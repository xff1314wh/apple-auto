# -*- coding: utf-8 -*-
"""任务中心：领下一条广告的入口。

没有可领任务时置 ad["no_task"]，engine 看到这个标记就收尾，不再等倒计时。
"""
import time

from ad_flow import actions, coords, log
from ad_page import _is_center, hit, locate_welfare

NAME = "center"
_PICK = ["去领取", "领福利", "看广告得金币", "立即领取", "去完成", "去看看", "领取"]
PAGE = NAME


def match(frame, ad):
    return _is_center(frame["items"], frame["nodes"])


def act(frame, ad):
    # locate_welfare 返回的是 (x, y) 坐标，hit 返回的是 OCR 条目，两者不能当一个用
    point = locate_welfare(frame["items"])
    if point is not None:
        actions.tap(*point)
        ad["entered"] = True
        log.log("领任务：点任务行按钮 %s" % (point,), page=PAGE, act="pick")
        time.sleep(0.9)
        return "advanced"

    btn = hit(frame["items"], _PICK)
    if btn is not None:
        actions.tap(*btn.center)
        ad["entered"] = True
        log.log("领任务：点「%s」%s" % ((btn.text or "")[:10], btn.center),
                page=PAGE, act="pick")
        time.sleep(0.9)
        return "advanced"

    # 任务中心但这条广告的任务已经没了：标记后收尾，别在这里空转
    if hit(frame["items"], ["已领取", "已完成", "明日再来", "今日已领完"]) is not None:
        ad["no_task"] = True
        log.log("任务已领完/已完成，本轮收尾", page=PAGE, act="no_task")
        return "done"

    # 红球是任务中心的入口，退化时点它
    if actions.tap(*coords.get("center_red_ball")):
        log.log("没读到任务按钮，点红球进任务中心", page=PAGE, act="redball")
        time.sleep(0.8)
        return "advanced"

    log.log("任务中心没读到可点的东西", page=PAGE, act="idle", tag="WARN")
    return "fail"
