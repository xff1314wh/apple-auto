"""WDA HTTP 控制台。用法: python quick.py <action> [args]"""
import base64
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    from . import screen
except ImportError:  # 直接当脚本跑（python quick.py ...）
    import screen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

# ---- 多设备槽位 ----
# 单机运行时这些环境变量都不存在，全部落到下面的默认值，行为与以前完全一致。
# 多开时由启动器（tasks/通用/multi_run.py）或 GUI 给每个任务子进程注入一套，
# 每台手机因此拥有独立的 WDA 端口、UDID 和 session 文件，互不覆盖 session。
SLOT = os.environ.get("WDA_SLOT", "").strip()
BASE = os.environ.get("WDA_BASE", "").strip() or "http://127.0.0.1:8100"
UDID = os.environ.get("WDA_UDID", "").strip() or "00008030-001E44DE02D0802E"
MJPEG_PORT = int(os.environ.get("WDA_MJPEG_PORT", "").strip() or "9100")
MJPEG_FPS = int(os.environ.get("WDA_MJPEG_FPS", "").strip() or "30")
# 预览流 JPEG 质量（1-100）：只影响 mirror 窗口画面，主流程 OCR 走高清 screenshot 不受影响。
# 调低 → 单帧变小、编码和 USB 传输排队更短、预览更跟手；太低文字会糊，可用 WDA_MJPEG_QUALITY 调。
MJPEG_QUALITY = max(1, min(100, int(os.environ.get("WDA_MJPEG_QUALITY", "").strip() or "15")))
# WDA 的 MJPEG 默认只推 10fps，录屏预览明显滞后；30fps 实测 29fps。
ACT_TIMEOUT = 8          # 点击 / 手势超时（秒）：正常 1~2s 就回，卡住也只等 8s 而不是 40s

# session 文件按本地端口分家：两台手机各写各的，否则第二个建 session 会顶掉第一个，
# 两边不停 invalid session 重建，直接把两台都拖死。8100 沿用旧文件名保持兼容。
_PORT_TAG = BASE.rstrip("/").rsplit(":", 1)[-1] or "8100"
SID_FILE = os.path.join(DATA, "wda_sid.txt" if _PORT_TAG == "8100" else f"wda_sid_{_PORT_TAG}.txt")

os.makedirs(os.path.join(DATA, "shots"), exist_ok=True)


def _session_dead(resp):
    if not isinstance(resp, dict):
        return False
    s = json.dumps(resp, ensure_ascii=False)
    return ("invalid session id" in s) or ("Session does not exist" in s)


_HTTP_TLS = threading.local()


def _conn_for(base, timeout):
    """返回当前线程复用的 HTTPConnection；BASE 或端口变化时自动重连。"""
    u = urllib.parse.urlsplit(base)
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    key = (u.scheme, host, port)
    cached = getattr(_HTTP_TLS, "conn", None)
    if cached is not None and cached[0] == key:
        conn = cached[1]
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn, True, key
    if cached is not None:
        try:
            cached[1].close()
        except Exception:
            pass
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = cls(host, port, timeout=timeout)
    _HTTP_TLS.conn = (key, conn)
    return conn, False, key


def _drop_conn():
    cached = getattr(_HTTP_TLS, "conn", None)
    if cached is not None:
        try:
            cached[1].close()
        except Exception:
            pass
        _HTTP_TLS.conn = None


def _send_once(method, path, payload, timeout):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Connection": "keep-alive"}
    if data:
        headers["Content-Type"] = "application/json"
    u = urllib.parse.urlsplit(BASE)
    prefix = u.path.rstrip("/")
    req_path = prefix + path if prefix else path
    for attempt in (0, 1):
        conn, reused, _ = _conn_for(BASE, timeout)
        try:
            conn.request(method, req_path, body=data, headers=headers)
            r = conn.getresponse()
            body = r.read().decode("utf-8", "replace")
            if r.status >= 400:
                return {"error": f"HTTP {r.status}: {body[:400]}"}
            return json.loads(body) if body else {}
        except (http.client.RemoteDisconnected, BrokenPipeError,
                ConnectionResetError, ConnectionAbortedError) as e:
            _drop_conn()
            if reused and attempt == 0:
                continue
            return {"error": f"{type(e).__name__}: {e}"}
        except Exception as e:
            _drop_conn()
            return {"error": f"{type(e).__name__}: {e}"}


def _req(method, path, payload=None, timeout=40, _retried=False):
    resp = _send_once(method, path, payload, timeout)
    if _retried or not _session_dead(resp):
        return resp
    old_sid = session()
    nr = start()
    if not nr.get("session"):
        return resp
    time.sleep(0.4)  # 新建 session 需要一点时间才在 WDA 注册好，否则紧接着的请求仍 404
    path = path.replace("/session/" + old_sid, "/session/" + nr["session"])
    return _req(method, path, payload, timeout, _retried=True)


