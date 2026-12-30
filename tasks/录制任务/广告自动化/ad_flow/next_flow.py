# -*- coding: utf-8 -*-
"""换条：把"当前这条"推进到"下一条的播放页"。这是全流程唯一允许的换条实现。

用户口径（这是判定标准，不是建议）：
    1. 进入下一条只有两个出口
         E1 播放页结算态 → 点胶囊 × → 「再看1个」浮层 → 点「领取奖励」
         E2 任务中心     → 点「去看广告 / 领福利 / 去领取」
       除此之外没有任何"换条手段"。上滑切条、点详情、点商品都不算。
    2. 换条成功只有一个判据：**看到了一条新的、还在倒计时的胶囊**。
       看到浮层不算、看到"领取奖励"不算、点了没反应更不算。
    3. 一次判准，不做复核。所以这里每轮只采一帧，不在同一帧上二次判定。
    4. 换条失败必须明确报失败（返回 False），绝不"看起来像换条了"就放行 ——
       旧实现里 do_claim 把 next_ad() 的返回值直接丢掉，结果没换条也进下一轮。

为什么单独一个模块：
    旧实现把换条散在 player.act / pops.next_ad / engine 三处，各判一点，
    三处对"换完了没有"的标准还不一样（一处只要点了按钮，一处只要看到浮层）。
    现在只有 to_next() 一个出口，engine 只在"倒计时已归零"时调它。
"""
import time

from ad_flow import actions, collect, log, pops, recover
from ad_flow.pages import player
from ad_page import (
    _capsule_item, _capsule_pending, _countdown_done, center_state,
    hit, locate_welfare,
)

PAGE = "next"

# 任务中心的领任务按钮（E2 出口）
_CENTER_PICK = ("去领取", "领福利", "看广告得金币", "立即领取", "去完成", "去看看", "领取")
# 「再看1个」浮层出现后最多等多久（浮层是动画弹出来的，太快判会漏）
OVERLAY_WAIT = 3.0
POLL = 0.35          # 每次重新采帧的间隔
TAP_WAIT = 0.5       # 点完一个换条动作后等页面响应（原来 1.0，一轮换条点 3~4 次，
                     # 白等 3 秒；点完下一轮循环本来就会立刻采帧看变化）
NEW_CAPSULE_TIMEOUT = 8.0   # 点了"领取奖励"之后，等新广告胶囊渲染出来
WHOLE_TIMEOUT = 40.0  # 整次换条的总上限，超了就是失败，交 main 清后台


def _cap_text(items, data=None):
    """当前帧的胶囊文案：整帧读不到时裁顶部条再认一次。"""
    cap = _capsule_item(items)
    if cap is not None and (cap.text or "").strip():
        return (cap.text or "").strip()
    zone = collect.zone_text(data)
    return zone.strip()


def _new_capsule(items, before, data=None):
    """这一帧是不是"新的、还在倒计时"的胶囊 —— 换条成功的唯一判据。

    :param before: 换条前的胶囊文案。空串表示"之前那帧压根没胶囊"。
    """
    text = _cap_text(items, data)
    if not text:
        return False
    if not _capsule_pending(text):       # 「已成功领取」= 还在旧的那条上
        return False
    # 文案跟换条前一模一样 = 还是同一颗胶囊，没换
    return text != (before or "").strip()


