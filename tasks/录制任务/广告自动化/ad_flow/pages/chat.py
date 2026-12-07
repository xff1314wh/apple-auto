# -*- coding: utf-8 -*-
"""客服会话页：发一句没发过的话术，读回确认发出去了才算完成。"""
from ad_flow import common, log

NAME = "chat"
PAGE = NAME
MAX_SEND = 2          # 一条广告最多发 2 句，防止 A→chat→A→chat 反复发


def match(frame, ad):
    return common.in_chat(frame["items"])


def act(frame, ad):
    if ad["consult_done"]:
        log.log("咨询已经发过，本页不再发第二句", page=PAGE, act="skip")
        return "done"
    if ad["sent"] >= MAX_SEND:
        log.log("已发 %d 句（上限），不再发" % ad["sent"], page=PAGE, act="skip", tag="WARN")
        ad["consult_done"] = True
        return "done"

    ok = common.send_text()
    if ok:
        ad["sent"] += 1
        ad["consult_done"] = True
        return "done"
    log.log("话术没发出去", page=PAGE, act="send", tag="WARN")
    return "fail"
