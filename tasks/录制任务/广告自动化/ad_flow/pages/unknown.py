# -*- coding: utf-8 -*-
"""兜底页：谁都不认的时候。只做一件安全的事——找「返回/关闭」点一下，
点不到就 return "fail"，让 engine 记两次失败后统一回退。

不许在这里猜页面类型、不许狂点坐标，否则又会回到以前那种"乱点把广告点没了"。
"""
import time

from ad_flow import actions, coords, log
from ad_page import hit

NAME = "unknown"
PAGE = NAME
_OUT = ["返回", "关闭", "跳过", "完成", "我知道了", "取消"]


def match(frame, ad):
    return True          # 只有 registry 走完全部 ORDER 才会轮到这里


def act(frame, ad):
    btn = hit(frame["items"], _OUT)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("兜底页点「%s」" % (btn.text or "")[:8], page=PAGE, act="back")
        time.sleep(0.3)
        return "advanced"
    if actions.tap(*coords.get("h5_back")):
        log.log("兜底页没读到按钮，点左上返回位", page=PAGE, act="back")
        time.sleep(0.3)
        return "advanced"
    log.log("兜底页无路可走，交回引擎回退", page=PAGE, act="stuck", tag="WARN")
    return "fail"
