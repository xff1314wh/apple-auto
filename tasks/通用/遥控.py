"""直接操作手机（不录制、不生成脚本）

左边是手机实时画面，对着画面点/拖/长按，动作立刻下发到手机：
  单击      → tap
  按住 700ms → 长按
  拖动      → 滑动（滚轮也能滑）
  右侧输入框 → 回车即发（键盘没弹起会自动去点输入框）

和 mirror 的区别：这里不记动作、不判异常页、不导出 py，只管操作顺滑。

顺滑是这么保证的：
  · 动作队列不设上限、不合并、不丢弃，点几下就发几下
  · 状态栏实时显示「待发 N」和每次的耗时，能看出系统收到了没
  · 画面走 9100 MJPEG 长连接 30 帧/秒，只留最新帧，旧帧直接扔
  · 点完 0.6 秒画面还没变化会标黄提醒，不用再猜生效没生效

运行：python tasks/通用/遥控.py
"""
import hashlib
import http.client
import io
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "core"))
import quick  # noqa: E402

PHONE_W, PHONE_H = 414, 896
VIEW_W = 356
VIEW_H = round(VIEW_W * PHONE_H / PHONE_W)

DRAG_PX = 20          # 画布位移超过这么多才当拖动
SWIPE_MIN_PT = 14     # 手机侧位移不足这么多点，仍按单击下发
LONG_MS = 700
FRAME_MS = 20
WHEEL_PT = 320        # 滚轮一格滑动多少手机点
WHEEL_MS = 260

MJPEG_HOST = "127.0.0.1"
MJPEG_PORT = quick.MJPEG_PORT
MJPEG_BOUNDARY = b"--BoundaryString"
RE_JPEG_LEN = re.compile(r"Content-Length:\s*(\d+)", re.I)

DESC = {"tap": "点击", "hold": "长按", "swipe": "滑动",
        "home": "主屏", "back": "返回", "text": "输入"}


def _parse_boundary(content_type):
    if not content_type:
        return None
    for part in content_type.split(";"):
        part = part.strip()
        if part.lower().startswith("boundary="):
            return part.split("=", 1)[1].strip().encode("latin1")
    return None


def _pop_jpeg_frame(buf, boundary):
    bi = buf.find(boundary)
    if bi < 0:
        return None, buf
    head_end = buf.find(b"\r\n\r\n", bi)
    if head_end < 0:
        return None, buf
    m = RE_JPEG_LEN.search(buf[bi:head_end].decode("latin1", "ignore"))
    if not m:
        return None, buf[bi + len(boundary):]
    n = int(m.group(1))
    start = head_end + 4
    end = start + n
    if len(buf) < end:
        return None, buf
    return buf[start:end], buf[end:]


