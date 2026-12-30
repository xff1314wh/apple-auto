"""WDA 自愈工具 v3：单机 / 多开通用。

每台设备按自己的 UDID + 本地端口独立维护，互不干扰：
  - 转发只清理本机自己的那条（v2 会把别的设备的转发一起杀掉，多开直接互相踩）
  - 端口、UDID、MJPEG 端口都可从命令行指定

用法：
  python wda_up.py                                         默认设备 / 8100
  python wda_up.py --force                                 强制重启 runner
  python wda_up.py --udid <UDID> --port 8101 --mjpeg 9101 --slot 1
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

DEFAULT_UDID = "00008030-001E44DE02D0802E"
XCTRUNNER = "com.facebook.WebDriverAgentRunner.xctrunner.G8Y52ZZLMM"
PY = sys.executable

# 运行时可被命令行覆盖（main 里赋值），模块内一律读这几个
UDID = DEFAULT_UDID
PORT = 8100
MJPEG = 9100
BASE = f"http://127.0.0.1:{PORT}"


def _run(cmd, timeout=30):
    """跑子命令。返回码非 0 也算失败，把 stderr 末行带出来。

    以前只看 stdout：`python -m pymobiledevice3` 模块没装时 stdout 是空的，
    调用方拿到空字符串就当成「没设备」，报"未发现设备"，把真正原因吞掉。
    """
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            lines = (r.stderr or "").strip().splitlines()
            tail = lines[-1][:160] if lines else "rc=%d" % r.returncode
            return f"__ERR__ rc={r.returncode}: {tail}"
        return r.stdout or ""
    except Exception as e:
        return f"__ERR__ {type(e).__name__}: {e}"


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _root():
    """仓库根目录（tasks/通用/wda_up.py 往上两级）。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _sid_file():
    """sessionId 文件，规则必须跟 core/quick.py 的 SID_FILE 完全一致。"""
    name = "wda_sid.txt" if PORT == 8100 else "wda_sid_%d.txt" % PORT
    return os.path.join(_root(), "data", name)


