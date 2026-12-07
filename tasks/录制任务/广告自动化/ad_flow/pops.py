# -*- coding: utf-8 -*-
"""弹窗 / 浮层唯一入口。

一张规则表，一个 dismiss()：认出来、点一下、返回 kind。不验证、不重抓帧——
主循环下一步自然会重抓，那才是唯一可靠的“有没有关掉”的证据。

规则字段：
    kind   类型名（日志用）
    any    命中任意一个词即算
    all    必须全部命中（用于“位置”这类泛词收窄）
    buttons 按顺序找按钮文案（text 动作用）
    act    allow（允许类，取最右）/ main（弹窗底部主按钮）/ text（按按钮词）
           / coord（固定坐标）
    via    "ocr"（默认，看 items）/"source"（看 nodes 的 name+value）
"""
import re

from ad_flow import actions, coords, log

_ALLOW_DENY = ("不允许", "拒绝", "暂不", "以后", "Don't", "Never", "不允许一次")
_ALLOW_OK = ("使用App时允许", "使用App期间允许", "使用期间允许", "仅使用期间",
             "允许一次", "允许使用", "允许", "同意", "好", "确定", "Allow", "OK")

RESUME_WORDS = ("继续观看", "继续播放", "点击继续")

RULES = (
    # 挽留层优先级最高：倒计时没走完点胶囊 × 会弹「再看N秒」，
    # 这是竞态异常，漏掉就会被后面规则点成关闭，整条广告作废。
    {"kind": "resume", "any": RESUME_WORDS, "buttons": RESUME_WORDS, "act": "text"},
    # 系统定位弹窗挡整页，必须点允许；「不允许」里也含「允许」，靠 _is_allow 先排否定
    {"kind": "location", "all": ("位置",),
     "any": ("想使用", "想访问", "获取你的位置", "获取您的位置", "允许访问位置"),
     "act": "allow", "fallback": coords.get("sys_allow_location")},
    {"kind": "notify", "any": ("想给您发送通知", "想给你发送通知", "想要发送通知",
                               "想推送通知", "发送通知"),
     "act": "allow", "fallback": coords.get("sys_allow_location")},
    {"kind": "paste", "any": ("允许粘贴", "粘贴自"), "act": "allow"},
    {"kind": "quit", "any": ("确定退出", "退出直播", "确定要退出"),
     "buttons": ("确定", "退出"), "act": "text"},
    {"kind": "leave", "any": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"),
     "buttons": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"), "act": "text"},
    {"kind": "privacy", "any": ("我已阅读并同意", "阅读并同意", "同意并继续"),
     "buttons": ("同意并继续", "同意", "我知道了"), "act": "text"},
    {"kind": "welfare", "any": ("被福利砸中", "被好运砸中", "试听课程机会", "恭喜您！被福利"),
     "buttons": ("查看详情", "立即领取", "免费领取", "立即咨询", "立即预约", "马上领取"),
     "act": "main"},
    {"kind": "coin", "any": ("瓜分金币", "开心收下", "恭喜获得", "金币已到账"),
     "buttons": ("开心收下", "知道了", "立即领取"), "act": "text"},
    {"kind": "rate", "any": ("给我们评分", "请为快手评分", "喜欢快手吗", "前往 App Store 评分"),
     "buttons": ("以后再说", "暂不", "关闭"), "act": "text"},
    # 整改前后出现的两类坐标型弹窗：文案固定、按钮位置固定，没有可靠文字按钮
    {"kind": "city_switch", "any": ("是否切换",), "act": "coord",
     "point": coords.get("center_city_cancel")},
    {"kind": "detail_leave", "any": ("确定放弃", "学习机会吗", "查看课程详情"),
     "act": "coord", "point": coords.get("h5_detail_close")},
)

_TAP_GAP = 0.5


def _is_allow(text):
    """是不是「允许」类按钮；「不允许 / 拒绝 / 暂不」先排除。"""
    t = (text or "").strip()
    if not t:
        return False
    if any(d in t for d in _ALLOW_DENY):
        return False
    return any(k in t for k in _ALLOW_OK)


def _text_of(items):
    return " ".join((it.text or "") for it in items or [])


def _source_blob(nodes):
    return " ".join("%s %s" % (n.get("name") or "", n.get("value") or "") for n in nodes or [])


def _rule_match(rule, items, nodes):
    if rule["act"] == "source":
        blob = _source_blob(nodes)
    else:
        blob = _text_of(items)
    if rule.get("all") and not all(k in blob for k in rule["all"]):
        return False
    return any(k in blob for k in rule.get("any", ()))


def _button_of(rule, items):
    """按规则选按钮，返回 (x, y, 文案, 来源)；找不到 None。"""
    act = rule["act"]
    if act == "coord":
        x, y = rule["point"]
        return x, y, "固定坐标", "coord"
    if act == "allow":
        cands = [i for i in items if _is_allow(i.text)]
        if cands:
            it = max(cands, key=lambda i: i.center[0])      # iOS 的「允许」在最右
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
        if rule.get("fallback"):
            x, y = rule["fallback"]
            return x, y, "允许", "coord"
        return None
    if act == "main":
        cands = [i for i in items
                 if any(k in (i.text or "") for k in rule["buttons"])
                 and 380 <= i.center[1] <= 760]
        if not cands:
            return None
        it = max(cands, key=lambda i: i.center[1])          # 主按钮在弹窗底部
        return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    for kw in rule.get("buttons", ()):
        cands = [i for i in items
                 if kw in (i.text or "") and not any(d in (i.text or "") for d in _ALLOW_DENY)]
        if cands:
            it = min(cands, key=lambda i: len(i.text or ""))
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    return None


def detect(items, nodes=None):
    """这一帧有没有要处理的弹窗；有返回 {"kind","x","y","label","via"}。"""
    if not items and not nodes:
        return None
    for rule in RULES:
        if not _rule_match(rule, items, nodes):
            continue
        got = _button_of(rule, items)
        if not got:
            continue
        x, y, label, via = got
        return {"kind": rule["kind"], "x": x, "y": y, "label": label, "via": via}
    return None


def dismiss(items, nodes=None):
    """认一个弹窗并点掉，返回 kind；没有弹窗返回 None。"""
    hit = detect(items, nodes)
    if not hit:
        return None
    log.log("弹窗「%s」→ 点「%s」(%d,%d) via=%s"
            % (hit["kind"], (hit["label"] or "")[:10], hit["x"], hit["y"], hit["via"]),
            tag="ACT")
    actions.tap(hit["x"], hit["y"])
    actions.sleep(_TAP_GAP)
    return hit["kind"]
