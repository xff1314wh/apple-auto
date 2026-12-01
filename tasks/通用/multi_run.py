# -*- coding: utf-8 -*-
"""多开启动器：一台手机一个子进程，各自独立的 WDA 端口与 session 文件。

用法：
    # 插上的设备全部跑同一个任务（-- 之后的参数原样透传给任务脚本）
    python tasks/通用/multi_run.py --task tasks/录制任务/未命名任务.py -- --minutes 120 --app kuaishou

    # 只跑 slot 0 和 2
    python tasks/通用/multi_run.py --task tasks/录制任务/未命名任务.py --slots 0,2 -- --minutes 60

    # 设备已经拉好 WDA，只起任务
    python tasks/通用/multi_run.py --task ... --no-wda

每个槽位的日志写到 data/logs/slot<N>_<时间>.log，控制台带 [N] 前缀。
"""
import argparse
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "core"))
import devices  # noqa: E402

PY = sys.executable
WDAUP = os.path.join(ROOT, "tasks", "通用", "wda_up.py")
LOG_DIR = os.path.join(ROOT, "data", "logs")

_lock = threading.Lock()


def log(msg):
    with _lock:
        print(msg, flush=True)


def ensure_wda(item, timeout=150):
    """拉起该槽位的 WDA。返回 (ok, 说明)。"""
    slot = item["slot"]
    cmd = [PY, WDAUP,
           "--udid", item["udid"],
           "--port", str(devices.port_of(slot)),
           "--mjpeg", str(devices.mjpeg_of(slot)),
           "--slot", str(slot)]
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)
        tail = (r.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {r.returncode}"
        return (r.returncode == 0), detail
    except subprocess.TimeoutExpired:
        return False, "拉起超时"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def start_task(item, task, argv, stamp):
    """起任务子进程，输出分两路：控制台带前缀、文件按槽位。"""
    slot = item["slot"]
    env = dict(os.environ)
    env.update(devices.env_for(slot, item))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    os.makedirs(LOG_DIR, exist_ok=True)
    logfile = os.path.join(LOG_DIR, f"slot{slot}_{stamp}.log")
    fh = open(logfile, "w", encoding="utf-8")

    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.Popen(
        [PY, task] + argv, cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", env=env,
        creationflags=creation, bufsize=1)

    def pump():
        try:
            for line in p.stdout:
                line = line.rstrip()
                fh.write(line + "\n")
                fh.flush()
                log(f"[{slot}] {line}")
        except Exception as e:
            log(f"[{slot}] 读取输出出错：{e}")
        finally:
            try:
                fh.close()
            except Exception:
                pass
            log(f"[{slot}] —— 进程结束（退出码 {p.wait()}）—— 日志：{logfile}")

    threading.Thread(target=pump, daemon=True).start()
    return p, logfile


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--task", required=True, help="任务脚本路径（相对项目根或绝对）")
    ap.add_argument("--slots", default="", help="只跑指定槽位，如 0,1；默认全部在线设备")
    ap.add_argument("--no-wda", action="store_true", help="跳过 WDA 拉起")
    ap.add_argument("--max", type=int, default=devices.MAX_SLOTS, help="最多同时跑几台")
    args, extra = ap.parse_known_args()
    if extra and extra[0] == "--":
        extra = extra[1:]

    task = args.task
    if not os.path.isabs(task):
        task = os.path.join(ROOT, task)
    if not os.path.exists(task):
        print(f"任务脚本不存在：{task}")
        return 1

    online = devices.sync()
    if not online:
        print("没有发现设备：插好线，确认 usbmux list 能看到设备")
        return 1

    want = {s.strip() for s in args.slots.split(",") if s.strip()}
    picked = [d for d in online if (not want or str(d["slot"]) in want)]
    picked = picked[:max(1, args.max)]
    if not picked:
        print(f"指定的槽位不在线：{args.slots}；当前在线 {[d['slot'] for d in online]}")
        return 1

    print("=== 本次多开 ===")
    for d in picked:
        print("  " + devices.describe(d))
    print(f"  任务：{task}")
    print(f"  参数：{extra or '(无)'}\n")

    ready = []
    for d in picked:
        if args.no_wda:
            ready.append(d)
            continue
        ok, detail = ensure_wda(d)
        print(f"[{d['slot']}] WDA {'就绪' if ok else '失败'}（{detail}）")
        if ok:
            ready.append(d)
    if not ready:
        print("没有一台准备就绪，退出")
        return 1

    stamp = time.strftime("%m%d_%H%M%S")
    procs = []
    for d in ready:
        p, lf = start_task(d, task, extra, stamp)
        procs.append((d["slot"], p, lf))

    print(f"\n已启动 {len(procs)} 台，Ctrl+C 全部停止\n")
    try:
        while any(p.poll() is None for _, p, _ in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n收到停止，正在结束所有子进程 ...")
        for _, p, _ in procs:
            if p.poll() is None:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               capture_output=True)
    time.sleep(1)
    print("全部结束")
    return 0


if __name__ == "__main__":
    sys.exit(main())
