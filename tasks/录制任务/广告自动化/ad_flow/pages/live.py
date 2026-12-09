# -*- coding: utf-8 -*-
"""直播间：只做一件事 —— 退出直播。别的流程一概不管。

「主播新人券」红包浮层不在这里处理，交给 pops 的 live_promo 规则：
它是模态层、压着整条直播，归"异常层"而不是"页面层"最合适 —— 直播间 / 播放页 /
落地页都可能弹它，挂在唯一 OCR 出口上才不用每个页面各写一遍。
engine 每步先清弹窗再认页面，所以这里看到的直播间一定已经把浮层清掉了。

点右上角偶尔会弹「忍痛离开 / 仍然离开」，同属一次性弹窗，也归 pops。
"""
import time

from ad_flow import actions, coords, log, pops
from ad_page import _ocr_live, hit

NAME = "live"
PAGE = NAME
_EXIT = ["退出直播"]
# 右上角关闭位有三个候选（不同版式差几个点），一次不行换下一个；
# 老实现写成 for 循环里第一轮就 return，后两个候选永远没机会试（真机踩过）。
_EXIT_SLOTS = ("live_exit_x", "live_exit_x_alt1", "live_exit_x_alt2")
_slot_try = [0]


def match(frame, ad):
    return _ocr_live(frame["items"]) or \
        hit(frame["items"], ["退出直播"]) is not None


def act(frame, ad):
    # 退出直播：先按文案点，读不到文案再按固定位轮着试
    btn = hit(frame["items"], _EXIT)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("点击「退出直播」%s" % (tuple(int(v) for v in btn.center),))
        time.sleep(0.5)
        return "advanced"

    key = _EXIT_SLOTS[_slot_try[0] % len(_EXIT_SLOTS)]
    _slot_try[0] += 1
    pos = coords.get(key)
    actions.tap(*pos)
    log.log("未读到「退出直播」，点击关闭位 %s(%s) 第 %d 次"
            % (key, pos, _slot_try[0]), page=PAGE, act="exit_x", tag="WARN")
    time.sleep(0.5)
    return "advanced"
