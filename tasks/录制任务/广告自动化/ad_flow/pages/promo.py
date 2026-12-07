# -*- coding: utf-8 -*-
"""开屏广告 / 插屏：盖在任务中心或播放页上面的那一层。"""
import time

from ad_flow import actions, coords, log
from ad_page import _promo_open, hit

NAME = "promo"
_SKIP = ["跳过", "跳过广告", "关闭广告", "关闭", "×"]
PAGE = NAME


def match(frame, ad):
    return _promo_open(frame["items"], frame["nodes"])


def act(frame, ad):
    skip = hit(frame["items"], _SKIP)
    if skip is not None:
        actions.tap(*skip.center)
        log.log("点「%s」关掉开屏" % (skip.text or "")[:8], page=PAGE, act="skip")
        time.sleep(0.4)
        return "advanced"
    # 文字没识别出来就退固定关闭位；点完还在就等倒计时自己走
    if actions.tap(*coords.get("center_popup_close")):
        log.log("没读到跳过文字，点右上关闭位", page=PAGE, act="skip")
        time.sleep(0.5)
        return "advanced"
    log.log("点不动（前台不对），下次再来", page=PAGE, act="skip", tag="WARN")
    return "next"
