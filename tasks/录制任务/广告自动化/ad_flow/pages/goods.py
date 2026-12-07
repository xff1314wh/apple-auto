# -*- coding: utf-8 -*-
"""商品页 / 商品详情页：任务是"逛"——随机点一栏，点过的不重复。

参数（都在下面三个常量里，改逛多久只动这里）：
    GOODS_TAPS_MIN  最少随机点几栏，低于这个不算逛过（任务硬要求）
    GOODS_TAPS_MAX  最多几栏，防止把 240 秒预算耗在商品页
    GOODS_SCROLL    栏都点过之后是否再滑一屏
"""
import random
import time

from ad_flow import actions, forms, log
from ad_page import _is_goods

NAME = "goods"
PAGE = NAME

GOODS_TAPS_MIN = 2
GOODS_TAPS_MAX = 5
GOODS_SCROLL = True
_TOP = 120
_BOTTOM = 760


def match(frame, ad):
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
        log.log("已随机点过 %d 栏（上限），不再点" % ad["goods_taps"], page=PAGE, act="browse")
        return "next"

    card = _pick(frame, ad)
    if card is not None:
        actions.tap(*card["center"])
        ad["goods_seen"].add(_key(card))
        ad["goods_taps"] += 1
        log.log("随机点第 %d 栏「%s」(%d,%d)"
                % (ad["goods_taps"], card["label"][:10], card["center"][0], card["center"][1]),
                page=PAGE, act="tap")
        time.sleep(0.6)
        return "advanced"

    # 栏都点过了：逛够就停，没逛够就下滑换一屏再找
    if ad["goods_taps"] < GOODS_TAPS_MIN:
        if GOODS_SCROLL and actions.swipe(207, 660, 207, 430, 0.25):
            log.log("本屏栏都点过，下滑换一屏（已点 %d 栏）" % ad["goods_taps"],
                    page=PAGE, act="scroll")
            time.sleep(0.4)
            return "advanced"
        log.log("商品栏不足 %d 且滑不动，按逛完处理" % GOODS_TAPS_MIN,
                page=PAGE, act="short", tag="WARN")
    log.log("商品页逛完（%d 栏），交回引擎" % ad["goods_taps"], page=PAGE, act="finish")
    return "next"
