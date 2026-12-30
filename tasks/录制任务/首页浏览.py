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
for _p in (HERE, os.path.join(ROOT, "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quick
import screen
import ocr as ocr_mod
import issue_checker as checker_mod
from guard import IssueGuard
import ks_common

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
# 上滑起点必须避开屏幕正中：底部导航中间的「+」圆心在 (207,845)，圆形按钮的
# 可点热区比文字大一圈。起点原本放在 (207,720)，只要 swipe2 有一次只执行到
# pointerDown 就返回（WDA 超时、session 被打断、广告页吃掉手势），手指就落在
# 「+」正上方那片区域，容易把发布页打出来。x 挪到 160、y 抬到 660，两个方向都拉开。
SWIPE_FROM = (160, 660)
SWIPE_TO = (160, 240)
SWIPE_MS = 320
TAB_HOME = (43, 840)         # 底部「首页」，OCR 认不出时兜底
# 底部兜底坐标（8100 真机实测）。极速版底部是 首页(≈37) / 朋友(≈121) / +(207) /
# 消息(≈287) / 我(≈368)；普通快手的推荐流在「精选」。
# 这里原来写 125 —— 那是「朋友」的位置，点下去进关注流，不是推荐首页。
TAB_FEED_PT = {"com.jiangjia.gif": (43, 840)}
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
    print(ks_common.format_log(msg, tag=tag, rules=_LOG_RULES), flush=True)


def shot_items():
    return ks_common.shot_items(quick, ocr_mod, log_fn=log)


# ============ source 节点：右边点赞按钮按真实坐标点 ============
def _src_nodes():
    """内存拉取并解析 source 节点表（pt 是设备真实坐标，无临时文件竞态）。"""
    return ks_common.src_nodes(quick)


# 底部导航中间的「+」：圆心 (207,845)，圆形大按钮的热区上下左右都外扩
# （实测 800~890 都算，长按就是录制/发布入口）。任何动作只要落进这块就不点 ——
# 会拉起相机页，WDA 直接没响应，比点歪一个 tab 严重得多。
_PLUS_X = (167, 247)
_PLUS_Y = 800


def _in_plus_zone(x, y):
    return _PLUS_X[0] <= x <= _PLUS_X[1] and y >= _PLUS_Y


def _safe_tap(x, y, why=""):
    """带「+」熔断的点击，坐标是 414*896 基准。返回 False = 被拦下没点。"""
    x, y = int(x), int(y)
    if _in_plus_zone(x, y):
        log("拦下点击 (%d,%d)%s：落在底部「+」热区，不执行" % (x, y, why), "WARN")
        return False
    quick.tap2(x, y)
    return True


def _tap_pt(pos):
    """按设备真实坐标点击：反算回 414 基准再走 tap2（8101 没有 /touch/perform）。"""
    _safe_tap(*screen.inv(pos))


def _right_btn(kind, items=None):
    """右侧竖排按钮（LIKE/COMMENT/COLLECT/SHARE）真实坐标，返回 (x, y, node) 或 None。"""
    return ks_common.right_btn(quick, kind, items)


# ============ 页面判断 ============
def _fingerprint(items):
    return ks_common.fingerprint(items)


def _is_live(items):
    return ks_common.is_live(items, LIVE_WORDS)


def _bottom_tab(items, words):
    """底部 tab 栏（y >= 780）里命中 words 的那一项；屏幕正中的「+」一票否决。"""
    for it in items:
        t = (it.text or "").replace(" ", "").strip()
        if t not in words or it.center[1] < 780:
            continue
        if _in_plus_zone(it.center[0], it.center[1]):
            continue            # 这是「+」，不是任何 tab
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
    ks_common.tap_back_arrow(quick, screen, fallback_pt=C_BACK, tap_fn=_tap_pt)
    time.sleep(0.5)


def goto_home():
    """回到推荐信息流：逐层点返回，认到底部 tab 就点「精选」（极速版点「首页」）。"""
    for _ in range(4):
        items = shot_items()
        tab = _feed_tab(items)
        if tab is not None:
            if tab.text.strip() != "精选":
                log("底部没有「精选」，退用「首页」页签", "WARN")
            _safe_tap(int(tab.center[0]), int(tab.center[1]))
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
        _safe_tap(int(tab.center[0]), int(tab.center[1]))
        time.sleep(0.8)
        return _in_feed()
    _safe_tap(*TAB_FEED_PT.get(KUAISHOU_BUNDLE, TAB_HOME))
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
    quick.set_target_bundle(KUAISHOU_BUNDLE)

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
