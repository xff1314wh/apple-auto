# -*- coding: utf-8 -*-
"""App Store 产品页 / 系统图库：只点「完成」，别的地方一个都不碰。"""
from ad_flow import common, log
from ad_page import _appstore_nodes, _looks_appstore

NAME = "appstore"
PAGE = NAME


def match(frame, ad):
    return _looks_appstore(frame["items"]) or bool(_appstore_nodes(frame["nodes"]))


def act(frame, ad):
    if common.close_appstore(frame["items"]):
        return "advanced"
    log.log("App Store 页无法退出", page=PAGE, act="close", tag="WARN")
    return "fail"
