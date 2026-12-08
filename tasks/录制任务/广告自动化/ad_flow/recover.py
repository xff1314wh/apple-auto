# -*- coding: utf-8 -*-
"""唯一回链实现：从任意页面退回「播放页」或「任务中心」。

手段表按代价排序，每种每轮只用一次：
    H5 容器 ×  →  左上箭头  →  右缘右滑  →  胶囊 ×  →  （最后才）拉 source 找按钮

性能约定（真机实测）：source 一次约 10 秒，截图 0.2 秒、整帧 OCR 0.7 秒、
顶部条 OCR 0.4 秒。所以每层先判“是不是已经到了”，再决定要不要动手；
source 每条广告最多用 2 次，只花在固定手段全失效的页面上。
"""
import time

from ad_flow import actions, collect, common, coords, log, pops
from ad_page import (
    _capsule_from_nodes, _capsule_item, _capsule_pending, _countdown_done,
    _is_capsule_text, _is_goods, _is_pay, _looks_appstore, _looks_rules,
    _on_player, center_state, hit, strong_consult,
)
from ad_vocab import _AD_ICON_WORDS, _CHAT_WORDS

PAGE = "recover"
_PLAYER_SRC_WORDS = ("说点什么", "已成功领取", "后可领取", "后可领")
_LEAVE_CONFIRM = ("仍然离开", "仍要退出", "仍然退出", "确定退出", "确认离开")
_QUIT_WORDS = ("忍痛离开", "仍然离开", "确定退出", "确认退出", "确认离开")


def _residual_landing(items, zone=""):
    """顶部只剩「已成功领取」残留 + 落地页证据 → 人还在落地页，不算播放页。"""
    if zone and _capsule_pending(zone):
        return False
    cap = _capsule_item(items)
    if cap is not None and _capsule_pending(cap.text):
        return False
    if cap is None and not zone:
        return False
    return _is_goods(items) or strong_consult(items) is not None


def _reached(target, items, zone=""):
    """这一帧是不是已经到达目标页。"""
    if target == "center":
        return center_state(items, []) != "none"
    if _is_pay(items) or _is_goods(items):
        return False
    if _residual_landing(items, zone):
        return False
    if _on_player(items):
        return True
    if zone and _is_capsule_text(zone) and not hit(items, _CHAT_WORDS):
        return True
    # 结算态广告页：胶囊已「已成功领取」，或已弹「再看1个」。这也算广告链上
    if hit(items, ["已成功领取", "再看1个", "领取奖励"]) is not None \
            and not hit(items, _CHAT_WORDS):
        return True
    return False


def _back_to_app(bundle):
    """把目标 App 切回前台；取不到 bundle 时按“已在前台”处理。"""
    if not bundle:
        return True
    cur = actions.bundle()
    if cur == bundle:
        return True
    for i in range(2):
        actions.activate(bundle)
        time.sleep(0.6)
        if actions.bundle() == bundle:
            return True
        log.log("第 %d 次切回目标 App 未成功" % (i + 1), page=PAGE, act="back_to_app")
    actions.open_app(bundle)
    time.sleep(1.6)
    ok = actions.bundle() == bundle
    log.log("目标 App 不在前台，已重新拉起" if ok else "重新拉起失败",
            page=PAGE, act="back_to_app", tag="OK" if ok else "ERR")
    return ok


def _dismiss_leave_by_nodes(nodes):
    """退出流程里碰上「继续浏览」挽留卡：点明确的退出按钮，不点「继续浏览」。"""
    for n in nodes or []:
        name = n["name"] or ""
        if n["type"] == "XCUIElementTypeButton" and any(w in name for w in _LEAVE_CONFIRM):
            actions.tap(*n["center"])
            log.log("挽留卡点「%s」继续退出" % name, page=PAGE, act="leave")
            time.sleep(0.2)
            return True
    return False


