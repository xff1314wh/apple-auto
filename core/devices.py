# -*- coding: utf-8 -*-
"""设备注册表：发现设备、分配槽位、给每个槽位算端口和环境变量。

多开的一切「身份」都从这里来：
    slot 0 → WDA :8100 · MJPEG :9100 · data/wda_sid.txt
    slot 1 → WDA :8101 · MJPEG :9101 · data/wda_sid_8101.txt
    slot N → WDA :810N · MJPEG :910N

槽位与 UDID 绑定并持久化到 data/devices.json：拔掉再插回来还是原来那个槽，
不会因为插拔顺序变化导致端口漂移、日志对不上号。
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REG_FILE = os.path.join(ROOT, "data", "devices.json")
PY = sys.executable

MAX_SLOTS = 8
PORT_BASE = 8100
MJPEG_BASE = 9100


# ---------- 注册表读写 ----------

def load_registry(path: str = REG_FILE) -> list:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict) and d.get("udid")]
    except Exception:
        pass
    return []


def save_registry(items: list, path: str = REG_FILE):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- 端口 ----------

def port_of(slot: int) -> int:
    return PORT_BASE + int(slot)


def mjpeg_of(slot: int) -> int:
    return MJPEG_BASE + int(slot)


def wda_alive(slot: int, timeout: float = 2.5, retries: int = 1) -> bool:
    """探本机 WDA 端口是否活着：只 GET /status，不建 session、不读 sid 文件。

    用于 GUI 刷新连接时区分「USB 插着」和「WDA 服务真的通」。
    WDA 在拉大页 source / 截图时会短暂排队，1.5s 单次探测会误判成"挂了"，
    所以给一次重试；仍失败才认为不通。
    """
    import urllib.error
    import urllib.request

    url = f"http://127.0.0.1:{port_of(slot)}/status"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, method="GET")
            with opener.open(req, timeout=timeout) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        if i < retries:
            time.sleep(0.3)
    return False


def env_for(slot: int, item: dict = None) -> dict:
    """给任务子进程注入的一套身份。单机（slot 0）注入后与默认值完全等价。"""
    e = {
        "WDA_SLOT": str(slot),
        "WDA_BASE": f"http://127.0.0.1:{port_of(slot)}",
        "WDA_MJPEG_PORT": str(mjpeg_of(slot)),
    }
    if item and item.get("udid"):
        e["WDA_UDID"] = item["udid"]
    return e


# ---------- 发现 ----------

def scan_devices(timeout: int = 25) -> list:
    """usbmux 当前看到的设备。失败返回空列表（当成"没插设备"处理）。"""
    try:
        out = subprocess.run(
            [PY, "-m", "pymobiledevice3", "usbmux", "list"],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace").stdout or ""
    except Exception:
        return []
    txt = out.strip()
    if not txt:
        return []
    try:
        data = json.loads(txt)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    devs = []
    for d in data:
        udid = d.get("Identifier") or d.get("UniqueDeviceID")
        if not udid:
            continue
        devs.append({
            "udid": udid,
            "name": d.get("DeviceName") or udid[-6:],
            "model": d.get("ProductType") or "",
            "ios": d.get("ProductVersion") or "",
        })
    return devs


def _free_slot(used: set) -> int:
    for s in range(MAX_SLOTS):
        if s not in used:
            return s
    raise RuntimeError(f"槽位已满（上限 {MAX_SLOTS} 台）")


def sync(registry: list = None) -> list:
    """把在线设备对齐到注册表，返回「在线设备」列表（每项带 slot）。

    - 老设备：按 UDID 找回原来的 slot
    - 新设备：取最小空闲 slot，写进注册表
    - 掉线的：保留记录，只标 online=False，重插回来 slot 不变
    """
    reg = registry if registry is not None else load_registry()
    online = scan_devices()
    by_udid = {d["udid"]: d for d in reg}

    # 先把全部标成离线，再按扫描结果点亮
    for d in reg:
        d["online"] = False

    for dev in online:
        item = by_udid.get(dev["udid"])
        if item is None:
            used = {d.get("slot") for d in reg}
            slot = _free_slot(used)
            item = {"slot": slot, "udid": dev["udid"]}
            reg.append(item)
            by_udid[dev["udid"]] = item
        item.update({
            "name": dev.get("name") or item.get("name") or dev["udid"][-6:],
            "model": dev.get("model") or item.get("model") or "",
            "ios": dev.get("ios") or item.get("ios") or "",
            "online": True,
        })

    reg.sort(key=lambda d: d.get("slot", 0))
    save_registry(reg)
    return [d for d in reg if d.get("online")]


def describe(item: dict) -> str:
    return (f"slot{item['slot']} · {item.get('name') or '?'} · "
            f":{port_of(item['slot'])} · {item.get('model') or '?'} iOS{item.get('ios') or '?'}")


if __name__ == "__main__":
    for d in sync():
        print(describe(d))
    off = [d for d in load_registry() if not d.get("online")]
    for d in off:
        print(f"(离线) {describe(d)}")
