# -*- coding: utf-8 -*-
"""跨页面复用的两段业务：进在线咨询、跑留资表单。

只有 landing / chat / form 三个页面会用到；页面之间互不 import，公共部分都放这里。
"""
import random
import time

import quick
from ad_flow import actions, collect, log
from ad_flow import coords
from ad_page import _looks_appstore, consult_cta, hit, is_lead_form, strong_consult
from ad_vocab import _CHAT_WORDS

PAGE = "consult"

CONSULT_TEXTS = [
    "你好，这个怎么收费？", "在吗？想了解下详情", "这个现在有活动吗？", "价格大概多少呀？",
    "我想咨询一下流程", "需要提前预约吗？", "有优惠吗？怎么领", "具体位置在哪？怎么去",
    "你们几点下班？", "这个包含哪些内容？", "大概多久能办好？", "可以先了解再决定吗？",
    "有体验价吗？想先试", "现在下单有赠品吗？", "这个和别的有啥区别", "有没有更划算的方案",
    "支持分期吗？", "能开发票吗？", "效果怎么样？有案例吗", "这周还有名额吗？",
    "需要带什么材料？", "有售后保障吗？", "支持退换吗？", "我先了解下，不着急",
    "方便留个联系方式吗", "你们地址发我一下", "这个套餐包含几次？", "到店再付款可以吗？",
    "我是第一次了解，麻烦说下", "想问问具体怎么弄",
]

# 落地页「获取专属方案」这类转化 CTA：点它才进留资表单。
# 「在线咨询」进的多是咨询预约列表 / 空页，点错门就永远填不上表。
LEAD_CTA = ["获取专属方案", "获取方案", "免费获取方案", "领取专属方案",
            "获取定制方案", "免费获取定制", "获取1v1", "1v1定制",
            "获取专属报价", "免费获取报价", "立即获取方案", "获取专属"]

_USED = set()
_LAST = [""]


def pick_text():
    """挑一句没发过的话术，且不和上一句相同。"""
    pool = [t for t in CONSULT_TEXTS if t not in _USED and t != _LAST[0]]
    if not pool:
        _USED.clear()
        pool = [t for t in CONSULT_TEXTS if t != _LAST[0]] or list(CONSULT_TEXTS)
    text = random.choice(pool)
    _USED.add(text)
    _LAST[0] = text
    return text


def in_chat(items):
    """这一帧是不是咨询会话页。

    词表优先；百度系客服浮层只有「客服在线为您服务 / 请您输入 / 发送」三件套，
    OCR 常读不全，所以再用「有发送键 + 有输入或欢迎语」兜一层。
    """
    if hit(items, _CHAT_WORDS) is not None:
        return True
    txt = " ".join((i.text or "") for i in items)
    return "发送" in txt and ("输入" in txt or "解答" in txt)


def send_text():
    """在会话页发一句话术并读回确认，成功返回 True。"""
    nodes = collect.nodes()
    box = next((n for n in nodes
                if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField")
                and n["center"][1] > 700), None)
    actions.tap(*(box["center"] if box else coords.get("chat_input")))
    text = pick_text()
    actions.keys(text)
    # 把键盘收回去：键盘弹起时整页上移，发送键位置会变
    actions.tap(*coords.get("chat_kb_hide"))
    time.sleep(0.9)
    nodes = collect.nodes()
    send = next((n for n in nodes if (n["name"] or "").strip() in ("发送", "发送消息", "Send")), None)
    if send is not None:
        pos = send["center"]
    else:
        btn = hit(collect.shot_items(), ["发送", "Send"])
        pos = btn.center if btn is not None else coords.get("chat_return")
    actions.tap(*pos)
    time.sleep(0.3)
    # 发出去后输入框回到占位符；还留着话术说明没发成功
    tail = collect.nodes()
    box2 = next((n for n in tail
                 if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField")
                 and n["center"][1] > 400), None)
    if box2 is not None and text[:6] in (box2["value"] or ""):
        log.log("话术还留在输入框里，没发出去", page=PAGE, act="send")
        return False
    log.log("已发送咨询：%s" % text, page=PAGE, act="send")
    time.sleep(0.15)
    return True


def open_consult(page):
    """进在线咨询：已在会话就发话术；否则找入口点开并等会话出现。

    只在 landing / chat 页面调用。表单页不要走这里（会把表单带走）。
    """
    items = page["items"]
    if in_chat(items):
        log.log("已在咨询会话页，直接发话术", page=PAGE, act="open")
        return send_text()

    cta = hit(items, LEAD_CTA)
    if cta is not None:
        log.log("落地页转化入口「%s」，点它进下一层" % cta.text, page=PAGE, act="open")
        actions.tap(*cta.center)
        time.sleep(0.9)
        after = collect.shot_items()
        if in_chat(after):
            return send_text()
        if is_lead_form(after, []):
            log.log("转化入口开的是留资表单，交给表单页", page=PAGE, act="open")
            return False

    btn = consult_cta(items)
    if btn is None:
        log.log("没找到咨询入口，不盲点固定坐标", page=PAGE, act="open")
        return False
    actions.tap(*btn.center)
    time.sleep(1.2)
    after = collect.shot_items()
    # 首点常只展开卡片，二次点才真跳
    if not in_chat(after):
        btn2 = consult_cta(after)
        if btn2 is not None:
            actions.tap(*btn2.center)
            time.sleep(1.2)
            after = collect.shot_items()
    for i in range(2):
        if in_chat(after):
            break
        time.sleep(1.5)
        after = collect.shot_items()
        log.log("等会话出现 %d/2：%s" % (i + 1, "已进" if in_chat(after) else "还没"), page=PAGE, act="open")
    if in_chat(after):
        return send_text()
    log.log("点开后没进会话", page=PAGE, act="open")
    return False


def run_form():
    """跑一遍留资表单，返回 {"ok","reason","filled"}。"""
    import ad_lead
    r = ad_lead.handle_lead()
    log.log("表单结果 ok=%s reason=%s 填了 %d 项"
            % (r.get("ok"), r.get("reason"), len(r.get("filled") or [])),
            page="form", act="result",
            tag="OK" if r.get("ok") else "WARN")
    return r
def close_appstore(items, nodes=None):
    """App Store 产品页 / 系统图库：只点「完成」，点完还在就返回 False。"""
    cands = [it for it in (items or []) if (it.text or "").strip() == "完成"]
    pos = min(cands, key=lambda it: it.center[1]).center if cands else None
    if pos is None:
        nodes = nodes if nodes is not None else collect.nodes()
        pos = next((n["center"] for n in nodes
                    if n["type"] == "XCUIElementTypeButton" and "完成" in (n["name"] or "")), None)
    if pos is None:
        log.log("App Store 页没找到「完成」，不乱点", page="appstore", act="close")
        return False
    actions.tap(int(pos[0]), int(pos[1]))
    log.log("App Store 页：点「完成」(%d,%d)" % (int(pos[0]), int(pos[1])),
            page="appstore", act="close")
    time.sleep(0.6)
    if _looks_appstore(collect.shot_items()):
        log.log("点了「完成」页面没退掉", page="appstore", act="close", tag="WARN")
        return False
    return True