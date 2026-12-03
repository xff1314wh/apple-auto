# -*- coding: utf-8 -*-
"""自动化流程：快手「首页自动下滑浏览」

只做一件事：停在首页信息流，一条条上滑，每条随机停留一会儿，按概率点赞。
不搜索、不评论、不关注，是最轻的日常活跃行为。

坐标：全部 414×896 基准，经 quick.tap2 / swipe2 按设备缩放；
点赞按钮不走缩放，直接读 source 节点（8101 上等比缩放会点空）。
"""
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "core"))

import quick
import screen
import ocr as ocr_mod
import issue_checker as checker_mod
from guard import IssueGuard

TASK_NAME = "首页浏览"
APP_BUNDLES = {"kuaishou": "com.jiangjia.gif", "nebula": "com.kuaishou.nebula"}
KUAISHOU_BUNDLE = APP_BUNDLES["nebula"]
KUAISHOU_BUNDLES = set(APP_BUNDLES.values())

# —— 跑多少 ——
VIDEO_COUNT = 30             # 看多少条后停（0 = 一直刷）
MINUTES = 0.0                # >0 时按时间跑，到点看完当前这条退出
FRESH_START = False          # True = 先清后台冷启动，慢但干净

# —— 节奏（秒）——
FALLBACK_HOLD = 30.0         # 停留时长沿用养号方案：普通视频固定 30s，广告按时间码看完
LIKE_PROB = 0.25             # 每条点赞概率
POST_OPEN = 0.35
TAP_GAP = 0.30
SWIPE_FROM = (207, 720)      # 上滑：从下方拖到上方
SWIPE_TO = (207, 240)
SWIPE_MS = 320
TAB_HOME = (43, 840)         # 底部「首页」，OCR 认不出时兜底
# 底部「精选」兜底坐标（8100 真机实测）。普通快手的「首页」是关注页，
# 算法推荐信息流在「精选」；极速版没有精选，只有首页/朋友。
TAB_FEED_PT = {"com.jiangjia.gif": (125, 840)}
C_BACK = (27, 60)            # 左上返回

# 底部 tab 栏：普通快手 首页/精选/消息/我，极速版 首页/朋友/消息/我
FEED_TABS = ("首页", "精选", "朋友", "消息", "我")
FEED_ENTRY = ("精选", "首页")   # 进信息流优先点「精选」
LIVE_WORDS = ["正在直播", "人在线", "在线人数", "观众榜", "讲解中"]

ISSUES = [
    {"name": "定位授权弹窗", "keywords": ["想使用你当前的位置", "精确位置", "允许定位"],
     "points": [{"action": "tap", "x": 140, "y": 517, "label": "不允许"}],
     "max_rounds": 2, "note": "定位授权，点不允许拒绝"},
    {"name": "离开挽留弹窗", "keywords": ["继续浏览", "查看课程详情"],
     "points": [{"action": "tap", "x": 137, "y": 612, "label": "继续浏览"}],
     "max_rounds": 2, "note": "挽留卡，点继续浏览关闭"},
    {"name": "红包福利弹窗", "keywords": ["爆红包", "红包可使用", "去使用", "限时免费领取"],
     "points": [{"action": "tap", "x": 207, "y": 685, "label": "关闭"}],
     "max_rounds": 2, "note": "第三方红包福利卡，点底部 × 关闭"},
]
GUARD = IssueGuard(ISSUES, quick, ocr_mod=ocr_mod, checker_mod=checker_mod,
                   post_action_sleep=0.1, recheck_gap=0.1)

_LOG_RULES = (
    ("ERR", ("失败", "异常", "错误", "不可达", "抓不到", "超时")),
    ("WARN", ("未找到", "没有", "跳过", "无变化", "仍在")),
    ("PAGE", ("判为", "页面", "类型")),
    ("ACT", ("已滑", "已点", "已回", "点击", "停留", "浏览")),
    ("OK", ("完成", "结束", "跑满", "成功")),
)


