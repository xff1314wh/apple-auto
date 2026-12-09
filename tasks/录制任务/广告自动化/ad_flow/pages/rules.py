# -*- coding: utf-8 -*-
"""规则说明 / 金币细则：读都不用读，点「我知道了」就退。"""
import time

from ad_flow import actions, log
from ad_page import _looks_rules, hit

NAME = "rules"
PAGE = NAME
_CLOSE = ["我知道了", "知道了", "我已阅读", "同意", "关闭", "返回"]


def match(frame, ad):
    return _looks_rules(frame["items"])


def act(frame, ad):
    btn = hit(frame["items"], _CLOSE)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("规则页：点击「%s」" % (btn.text or "")[:8], page=PAGE, act="close")
        time.sleep(0.4)
        return "advanced"
    log.log("规则页未找到关闭按钮", page=PAGE, act="close", tag="WARN")
    return "fail"
