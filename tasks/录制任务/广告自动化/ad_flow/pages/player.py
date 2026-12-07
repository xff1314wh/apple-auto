# -*- coding: utf-8 -*-
"""广告播放页：唯一要等的页面。倒计时只在播放页往前走。

秒数只从胶囊文字上读（「12秒后可领取」「剩余 12 秒」）。读不到就按"还没走完"处理，
绝不用旧值硬判 —— 切过后台之后旧值一律作废（ad["left_dirty"]），读到新的才清标记。
"""
import re
import time

from ad_flow import actions, log
from ad_page import _capsule_item, _countdown_done, _on_player, hit

NAME = "player"
PAGE = NAME
NEXT = ["再看1个", "领取奖励", "去领取", "再领一次"]
WAIT = 1.0           # 每圈等多久再看一眼；太小浪费帧，太大拖时间


def _seconds(items):
    """从顶部胶囊读剩余秒数；读不到返回 None。

    数字后面必须跟 s/秒：「已成功领取260金币」里的 260 是金币数，取它会得到
    剩 260 秒，引擎就会干等四分钟（真机实测踩过）。
    """
    cap = _capsule_item(items)
    if cap is None:
        return None
    m = re.search(r"(\d{1,3})\s*(?:s|秒)", cap.text or "")
    return int(m.group(1)) if m else None


def match(frame, ad):
    return _on_player(frame["items"]) or _capsule_item(frame["items"]) is not None


def act(frame, ad):
    sec = _seconds(frame["items"])
    if sec is not None:
        if ad["left_dirty"] or ad["left"] != sec:
            log.log("胶囊读秒：剩 %ds" % sec, page=PAGE, act="clock")
        ad["left"] = sec
        ad["left_dirty"] = False
    elif ad["left_dirty"]:
        log.log("胶囊没读到秒数，按还没走完处理", page=PAGE, act="clock", tag="WARN")
        ad["left"] = 1

    if _countdown_done(frame["items"]) or (ad["left"] is not None and ad["left"] <= 0):
        btn = hit(frame["items"], NEXT)
        if btn is not None:
            actions.tap(*btn.center)
            log.log("倒计时归零，点「%s」" % (btn.text or "")[:8], page=PAGE, act="next_ad")
            time.sleep(0.4)
        else:
            log.log("倒计时归零，等引擎收尾", page=PAGE, act="done", tag="OK")
        ad["countdown_zero"] = True
        return "done"

    time.sleep(WAIT)
    return "next"