def _confirm_quit_by_nodes(nodes):
    """「真的舍得离开吗」二次确认：只认名字正好等于确认键的 Button。"""
    blob = " ".join(str(n["name"] or "") for n in nodes or [])
    if not any(k in blob for k in ("真的舍得离开", "退出将失去", "忍痛离开")):
        return False
    for n in nodes or []:
        name = (n["name"] or "").replace(" ", "").strip()
        if n["type"] == "XCUIElementTypeButton" and name in _QUIT_WORDS:
            actions.tap(*n["center"])
            log.log("退出确认弹窗：点「%s」" % name, page=PAGE, act="quit")
            time.sleep(0.3)
            return True
    return False


def recover(target="player", *, max_layers=8, bundle=None,
            means=None, allow_close=True):
    """退回 target（"player" / "center"）；成功返回 True。

    :param max_layers: 最多尝试的层数，防止在退不掉的页面空转
    :param bundle:     本轮目标 App，用于第三方 App 归位；None 表示不切前台
    :param means:      只允许用这些固定手段，None = 全部。可选 "h5x"/"corner"/"gesture"
                       未知页面往上退时只能给 ("corner", "gesture")：
                       未知页的 × 往往是"关闭整个 H5/广告"，点下去广告链就断了。
    :param allow_close: source 段是否允许点"关闭/×"按钮；False 时只认 back
    """
    if target not in ("player", "center"):
        raise ValueError("target 只能是 player / center，收到 %r" % target)
    if not _back_to_app(bundle):
        log.log("切不回目标 App，放弃返回", page=PAGE, act="start", tag="ERR")
        return False

    tried = set()
    src_used = 0
    for step in range(max_layers):
        if not _back_to_app(bundle):
            return False
        items, shot = collect.shot()
        if not items:
            time.sleep(0.2)

        if _looks_appstore(items):
            if not common.close_appstore(items):
                return False
            continue

        if _reached(target, items):
            log.log("已到达 %s，停止返回" % target, page=PAGE, act="done", tag="OK")
            return True

        zone = collect.zone_text(shot)
        if _reached(target, items, zone):
            log.log("顶部胶囊在（%s），已到达 %s" % (zone[:16], target),
                    page=PAGE, act="done", tag="OK")
            return True

        # 「放弃类」按钮不是返回手段，是"这条广告我不要了"的确认键。
        # 以前它排在手段表之前、且不受 means / allow_close 约束，于是未知页回退
        # 一进 recover 就先按「确定放弃」——比 < 还优先。真机 21:08 日志：点了
        # 「确定放弃」，下一帧还在未知页，层数用尽直接 unknown_stuck，广告白丢。
        # 现在挪到所有返回手段之后（见下面），并且只有 allow_close 才允许点。

        # 退页面时不接新广告：这里点「领取奖励」等于一边往外退一边往里进。
        # 「放弃类」弹窗同理：allow_close=False（未知页只点 <）时连弹窗层都不许碰。
        skip = ("next_ad",) if allow_close else ("next_ad", "leave", "detail_leave")
        if pops.dismiss(items, skip=skip):
            continue

        # 手段只留真正的「返回」。胶囊 × 不在这里：
        # 倒计时没走完点它弹「再看N秒」挽留层，走完点它弹「再看1个」接了下一条，
        # 它不是退出手段，是切条手段，混进回退只会越退越深（真机踩过）。
        acts = [("h5x", coords.get("h5_close"), "H5 容器 × 关整页"),
                ("corner", coords.get("h5_back"), "左上返回箭头"),
                ("gesture", None, "右缘右滑返回")]
        if means is not None:
            acts = [a for a in acts if a[0] in means]
        # 播放页左上角就是那颗胶囊、再往左是「广告」角标：h5x (78,71) 点的是胶囊，
        # corner (31,70) 点的是角标，两个都会误触。顶部有胶囊、或有「继续观看」挽留层，
        # 就说明人还在播放页，只留右滑。
        if _capsule_item(items) is not None \
                or hit(items, ("继续观看", "继续播放", "点击继续")) is not None:
            acts = [a for a in acts if a[0] == "gesture"]
        pending = [a for a in acts if a[0] not in tried]
        if pending:
            key, ctr, label = pending[0]
            tried.add(key)
            if key == "gesture":
                actions.back_gesture()
            else:
                actions.tap(*ctr)
            log.log(label, page=PAGE, act=key)
            time.sleep(0.25)
            continue

        # 返回手段都试过了，才轮到「忍痛离开 / 确定放弃」这类二次确认。
        # 而且只在允许关页时点：未知页回退的口径是"只点 <、绝不点 ×"，那就更不能
        # 替用户按放弃键（那是主动丢掉这条广告的金币）。
        if allow_close:
            leave = hit(items, ["忍痛离开", "确定放弃", "仍然离开", "确定离开"])
            if leave is not None:
                actions.tap(*[int(v) for v in leave.center])
                log.log("点「%s」继续退出" % leave.text[:8], page=PAGE, act="leave")
                time.sleep(0.25)
                continue

        if src_used >= 2:
            log.log("固定手段试完，页面仍没动，停止空点", page=PAGE, act="give_up", tag="ERR")
            return False
        src_used += 1
        nodes = collect.nodes()
        blob = " ".join(str(n["name"] or "") for n in nodes)
        if "退出直播" not in blob and any(k in blob for k in _PLAYER_SRC_WORDS) \
                and not any(k in blob for k in _CHAT_WORDS):
            return True
        if "领福利" in blob and "看广告得金币" in blob:
            return True
        if _capsule_from_nodes(nodes) is not None \
                and not any(k in blob for k in _CHAT_WORDS) \
                and not _residual_landing(items):
            if "规则说明" in blob:
                btn = hit(collect.shot_items(), ["我知道了", "知道了", "关闭", "返回", "返回快手"])
                actions.tap(*(btn.center if btn is not None else coords.get("h5_back")))
                time.sleep(0.5)
                continue
            log.log("source 里有顶部胶囊，已在播放页", page=PAGE, act="source", tag="OK")
            return True
        if _dismiss_leave_by_nodes(nodes):
            continue
        if _confirm_quit_by_nodes(nodes):
            continue

        navs = [n for n in nodes
                if n["type"] == "XCUIElementTypeButton" and n["center"][1] <= 110
                and not any(w in (n["name"] or "") for w in _AD_ICON_WORDS)]
        done = next((n["center"] for n in navs if "完成" in (n["name"] or "")), None)
        close = None if not allow_close else next(
            (n["center"] for n in navs
             if any(w in (n["name"] or "").lower() for w in ("close", "dismiss", "×", "关闭"))), None)
        back = next((n["center"] for n in navs
                     if any(w in (n["name"] or "").lower() for w in ("back", "返回"))), None)
        if back is None:
            back = next((n["center"] for n in navs if n["center"][0] <= 60), None)
        for label, ctr in (("系统画廊「完成」", done), ("source 关闭按钮", close), ("source 返回箭头", back)):
            if ctr:
                actions.tap(*[int(v) for v in ctr])
                log.log("%s %s" % (label, tuple(int(v) for v in ctr)), page=PAGE, act="source")
                time.sleep(0.25)
                break
        else:
            btn = hit(collect.shot_items(), ["返回", "关闭", "完成", "跳过"])
            if btn is None:
                # 已经退到快手自己的页面（首页 / 发现页），没有"返回"可点。
                # 回任务中心要靠入口往前走：红包球，或「我」页的「做任务兑好礼」。
                # 不补这一步，退完就停在首页，下一轮开头直接 no_center（真机连续踩）。
                if target == "center" and "entry" not in tried:
                    tried.add("entry")
                    entry = hit(items, ["做任务", "兑好礼"])
                    pos = entry.center if entry is not None else coords.get("center_red_ball")
                    actions.tap(*[int(v) for v in pos])
                    log.log("点任务中心入口 %s" % (tuple(int(v) for v in pos),))
                    time.sleep(1.6)                 # H5 任务中心要加载
                    continue
                log.log("WebView 也没有返回按钮，停止空点", page=PAGE, act="give_up", tag="ERR")
                return False
            actions.tap(*[int(v) for v in btn.center])
            log.log("点 WebView 返回/关闭文字按钮", page=PAGE, act="source")
            time.sleep(0.25)

    items = collect.shot_items()
    ok = _reached(target, items)
    log.log("层数用尽，%s" % ("已到达" if ok else "仍未到达"), page=PAGE, act="end",
            tag="OK" if ok else "ERR")
    return ok
