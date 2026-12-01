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
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace").stdout or ""
    except Exception as e:
        return f"__ERR__ {type(e).__name__}: {e}"


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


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
    try:
        with _opener().open(BASE + "/status", timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return '"state" : "success"' in body or '"state":"success"' in body
    except Exception:
        return False


def usbmux_devices():
    """返回 usbmux 看到的设备列表（dict 列表）；失败返回 None。"""
    out = _run([PY, "-m", "pymobiledevice3", "usbmux", "list"], timeout=25)
    if "__ERR__" in out:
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
            last = "usbmux 查询失败"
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

    # WDA 不通：先清掉本机这条可能僵死的转发，再重起
    my_pid = port_pid()
    if my_pid:
        say(f":{PORT} 由 pid {my_pid} 占用但没响应，清理后重启")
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
    for i in range(14):
        time.sleep(1)
        if wda_ok(timeout=3):
            say(f"就绪（等待 {i + 1}s）")
            return True
    say("runner 起来了但 WDA 没响应，可能是 WDA 卡住，再试一次 --force")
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
    ok = ensure(force=a.force)
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
