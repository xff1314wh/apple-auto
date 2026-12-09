# -*- coding: utf-8 -*-
"""登录 / 手机号授权页：只退出，绝不输入任何账号。"""
import time

from ad_flow import actions, coords, log
from ad_page import hit

NAME = "login"
PAGE = NAME
_LOGIN = ["一键登录", "手机号登录", "本机号码一键登录", "同意协议并登录", "其他手机号登录"]
_BACK = ["取消", "关闭", "暂不登录", "返回", "以后再说"]


def match(frame, ad):
    return hit(frame["items"], _LOGIN) is not None


def act(frame, ad):
    btn = hit(frame["items"], _BACK)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("登录页：点击「%s」退出" % (btn.text or "")[:8], page=PAGE, act="back")
        time.sleep(0.4)
        return "advanced"
    if actions.tap(*coords.get("ks_back")):
        log.log("登录页未找到「取消」，点击左上返回", page=PAGE, act="back")
        time.sleep(0.4)
        return "advanced"
    log.log("登录页无法退出", page=PAGE, act="back", tag="WARN")
    return "fail"
