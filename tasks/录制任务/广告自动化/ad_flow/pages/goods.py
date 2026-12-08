# -*- coding: utf-8 -*-
"""商品页 / 商品详情页：任务是"逛"——随机点一栏，点过的不重复。

参数（都在下面两个常量里）：
    GOODS_TAPS_MAX  最多查看几个商品（任务口径：滑一屏 + 看一个）
    GOODS_SCROLL    没识别到商品栏时是否下滑一屏再找
"""
import random
import time

from ad_flow import actions, forms, log
from ad_page import _is_goods

NAME = "goods"
PAGE = NAME

GOODS_TAPS_MAX = 1
GOODS_SCROLL = True
_TOP = 120
_BOTTOM = 760


def match(frame, ad):
    # 逛够了就不再抢页面。旧实现只判 _is_goods，看完商品还是 True，
    # act 就一路走「已查看 N 个商品，交回引擎」→ return "next" 空转，
    # 而引擎对 next 只是 continue，页面没变就一步一句重复到 12 步用尽
    # （真机日志：第3轮 S8~S12，每步 1 秒，倒计时完全没人管）。
    if ad.get("goods_taps", 0) >= GOODS_TAPS_MAX:
        return False
    return _is_goods(frame["items"])


def _pick(frame, ad):
    """商品栏里随机挑一个还没点过的卡片。"""
    rows = forms._ocr_option_rows(frame["items"])
    rows = [r for r in rows if _TOP < r[0]["center"][1] < _BOTTOM]
    pool = [c for r in rows for c in r
            if ("%s@%d,%d" % (c["label"], c["center"][0], c["center"][1])) not in ad["goods_seen"]]
    return random.choice(pool) if pool else None


def _key(card):
    return "%s@%d,%d" % (card["label"], card["center"][0], card["center"][1])


def act(frame, ad):
    if ad["goods_taps"] >= GOODS_TAPS_MAX:
        # match 已经挡掉了，正常走不到这里
        log.log("商品看够了，让后面的页面接手", page=PAGE, act="finish")
        return "next"

    card = _pick(frame, ad)
    if card is not None:
        actions.tap(*card["center"])
        ad["goods_seen"].add(_key(card))
        ad["goods_taps"] += 1
        log.log("查看商品「%s」(%d,%d)"
                % (card["label"][:10], card["center"][0], card["center"][1]),
                page=PAGE, act="tap")
        time.sleep(0.6)
        return "advanced"

    # 没识别到商品栏：下滑一屏浏览，下一帧再找
    if GOODS_SCROLL and actions.swipe(207, 660, 207, 430, 0.25):
        log.log("没识别到商品栏，下滑一屏再找（已看 %d 个）" % ad["goods_taps"],
                page=PAGE, act="scroll")
        time.sleep(0.4)
        return "advanced"
    log.log("商品页没可点商品，交回引擎", page=PAGE, act="finish", tag="WARN")
    return "next"
