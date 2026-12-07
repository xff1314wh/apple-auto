# -*- coding: utf-8 -*-
"""咨询预约列表 / 空列表 / 刷新页。

「在线咨询」点进去经常是这样一个列表，不填表也不发消息；要么点第一条进会话，
要么是空列表，点刷新，再空就认输交回引擎。
"""
import time

from ad_flow import actions, log
from ad_page import _listish, hit

NAME = "list"
PAGE = NAME
_ITEM = ["在线咨询", "立即咨询", "咨询TA", "问客服", "去咨询", "开始咨询"]
_REFRESH = ["刷新", "点击刷新", "重新加载", "换一批"]
_EMPTY = ["暂无", "没有更多", "空空如也", "暂无数据", "暂无内容"]


def match(frame, ad):
    return _listish(frame["items"], frame["nodes"])


def act(frame, ad):
    item = hit(frame["items"], _ITEM)
    if item is not None:
        actions.tap(*item.center)
        log.log("列表里点「%s」进会话" % (item.text or "")[:8], page=PAGE, act="open")
        time.sleep(0.9)
        return "advanced"

    if hit(frame["items"], _EMPTY) is not None or ad["scroll"] >= 1:
        btn = hit(frame["items"], _REFRESH)
        if btn is not None and ad["scroll"] < 2:
            ad["scroll"] += 1
            actions.tap(*btn.center)
            log.log("列表是空的，点刷新 %d/2" % ad["scroll"], page=PAGE, act="refresh")
            time.sleep(0.9)
            return "advanced"

    log.log("列表页没有可点的会话项", page=PAGE, act="idle", tag="WARN")
    return "fail"
