# -*- coding: utf-8 -*-
"""直播间：只负责退出。退出会连弹两层确认（忍痛离开 / 继续观看）。"""
import time

from ad_flow import actions, coords, log, pops
from ad_page import _ocr_live, hit

NAME = "live"
PAGE = NAME
_EXIT = ["退出直播", "关闭", "×", "退出"]
_LEAVE = ["忍痛离开", "仍然离开", "确定退出", "确认退出", "确定"]


def match(frame, ad):
    return _ocr_live(frame["items"]) or \
        hit(frame["items"], ["退出直播"]) is not None


def act(frame, ad):
    leave = hit(frame["items"], _LEAVE)
    if leave is not None:
        actions.tap(*leave.center)
        log.log("直播退出确认：点「%s」" % (leave.text or "")[:8], page=PAGE, act="leave")
        time.sleep(0.4)
        return "advanced"

    btn = hit(frame["items"], _EXIT)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("点「%s」退出直播" % (btn.text or "")[:8], page=PAGE, act="exit")
        time.sleep(0.5)
        return "advanced"

    if pops.dismiss(frame["items"], frame["nodes"]):
        return "advanced"

    for i, key in enumerate(("live_exit_x", "live_exit_x_alt1", "live_exit_x_alt2")):
        if actions.tap(*coords.get(key)):
            log.log("直播间右上关闭位 #%d" % (i + 1), page=PAGE, act="exit")
            time.sleep(0.5)
            return "advanced"

    log.log("直播间退不出去", page=PAGE, act="exit", tag="WARN")
    return "fail"