BUNDLE_FILE = SID_FILE + ".bundle"


def session():
    with open(SID_FILE, encoding="utf-8-sig") as f:
        return f.read().strip()


def bound_bundle():
    """当前 session 创建时绑定的 bundleId；空串表示不绑定（能操作任意前台 App）。"""
    try:
        with open(BUNDLE_FILE, encoding="utf-8-sig") as f:
            return f.read().strip()
    except Exception:
        return ""


def _write_bound(bundle):
    try:
        with open(BUNDLE_FILE, "w", encoding="utf-8") as f:
            f.write(bundle or "")
    except Exception:
        pass


def active_bundle():
    """当前前台 App 的 bundleId；取不到返回空串。

    刚重建 session / App 正在切换的瞬间会返回空，直接信它会把「其实在第三方 App」
    误判成「已在目标 App」，退页面时就会一直空点固定坐标。所以重试两次。
    """
    for i in range(3):
        r = _req("GET", f"/session/{session()}/wda/activeAppInfo", None, timeout=10)
        v = r.get("value") or {}
        bid = v.get("bundleId") or ""
        if bid:
            return bid
        if i < 2:
            time.sleep(0.2)
    return ""


def start(bundle=""):
    payload = {"capabilities": {"alwaysMatch": ({"bundleId": bundle} if bundle else {})}}
    r = _req("POST", "/session", payload)
    sid = None
    if isinstance(r.get("value"), dict):
        sid = r["value"].get("sessionId")
    sid = sid or r.get("sessionId")
    if not sid:
        return {"error": r}
    with open(SID_FILE, "w", encoding="utf-8") as f:
        f.write(sid)
    _write_bound(bundle)
    return {"session": sid}


_TUNED = set()


def tune_stream(sid=None, fps=None):
    """把会话的三件事一次调好（同一 session 只做一次）：

    1. mjpegServerFramerate：WDA 默认只推 10fps，预览比手上慢半拍；
    2. waitForIdleTimeout / animationCoolOffTimeout：默认 10s / 2s，
       每次交互后 WDA 都要等 app「静止」，而快手播放页的视频一直在动，
       永远等不到静止，点击就会卡到超时才返回（实测 8.71s，压到 0.1s 后 0.41s）。
    只影响等待策略，不改变点击与抓帧的语义。
    """
    sid = sid or session()
    fps = MJPEG_FPS if fps is None else int(fps)
    # 上限 30：真机实测 45 只多 3 帧且单帧体积翻倍，60 会把 WDA 的 mjpeg server
    # 直接打挂（9100 拒连，只能重连恢复）。
    fps = max(5, min(fps, 30))
    if not sid or (sid, fps) in _TUNED:
        return None
    r = _req("POST", f"/session/{sid}/appium/settings",
             {"settings": {"mjpegServerFramerate": fps,
                           "mjpegServerScreenshotQuality": MJPEG_QUALITY,
                           "mjpegServerCompressionQuality": MJPEG_QUALITY,
                           "waitForIdleTimeout": 0.1,
                           "animationCoolOffTimeout": 0.1}}, timeout=10)
    if not (isinstance(r, dict) and r.get("error")):
        _TUNED.add((sid, fps))
    return r

def ensure_session():
    """任务开始前统一入口：校验当前会话是否还活着，失效才重建。

    判活顺序：读本地 sid → 探活一次；有效就保留，无 sid / 失效 / 连不上则重建。
    重连判断只收敛在连接层，GUI、渲染模板、手工脚本都调这里，不各自实现。

    返回 {"session": sid, "reconnected": bool, "error": None | 详情}。
    """
    sid = ""
    try:
        sid = session()
    except Exception:
        sid = ""

    if sid:
        probe = _send_once("GET", f"/session/{sid}/screenshot", None, 10)
        alive = not (isinstance(probe, dict)
                     and (probe.get("error") or _session_dead(probe)))
        if alive:
            bound = bound_bundle()
            if not bound:
                tune_stream(sid)
                return {"session": sid, "reconnected": False, "error": None}
            # 绑定了某个 App：截图能取不代表能用 —— App 一旦退出，这个 session 上
            # 所有交互都会 400「is not running」，必须确认它还在前台
            info = _send_once("GET", f"/session/{sid}/wda/activeAppInfo", None, 8)
            cur = ((info or {}).get("value") or {}).get("bundleId") or ""
            if cur == bound:
                tune_stream(sid)
                return {"session": sid, "reconnected": False, "error": None}

    nr = start("")
    if nr.get("session"):
        tune_stream(nr["session"])
        return {"session": nr["session"], "reconnected": True, "error": None}
    return {"session": sid, "reconnected": False, "error": nr}