def watch_new_capsule(before="", timeout=NEW_CAPSULE_TIMEOUT):
    """等新胶囊出现。返回 True/False。只读，不点任何东西。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        frame = collect.frame()
        if _new_capsule(frame["items"], before):
            log.log("切换成功：新胶囊「%s」" % _cap_text(frame["items"])[:18],
                    page=PAGE, act="verify", tag="OK")
            return True
        actions.sleep(POLL)
    log.log("等待 %.0f 秒未见新胶囊" % timeout,
            page=PAGE, act="verify", tag="WARN")
    return False


def _tap_capsule_x(items, nodes=None):
    """点播放页结算态胶囊的 ×。节点 frame 优先，OCR 框过宽时走兜底。"""
    if nodes is None:
        nodes = collect.nodes()
    pos = player._capsule_x(items, nodes)
    if pos is None:
        return False
    actions.tap(*pos)
    log.log("结算态：点击胶囊关闭按钮 %s" % (tuple(int(v) for v in pos),),
            page=PAGE, act="capsule_x")
    actions.sleep(TAP_WAIT)
    return True


def _enter_from_center(items):
    """E2 出口：任务中心点领任务按钮。返回点没点上。"""
    point = locate_welfare(items)
    if point is not None:
        actions.tap(*point)
        log.log("任务中心出口：点击任务行按钮 %s" % (point,), page=PAGE, act="center")
        actions.sleep(TAP_WAIT)
        return True
    btn = hit(items, _CENTER_PICK)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("任务中心出口：点击「%s」%s" % ((btn.text or "")[:10], btn.center),
                page=PAGE, act="center")
        actions.sleep(TAP_WAIT)
        return True
    return False


def to_next(bundle=None, timeout=WHOLE_TIMEOUT):
    """把当前这条推进到下一条的播放页。返回 (True/False, 原因)。

    每轮重新采一帧再决定做什么，不在旧帧上连续动手（每次点击都会改页面）。
    动作只有三种，全部属于上面那两个出口：
        清「再看1个」浮层（点领取奖励）       ← E1 的后半段
        点结算态胶囊 ×                        ← E1 的前半段
        任务中心点领任务                       ← E2
    其余页面（落地页 / 商品页 / 会话页）一律 recover 回播放页，不算换条手段。
    """
    t0 = time.time()
    before = ""
    saw_overlay = False
    center_tried = False

    # 起点先记一次胶囊文案，用来判断"后来看到的是不是新胶囊"
    start = collect.frame()
    before = _cap_text(start["items"], start.get("data"))
    log.log("开始切换，当前胶囊「%s」" % (before[:18] or "无"), page=PAGE, act="start")

    # 起点本身就是结算浮层：直接走 E1 后半段，省一次点击
    k = pops.dismiss(start["items"], start["nodes"])
    if k == "next_ad":
        saw_overlay = True
        actions.sleep(TAP_WAIT)

    while time.time() - t0 < timeout:
        frame = collect.frame(need_nodes=False)
        items = frame["items"]

        if _new_capsule(items, before):
            log.log("切换成功：新胶囊「%s」" % _cap_text(items)[:18],
                    page=PAGE, act="verify", tag="OK")
            return True, "capsule"

        # ① 「再看1个」浮层 = E1 后半段：点「领取奖励」，这是唯一正确的按钮。
        #    pops 里 next_ad 规则的 act=main，选的是浮层底部主按钮，不会点标题。
        k = pops.dismiss(items)
        if k == "next_ad":
            saw_overlay = True
            log.log("点击「领取奖励」，切换下一条", page=PAGE, act="overlay")
            actions.sleep(TAP_WAIT)
            continue
        if k:
            # 别的弹窗（定位 / 挽留 / 红包层）先清掉再看，不算换条手段
            continue

        # ② 任务中心 = E2 出口
        if center_state(items, []) != "none":
            if center_tried:
                # 已经点过一次任务按钮还没进广告：这轮没有可换的任务了
                log.log("任务中心无响应，判定无下一条", page=PAGE, act="center", tag="WARN")
                return False, "center_stuck"
            center_tried = True
            if not _enter_from_center(items):
                log.log("任务中心未读到领任务按钮", page=PAGE, act="center", tag="WARN")
                return False, "center_empty"
            continue

        # ③ 播放页结算态 = E1 前半段：点胶囊 ×
        cap = _capsule_item(items)
        counting = cap is not None and _capsule_pending(cap.text or "")
        if _countdown_done(items) or (cap is not None and not counting):
            if not _tap_capsule_x(items):
                log.log("结算态但未读到胶囊位置", page=PAGE, act="capsule_x", tag="ERR")
                return False, "no_capsule_pos"
            continue

        # ④ 还在倒计时：这条还没看完，不能换条。等它走完。
        if counting:
            sec = player._seconds(items)
            wait = min(sec if sec else 5, 8.0)
            log.log("本条仍在倒计时（剩 %s 秒），等待 %s 秒" % (sec, wait), page=PAGE, act="wait")
            actions.sleep(wait)
            continue

        # ⑤ 其他页面：不是播放页，先回播放页（这是回退，不是换条手段）
        if saw_overlay:
            # 已经点过「领取奖励」但落到别的页面：给它渲染时间，别再乱退
            actions.sleep(0.6)
            saw_overlay = False
            continue
        log.log("非播放页，先返回播放页", page=PAGE, act="recover")
        if not recover.recover("player", bundle=bundle):
            return False, "recover_failed"
        continue

    log.log("切换超时（%.0f 秒）" % timeout, page=PAGE, act="timeout", tag="ERR")
    return False, "timeout"