def log(msg, tag=None):
    txt = str(msg)
    if tag is None:
        if txt.strip().startswith(("---", "===")):
            tag = "SEP"
        else:
            tag = next((t for t, words in _LOG_RULES if any(w in txt for w in words)), "INFO")
    depth = max(0, (len(txt) - len(txt.lstrip(" "))) // 2)
    print(f"[{time.strftime('%H:%M:%S')}] [{tag:<4}] {'  ' * depth}{txt.strip()}", flush=True)


def shot_items():
    data, err = quick.shot_bytes()
    if err or not data:
        return []
    try:
        return ocr_mod.recognize(data)
    except Exception as e:
        log(f"OCR 异常：{type(e).__name__}: {str(e)[:60]}")
        return []


# ============ source 节点：右边点赞按钮按真实坐标点 ============
def _src_nodes():
    """拉一次 source 解析成节点表（pt 是设备真实坐标，不做换算）。"""
    import tempfile
    import xml.etree.ElementTree as ET
    p = os.path.join(tempfile.gettempdir(), "home_browse_src.xml")
    try:
        quick.source(p)
        root = ET.parse(p).getroot()
    except Exception:
        return []
    out = []
    for n in root.iter():
        a = n.attrib
        if "x" not in a or "y" not in a:
            continue
        try:
            x = float(a["x"]); y = float(a["y"])
            w = float(a.get("width", 0)); h = float(a.get("height", 0))
        except ValueError:
            continue
        out.append({"type": a.get("type", ""), "name": a.get("name", ""),
                    "value": a.get("value", ""), "label": a.get("label", ""),
                    "pt": (x + w / 2.0, y + h / 2.0)})
    return out


def _tap_pt(pos):
    """按设备真实坐标点击：反算回 414 基准再走 tap2（8101 没有 /touch/perform）。"""
    quick.tap2(*screen.inv(pos))


def _right_btn(kind):
    """右侧竖排按钮（LIKE/COMMENT/COLLECT/SHARE）真实坐标，返回 (x, y, node) 或 None。"""
    for n in _src_nodes():
        if n["name"] == kind or n["name"].startswith(kind):
            return (n["pt"][0], n["pt"][1], n)
    return None


# ============ 页面判断 ============
def _fingerprint(items):
    return "|".join(sorted((it.text or "") for it in items))[:200]


def _is_live(items):
    text = " ".join((it.text or "") for it in items).lower()
    return any(w.lower() in text for w in LIVE_WORDS)


def _bottom_tab(items, words):
    """底部 tab 栏（y >= 780）里命中 words 的那一项。"""
    for it in items:
        t = (it.text or "").replace(" ", "").strip()
        if t in words and it.center[1] >= 780:
            return it
    return None


def _home_tab(items):
    """底部任一主 tab：认得出就说明踩在主界面上（结果页/详情页没有底部 tab）。"""
    return _bottom_tab(items, FEED_TABS)


def _feed_tab(items):
    """该进的那个信息流页签：优先「精选」，极速版没有就退回「首页」。"""
    for w in FEED_ENTRY:
        it = _bottom_tab(items, (w,))
        if it is not None:
            return it
    return None


def _in_feed(items=None):
    items = shot_items() if items is None else items
    # 底部 tab 栏至少认得出两个才算主界面；单认一个容易把详情页底部的
    # 「首页」字样误判成 tab（普通快手没有「朋友」，旧判定在它上面恒为 False）。
    n = sum(1 for it in items
            if (it.text or "").replace(" ", "").strip() in FEED_TABS
            and it.center[1] >= 780)
    return n >= 2


def _tap_back_arrow():
    pos = None
    for n in _src_nodes():
        if "nav back" in (n["name"] or "") and n["pt"][0] < 120 and n["pt"][1] < 160:
            pos = n["pt"]
            break
    if pos:
        _tap_pt(pos)
    else:
        quick.tap2(*C_BACK)
    time.sleep(0.5)


def goto_home():
    """回到推荐信息流：逐层点返回，认到底部 tab 就点「精选」（极速版点「首页」）。"""
    for _ in range(4):
        items = shot_items()
        tab = _feed_tab(items)
        if tab is not None:
            if tab.text.strip() != "精选":
                log("底部没有「精选」，退用「首页」页签", "WARN")
            quick.tap2(int(tab.center[0]), int(tab.center[1]))
            time.sleep(0.8)
            return _in_feed()
        if _in_feed(items):
            return True
        _tap_back_arrow()
    log("退不回信息流，切前台重新拉起", "WARN")
    quick.open_app(KUAISHOU_BUNDLE)
    time.sleep(3.0)
    quick.ensure_session()
    items = shot_items()
    tab = _feed_tab(items)
    if tab is not None:
        quick.tap2(int(tab.center[0]), int(tab.center[1]))
        time.sleep(0.8)
        return _in_feed()
    quick.tap2(*TAB_FEED_PT.get(KUAISHOU_BUNDLE, TAB_HOME))
    time.sleep(0.8)
    return _in_feed()


# ============ 动作 ============
def _do_like():
    """点赞：按 source 的 LIKE 节点点，已赞过就跳过（避免把赞取消）。"""
    hit = _right_btn("LIKE")
    if not hit:
        log("右侧没读到点赞按钮，本条不点赞", "WARN")
        return
    blob = (hit[2]["value"] or "") + (hit[2]["label"] or "") + (hit[2]["name"] or "")
    if "未点赞" not in blob:
        log("这条已经赞过，跳过")
        return
    _tap_pt((hit[0], hit[1]))
    time.sleep(TAP_GAP)
    log(f"已点赞 ({int(hit[0])},{int(hit[1])})", "ACT")


def watch_one():
    """一条视频：判直播 → 随机停留 → 概率点赞。"""
    items = shot_items()
    if _is_live(items):
        log("直播页，看一眼就滑走", "WARN")
        time.sleep(random.uniform(2.0, 4.0))
        return
    yh = _yanghao()
    if yh:
        yh.watch_one()           # 广告读时间码看完，普通视频固定 30s，与养号同一条规则
    else:
        log(f"停留 {FALLBACK_HOLD:g}s", "ACT")
        time.sleep(FALLBACK_HOLD)
    if random.random() < LIKE_PROB:
        _do_like()


def _swipe_next():
    """上滑切下一条，滑完校验画面确实变了，没变重试。"""
    before = _fingerprint(shot_items())
    for i in range(3):
        quick.swipe2(SWIPE_FROM[0], SWIPE_FROM[1], SWIPE_TO[0], SWIPE_TO[1], SWIPE_MS)
        time.sleep(0.55)
        items = shot_items()
        if _is_live(items) or _fingerprint(items) != before:
            log("已滑到下一条", "ACT")
            return True
        log(f"上滑没换条（第 {i + 1} 次），再来一次", "WARN")
    return False


_YH = None


def _yanghao():
    """加载养号任务模块，复用它的完播停留实现。

    停留时长只有一处定义（养号任务里的 FALLBACK_HOLD / MIN_HOLD / 时间码读取），
    这里直接调它的 watch_one，避免两份逻辑各改各的、跑出两种节奏。
    """
    global _YH
    if _YH is not None:
        return _YH
    try:
        import importlib.util
        p = os.path.join(HERE, "养号任务.py")
        spec = importlib.util.spec_from_file_location("kuaishou_yanghao", p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _YH = m
    except Exception as e:
        log(f"加载养号停留逻辑失败（{type(e).__name__}），退回固定 {FALLBACK_HOLD:g}s", "WARN")
        _YH = False
    return _YH


def _apply_cli():
    global VIDEO_COUNT, MINUTES, LIKE_PROB, KUAISHOU_BUNDLE, FRESH_START
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("videos", nargs="?", default=None)
    p.add_argument("--videos", dest="videos_opt", default=None)
    p.add_argument("--minutes", dest="minutes", default=None)
    p.add_argument("--like-prob", dest="like_prob", default=None)
    p.add_argument("--app", dest="app", default=None, choices=["kuaishou", "nebula"])
    p.add_argument("--fresh", dest="fresh", default=None)
    a = p.parse_args()
    _vc = a.videos_opt if a.videos_opt is not None else a.videos
    if _vc:
        VIDEO_COUNT = int(_vc)
    if a.minutes:
        MINUTES = float(a.minutes)
        VIDEO_COUNT = 0            # 按时间跑时条数不参与
    if a.like_prob is not None:
        LIKE_PROB = float(a.like_prob)
    if a.app:
        KUAISHOU_BUNDLE = APP_BUNDLES[a.app]
    if a.fresh:
        FRESH_START = a.fresh.lower() in ("1", "on", "true", "yes")


def main():
    global KUAISHOU_BUNDLE
    _apply_cli()
    log(f"=== {TASK_NAME} 启动（Ctrl+C 停止）===")
    log(f"看 {VIDEO_COUNT or '不限'} 条｜停留按养号完播方案（普通 30s / 广告看完）｜点赞概率 {LIKE_PROB:g}")

    conn = quick.ensure_session()
    if conn.get("error"):
        log(f"连接 WDA 失败：{conn['error']}")
        return
    if conn.get("reconnected"):
        log("WDA 会话已重建")

    cur = ""
    try:
        cur = quick.active_bundle()
    except Exception:
        cur = ""
    if cur in KUAISHOU_BUNDLES and cur != KUAISHOU_BUNDLE:
        log(f"当前前台是 {cur}，跟随它")
        KUAISHOU_BUNDLE = cur
    elif cur != KUAISHOU_BUNDLE or FRESH_START:
        log(f"切到 {KUAISHOU_BUNDLE}")
        quick.open_app(KUAISHOU_BUNDLE, clean=FRESH_START)
        time.sleep(3.0)
        quick.ensure_session()

    yh = _yanghao()
    if yh:
        yh._mj_start()           # 广告读时间码要从屏幕流抓帧

    if not goto_home():
        log("进不了首页信息流，退出", "ERR")
        return
    log("已在首页信息流")
    GUARD.check_and_handle()

    deadline = time.time() + MINUTES * 60 if MINUTES > 0 else 0.0
    n = 0
    try:
        while True:
            if deadline and time.time() >= deadline:
                log(f"跑满 {MINUTES:g} 分钟，退出", "OK")
                break
            if VIDEO_COUNT and n >= VIDEO_COUNT:
                log(f"看完 {n} 条，退出", "OK")
                break
            n += 1
            log(f"--- 第 {n} 条 ---")
            try:
                watch_one()
                if not _swipe_next():
                    # 广告页常禁止手势：等它自己播完再滑，别立刻重开 App
                    log("这条滑不动（多半是广告页），等 4s 再试", "WARN")
                    time.sleep(4.0)
                    if not _swipe_next():
                        log("还是滑不动，回首页", "WARN")
                        goto_home()
            except Exception as e:
                log(f"第 {n} 条异常：{type(e).__name__}: {str(e)[:90]}", "ERR")
                goto_home()
            GUARD.check_and_handle()
            time.sleep(random.uniform(0.3, 0.9))
    except KeyboardInterrupt:
        log("手动停止")


if __name__ == "__main__":
    main()
