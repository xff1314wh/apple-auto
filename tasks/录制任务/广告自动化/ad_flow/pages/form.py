# -*- coding: utf-8 -*-
"""留资表单页：只判页和汇报结果，怎么填交给 forms.do_form。"""
from ad_flow import forms, log
from ad_page import is_lead_form

NAME = "form"
PAGE = NAME


def match(frame, ad):
    return is_lead_form(frame["items"], frame["nodes"])


def act(frame, ad):
    # 表单这页已经处理过（交成了 / 超时放弃了）：一律走正常收尾，
    # 让引擎用全套手段退回去。再报 fail 会累计到 n=2 触发 no_player，
    # 那条路是给「页面栈烂掉」准备的，表单页不该走。
    if ad.get("form_done"):
        log.log("表单这页已处理过，退回播放页", page=PAGE, act="done")
        return "done"
    if ad.get("form_tried"):
        log.log("表单已试过一次，不再重填", page=PAGE, act="fail", tag="WARN")
        return "fail"
    ad["form_tried"] = True
    r = forms.do_form(ad)
    if r.get("ok"):
        ad["form_done"] = True
        log.log("表单提交成功（reason=%s）" % r.get("reason"), page=PAGE, act="done", tag="OK")
        return "done"
    if r.get("reason") == "timeout":
        ad["form_done"] = True
        log.log("表单超时放弃，退回播放页", page=PAGE, act="done", tag="WARN")
        return "done"
    log.log("表单没交成（reason=%s）" % r.get("reason"), page=PAGE, act="fail", tag="WARN")
    return "fail"
