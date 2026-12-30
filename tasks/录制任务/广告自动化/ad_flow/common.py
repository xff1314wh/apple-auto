# -*- coding: utf-8 -*-
"""跨页面复用的两段业务：进在线咨询、跑留资表单。

只有 landing / chat / form 三个页面会用到；页面之间互不 import，公共部分都放这里。
"""
import random
import time

import quick
import screen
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


# 会话页输入框的占位文字。百度/美团这类客服浮层底部只会写「请您输入...」，
# 封闭 WebView 里读不到可用的输入框节点，只能按这行字定位。
_INPUT_HINT = ("请您输入", "请输入", "输入消息", "说点什么", "输入内容", "聊聊",
               # 快手原生客服会话页（海之声、装修、医美这类）底部只写这一句。
               # 不收它就算页面被判成 chat，_chat_box() 也找不到输入框，话术发不出去。
               "可详细描述", "详细描述您的问题")


# 键盘上会出现的动作键名 / 数字键盘的字母标注，OCR 见到任意一个、且落在下半屏
# 就认为键盘还挂着。别用 /wda/keyboard/shown：14 Pro / 8101 这类标准 WDA 没有
# 这个接口，恒返 False，于是「点输入框没弹键盘」不补点、「重试前」也不收键盘，
# 两次的残留全叠进同一个输入框（真机留下过 Jgdddhbbnn 这种拼音串）。
_KB_MARKS = ("完成", "换行", "发送", "搜索", "done", "go", "next",
             "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz")


def _kb_open(items=None):
    """键盘是否还挂着（OCR 判定）。"""
    items = items if items is not None else collect.shot_items()
    for it in items or []:
        t = (it.text or "").strip().strip("，。！？、,.:; ")
        if it.center[1] < 520:
            continue
        if t.lower() in _KB_MARKS:
            return True
        if len(t) == 1 and t.isdigit():
            return True
    return False


def _send_btn(nodes, items, box):
    """发送键位置：source → OCR → 从输入框几何推导 → 死坐标。

    京东/淘宝这类 H5 的发送键是纯图形（蓝色 ▶），source 里没有 "发送" 这个名字，
    OCR 也读不出字，只剩死坐标 chat_return=(361,794)。可那是按快手原生客服页
    量的，14 Pro(393×852) 换算成 (342,750)，实际按钮在 (353,775)，纵向差 25pt，
    正好点在按钮上边缘外面。所以优先按几何推：它永远贴在底栏右侧、比输入框
    中心低十几点。
    """
    for n in nodes or []:
        t = ((n.get("name") or "") + " " + (n.get("value") or "")).strip()
        if t in ("发送", "发送消息", "Send"):
            return n["center"]
    it = hit(items or [], ["发送", "Send"])
    if it is not None:
        return it.center
    if box is not None:
        # 蓝色 ▶ 跟输入框里的文字是同一水平线，别再加偏移
        return (int(screen.size()[0]) - 40, int(box[1]))
    return coords.get("chat_return")


def _chat_box(nodes, items):
    """会话页输入框位置：source 节点优先 → OCR 占位文字 → 死坐标兜底。

    死坐标 chat_input=(107,826) 是按快手客服页量的；百度客服的输入框中心在
    y≈866，照它点会点在框外空白上，键盘不弹，后面 keys 全打在空气里。
    """
    box = next((n for n in nodes or []
                if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField")
                and n["center"][1] > 700), None)
    if box is not None:
        return box["center"]
    for it in items or []:
        t = it.text or ""
        if any(k in t for k in _INPUT_HINT) and it.center[1] > 700:
            return it.center
    # 输入框里已经有字：占位文字被顶掉了，OCR 只剩我们打进去的那句话。
    # 底栏最靠下的那条长文本就是输入框本身，比死坐标可靠 ——
    # 京东/淘宝 H5 的底栏比快手原生客服页高 20pt，同一套「距底多少」对不上
    cand = [it for it in items or []
            if it.center[1] > 700 and len((it.text or "").strip()) >= 4]
    if cand:
        return max(cand, key=lambda i: i.center[1]).center
    return coords.get("chat_input")


def _typed(nodes, text):
    """输入框里到底有没有这句话。"""
    for n in nodes or []:
        if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField"):
            if text[:6] and text[:6] in (n["value"] or ""):
                return True
    return False


