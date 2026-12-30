# -*- coding: utf-8 -*-
"""DDI（Developer Disk Image）挂载：给在线的每台 iPhone 挂上开发镜像。

WDA runner 必须挂了 DDI 才能启动；手机重启 / 换线后 DDI 会掉，要先跑这个。
挂载要从 github 拉匹配 iOS 版本的 DDM/DDI，本机走代理 127.0.0.1:7897；
代理没开、或直连不通时 auto-mount 会卡在下载，这里先预检并把原因说清楚。

用法：
  python mount_ddi.py                 给全部在线设备挂
  python mount_ddi.py --udid <UDID>  只挂指定一台
  python mount_ddi.py --force         已挂载的也重新挂一遍
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "core"))
PY = sys.executable

GITHUB_MANIFEST = ("https://raw.githubusercontent.com/doronz88/DeveloperDiskImage/"
                   "main/PersonalizedImages/Xcode_iOS_DDI_Personalized/BuildManifest.plist")
PROXY_HINT = "代理 127.0.0.1:7897 没在监听，或 github 直连被墙：先打开代理客户端再挂 DDI"

DEFAULT_PROXY = "http://127.0.0.1:7897"


def _ensure_proxy():
    """pymobiledevice3 内部 requests 靠环境变量走代理（repo.py 没传 proxies）。
    GUI / bat 拉起的子进程常常没继承到 User 级 HTTPS_PROXY，requests 就直连，
    raw.githubusercontent.com 本地 DNS 解析失败（Errno 11004）。这里兜底补一份；
    已有代理变量则不覆盖。子进程 subprocess 默认继承当前 os.environ。
    """
    if not os.environ.get("HTTPS_PROXY") and not os.environ.get("https_proxy"):
        os.environ["HTTPS_PROXY"] = DEFAULT_PROXY
        os.environ["https_proxy"] = DEFAULT_PROXY
    if not os.environ.get("HTTP_PROXY") and not os.environ.get("http_proxy"):
        os.environ["HTTP_PROXY"] = DEFAULT_PROXY
        os.environ["http_proxy"] = DEFAULT_PROXY
    os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")


def _run(cmd, timeout=240):
    """跑子命令。返回 (stdout, err)；err 非空就是失败，把 stderr 末行带出来。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            lines = (r.stderr or r.stdout or "").strip().splitlines()
            tail = lines[-1][:160] if lines else f"rc={r.returncode}"
            return None, f"__ERR__ rc={r.returncode}: {tail}"
        return r.stdout or "", None
    except Exception as e:
        return None, f"__ERR__ {type(e).__name__}: {e}"


def _friendly(err: str) -> str:
    """把底层报错翻成人话。"""
    if "DeviceLocked" in err:
        return "手机锁屏了：解锁屏幕后重跑挂载"
    return err


def list_mounted(udid):
    """返回 (是否已挂载, err)。list 空数组 = 未挂载。"""
    out, err = _run([PY, "-m", "pymobiledevice3", "mounter", "list", "--udid", udid],
                    timeout=30)
    if err:
        return None, err
    txt = (out or "").strip()
    if not txt:
        return False, None
    try:
        data = json.loads(txt)
    except Exception:
        return None, "list 输出不是 JSON"
    if not isinstance(data, list):
        return None, "list 输出不是数组"
    return any(x.get("IsMounted") for x in data), None


def mount(udid):
    """挂 DDI，返回失败原因；成功返回 None。"""
    _, err = _run([PY, "-m", "pymobiledevice3", "mounter", "auto-mount", "--udid", udid],
                  timeout=240)
    return err


def github_ok(timeout=10):
    """预检 DDI 下载源能不能连（信任环境代理变量）。"""
    try:
        urllib.request.urlopen(GITHUB_MANIFEST, timeout=timeout)
        return True
    except Exception:
        return False


def main():
    _ensure_proxy()
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--udid", default="")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    if a.udid:
        devs = [{"udid": a.udid, "name": a.udid[-6:], "model": "", "ios": ""}]
    else:
        from devices import scan_devices
        devs = scan_devices()

    if not devs:
        print("没发现在线设备：插线 / 确认同网络后再跑挂载")
        return 1

    if not github_ok():
        print("⚠ DDI 下载源连不上：" + PROXY_HINT)
        return 1

    failed = 0
    for d in devs:
        udid = d["udid"]
        name = d.get("name") or udid[-6:]
        mounted, err = list_mounted(udid)
        if err:
            print(f"[{name}] 查询挂载状态失败：{_friendly(err)}")
            failed += 1
            continue
        if mounted and not a.force:
            print(f"[{name}] 已挂载，跳过")
            continue
        print(f"[{name}] 挂载 DDI ...")
        merr = mount(udid)
        if merr:
            print(f"[{name}] 挂载失败：{_friendly(merr)}")
            failed += 1
        else:
            print(f"[{name}] 挂载成功")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