def _port_open(host, port):
    """探测本机端口是否可连通（不发应用层请求）。"""
    s = socket.socket()
    s.settimeout(1.0)
    try:
        s.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        s.close()


_FWD_LOCK = threading.Lock()


def ensure_mjpeg_forward(port=None, udid=None, timeout=5.0, spawn=True):
    """确保某台设备的 MJPEG 流端口已 usbmux 转发到本机。

    port/udid 不传就用本进程身份（slot 的环境变量）。GUI 里同时预览多台时必须
    显式传：GUI 进程的 quick 身份是默认那台，写死 9100/默认 UDID 会让第二台永远黑屏。
    spawn=False 时只探测、不新建转发进程（避免反复失败时堆一堆 forward）。
    """
    port = int(port or MJPEG_PORT)
    udid = (udid or UDID).strip()
    if _port_open("127.0.0.1", port):
        return True
    if not spawn:
        return False
    # 并发时（GUI 多线程 / 多任务同时启动）串行化：同一端口只能起一条 forward，
    # 重复两条会同时 LISTEN，连接被随机分到不同链路，表现为间歇性连接重置
    with _FWD_LOCK:
        if _port_open("127.0.0.1", port):
            return True
        subprocess.Popen(
            [sys.executable, "-m", "pymobiledevice3", "usbmux", "forward",
             str(port), str(port), f"--serial={udid}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + timeout
    while time.time() < end:
        if _port_open("127.0.0.1", port):
            return True
        time.sleep(0.3)
    return False


def go_back(y=448):
    """返回上一页：左边缘分步右滑（单跳不行，必须分几步走，实测微信有效）"""
    gy = int(screen.sy(y))
    acts = [{"type": "pointer", "id": "finger1",
             "parameters": {"pointerType": "touch"},
             "actions": [
                 {"type": "pointerMove", "duration": 0, "x": 1, "y": gy},
                 {"type": "pointerDown", "button": 0},
                 {"type": "pointerMove", "duration": 20, "x": int(screen.sx(40)), "y": gy},
                 {"type": "pointerMove", "duration": 40, "x": int(screen.sx(120)), "y": gy},
                 {"type": "pointerMove", "duration": 60, "x": int(screen.sx(260)), "y": gy},
                 {"type": "pointerUp", "button": 0}]}]
    return _actions(acts)


def press_home():
    """按 Home 键回主屏（/wda/pressButton 实测可用）"""
    return _req("POST", "/session/" + session() + "/wda/pressButton", {"name": "home"})


def tap(x, y):
    x, y = screen.scaled((x, y))
    return _req("POST", f"/session/{session()}/wda/tap/0", {"x": int(x), "y": int(y)})


def keys(text):
    r = _req("POST", f"/session/{session()}/wda/keys", {"value": [text]})
    if _invalid_state(r):
        _repair(r)
        r = _req("POST", f"/session/{session()}/wda/keys", {"value": [text]})
    return r


def find_input_point():
    """当前页第一个可编辑输入框的中心点（逻辑坐标）；找不到返回 None。

    用于不依赖「用户先点一下框」的输入：支付宝这类自绘输入框读不到 value，
    但节点本身还在 source 里，能拿到 rect。
    """
    r = _req("GET", f"/session/{session()}/source", None, timeout=20)
    s = r.get("value") or ""
    for tag in ("SecureTextField", "TextField", "TextView"):
        for m in re.finditer(r"<XCUIElementType" + tag + r" ([^>]*)>", s):
            a = m.group(1)
            if 'enabled="true"' not in a or 'visible="true"' not in a:
                continue
            rc = re.search(r'x="(-?\d+)" y="(-?\d+)" width="(\d+)" height="(\d+)"', a)
            if not rc:
                continue
            x, y, w, h = (int(v) for v in rc.groups())
            if w < 20 or h < 10:
                continue
            return (x + w // 2, y + h // 2)
    return None


def type_chars(text, box_xy=None, pre_gap=0.30, post_gap=0.65, auto_focus=False):
    """逐字符输入：每个字符打之前重新点一次输入框。

    支付宝等自绘输入框（XCUIElementTypeTextView）只认单字符注入，
    整串 typeText 会被吞掉（实测 6 位一字不进），必须一位一位打。
    box_xy 为输入框中心的逻辑坐标；None 表示不重复点击。
    返回 (成功字符数, 总数)。
    """
    if box_xy is None and auto_focus:
        box_xy = find_input_point()
    ok = 0
    for ch in text:
        if box_xy:
            tap2(box_xy[0], box_xy[1])
            time.sleep(pre_gap)
        r = keys(ch)
        if not r.get("error"):
            ok += 1
        time.sleep(post_gap)
    return ok, len(text)


def keyboard_shown():
    """系统键盘当前是否弹着。"""
    r = _req("GET", f"/session/{session()}/wda/keyboard/shown", None, timeout=8)
    return bool(r.get("value"))


def wait_keyboard(timeout=2.0):
    """等键盘起来，超时返回 False。"""
    t = time.time()
    while time.time() - t < timeout:
        if keyboard_shown():
            return True
        time.sleep(0.15)
    return keyboard_shown()


def focus_input():
    """键盘没起时自己去点页面上的输入框。返回 (ok, err)。"""
    sid = session()
    r = _req("POST", f"/session/{sid}/elements",
             {"using": "xpath",
              "value": "//XCUIElementTypeTextField | //XCUIElementTypeSecureTextField "
                       "| //XCUIElementTypeTextView | //XCUIElementTypeSearchField"},
             timeout=15)
    els = r.get("value") or []
    if not isinstance(els, list) or not els:
        return False, "当前页没找到输入框"
    eid = els[0].get("ELEMENT") or els[0].get("element-6066-11e4-a52e-4f735466cecf")
    rr = _req("GET", f"/session/{sid}/element/{eid}/rect", None, timeout=10)
    rc = rr.get("value") or {}
    if not rc:
        return False, "拿不到输入框位置"
    tap2(int(rc["x"] + rc["width"] / 2), int(rc["y"] + rc["height"] / 2))
    return True, ""


def shot(path):
    r = _req("GET", f"/session/{session()}/screenshot", timeout=20)
    b64 = (r.get("value") or "")
    if isinstance(b64, dict):
        b64 = b64.get("data", "")
    if not b64:
        return {"error": r}
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64))
    return {"saved": path}


def shot_bytes():
    """取一张截图原始字节，不落盘（镜像窗口用）。"""
    r = _req("GET", f"/session/{session()}/screenshot", timeout=20)
    b64 = (r.get("value") or "")
    if isinstance(b64, dict):
        b64 = b64.get("data", "")
    if not b64:
        return None, r
    return base64.b64decode(b64), None


def source(path):
    r = _req("GET", f"/session/{session()}/source", timeout=25)
    with open(path, "w", encoding="utf-8") as f:
        f.write(r.get("value", ""))
    return {"saved": path, "len": len(r.get("value", ""))}


# 当前要操作的 App。session 一旦绑定的 App 被切到后台/挂起，WDA 所有交互都会
# 返回 400 "invalid element state" —— 表现就是"手机点不动了"，其实 session 没死。
# 记录目标 bundle，出错时重新激活它就能继续用同一个 session。
TARGET_BUNDLE = os.environ.get("TASK_BUNDLE") or "com.kuaishou.nebula"


def set_target_bundle(bid):
    """改「出错时拉回前台」的目标 App。

    遥控别的 App（如支付宝）前必须设成当前前台，否则任何一次 invalid state
    都会把快手拉回来，表现就是「点一下被吞、页面还跳走了」。
    """
    global TARGET_BUNDLE
    if bid:
        TARGET_BUNDLE = bid
    return TARGET_BUNDLE


def _invalid_state(resp):
    try:
        return "invalid element state" in json.dumps(resp, ensure_ascii=False)
    except Exception:
        return False


def _recover_app():
    """把 App 拉回前台，让绑定的 session 恢复可用。"""
    try:
        app_activate(TARGET_BUNDLE)
    except Exception:
        pass
    time.sleep(0.8)


def _err_text(resp):
    try:
        return json.dumps(resp, ensure_ascii=False)
    except Exception:
        return str(resp)


def _app_gone(resp):
    """session 绑定的 App 已经不在运行（退出/闪退/被清后台）。

    这种状态下所有交互都返回 400「is not running」，而且激活任何别的 App 都救不回来
    —— 必须重建 session，否则表现就是「手机彻底点不动」。
    """
    t = _err_text(resp)
    return ("is not running" in t) or ("possibly crashed" in t) or ("has died" in t)


def _repair(resp):
    """交互失败后的恢复：App 没了就重建 session，否则只是被切后台，拉回前台即可。"""
    if _app_gone(resp):
        try:
            start("")
            time.sleep(0.5)
            return
        except Exception:
            pass
    _recover_app()


def tap2(x, y):
    x, y = screen.scaled((x, y))
    acts = {"actions": [{"type": "pointer", "id": "finger1",
                         "parameters": {"pointerType": "touch"},
                         "actions": [
                             {"type": "pointerMove", "duration": 0, "x": int(x), "y": int(y)},
                             {"type": "pointerDown", "button": 0},
                             {"type": "pause", "duration": 80},
                             {"type": "pointerUp", "button": 0}]}]}
    r = _req("POST", f"/session/{session()}/actions", acts, timeout=ACT_TIMEOUT)
    if _invalid_state(r):
        _repair(r)
        r = _req("POST", f"/session/{session()}/actions", acts, timeout=ACT_TIMEOUT)
    return r


def swipe(x1, y1, x2, y2, dur=0.3):
    x1, y1 = screen.scaled((x1, y1))
    x2, y2 = screen.scaled((x2, y2))
    return _req("POST", f"/session/{session()}/wda/dragfromtoforduration",
                {"fromX": x1, "fromY": y1, "toX": x2, "toY": y2, "duration": dur},
                timeout=ACT_TIMEOUT)


def _actions(acts, timeout=ACT_TIMEOUT):
    return _req("POST", f"/session/{session()}/actions", {"actions": acts}, timeout=timeout)


def long_press(x, y, hold_ms=1200):
    """按住 hold_ms 毫秒再松手。"""
    x, y = screen.scaled((x, y))
    acts = [{"type": "pointer", "id": "finger1",
             "parameters": {"pointerType": "touch"},
             "actions": [{"type": "pointerMove", "duration": 0, "x": int(x), "y": int(y)},
                         {"type": "pointerDown", "button": 0},
                         {"type": "pause", "duration": int(hold_ms)},
                         {"type": "pointerUp", "button": 0}]}]
    return _actions(acts)


def swipe2(x1, y1, x2, y2, dur_ms=300, settle_ms=0):
    """从 (x1,y1) 滑到 (x2,y2)，全程 dur_ms 毫秒；带中间轨迹点，便于 WebView 识别为拖拽滚动。

    :param settle_ms: 松手前在终点按住不动的毫秒数。

    iOS 的 UIScrollView 按松手瞬间的触摸速度做惯性减速。末段是
    (距离/2)/(时长/2)，300ms 滑 400pt 就是 ~1000pt/s，松手后还会再滚
    300~500pt —— 表单页会直接划过头、把中间一行字段带出视野。
    settle_ms>0 时手指到终点先停住，系统算出的 velocity 归零，抬手即停。
    """
    x1, y1 = screen.scaled((x1, y1))
    x2, y2 = screen.scaled((x2, y2))
    mx = (x1 + x2) / 2
    my = (y1 + y2) / 2
    acts = [{"type": "pointer", "id": "finger1",
             "parameters": {"pointerType": "touch"},
             "actions": [{"type": "pointerMove", "duration": 0, "x": int(x1), "y": int(y1)},
                         {"type": "pointerDown", "button": 0},
                         {"type": "pointerMove", "duration": int(dur_ms / 2), "x": int(mx), "y": int(my)},
                         {"type": "pointerMove", "duration": int(dur_ms / 2), "x": int(x2), "y": int(y2)}]}]
    if settle_ms > 0:
        acts[0]["actions"].append({"type": "pause", "duration": int(settle_ms)})
    acts[0]["actions"].append({"type": "pointerUp", "button": 0})
    return _actions(acts)


def find_el(using, value):
    """按 using(label/name/accessibility id) 找元素，返回 element id"""
    r = _req("POST", f"/session/{session()}/element",
             {"using": using, "value": value}, timeout=20)
    v = r.get("value") or {}
    if isinstance(v, dict):
        for k in ("ELEMENT", "element-6066-11e4-a52e-4f7302a00e33", "elementId"):
            if v.get(k):
                return {"eid": v[k]}
    return {"error": r}


def click(eid):
    return _req("POST", f"/session/{session()}/element/{eid}/click", {"id": eid}, timeout=20)


def find_by_xpath(xpath):
    """按 xpath 找元素，返回 element id；找不到返回 None。"""
    r = _req("POST", f"/session/{session()}/element",
             {"using": "xpath", "value": xpath}, timeout=20)
    v = r.get("value") or {}
    for k in ("ELEMENT", "element-6066-11e4-a52e-4f735466cecf", "elementId"):
        if isinstance(v, dict) and v.get(k) and v[k]:
            return v[k]
    return None


def find_elements(xpath):
    """按 xpath 批量查询元素，返回 element id 列表；找不到返回空列表。

    标准 /elements 端点可返回同类型全部元素，用于按页面顺序和输入框节点一一配对。
    """
    r = _req("POST", f"/session/{session()}/elements",
             {"using": "xpath", "value": xpath}, timeout=20)
    v = r.get("value") or []
    out = []
    if isinstance(v, list):
        for el in v:
            if isinstance(el, dict):
                eid = (el.get("ELEMENT")
                       or el.get("element-6066-11e4-a52e-4f735466cecf")
                       or el.get("elementId"))
                if eid:
                    out.append(eid)
    return out


def set_value(eid, text):
    """覆盖式写入元素文本（WDA /element/{id}/value）。

    对快手自管输入框是直接覆盖，不像 keys() 那样逐字追加，可避免旧词残留拼接。
    """
    return _req("POST", f"/session/{session()}/element/{eid}/value",
                {"value": [text]}, timeout=15)


def findclick(using, value):
    e = find_el(using, value)
    if e.get("error"):
        return e
    return click(e["eid"])


def _dvt(*args, timeout=30):
    """经 pymobiledevice3 DVT 设备层下发命令（依赖本地 tunneld 常驻）。

    返回 {ok, out, err}；隧道不通或设备锁屏时 ok=False。
    """
    cmd = [sys.executable, "-m", "pymobiledevice3", "developer", "dvt",
           *args, "--udid", UDID]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        err = (p.stderr or "").strip()
        ok = p.returncode == 0
        # pymobiledevice3 连不上 tunneld 时仍返回 0、stdout 为空，必须按 stderr 判失败，
        # 否则上层会把空输出当成功再去 json.loads 炸掉。
        if ok and ("Unable to connect to Tunneld" in err or "InvalidServiceError" in err):
            ok = False
        return {"ok": ok,
                "out": (p.stdout or "").strip(),
                "err": err[-200:]}
    except Exception as e:
        return {"ok": False, "err": f"{type(e).__name__}: {e}"}


def activate_app(bundle):
    """拉起/激活 App。

    WDA 未注册 App 启停 HTTP 路由（appium / wda 端点全 404），
    可用通道是：用 bundleId 新建一个 WDA session，由 WDA 附着并拉起该 App。
    """
    r = start(bundle)
    return r if r.get("session") else {"error": r}


def app_activate(bundle):
    """把已在后台的 App 拉到前台，不重启进程。

    与 activate_app 的区别：activate_app 走新建 session，等价 launch，会把 App 重启、
    页面状态丢光；这个端点只做前台切换，App 还活着时原页面原样留着。
    """
    return _req("POST", f"/session/{session()}/wda/apps/activate",
                {"bundleId": bundle}, timeout=15)


def terminate_app(bundle):
    """杀后台进程（DVT pkill，按 bundleId 匹配，需 tunneld 在跑）。

    成功返回 {ok: True}；隧道不通时返回 {ok: False, error}，调用方据此降级。
    """
    r = _dvt("pkill", bundle, "--bundle")
    if r["ok"]:
        return {"ok": True}
    return {"ok": False, "error": (r.get("err") or "pkill 失败") + "（需管理员 tunneld 隧道在运行）"}


WDA_BUNDLE = "com.facebook.WebDriverAgentRunner"


def _proclist():
    r = _dvt("proclist", timeout=30)
    if not r["ok"]:
        return None, (r.get("err") or "proclist 失败") + "（需管理员 tunneld 隧道在运行）"
    if not r["out"]:
        return None, "proclist 无输出（tunneld 隧道未运行）"
    try:
        return json.loads(r["out"]), None
    except Exception as e:
        return None, f"解析进程列表失败：{e}"


def _wda_terminate(bundle, timeout=20):
    """用 WDA 结束一个 App，返回 (是否已终止, 说明)。

    App 正在运行时 WDA 把它杀掉，HTTP 连接常被一起带断；
    这种断连按「已终止」算，并重建 session 供后续调用。
    """
    r = _req("POST", "/session/%s/wda/apps/terminate" % session(),
             {"bundleId": bundle}, timeout=timeout)
    if "error" in r:
        note = str(r.get("error"))
        low = note.lower()
        need_new = ("close" in low or "reset" in low or "abort" in low
                    or "connection" in low or "remotedisconnect" in low)
        if need_new:
            ensure_session()
            time.sleep(0.3)
            return True, "杀掉后连接断开"
        return False, note
    v = r.get("value")
    if isinstance(v, dict):
        v = v.get("value")
    return bool(v), ("已终止" if v else "未在运行")


def clear_background(exclude=None):
    """清空后台用户 App，保留 WDA 与系统进程。

    只杀 bundleId 属于已装用户 App 列表的运行中进程；WDA runner 显式排除。
    :param exclude: 额外排除的 bundle 列表。
    :return: {ok, killed:[{name,bundle,pid}], skipped:[...], errors:[...]}
    """
    exclude = set(exclude or [])
    exclude.add(WDA_BUNDLE)

    procs, err = _proclist()      # 需要管理员 tunneld；拿不到就走下面的 WDA 兜底
    need_wda = procs is None

    try:
        from apps import list_installed_apps
        user_apps, e2 = list_installed_apps()
    except Exception as e:
        return {"ok": False, "error": f"列举用户 App 失败：{e}", "killed": [], "skipped": [], "errors": [str(e)]}
    if e2:
        return {"ok": False, "error": f"列举用户 App 失败：{e2}", "killed": [], "skipped": [], "errors": [e2]}
    user_bundles = {a["bundle"] for a in user_apps}

    if need_wda:
        # 隧道没起（要管理员）时：先用 WDA 把前台 App 结束掉，再逐个清其余已装 App。
        # 没在运行的 App 会立刻返回 false，连接不断，只有真正在跑的会断一次连接。
        killed, errors = [], []
        active = active_bundle()
        order = ([active] if active in user_bundles else []) + \
                [b for b in sorted(user_bundles) if b != active]
        for b in order:
            if b in exclude or "WebDriverAgent" in b:
                continue
            ok, note = _wda_terminate(b)
            if ok:
                killed.append({"name": "", "bundle": b, "pid": None})
            elif note and note != "未在运行":
                errors.append(f"{b}: {note}")
        return {"ok": True, "killed": killed, "skipped": [], "errors": errors,
                "via": "wda", "note": err}

    killed, skipped, errors = [], [], []
    for proc in procs:
        bundle = proc.get("bundleIdentifier") or ""
        if not bundle:
            continue
        if bundle in exclude or "WebDriverAgent" in bundle:
            skipped.append({"name": proc.get("name"), "bundle": bundle, "pid": proc.get("pid")})
            continue
        if bundle not in user_bundles:
            continue  # 系统/自带 App 不动
        pid = proc.get("pid")
        if not pid:
            continue
        r = _dvt("kill", str(pid), timeout=15)
        if r["ok"]:
            killed.append({"name": proc.get("name"), "bundle": bundle, "pid": pid})
        else:
            errors.append(f"{bundle}(pid {pid}): {r.get('err')}")

    return {"ok": not errors, "killed": killed, "skipped": skipped, "errors": errors}


def open_app(bundle, clean=False):
    """打开 App。

    clean=True：先 DVT pkill 清掉后台进程，再由 WDA session 重新附着拉起，
    实现冷启动；杀进程失败不阻断，降级为直接激活。
    clean=False：直接激活（后台拉前台，不在则启动）。
    """
    killed = None
    if clean:
        killed = terminate_app(bundle)
        if killed.get("ok"):
            time.sleep(0.6)
    r = activate_app(bundle)
    if killed and not killed.get("ok"):
        r["kill_fallback"] = killed
    return r


def is_locked():
    """设备是否处于锁屏状态。查不到时返回 None。

    `/wda/locked` 在 iOS 18 上会偶发挂死：同一时刻 /status 只要 0.05 秒就回来，
    它却一直不响应。默认 40 秒会被放大成"任务卡在启动"（ensure_unlocked 调两次
    + prepare 一次，最坏 120 秒），所以这里单独压到 3 秒，查不到就当未知。
    """
    sid = session()
    r = _req("GET", f"/session/{sid}/wda/locked", timeout=3)
    v = r.get("value")
    return v if isinstance(v, bool) else None


def wake():
    """唤醒屏幕（亮到密码页）。仅点亮，不能代替输入密码解锁。"""
    return _req("POST", f"/session/{session()}/wda/unlock", {}, timeout=8)


# 密码盘数字键中心（逻辑坐标 414x896，iOS 18.7.8 在 iPhone 11 上实测）。
# 旧表按更早的锁屏标定，整体偏下最多 60 点（0 键完全点空），已按实测重标。
# 换机型/换系统优先走 _pin_layout() 的 OCR 自适应，这张表只做兜底。
_PIN_KEYS = {
    "1": (92, 364), "2": (207, 364), "3": (321, 364),
    "4": (92, 455), "5": (207, 455), "6": (321, 455),
    "7": (92, 546), "8": (207, 546), "9": (321, 546),
    "0": (207, 637),
}

# 数字键与它正下方字母标签的纵向偏移（实测 414x896：28 / 36 / 46），
# 以及行距 91：0 键落在第三行再往下正好一个行距。
_PIN_ROW_OFFSET = {"ABC": 28, "DEF": 28, "GHI": 36, "JKL": 36, "MNO": 36,
                   "PQRS": 46, "TUV": 46, "WXYZ": 46}
_PIN_ROW_STEP = 91


def _pin_layout():
    """按锁屏密码页的字母标签反推数字键中心，适配不同机型；识别不到返回 None。

    iOS 密码盘的数字是大号白字，OCR 常常整个漏读，但下方 ABC/GHI/PQRS 这些
    小字非常稳定。用三列字母的 x 当列中心、字母 y 减固定偏移得到数字行 y，
    0 键再往下加一个行距，就不必为每台机型重标坐标。
    """
    try:
        try:
            import ocr
        except ImportError:
            from . import ocr
        b = shot_bytes()
        b = b[0] if isinstance(b, tuple) else b
        if not b:
            return None
        items = ocr.recognize(b)
    except Exception:
        return None
    col = {}
    for it in items:
        t = (it.text or "").strip().upper()
        if t in _PIN_ROW_OFFSET:
            col[t] = (float(it.center[0]), float(it.center[1]))
    need = ("ABC", "GHI", "PQRS", "WXYZ")
    if not all(k in col for k in need):
        return None
    x2 = col["ABC"][0]
    x1 = col["GHI"][0]
    x3 = col["WXYZ"][0]
    y1 = col["ABC"][1] - _PIN_ROW_OFFSET["ABC"]
    y2 = col["GHI"][1] - _PIN_ROW_OFFSET["GHI"]
    y3 = col["PQRS"][1] - _PIN_ROW_OFFSET["PQRS"]
    return {
        "1": (x1, y1), "2": (x2, y1), "3": (x3, y1),
        "4": (x1, y2), "5": (x2, y2), "6": (x3, y2),
        "7": (x1, y3), "8": (x2, y3), "9": (x3, y3),
        "0": (x2, y3 + _PIN_ROW_STEP),
    }


def unlock(pin, interval=0.35, settle=2.0):
    """唤醒并输入密码解锁（库内工具，主流程不自动调用）。

    :param pin: 数字锁屏密码字符串，由调用方传入；本模块不持久化、不写死密码。
    :param interval: 按键间隔秒。
    :param settle: 输完等待解锁完成的秒数。
    :return: {"unlocked": bool, "already": bool, "locked_after": bool|None}
    """
    if is_locked() is False:
        return {"unlocked": True, "already": True, "locked_after": False}

    # wake 端点会阻塞等待解锁，丢到线程里跑，主线程继续等密码页出现
    threading.Thread(target=wake, daemon=True).start()
    time.sleep(1.3)
    # 唤醒本身可能就把设备解开了（无密码 / 刚解过），这时绝不能再发按键，
    # 否则数字会落进当前前台 App 的输入框里。
    if is_locked() is False:
        return {"unlocked": True, "already": True, "locked_after": False}

    pin = str(pin)
    for ch in pin:
        if not ch.isdigit():
            return {"unlocked": False, "already": False, "error": f"非法密码位: {ch}"}

    # 锁屏密码页收不到 /actions 的合成点击：实测点 0 键中心圆点纹丝不动，
    # 坐标怎么标都没用。WDA 的 keys 通道直接发数字键才生效（实测第一下就实心），
    # 且不依赖机型坐标。逐位发，留一点节流时间，别被 iOS 丢键。
    sid = session()
    sent = 0
    for ch in pin:
        r = _req("POST", f"/session/{sid}/wda/keys", {"value": [ch]}, 8)
        if r.get("error"):
            break
        sent += 1
        time.sleep(0.22)
    if sent < len(pin):
        # 老版 WDA 没有 keys 端点时才退回坐标点击（新系统上基本不会走到）
        keys = _pin_layout() or _PIN_KEYS
        for ch in pin[sent:]:
            tap2(*keys[ch])
            time.sleep(0.3)

    time.sleep(settle)
    # 解锁后 WDA 状态同步有延迟，轮询最多再等 6s，变 False 即成功
    locked = is_locked()
    for _ in range(6):
        if locked is False:
            break
        time.sleep(1)
        locked = is_locked()
    return {"unlocked": locked is False, "already": False, "locked_after": locked}


if __name__ == "__main__":
    act = sys.argv[1]
    if act == "start":
        print(start(sys.argv[2] if len(sys.argv) > 2 else ""))
    elif act == "tap":
        print(tap(sys.argv[2], sys.argv[3]))
    elif act == "source":
        print(source(sys.argv[2]))
    elif act == "tap2":
        print(tap2(sys.argv[2], sys.argv[3]))
    elif act == "keys":
        print(keys(sys.argv[2]))
    elif act == "shot":
        print(shot(sys.argv[2]))
    elif act == "swipe":
        print(swipe(*[float(v) for v in sys.argv[2:6]]))
    elif act == "find":
        print(find_el(sys.argv[2], sys.argv[3]))
    elif act == "findclick":
        print(findclick(sys.argv[2], sys.argv[3]))
