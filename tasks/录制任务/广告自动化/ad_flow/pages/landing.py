# -*- coding: utf-8 -*-
"""广告落地页：先做转化（咨询/表单），两个都做不了才往下滑找表单，滑三次没有就认输。"""
import time

from ad_flow import actions, common, log
from ad_page import consult_cta, is_lead_landing

NAME = "landing"
PAGE = NAME
MAX_SCROLL = 3


def match(frame, ad):
    return is_lead_landing(frame["items"], frame["nodes"])


def act(frame, ad):
    if not ad["consult_done"] and consult_cta(frame["items"]) is not None:
        log.log("落地页有咨询入口，先做咨询", page=PAGE, act="consult")
        if common.open_consult(frame):
            ad["consult_done"] = True
            ad["sent"] += 1
            return "done"
        # 没进会话：可能点开的是表单，也可能没反应，都交给下一帧重新认
        return "advanced"

    if ad["scroll"] < MAX_SCROLL:
        ad["scroll"] += 1
        if actions.swipe(207, 660, 207, 420, 0.25):
            log.log("落地页：下滑查找表单 %d/%d" % (ad["scroll"], MAX_SCROLL),
                    page=PAGE, act="scroll")
            time.sleep(0.4)
            return "advanced"

    log.log("落地页未找到咨询入口和表单（已滑动 %d 次）" % ad["scroll"],
            page=PAGE, act="give_up", tag="WARN")
    return "fail"
