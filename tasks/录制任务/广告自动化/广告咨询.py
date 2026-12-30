# -*- coding: utf-8 -*-
"""快手广告咨询自动化 —— 入口层。

本文件只管"进程级"的事：
    命令行 → 连 WDA → 解锁 → 把 App 拉到起点页 → 按轮次调引擎 → 超时清后台重拉 → 收尾

一条广告怎么跑（认页面、做动作、记账、回退）全在 ad_flow/ 里：
    engine.py    每步：查前台 → 采帧 → 清弹窗 → 认页面 → 记账
    pages/       13 个页面，一个文件一个页面
    recover.py   唯一回链实现
    actions.py   所有写操作，出门前校验前台 App

所以这个文件不该再长。加功能请加到 ad_flow/pages/ 下，不要往这里加流程。
"""
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
# 本文件在 tasks/录制任务/广告自动化/ 下，往上三级才是项目根（core/、data/ 所在）
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for _p in (os.path.join(ROOT, "core"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quick                        # noqa: E402
import ocr as ocr_mod               # noqa: E402
from ad_flow import actions, collect, coords, engine, log, recover   # noqa: E402
from ad_page import _is_center      # noqa: E402

# ============ 可调配置 ============
DEFAULT_ROUNDS = 10          # 0 = 一直跑到 Ctrl+C
TASK_NAME = "快手广告咨询"
APP_BUNDLES = {"kuaishou": "com.jiangjia.gif", "nebula": "com.kuaishou.nebula"}
TASK_BUNDLE = APP_BUNDLES["nebula"]      # 默认极速版，--app 可覆盖
KUAISHOU_BUNDLES = set(APP_BUNDLES.values())
MINUTES = 0.0                # >0 时按时间跑，轮次不参与
CLEAN_START = True           # 启动时是否清后台重开 App（--clean-start off 可关）
ROUND_GAP = 0.1              # 两轮之间间隔
MAX_TIMEOUT_RECOVER = 5      # 连续几条跑满预算就认为设备/网络有问题


# ============ 解锁 ============
def _unlock_pin():
    """当前手机的锁屏密码。

    优先级：环境变量 UNLOCK_PIN > data/unlock.json 的 pins[UDID] > pins[slotN] > pin。
    两台机密码不同，按键区分，不能只放一个 pin。
    """
    pin = os.environ.get("UNLOCK_PIN", "").strip()
    if pin:
        return pin
    try:
        with open(os.path.join(ROOT, "data", "unlock.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return ""
    pins = cfg.get("pins") or {}
    udid = (getattr(quick, "UDID", "") or "").strip()
    if udid and pins.get(udid):
        return str(pins[udid]).strip()
    slot = None
    try:
        with open(os.path.join(ROOT, "data", "devices.json"), encoding="utf-8") as f:
            reg = json.load(f)
        for d in reg:
            if d.get("udid") == udid:
                slot = d.get("slot")
                break
    except Exception:
        pass
    if slot is not None and pins.get("slot%s" % slot):
        return str(pins["slot%s" % slot]).strip()
    return str(cfg.get("pin") or "").strip()


def ensure_unlocked():
    """锁屏时先解锁。密码取环境变量 UNLOCK_PIN，没配就只点亮屏幕。

    锁屏状态下 active_bundle() 报 springboard、app_activate 直接 400，
    截出来是锁屏壁纸，OCR 什么都读不到——表现就是"连任务中心都认不出来"。
    """
    try:
        if quick.is_locked() is False:
            return True
    except Exception:
        pass
    pin = _unlock_pin()
    log.log("设备已锁屏" + ("，自动解锁" if pin else "，仅点亮屏幕"),
            page="main", act="unlock")
    try:
        quick.wake()
    except Exception as e:
        log.log("点亮屏幕失败：%s" % type(e).__name__, page="main", act="unlock", tag="WARN")
    time.sleep(1.0)
    try:
        if quick.is_locked() is False:
            log.log("已解锁", page="main", act="unlock", tag="OK")
            return True
    except Exception:
        pass
    if not pin:
        return False
    r = quick.unlock(pin)
    time.sleep(0.5)
    try:
        if quick.is_locked() is False:
            log.log("已解锁", page="main", act="unlock", tag="OK")
            return True
    except Exception:
        return True
    log.log("解锁未确认：%s" % str(r)[:80], page="main", act="unlock", tag="ERR")
    log.log("设备仍锁屏，页面判定将失败：请配置 UNLOCK_PIN 或 data/unlock.json",
            page="main", act="unlock", tag="ERR")
    return False


# ============ 起点页 ============
def prepare():
    """冷启动 → 归位任务中心；已在位直接返回，可重复调用。"""
    log.log("初始化起始页：任务中心", page="main", act="prepare")
    quick.ensure_session()
    ensure_unlocked()
    quick.open_app(TASK_BUNDLE, clean=CLEAN_START)
    time.sleep(1.5)                     # 冷启动起稳
    quick.ensure_session()              # App 被杀后旧会话失效，必须重建
    time.sleep(0.2)
    actions.set_target(TASK_BUNDLE)
    quick.set_target_bundle(TASK_BUNDLE)

    # recover 只会往后退，进不去任务中心。入口是两个：
    #   「我」页的「做任务兑好礼」，或发现页左上角的红包悬浮球。
    # 每轮：先看是不是已经在中心；不在就点入口；三次都不行才认命继续跑。
    for i in range(1, 4):
        frame = collect.frame(need_nodes=True, target_bundle=TASK_BUNDLE)
        if _is_center(frame["items"], frame["nodes"]):
            log.log("已在任务中心", page="main", act="prepare", tag="OK")
            return True

        entry = next((it for it in frame["items"]
                      if ("做任务" in (it.text or "") or "兑好礼" in (it.text or ""))
                      and len((it.text or "").strip()) <= 10), None)
        if entry is not None:
            log.log("进入任务中心（第 %d 次）：点击「%s」"
                    % (i, (entry.text or "")[:10]),
                    page="main", act="prepare")
            actions.tap(*entry.center)
        else:
            pos = coords.get("center_red_ball")
            log.log("进入任务中心（第 %d 次）：点击红包球" % i, page="main", act="prepare")
            actions.tap(*pos)
        time.sleep(1.2)                    # H5 活动页加载

    frame = collect.frame(need_nodes=True, target_bundle=TASK_BUNDLE)
    if _is_center(frame["items"], frame["nodes"]):
        log.log("已在任务中心", page="main", act="prepare", tag="OK")
        return True
    log.log("起始页未确认，按当前页面继续", page="main", act="prepare", tag="WARN")
    return False


def hard_recover(reason=""):
    """终极大兜底：先不杀进程归位一次，不行才清后台重拉。

    退不回播放页多数只是页面栈错位，快手本身还活着、任务中心也在 ——
    这种只要切回前台再点一次入口就能归位（3~4 秒）。
    只有真的卡死（WebView 白屏、胶囊一直不出现、App 无响应）才需要杀进程冷启动，
    那一步 12 秒，还会把这一条已经看的时长一起丢掉。
    """
    global CLEAN_START, prepare
    saved = CLEAN_START
    log.log("恢复（%s）：尝试软归位" % (reason or "原因不明"), tag="WARN")
    CLEAN_START = False
    try:
        if prepare():
            log.log("软归位成功，继续下一条", page="main", act="recover", tag="OK")
            return True
    except Exception:
        pass
    finally:
        CLEAN_START = saved
    log.log("软归位失败，重启 App（%s）" % (reason or "原因不明"),
            tag="ERR")
    saved = CLEAN_START
    CLEAN_START = True
    try:
        return prepare()
    except Exception as e:
        log.log("重启失败：%s: %s" % (type(e).__name__, str(e)[:70]),
                page="main", act="recover", tag="ERR")
        return False
    finally:
        CLEAN_START = saved


# ============ 落盘统计 ============
ADS_LOG = os.path.join(ROOT, "data", "logs", "ads.jsonl")


def _record_ad_stats(round_no, bundle, r, elapsed_s, log_path=None):
    """把每条广告结果追加写入 JSONL，供后续统计页面卡点/耗时/成功率。"""
    ad = (r or {}).get("ad") or {}
    if not ad:
        return
    rec = {
        "ts": round(time.time(), 3),
        "slot": getattr(quick, "SLOT", "") or "0",
        "bundle": bundle,
        "round": round_no,
        "ok": bool(r.get("ok")),
        "reason": r.get("reason") or "",
        "elapsed_s": round(float(elapsed_s), 2),
        "steps": len(ad.get("route") or []),
        "route": list(ad.get("route") or []),
        "consult_done": bool(ad.get("consult_done")),
        "form_done": bool(ad.get("form_done")),
        "countdown_zero": bool(ad.get("countdown_zero")),
        "background": int(ad.get("background") or 0),
        "src_used": max(0, 2 - int(ad.get("src_budget", 2))),
        "errors": list(ad.get("errors") or [])[:5],
    }
    path = log_path or ADS_LOG
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ============ 一轮 ============
def run_ad(round_no):
    """一条广告 = 一次引擎跑完。

    :return: "done" 本条处理完；"timeout" 跑满预算或卡死，main 会清后台重拉
    """
    log.banner("========== 第 %d 轮开始 ==========" % round_no)
    ensure_unlocked()
    actions.set_target(TASK_BUNDLE)
    quick.set_target_bundle(TASK_BUNDLE)
    if not actions.guard(force=True):
        if not actions.bundle():
            log.log("无法读取前台 App，结束本轮", page="main", act="round", tag="ERR")
            return "offline"
        log.log("无法切回目标 App，跳过本轮", page="main", act="round", tag="ERR")
        return "timeout"

    t0 = time.time()
    r = engine.run_ad(TASK_BUNDLE, round_no)
    elapsed = time.time() - t0
    _record_ad_stats(round_no, TASK_BUNDLE, r, elapsed)
    ad = r.get("ad") or {}
    log.banner("========== 第 %d 轮结束：%s（%d 步）=========="
               % (round_no, log.plain(r.get("reason")), len(ad.get("route") or [])),
               tag="OK" if r.get("ok") else "WARN")
    for e in (ad.get("errors") or [])[:5]:
        log.log("    · %s" % e, tag="ERR")
    if r.get("reason") == "offline":
        return "offline"
    if r.get("reason") == "no_next":
        return "no_next"          # 倒计时走完但没换到下一条：要清后台，不能当成正常
    if r.get("reason") in ("budget", "steps", "no_player", "background"):
        return "timeout"
    return "done"


def run_once(round_no):
    return run_ad(round_no)


# ============ 命令行 ============
def _apply_cli():
    """解析命令行：位置参数 rounds，可选 --minutes / --app / --clean-start / --ocr-device。"""
    global DEFAULT_ROUNDS, MINUTES, TASK_BUNDLE, CLEAN_START
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("rounds", nargs="?", default=None)
    p.add_argument("--minutes", default=None)
    p.add_argument("--app", default=None, choices=["kuaishou", "nebula"])
    p.add_argument("--clean-start", default="on", choices=["on", "off"])
    p.add_argument("--ocr-device", default=None, choices=["cpu", "gpu"])
    a = p.parse_args()
    if a.rounds:
        DEFAULT_ROUNDS = int(a.rounds)
    if a.app:
        TASK_BUNDLE = APP_BUNDLES[a.app]
    if a.minutes:
        MINUTES = float(a.minutes)
        DEFAULT_ROUNDS = 0               # 按时间跑时，轮次不参与
    CLEAN_START = (a.clean_start != "off")
    if a.ocr_device:
        ocr_mod.set_device(a.ocr_device)


def main():
    global TASK_BUNDLE
    _apply_cli()
    print("=== %s 启动（Ctrl+C 停止）===" % TASK_NAME)
    conn = quick.ensure_session()
    if conn.get("error"):
        print("连接 WDA 失败：%s" % conn["error"])
        return
    if conn.get("reconnected"):
        print("WDA 会话已重建")

    # 预热 OCR 并打出实际设备：引擎懒加载，不预热首次识别要等 1.5~10 秒；
    # 而且只有真跑过一帧，device_info() 才知道 GPU 到底起没起来。
    t0 = time.time()
    frame, _err = quick.shot_bytes()
    if frame:
        try:
            ocr_mod.recognize(frame)
        except Exception as e:
            log.log("OCR 预热失败：%s: %s" % (type(e).__name__, str(e)[:60]),
                    page="main", act="preheat", tag="WARN")
    dev = ocr_mod.device_info()
    log.log("OCR 设备：%s，预热 %.1fs" % (dev, time.time() - t0), page="main", act="preheat")

    # 前台已经停在快手系某个 App 时跟随它，别把用户从快手切到极速版
    cur_app = quick.active_bundle()
    if cur_app in KUAISHOU_BUNDLES and cur_app != TASK_BUNDLE:
        log.log("前台为 %s，跟随（参数指定 %s）" % (cur_app, TASK_BUNDLE),
                page="main", act="follow")
        TASK_BUNDLE = cur_app

    if MINUTES > 0 or quick.active_bundle() not in KUAISHOU_BUNDLES:
        prepare()

    deadline = time.time() + MINUTES * 60 if MINUTES > 0 else 0.0
    if deadline:
        print("按时间跑 %g 分钟，到点跑完当前一轮退出" % MINUTES, flush=True)

    rounds = 0
    timeouts = 0
    errors = 0          # 连续抛异常的轮数：连挂 3 轮就不是偶发，别原地刷日志
    try:
        while True:
            if deadline and time.time() >= deadline:
                print("跑满 %g 分钟，退出" % MINUTES, flush=True)
                break
            if DEFAULT_ROUNDS and rounds >= DEFAULT_ROUNDS:
                print("跑满 %d 轮，退出" % rounds)
                break
            rounds += 1
            try:
                status = run_once(rounds)
            except Exception as e:
                errors += 1
                log.log("第 %d 轮异常：%s: %s" % (rounds, type(e).__name__, str(e)[:90]),
                        page="main", act="round", tag="ERR")
                # 只打类型和消息看不出哪一行，traceback 是本轮唯一的现场
                for line in traceback.format_exc().rstrip().splitlines()[-6:]:
                    print("    " + line, flush=True)
                if errors >= 3:
                    print("连续 %d 轮抛异常，收尾退出（这不是偶发，先看上面的 traceback）"
                          % errors, flush=True)
                    break
                status = "done"

            if status == "offline":
                print("WDA / 设备掉线，整场结束（重新插线后再跑）", flush=True)
                break
            if status in ("timeout", "no_next"):
                print("第 %d 轮%s，清后台重拉后继续"
                      % (rounds, "超时" if status == "timeout" else "没换到下一条"), flush=True)
                if not hard_recover("单条广告跑满预算" if status == "timeout" else "换条失败"):
                    print("重拉失败，收尾退出", flush=True)
                    break
                timeouts += 1
                if timeouts >= MAX_TIMEOUT_RECOVER:
                    print("连续 %d 条都跑满预算，设备或网络可能有问题，收尾退出" % timeouts,
                          flush=True)
                    break
            else:
                timeouts = 0
                errors = 0
            time.sleep(ROUND_GAP)
    except KeyboardInterrupt:
        print("手动停止")
    finally:
        # 收尾：把快手带回前台并尽量退回任务中心，别把手机停在其他 App 上
        actions.set_target(TASK_BUNDLE)
        if recover.recover("center", bundle=TASK_BUNDLE):
            log.log("收尾完成，已回到任务中心", page="main", act="stop", tag="OK")
        else:
            log.log("收尾未到达任务中心，已尝试切回", page="main", act="stop", tag="WARN")


if __name__ == "__main__":
    main()