class RemoteApp:
    def __init__(self, root):
        self.root = root
        self.stop = False
        self.lock = threading.Lock()
        self.raw = None
        self.raw_new = False
        self.raw_ts = 0.0
        self.pil = None
        self.pil_new = False

        self.photo = None
        self.item = None
        self.press = None
        self.dragging = False
        self.pending = 0
        self.inject_q = queue.Queue()     # 无上限：一下都不丢

        self._sig = None                  # 当前画面指纹，用来判断这一下有没有反应
        self._expect = None               # (指纹, 时间, 动作) 待确认
        self.shown = 0
        self.grabbed = 0
        self.used = 0
        self.fps_t = time.time()
        self.stream_fails = 0

        root.title("手机遥控 — 直接操作")
        root.geometry(f"{VIEW_W + 340}x{VIEW_H + 110}")
        root.minsize(VIEW_W + 320, 640)
        self._build()

        threading.Thread(target=self._mjpeg_worker, daemon=True).start()
        threading.Thread(target=self._decode_worker, daemon=True).start()
        threading.Thread(target=self._inject_loop, daemon=True).start()
        self.root.after(FRAME_MS, self._tick)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<Escape>", lambda e: self._send("back"))

    # ---------------- 界面 ----------------
    def _build(self):
        main = ttk.Frame(self.root, padding=8)
        main.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(main, width=VIEW_W, height=VIEW_H,
                                bg="#111", highlightthickness=0, cursor="hand2")
        self.canvas.pack(side="left")
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)

        side = ttk.Frame(main, padding=(10, 0, 0, 0))
        side.pack(side="left", fill="both", expand=True)

        ttk.Label(side, text="手机遥控", font=("", 12, "bold")).pack(anchor="w")
        ttk.Label(side, text=f"{PHONE_W}×{PHONE_H} · {quick.BASE}", foreground="#666").pack(anchor="w")

        row = ttk.Frame(side)
        row.pack(fill="x", pady=(10, 0))
        self.fps_lb = ttk.Label(row, text="画面：连接中…", foreground="#666")
        self.fps_lb.pack(anchor="w")
        self.act_lb = ttk.Label(row, text="上次：—", foreground="#666")
        self.act_lb.pack(anchor="w")
        self.q_lb = ttk.Label(row, text="待发 0", foreground="#666")
        self.q_lb.pack(anchor="w")

        ttk.Separator(side).pack(fill="x", pady=10)

        ttk.Label(side, text="输入文字").pack(anchor="w")
        self.text_in = ttk.Entry(side, width=20)
        self.text_in.pack(fill="x", pady=(4, 4))
        self.text_in.bind("<Return>", lambda e: self._send_text())
        ttk.Button(side, text="输入到手机", command=self._send_text).pack(fill="x")

        ttk.Separator(side).pack(fill="x", pady=10)

        ttk.Button(side, text="主屏（Home）", command=lambda: self._send("home")).pack(fill="x", pady=(0, 4))
        ttk.Button(side, text="返回（边缘手势）", command=lambda: self._send("back")).pack(fill="x", pady=(0, 4))
        ttk.Button(side, text="点亮屏幕", command=self._wake_screen).pack(fill="x")

        ttk.Separator(side).pack(fill="x", pady=10)
        ttk.Label(side, text="单击=点  按住=长按  拖动=滑", foreground="#888").pack(anchor="w")
        ttk.Label(side, text="滚轮=上下滑动  Esc=返回", foreground="#888").pack(anchor="w")

    # ---------------- 画面：读流 / 解码 / 贴图 ----------------
    def _mjpeg_worker(self):
        conn = None
        resp = None
        buf = b""
        boundary = MJPEG_BOUNDARY
        while not self.stop:
            try:
                if conn is None:
                    quick.ensure_session()
                    quick.tune_stream()
                    if not quick.ensure_mjpeg_forward(MJPEG_PORT, quick.UDID):
                        time.sleep(0.5)
                        continue
                    conn = http.client.HTTPConnection(MJPEG_HOST, MJPEG_PORT, timeout=10)
                    conn.request("GET", "/")
                    resp = conn.getresponse()
                    if resp.status != 200:
                        resp.read()
                        conn.close()
                        conn = None
                        time.sleep(0.5)
                        continue
                    boundary = _parse_boundary(resp.headers.get("Content-Type", "")) or MJPEG_BOUNDARY
                    buf = b""

                chunk = resp.read(65536)
                if not chunk:
                    raise EOFError("stream closed")
                buf += chunk
                jpeg, buf = _pop_jpeg_frame(buf, boundary)
                if jpeg is None or not jpeg.startswith(b"\xff\xd8"):
                    continue
                ts = time.time()
                with self.lock:
                    self.grabbed += 1
                    self.raw = jpeg
                    self.raw_ts = ts
                    self.raw_new = True
                    self.used += 1
            except Exception:
                try:
                    if conn:
                        conn.close()
                except Exception:
                    pass
                conn, resp, buf = None, None, b""
                self.stream_fails += 1
                if self.stream_fails >= 3:
                    threading.Thread(target=self._shot_worker, daemon=True).start()
                    return
                try:
                    quick.ensure_session()
                except Exception:
                    pass
                time.sleep(0.5)

    def _shot_worker(self):
        """9100 推流不可用时退回截图轮询。"""
        while not self.stop:
            t0 = time.time()
            try:
                r = quick.shot_bytes()
                data = r[0] if isinstance(r, tuple) else r
                if data:
                    with self.lock:
                        self.raw = data
                        self.raw_ts = time.time()
                        self.raw_new = True
            except Exception:
                time.sleep(0.8)
            time.sleep(max(0.0, 0.25 - (time.time() - t0)))

    def _decode_worker(self):
        from PIL import Image
        while not self.stop:
            raw = None
            with self.lock:
                if self.raw_new and self.raw:
                    raw = self.raw
                    self.raw = None
                    self.raw_new = False
            if raw is None:
                time.sleep(0.008)
                continue
            try:
                im = Image.open(io.BytesIO(raw)).convert("RGB")
                if im.width >= 600:
                    im = im.reduce(2)
                im = im.resize((VIEW_W, VIEW_H), Image.BILINEAR)
                with self.lock:
                    self.pil = im
                    self.pil_new = True
            except Exception:
                pass
            del raw

    def _tick(self):
        im = None
        with self.lock:
            if self.pil_new and self.pil:
                im = self.pil
                self.pil = None
                self.pil_new = False
        if im:
            try:
                self._sig = hashlib.md5(
                    im.resize((24, 52)).convert("L").tobytes()
                ).hexdigest()
                from PIL import ImageTk
                if self.photo is None:
                    self.photo = ImageTk.PhotoImage(im)
                    self.item = self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
                else:
                    self.photo.paste(im)
                self.canvas.tag_lower(self.item)
                self.canvas.tag_raise("mark")
                self.shown += 1
            except Exception as e:
                self.fps_lb.configure(text=f"贴图失败 {e}", foreground="#c0392b")
                self.photo = None
            del im

        # 点完一直没反应：标黄，别让人猜
        if self._expect and self._sig:
            sig0, t0, kind = self._expect
            if time.time() - t0 > 0.6:
                if self._sig == sig0:
                    self.act_lb.configure(text=f"⚠ 这一下（{DESC.get(kind, kind)}）画面没变化",
                                          foreground="#b8860b")
                self._expect = None

        if time.time() - self.fps_t > 2:
            span = time.time() - self.fps_t
            fps = self.shown / span
            if self.shown:
                self.fps_lb.configure(text=f"画面：{fps:.0f} 帧/秒", foreground="#0a7a52")
            else:
                self.fps_lb.configure(text="画面：无响应（检查数据线）", foreground="#c0392b")
            self.shown = 0
            self.fps_t = time.time()

        if not self.stop:
            self.root.after(FRAME_MS, self._tick)

    # ---------------- 手势 ----------------
    def _to_phone(self, x, y):
        return (round(x * PHONE_W / VIEW_W), round(y * PHONE_H / VIEW_H))

    def _on_press(self, ev):
        self.press = (ev.x, ev.y, time.time())
        self.dragging = False
        self.canvas.delete("preview")

    def _on_motion(self, ev):
        if not self.press:
            return
        x0, y0, _ = self.press
        if ((ev.x - x0) ** 2 + (ev.y - y0) ** 2) ** 0.5 > DRAG_PX:
            self.dragging = True
            self.canvas.delete("preview")
            self.canvas.create_line(x0, y0, ev.x, ev.y, fill="#ff9500", width=2, tags="preview")

    def _on_release(self, ev):
        if not self.press:
            return
        x0, y0, t0 = self.press
        self.press = None
        dt = int((time.time() - t0) * 1000)
        p0 = self._to_phone(x0, y0)
        p1 = self._to_phone(ev.x, ev.y)
        self.canvas.delete("preview")
        moved = ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5

        if self.dragging and moved >= SWIPE_MIN_PT:
            self._send("swipe", p0[0], p0[1], p1[0], p1[1], max(dt, 120))
            self._dot(ev.x, ev.y, "#0a7a52")
        elif self.dragging:
            self._send("tap", p0[0], p0[1])
            self._dot(ev.x, ev.y, "#ff3b30")
        elif dt >= LONG_MS:
            self._send("hold", p0[0], p0[1], dt)
            self._dot(ev.x, ev.y, "#ff9500")
        else:
            self._send("tap", p0[0], p0[1])
            self._dot(ev.x, ev.y, "#ff3b30")

    def _on_wheel(self, ev):
        step = -1 if ev.delta > 0 else 1        # 上滚 = 内容往下翻
        cx, cy = PHONE_W // 2, PHONE_H // 2
        self._send("swipe", cx, cy + step * WHEEL_PT // 2, cx, cy - step * WHEEL_PT // 2, WHEEL_MS)
        self._dot(VIEW_W // 2, VIEW_H // 2, "#0a7a52")

    def _dot(self, cx, cy, color):
        self.canvas.delete("mark")
        self.canvas.create_oval(cx - 10, cy - 10, cx + 10, cy + 10,
                                outline=color, width=2, tags="mark")
        self.canvas.tag_raise("mark")

    # ---------------- 下发 ----------------
    def _send(self, kind, *args):
        if kind in ("tap", "hold") and len(args) >= 2:
            self._last_tap = (args[0], args[1])   # 当作输入框锚点
        self.inject_q.put((kind, args))          # 不丢、不合并
        self.q_lb.configure(text=f"待发 {self.inject_q.qsize()}")
        if kind == "tap":
            self._expect = (self._sig, time.time(), kind)

    def _inject_loop(self):
        while not self.stop:
            try:
                kind, args = self.inject_q.get(timeout=0.3)
            except queue.Empty:
                continue
            t = time.time()
            ok, err = True, ""
            try:
                if kind == "tap":
                    r = quick.tap2(*args)
                elif kind == "hold":
                    r = quick.long_press(*args)
                elif kind == "swipe":
                    r = quick.swipe2(*args)
                elif kind == "home":
                    r = quick.press_home()
                elif kind == "back":
                    r = quick.go_back()
                elif kind == "text":
                    r = self._type_text(args[0])
                else:
                    r = None
                ok = not (isinstance(r, dict) and r.get("error"))
                if isinstance(r, dict) and r.get("skipped"):
                    ok, err = False, r.get("skipped")
                elif not ok:
                    err = str(r)[:80]
            except Exception as e:
                ok, err = False, f"{type(e).__name__}: {e}"
            dt = time.time() - t
            self.root.after(0, self._show_result, kind, ok, err, dt)

    def _type_text(self, s):
        # 自绘输入框（如支付宝密码框）的 keyboard_shown 恒为 False，不能拿它当前置条件；
        # 整串 typeText 会被吞，连续快发也会丢字，必须每字前重一下输入框再发 1 个字符。
        box = getattr(self, "_last_tap", None)
        n, total = quick.type_chars(s, box_xy=box, pre_gap=0.30, post_gap=0.65)
        if n < total:
            return {"error": "%d/%d 个字符没发出去" % (total - n, total)}
        return {"sent": total, "anchor": bool(box)}

    def _show_result(self, kind, ok, err, dt):
        self.q_lb.configure(text=f"待发 {self.inject_q.qsize()}")
        name = DESC.get(kind, kind)
        if ok:
            self.act_lb.configure(text=f"✓ {name} {dt:.2f}s", foreground="#0a7a52")
        else:
            self.act_lb.configure(text=f"✗ {name}：{err[:44]}", foreground="#c0392b")

    # ---------------- 杂项 ----------------
    def _send_text(self):
        s = self.text_in.get().strip()
        if not s:
            return
        self.text_in.delete(0, "end")
        self._send("text", s)

    def _wake_screen(self):
        def work():
            try:
                if quick.is_locked() is False:
                    self.root.after(0, lambda: self.act_lb.configure(
                        text="屏幕已亮，无需唤醒", foreground="#666"))
                    return
                quick.wake()
                self.root.after(0, lambda: self.act_lb.configure(
                    text="✓ 已点亮屏幕", foreground="#0a7a52"))
            except Exception as e:
                msg = f"唤醒失败 {type(e).__name__}"
                self.root.after(0, lambda: self.act_lb.configure(text=msg, foreground="#c0392b"))
        threading.Thread(target=work, daemon=True).start()

    def _close(self):
        self.stop = True
        try:
            self.root.destroy()
        except Exception:
            pass


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    RemoteApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