def _status_alive(timeout=3):
    """/status 只看转发层是否应答，不能当 runner 活着的证据。"""
    try:
        with _opener().open(BASE + "/status", timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
        return '"state" : "success"' in body or '"state":"success"' in body
    except Exception:
        return False


def _start_session(timeout=15):
    """建一个 WDA session 并把 sid 写回文件（跟 core/quick.py 的 start() 同规则）。

    重启 runner 后旧 sid 一定失效，不重建就拿不到任何经 session 的端点，
    wda_ok() 会一直判死，循环空转到超时。
    """
    payload = {"capabilities": {"alwaysMatch": {}}}
    req = urllib.request.Request(BASE + "/session", data=json.dumps(payload).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with _opener().open(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except Exception:
        return ""
    sid = ""
    if isinstance(resp.get("value"), dict):
        sid = resp["value"].get("sessionId") or ""
    sid = sid or resp.get("sessionId") or ""
    if sid:
        try:
            with open(_sid_file(), "w", encoding="utf-8") as f:
                f.write(sid)
        except Exception:
            pass
    return sid


def port_open(port, host="127.0.0.1", timeout=1.0):
    import socket
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def wda_ok(timeout=4):
    """WDA 是不是真的能干活。

    只探 /status 不够：转发僵死、后面的 runner 内部卡住时，/status 照样回
    "state": "success"（它不查设备，转发层直接应答），ensure() 就会误判成
    "已就绪"，任务启动后第一个 /session/... 请求就挂死，表现是 socket 一直等。
    所以除了 /status，再探一个必须经过 session 才能应答的端点。
    """
    try:
        with _opener().open(BASE + "/status", timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
    except Exception:
        return False
    if '"state" : "success"' not in body and '"state":"success"' not in body:
        return False

    # 探针别用 /wda/locked：iOS 锁屏时这个端点会挂住等设备状态，一直等到超时，
    # 「手机锁着」就被误判成「runner 死了」，ensure() 去重启 runner，重启完手机
    # 还是锁着、再探又超时——表现就是反复拉起、反复退出，越查越乱。
    # /wda/device 也不行（pymobiledevice3 的 DVT 转发上没有这个端点，恒 404）。
    # /wda/activeAppInfo 锁屏时照样应答（前台报 SpringBoard），实测 0.2~0.4s，
    # 它只证明「session 路由能通到 runner」，不牵扯设备锁屏状态。
    try:
        with open(_sid_file(), "r", encoding="utf-8") as f:
            sid = f.read().strip()
    except Exception:
        return True
    if not sid:
        return True

    try:
        with _opener().open(BASE + "/session/%s/wda/activeAppInfo" % sid, timeout=timeout) as r2:
            return r2.status == 200
    except Exception:
        return False


_LAST_USBMUX_ERR = ""


def usbmux_devices():
    """返回 usbmux 看到的设备列表（dict 列表）；失败返回 None 并把原因留在 _LAST_USBMUX_ERR。"""
    global _LAST_USBMUX_ERR
    out = _run([PY, "-m", "pymobiledevice3", "usbmux", "list"], timeout=25)
    if "__ERR__" in out:
        _LAST_USBMUX_ERR = out
        return None
    out = out.strip()
    if not out:
        return []
    try:
        data = json.loads(out)
        return data if isinstance(data, list) else []
    except Exception:
        return None


def device_online(retries=3, delay=1.0, verbose=True):
    """接触不良时 USB 会短暂消失，重试几次再下结论。"""
    last = None
    for i in range(retries):
        devs = usbmux_devices()
        if devs is not None:
            ids = {d.get("Identifier") or d.get("UniqueDeviceID") for d in devs}
            if UDID in ids:
                return True, "OK"
            last = "设备不在 usbmux 列表里"
        else:
            last = "usbmux 查询失败（%s）" % (_LAST_USBMUX_ERR or "无输出")
        if i < retries - 1:
            if verbose:
                print(f"[wda:{PORT}] 未发现设备，重试 {i + 1}/{retries - 1} ...", flush=True)
            time.sleep(delay)
    return False, last


def port_pid(port=None):
    port = port or PORT
    out = _run(["netstat", "-ano"], timeout=15)
    for line in out.splitlines():
        if f"127.0.0.1:{port}" in line and "LISTENING" in line:
            parts = line.split()
            if parts:
                try:
                    return int(parts[-1])
                except ValueError:
                    return None
    return None


def kill_pid(pid):
    _run(["taskkill", "/PID", str(pid), "/F"], timeout=10)


def _python_cmdlines():
    """拿本机所有 python 进程的 进程号+命令行。优先用 CIM，退回 wmic。"""
    cim = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
           "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cim], timeout=30)
    if out and "ProcessId" in out:
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            return [(int(d.get("ProcessId") or 0), d.get("CommandLine") or "") for d in data]
        except Exception:
            pass
    out = _run([PY, "-c",
                "import subprocess;"
                "print(subprocess.run(['wmic','process','where',\"name='python.exe'\","
                "'get','ProcessId,CommandLine'],capture_output=True,text=True).stdout)"],
               timeout=30)
    res = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[-1].isdigit():
            continue
        res.append((int(parts[-1]), line))
    return res


def kill_my_forwards():
    """只杀「本机 + 本 UDID」的 usbmux forward，别的设备的转发一根都不能碰。

    多开时给第二台拉 WDA 会走到这里；按 UDID/本地端口精确匹配，
    否则会把第一台正在用的转发进程杀掉，第一台立刻掉线。
    """
    killed = []
    for pid, cmdline in _python_cmdlines():
        if not pid or "usbmux" not in cmdline or "forward" not in cmdline:
            continue
        own_udid = f"--serial={UDID}" in cmdline
        own_port = f" forward {PORT} " in cmdline
        if not (own_udid or own_port):
            continue
        kill_pid(pid)
        killed.append(pid)
    if killed:
        print(f"[wda:{PORT}] 清理本机旧转发：{killed}", flush=True)
    return killed


def ensure_forward(target_local, target_device, label):
    """建一条常驻转发；端口已在监听直接返回。"""
    if port_open(target_local):
        return True, f"{label} 已监听 :{target_local}"
    subprocess.Popen(
        [PY, "-m", "pymobiledevice3", "usbmux", "forward",
         str(target_local), str(target_device), f"--serial={UDID}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(24):
        time.sleep(0.5)
        if port_open(target_local):
            return True, f"{label} 新建转发 → :{target_local}"
    return False, f"{label} 转发建不起来（端口被占或设备不通）"


def launch_runner():
    """冷启动 runner。

    先 terminate 再 launch：手机上旧 runner 还活着（只是 session 卡住）时直接
    launch，会变成两个 xctrunner 抢同一个 bundle，iOS 通常把后起的那个杀掉，
    现象就是「拉起来了、立刻又退出」。terminate 失败不用管（本来就没有）。
    """
    _run([PY, "-m", "pymobiledevice3", "developer", "dvt",
          "terminate", XCTRUNNER, "--udid", UDID], timeout=30)
    time.sleep(1.0)
    _run([PY, "-m", "pymobiledevice3", "developer", "dvt",
          "launch", XCTRUNNER, "--udid", UDID], timeout=60)


def ensure(force=False, verbose=True):
    def say(m):
        if verbose:
            print(f"[wda:{PORT}] {m}", flush=True)

    ok, detail = device_online(verbose=verbose)
    if not ok:
        say(f"设备不在线：插着线但 usbmux 看不到（{detail}）")
        say("      建议：重新插一下，或换一个 USB 口 / 换根线")
        return False

    if wda_ok() and not force:
        say("已就绪")
        return True

    # ── 普通检查：只读。不杀转发、不拉 runner ──
    # 以前这里「探活失败就重启 runner」，而普活的端点又会被锁屏拖超时，
    # 于是「手机锁着」被当成「runner 死了」→ 每跑一次检查 WDA 就被重启一遍，
    # 重启完手机还锁着，下一次检查再判死、再重启，越查越乱。
    # 检查就该只是看一眼：能通则返回，不能通只补轻量的那一半。
    if not force:
        if wda_ok():
            say("已就绪")
            return True

        if _status_alive():
            # 转发活着，只是 session 拿不到——先重建 session，不动 runner
            say("转发在、session 不通，重建 session")
            sid = _start_session()
            if sid and wda_ok(timeout=4):
                say("已就绪（session 已重建）")
                return True
            say("WDA 在，但 session 建不起来：手机锁屏 / 正在播广告 / DDI 掉了")
            say("      先解锁屏幕，或双击 挂载DDI.bat。确定要重启 WDA 请加 --force")
            return False

        # 转发进程自己没应答（USB 抖过、线碰过）→ 只重建转发，手机上 runner 不动
        say("转发没应答，只重建转发（不碰 runner）")
        my_pid = port_pid()
        if my_pid:
            say(f":{PORT} 由 pid {my_pid} 占着但不应答，清掉")
            kill_pid(my_pid)
            time.sleep(0.8)
        kill_my_forwards()
        time.sleep(0.5)
        ok, detail = ensure_forward(PORT, 8100, "WDA")
        say(detail)
        if not ok:
            return False
        ok2, detail2 = ensure_forward(MJPEG, 9100, "MJPEG")
        if verbose:
            say(detail2)
        if wda_ok(timeout=4):
            say("转发重建完成，runner 仍存活")
            return True
        say("转发重建了，runner 仍不响应。要重启 runner 请加 --force")
        return False

    # ── --force：用户明确要求全量重启 runner ──
    say("强制重启 runner")
    my_pid = port_pid()
    if my_pid:
        say(f":{PORT} 由 pid {my_pid} 占着，清掉")
        kill_pid(my_pid)
        time.sleep(0.8)
    kill_my_forwards()
    time.sleep(0.5)

    ok, detail = ensure_forward(PORT, 8100, "WDA")
    say(detail)
    if not ok:
        return False

    # MJPEG 屏幕流：GUI 预览和抓帧都要用
    ok2, detail2 = ensure_forward(MJPEG, 9100, "MJPEG")
    if verbose:
        say(detail2)

    say("启动 runner ...")
    launch_runner()
    # runner 重启后旧 sid 必然失效，必须重建 session 才能验证它真的活了
    for i in range(14):
        time.sleep(1)
        if _status_alive():
            _start_session()
            if wda_ok(timeout=3):
                say(f"就绪（等待 {i + 1}s）")
                return True
    say("runner 起来了但 WDA 没响应。手机重启过的话，先双击 挂载DDI.bat 再试")
    return False


def _parse():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--udid", default="", help="设备 UDID，默认内置那台")
    ap.add_argument("--port", type=int, default=0, help="WDA 本地端口，默认 8100")
    ap.add_argument("--mjpeg", type=int, default=0, help="MJPEG 本地端口，默认 9100")
    ap.add_argument("--slot", default="", help="多开槽位号（仅用于日志）")
    ap.add_argument("--force", action="store_true", help="强制重启 runner")
    return ap.parse_args()


def main():
    global UDID, PORT, MJPEG, BASE
    a = _parse()
    UDID = (a.udid or "").strip() or DEFAULT_UDID
    PORT = a.port or 8100
    MJPEG = a.mjpeg or (9100 + max(0, PORT - 8100))
    BASE = f"http://127.0.0.1:{PORT}"
    print("[wda:%d] python=%s" % (PORT, sys.executable))
    try:
        import importlib.metadata as _md
        _ver = _md.version("pymobiledevice3")
    except Exception as _e:
        _ver = "读不到（%s）" % type(_e).__name__
    print("[wda:%d] pymobiledevice3=%s" % (PORT, _ver))
    ok = ensure(force=a.force)
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
