# -*- coding: utf-8 -*-
"""留资表单页：交给 ad_lead.handle_lead 填，成功才算完成。"""
from ad_flow import common, log
from ad_page import is_lead_form

NAME = "form"
PAGE = NAME


def match(frame, ad):
    return is_lead_form(frame["items"], frame["nodes"])


def act(frame, ad):
    r = common.run_form()
    if r.get("ok"):
        ad["form_done"] = True
        log.log("表单提交成功（reason=%s）" % r.get("reason"), page=PAGE, act="done", tag="OK")
        return "done"
    log.log("表单没交成（reason=%s），交回引擎重试" % r.get("reason"),
            page=PAGE, act="fail", tag="WARN")
    return "fail"