def send_text():
    """在会话页发一句话术，成功返回 True。

    两道校验，少一道就会出「日志写已发送、页面上一条都没有」：
    ① 打完字先确认字真的进了输入框，没进就不点发送，重试一次；
    ② 点完发送再确认会话气泡里出现了这句话。

    速度：collect.nodes() 每调一次要重新拉一遍 WDA source（实测 2~10 秒），
    旧版一次发送拉了三次（判 location、判 typing、找发送键），光这一项就吃掉
    20 秒上下。现在开头拉一次，之后一律先用同一帧 OCR 判断，只有 OCR 读不到
    （封闭 WebView 没有文字渲染）才拉 source 兜底。
    """
    text = pick_text()
    typed_ok = False
    nodes = collect.nodes()          # 唯一一次无条件 source
    items = collect.shot_items()
    for attempt in range(2):
        if attempt:
            # 上一轮点过输入框、打过字，节点结构可能变了，重试时重新拉一次
            nodes = collect.nodes()
            items = collect.shot_items()
        pos = _chat_box(nodes, items)
        actions.tap(*pos)
        time.sleep(0.5)
        items = collect.shot_items()
        if not _kb_open(items):
            # H5 输入框第一次点常常只拿到焦点不弹键盘，再点一次才起
            actions.tap(*pos)
            time.sleep(0.5)
            items = collect.shot_items()
        actions.keys(text)
        time.sleep(0.35)
        items = collect.shot_items()
        # 先看 OCR：底部那一条出现了这句话就算真打进去了，省一次 source 往返
        if any(text[:6] in (it.text or "") and it.center[1] > 720 for it in items):
            typed_ok = True
            break
        # OCR 读不到（封闭 WebView）才拉 source 兜底
        if _typed(collect.nodes(), text):
            typed_ok = True
            break
        log.log("输入失败（点击 %d,%d），重试" % (int(pos[0]), int(pos[1])),
                page=PAGE, act="send", tag="WARN")
        if _kb_open(items):
            actions.tap(*coords.get("chat_kb_hide"))
            time.sleep(0.5)
    if not typed_ok:
        log.log("无法输入，取消发送", page=PAGE, act="send", tag="ERR")
        return False

    # 收键盘：键盘弹着时整页上移，发送键位置和收起后不一样
    actions.tap(*coords.get("chat_kb_hide"))
    time.sleep(0.7)
    items = collect.shot_items()
    # 发送键：OCR 认得出「发送」就直接用；否则先看已拿到的 nodes，没有再拉 source
    send_hit = hit(items, ["发送", "Send"])
    if send_hit is not None:
        spos = send_hit.center
    else:
        has_node_send = any(
            ((n.get("name") or "") + " " + (n.get("value") or "")).strip()
            in ("发送", "发送消息", "Send")
            for n in (nodes or [])
        )
        src_nodes = nodes if has_node_send else collect.nodes()
        spos = _send_btn(src_nodes, items, pos)
    log.log("点击发送 %s" % (tuple(int(v) for v in spos),), page=PAGE, act="send")
    actions.tap(*spos)
    time.sleep(0.45)

    # 读回：只看输入框那条线以上，避免把还留在框里的文字当成气泡
    for _ in range(3):
        time.sleep(0.45)
        txt = " ".join((i.text or "") for i in collect.shot_items()
                       if i.center[1] < 700)
        if text[:6] in txt:
            log.log("已发送：%s" % text, page=PAGE, act="send")
            return True
    log.log("消息未发出（会话中未出现）", page=PAGE, act="send", tag="ERR")
    return False

def open_consult(page):
    """进在线咨询：已在会话就发话术；否则找入口点开并等会话出现。

    只在 landing / chat 页面调用。表单页不要走这里（会把表单带走）。
    """
    items = page["items"]
    if in_chat(items):
        log.log("已在会话页，直接发送", page=PAGE, act="open")
        return send_text()

    cta = hit(items, LEAD_CTA)
    if cta is not None:
        log.log("点击转化入口「%s」" % cta.text, page=PAGE, act="open")
        actions.tap(*cta.center)
        time.sleep(0.9)
        after = collect.shot_items()
        if in_chat(after):
            return send_text()
        if is_lead_form(after, []):
            log.log("转化入口为留资表单", page=PAGE, act="open")
            return False

    btn = consult_cta(items)
    if btn is None:
        log.log("未找到咨询入口", page=PAGE, act="open")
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
    if in_chat(after):
        return send_text()
    log.log("点击后未进入会话", page=PAGE, act="open")
    return False


def run_form():
    """跑一遍留资表单，返回 {"ok","reason","filled"}。"""
    import ad_lead
    r = ad_lead.handle_lead()
    log.log("表单结果：%s，填写 %d 项"
            % ("已提交" if r.get("ok") else "未提交", len(r.get("filled") or [])),
            page="form", act="result",
            tag="OK" if r.get("ok") else "WARN")
    return r
def close_appstore(items, nodes=None):
    """App Store 产品页 / 系统图库：只点「完成」，点完还在就返回 False。"""
    cands = [it for it in (items or []) if (it.text or "").strip() == "完成"]
    pos = min(cands, key=lambda it: it.center[1]).center if cands else None
    if pos is None and nodes:
        pos = next((n["center"] for n in nodes
                    if n["type"] == "XCUIElementTypeButton" and "完成" in (n["name"] or "")), None)
    if pos is None:
        log.log("App Store 页未找到「完成」", page="appstore", act="close")
        return False
    actions.tap(int(pos[0]), int(pos[1]))
    log.log("点击「完成」(%d,%d)" % (int(pos[0]), int(pos[1])),
            page="appstore", act="close")
    time.sleep(0.3)
    if _looks_appstore(collect.shot_items()):
        log.log("点击「完成」后未退出", page="appstore", act="close", tag="WARN")
        return False
    return True