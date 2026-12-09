# -*- coding: utf-8 -*-
"""留资表单的字段填写工具库。

从 广告咨询.py 原样搬出来的「能填表的那一套」：手机号/姓名生成、输入框定位与写入、
单选组识别、必选下拉、协议勾选、提交按钮定位。只读判定在 ad_page.py，
多屏填写循环在 ad_lead.py，本文件只提供可复用的小函数。

依赖方向：forms → collect / actions / ad_page / ad_vocab / coords，不 import 页面模块。
"""
import io
import random
import re
import time

import quick

try:
    from PIL import Image
except Exception:
    Image = None

from ad_flow import actions, coords, log
from ad_flow import collect
from ad_flow import pops
from ad_page import hit, is_lead_form
from ad_vocab import (
    AGREEMENT_WORDS, FIELD_NAME, FIELD_PHONE, FIELD_SKIP, FORM_SUBMIT_WORDS,
    LIST_FILTER_WORDS, ROW_TOL, SUBMIT_WORDS, _TITLE_MARKS,
)

TAP_GAP = 0.08
LEAD_SCROLL_WAIT = 0.15

# ============ 随机身份 ============
PHONE_PREFIXES = [
    "134", "135", "136", "137", "138", "139", "150", "151", "152",
    "157", "158", "159", "182", "183", "184", "187", "188",     # 移动
    "130", "131", "132", "155", "156", "185", "186",             # 联通
    "133", "153", "180", "181", "189",                           # 电信
]
_PHONE_BAD_TAIL = {
    "0000", "1111", "2222", "3333", "4444", "5555", "6666", "7777", "8888", "9999",
    "1234", "2345", "3456", "4567", "5678", "6789", "0123",
    "4321", "5432", "6543", "7654", "8765", "9876", "3210",
}
_PHONE_USED = set()
OPTION_WORDS = ["本人", "孩子", "岁", "度", "颗", "以内", "以上", "不确定", "男性", "女性", "男", "女", "是", "否"]
OPTION_PREFER = []
SURNAMES = ["王", "李", "张", "刘", "陈", "杨", "赵", "黄", "周", "吴", "徐", "孙"]
GIVEN_NAMES = ["伟", "芳", "娜", "敏", "静", "磊", "军", "洋", "勇", "艳", "杰", "涛", "明", "超", "雪", "晨"]


def gen_phone():
    """随机 11 位手机号：真实号段 + 非豹子尾 + 进程内去重。"""
    for _ in range(50):
        num = (random.choice(PHONE_PREFIXES)
               + "%04d" % random.randint(1000, 9999)
               + "%04d" % random.randint(0, 9999))
        if num[-4:] in _PHONE_BAD_TAIL or num in _PHONE_USED:
            continue
        _PHONE_USED.add(num)
        return num
    num = (random.choice(PHONE_PREFIXES)
           + "%04d" % random.randint(1000, 9999)
           + "%04d" % random.randint(1, 9998))
    _PHONE_USED.add(num)
    return num


def gen_name():
    """随机中文名。"""
    return random.choice(SURNAMES) + random.choice(GIVEN_NAMES)


# ============ 提交按钮 ============
# 短词必须全等命中，避免「不确定」含「确定」被当成提交钮
_COMMIT_EXACT = {"确定", "确认", "下一步"}
_COMMIT_SUB = ["提交", "确认提交", "立即提交", "立即获取", "获取方案", "定制方案",
               "获取1v1", "1v1定制方案", "获取报价", "获取底价", "获取名额",
               "落地方案", "获取资料", "获取优惠"]
_CTA_ACT = ("获取", "领取", "免费领", "一键", "立即获取", "立即领取", "预约", "申请")
_CTA_NOUN = ("方案", "报价", "底价", "名额", "资料", "定制")
_CTA_SKIP = ("验证码", "下载", "安装")


def _is_lead_cta(t):
    """「获取××方案」这类提交按钮（长度卡 22 字，避免命中正文长句）。"""
    t = (t or "").strip()
    if not t or len(t) > 22:
        return False
    if any(k in t for k in _CTA_SKIP):
        return False
    return any(a in t for a in _CTA_ACT) and any(n in t for n in _CTA_NOUN)


_SUBMIT_MIN_Y = 300       # 强文案命中就认，不再只认下半屏：一屏滑 250pt，
                          # 三屏就能把这个按钮顶到屏幕上方，卡 480 会一直判「本屏无提交钮」


def _commit_hit(t):
    """提交钮文案：短词全等，长词子串，或动词+名词组合。"""
    t = (t or "").strip().lower()
    if not t or len(t) > 22 or any(k in t for k in _CTA_SKIP):
        return False
    if t in _COMMIT_EXACT:
        return True
    if any(k in t.lower() for k in _COMMIT_SUB):
        return True
    return _is_lead_cta(t)


def _cta_box_width(box):
    """OCR 框宽度；真机 box 是四点坐标，两种形状都兼容，取不到返回 0。"""
    try:
        if not box:
            return 0.0
        a, b = box[0], box[2]
        if isinstance(a, (list, tuple)):
            return abs(float(b[0]) - float(a[0]))
        return abs(float(b) - float(a))
    except (TypeError, ValueError, IndexError, KeyError):
        return 0.0


def _submit_shape(w, cy):
    """提交主钮：整条宽钮，或贴底窄钮；屏中窄选项卡不算。"""
    return w >= 240 or cy >= 700


def _find_submit_node(nodes):
    """source 轨：强文案命中看下半屏；弱宽词表才要求宽钮/贴底。"""
    types = ("XCUIElementTypeButton", "XCUIElementTypeStaticText", "XCUIElementTypeOther")
    strong, weak = [], []
    for n in (nodes or []):
        if n["type"] not in types:
            continue
        t = (n.get("name") or "") + " " + (n.get("value") or "")
        if any(k in t for k in _CTA_SKIP):
            continue
        cy = n["center"][1]
        if _commit_hit(t):
            if cy >= _SUBMIT_MIN_Y:
                strong.append(n)
        elif any(k in t for k in SUBMIT_WORDS) and _submit_shape(n.get("w") or 0, cy):
            weak.append(n)
    return strong[0] if strong else (weak[0] if weak else None)


def _hit_submit(items):
    """OCR 轨同上：强文案命中看下半屏；弱宽词表才要求宽钮/贴底。"""
    strong, weak = [], []
    for it in (items or []):
        t = it.text or ""
        if any(k in t for k in _CTA_SKIP):
            continue
        cy = it.center[1]
        if _commit_hit(t):
            if cy >= _SUBMIT_MIN_Y:
                strong.append(it)
        elif any(k in t for k in SUBMIT_WORDS) and _submit_shape(
                _cta_box_width(getattr(it, "box", None)), cy):
            weak.append(it)
    return strong[0] if strong else (weak[0] if weak else None)


# ============ 验证码按钮 ============
_CODE_ACT = ("获取", "发送", "重发", "重新获取", "免费获取", "立即获取")
_CODE_NOUN = ("验证", "动态码")
_CODE_SKIP_HINTS = ("请输入", "请填写", "输入手机", "输入验证")


def _find_code_btn(items, nodes=None):
    """定位「获取验证码」类按钮，返回坐标；OCR 拆行时把同水平带动词/名词合成一个点。"""
    def usable(t):
        t = (t or "").strip()
        return bool(t) and not any(h in t for h in _CODE_SKIP_HINTS)

    for it in (items or []):
        t = it.text or ""
        if usable(t) and any(k in t for k in _CODE_ACT) and any(n in t for n in _CODE_NOUN):
            return it.center
    acts = [it for it in (items or []) if usable(it.text) and any(k in (it.text or "") for k in _CODE_ACT)]
    nouns = [it for it in (items or []) if usable(it.text) and any(n in (it.text or "") for n in _CODE_NOUN)]
    for a in acts:
        for b in nouns:
            if abs(a.center[1] - b.center[1]) <= 26:
                return ((a.center[0] + b.center[0]) / 2.0, (a.center[1] + b.center[1]) / 2.0)
    for n in (nodes or []):
        blob = ((n["name"] or "") + " " + (n["value"] or "")).strip()
        if usable(blob) and any(k in blob for k in _CODE_ACT) and any(x in blob for x in _CODE_NOUN):
            return n["center"]
    return None


# ============ 输入框 ============
_PLACEHOLDER_HINTS = ["请输入", "手机", "电话", "姓名", "名字", "称呼", "联系方式", "验证码", "城市", "地区"]


def _is_placeholder_text(t):
    return any(k in (t or "") for k in _PLACEHOLDER_HINTS)


def _field_hint(n, nodes):
    """输入框的占位 / 标签提示词：优先自身属性，其次同行旁挂占位文字。"""
    h = (n["placeholder"] + n["name"] + n["value"]).strip()
    if h:
        return h.lower()
    sib = next((s["name"] or s["value"] for s in nodes
                if s["type"] == "XCUIElementTypeStaticText"
                and abs(s["y"] - n["y"]) < 12 and _is_placeholder_text(s["name"] or s["value"])), "")
    return sib.lower()


def _field_eid(placeholder):
    """按占位词用 xpath 定位 TextField；依次试 placeholderValue/value/name/label。"""
    if not placeholder:
        return None
    for attr in ("placeholderValue", "value", "name", "label"):
        eid = actions.find_xpath('//XCUIElementTypeTextField[@%s="%s"]' % (attr, placeholder))
        if eid:
            return eid
    return None


_KB_OPENED = False


def _kb_done_button(nodes):
    """键盘工具条上的「完成 / Done」（y>380，避免命中页面自己的完成键）。"""
    for n in nodes or []:
        if n.get("type") != "XCUIElementTypeButton":
            continue
        t = ((n.get("name") or "") + " " + (n.get("value") or "")).replace(" ", "")
        if t in ("完成", "Done", "收起", "收起键盘") and n["center"][1] > 380:
            return n
    return None


def _hide_keyboard(settle=1.0):
    """本轮弹过键盘才收；点键盘自带「完成」，没有就点空白。

    settle 至少要 1 秒：键盘收起是个 250ms 的动画，点完立刻去点下一步，
    这一步会落在还没落下的键盘上，等于白点（真机踩过：收完马上点选项，
    实际点到了键盘上，选项一个都没选中，键盘也还挂着）。
    """
    global _KB_OPENED
    if not _KB_OPENED:
        return True
    _KB_OPENED = False
    btn = _kb_done_button(collect.nodes())
    if btn is None:
        log.log("没找到键盘上的「完成」，点顶部导航栏收键盘 %s" % (_KB_HIDE_PT,),
                page="form", act="hide_kb")
        actions.tap(*_KB_HIDE_PT)
        time.sleep(0.4)
        if keyboard_open():
            actions.tap(*_KB_HIDE_PT)
            time.sleep(0.4)
        return True
    actions.tap(*[int(v) for v in btn["center"]])
    log.log("键盘已收起（点「完成」%d,%d）" % (int(btn["center"][0]), int(btn["center"][1])),
            page="form", act="hide_kb")
    time.sleep(settle)
    return True


def _fill_field(n, text, eid=None):
    """聚焦并写入一个输入框：标准 clear → 真实键盘输入；拿不到句柄才按坐标点。"""
    global _KB_OPENED
    _KB_OPENED = True
    target = _field_eid(n["placeholder"] or n["value"]) or eid
    if target:
        return actions.fill_element(target, text)
    actions.tap(*n["center"])
    actions.keys(text)
    return True


# ============ 单选组 ============
_NOISE_WORDS = ("km", "公里", "￥", "¥", "预约", "收藏", "导航", "电话", "评分",
                "★", "已售", "人均", "营业", "评价", "推荐", "详情", "抢购")


def _not_option_label(t):
    """商户卡片 / 价格 / 距离这类同排等宽文字不是选项。"""
    tl = (t or "").lower()
    if any(w in tl for w in _NOISE_WORDS):
        return True
    return bool(re.match(r"^[\d.,%]+$", t or ""))


_FORM_TITLE_WORDS = ("年龄", "预算", "时间", "数量", "性别", "意向", "城市", "方案",
                     "收入", "职业", "学历", "程度", "面积", "车型", "品牌", "门店",
                     "姓名", "人数", "区域", "部位", "症状")


def _under_form_title(y, items):
    """这一行选项正上方 22~115pt 有没有表单标题，避免把页头/商户卡片当选项组。"""
    for it in items:
        t = (it.text or "").strip()
        dy = y - it.center[1]
        if not (22 <= dy <= 115):
            continue
        if t.startswith("*") or any(w in t for w in _FORM_TITLE_WORDS):
            return True
    return False


def _ocr_option_rows(items):
    """从 OCR 里按「同一行几个等宽短文本」聚出单选组（不依赖 source）。"""
    cands = []
    for it in items:
        t = (it.text or "").strip()
        if not t or len(t) > 12:
            continue
        if any(k in t for k in ("收起", "展开", "请选择", "验证码")):
            continue
        if _not_option_label(t):
            continue
        if not it.box or len(it.box) < 4:
            continue
        xs = [p[0] for p in it.box]
        ys = [p[1] for p in it.box]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if not (26 <= w <= 170) or h < 12:
            continue
        cands.append({"label": t, "center": (int(it.center[0]), int(it.center[1])),
                      "w": w, "l": min(xs), "r": max(xs)})
    if not cands:
        return []
    cands.sort(key=lambda c: (c["center"][1], c["center"][0]))
    rows, cur = [], [cands[0]]
    for c in cands[1:]:
        if c["center"][1] - cur[0]["center"][1] > 12:
            rows.append(cur)
            cur = [c]
        else:
            cur.append(c)
    rows.append(cur)

    out = []
    for row in rows:
        row.sort(key=lambda c: c["l"])
        if len(row) < 2:
            continue
        ws = [c["w"] for c in row]
        if max(ws) - min(ws) > 40:
            continue
        gaps = [row[i + 1]["l"] - row[i]["r"] for i in range(len(row) - 1)]
        if any(g < 6 or g > 200 for g in gaps):
            continue
        if max(gaps) - min(gaps) > 16:
            continue
        out.append(row)
    return out


_OPTION_TITLE_WORDS = ["您", "意向", "目前", "请选择", "选择", "城市", "地区", "度数", "年龄"]


def _is_option_text(t):
    t = (t or "").strip()
    if not t or len(t) > 12:
        return False
    if any(k in t for k in _OPTION_TITLE_WORDS):
        return False
    return any(w in t for w in OPTION_WORDS)


FIELD_TITLE_WORDS = tuple(FIELD_PHONE + FIELD_NAME + FIELD_SKIP
                          + ["度数", "年龄", "性别", "意向", "预算", "方案"])
_TITLE_QUESTION_WORDS = ["请问", "是否", "还是", "吗", "？", "?", "请选择", "选填"]


def _is_title_text(t):
    """字段标题判定：疑问式长标题优先当标题，其次按字段词。"""
    t = (t or "").strip()
    if not t or len(t) > 20:
        return False
    if any(k in t for k in _TITLE_QUESTION_WORDS):
        return True
    if _is_option_text(t):
        return False
    return any(w in t for w in FIELD_TITLE_WORDS)


def _card_of(nodes, s):
    """找包住这段文字的卡片容器，点它比点文字更稳。"""
    best = None
    for n in nodes:
        if n["type"] != "XCUIElementTypeOther":
            continue
        w, h = (n.get("w") or 0), (n.get("h") or 0)
        if not (55 <= w <= 260 and 26 <= h <= 64):
            continue
        cx, cy = s["center"]
        if n["x"] <= cx <= n["x"] + w and n["y"] <= cy <= n["y"] + h:
            if best is None or (w * h) < ((best.get("w") or 0) * (best.get("h") or 0)):
                best = n
    return best


def _geom_option_rows(nodes):
    """按几何形状找「一行几个等大卡片」的单选组，完全不看文案。"""
    cands = []
    for n in nodes:
        if n["type"] not in ("XCUIElementTypeStaticText", "XCUIElementTypeButton"):
            continue
        t = (n.get("name") or "").strip()
        if not t or len(t) > 14 or "收起" in t or "展开" in t:
            continue
        if _not_option_label(t):
            continue
        card = _card_of(nodes, n) or n
        w, h = (card.get("w") or 0), (card.get("h") or 0)
        if h < 14 or not (1.05 <= w / float(h) <= 5.5):
            continue
        cands.append({"label": t,
                      "center": (int(card["center"][0]), int(card["center"][1])),
                      "w": w, "h": h})
    if not cands:
        return []
    cands.sort(key=lambda c: (c["center"][1], c["center"][0]))
    rows, cur = [], [cands[0]]
    for c in cands[1:]:
        if c["center"][1] - cur[0]["center"][1] > 16:
            rows.append(cur)
            cur = [c]
        else:
            cur.append(c)
    rows.append(cur)
    out = []
    for row in rows:
        if len(row) < 2:
            continue
        ws = [c["w"] for c in row]
        if max(ws) - min(ws) > 36:
            continue
        out.append(sorted(row, key=lambda c: c["center"][0]))
    return out


def _field_blocks(nodes):
    """按纵向把 source 节点切成字段块：标题下方最近的输入框/选项归属该标题。"""
    titles = [n for n in nodes
              if n["type"] == "XCUIElementTypeStaticText" and _is_title_text(n["name"])]
    titles.sort(key=lambda n: n["center"][1])
    blocks = [{"title": t["name"], "y": t["center"][1], "fields": [], "options": []}
              for t in titles]

    def owner(y):
        cur = None
        best = 101
        for b in blocks:
            if b["y"] <= y + 10 and y - b["y"] <= 100 and y - b["y"] < best:
                cur, best = b, y - b["y"]
        return cur

    for n in nodes:
        if n["type"] == "XCUIElementTypeTextField":
            b = owner(n["center"][1])
            if b:
                b["fields"].append(n)
        elif n["type"] == "XCUIElementTypeStaticText" and _is_option_text(n["name"]):
            b = owner(n["center"][1])
            if b:
                card = _card_of(nodes, n)
                if card is not None:
                    card = dict(card)
                    card["label"] = (n.get("name") or "").strip()
                    b["options"].append(card)
                else:
                    b["options"].append(n)
    return blocks


def _classify_field(hint):
    """输入框语义：phone / name / skip / text。"""
    h = (hint or "").lower()
    if any(k in h for k in FIELD_PHONE):
        return "phone"
    if any(k in h for k in FIELD_NAME):
        return "name"
    if any(k in h for k in FIELD_SKIP):
        return "skip"
    return "text"


def _already_filled(n):
    """输入框已有真实值（非占位、非脱敏）视为已填。"""
    v = (n["value"] or "").strip()
    if not v or "*" in v:
        return False
    return not any(k in v for k in ("请输入", "请选择", "请填写", "请完善"))


def _write_textfield(f, fkind, eid, filled_fields, filled_kinds):
    """填一个输入框并登记去重集合。"""
    text = gen_phone() if fkind == "phone" else gen_name()
    _fill_field(f, text, eid)
    filled_fields.add(f["center"])
    filled_kinds.add(fkind)


def _agree_dot(nodes, agree):
    """协议文字左侧那个勾选控件（同排、在左侧、≤40）。"""
    cands = [x for x in nodes
             if abs(x["y"] - agree["y"]) < 16
             and x["x"] + x["w"] <= agree["x"] + 8
             and 0 < x["w"] <= 40 and 0 < x["h"] <= 40]
    if not cands:
        return None
    return max(cands, key=lambda x: x["x"])


def _dot_checked(n):
    """勾选态：value 为 1/true/... 视为已勾选。"""
    return (n.get("value") or "").strip().lower() in (
        "1", "true", "yes", "on", "checked", "已选中", "已勾选")


def _masked_phone(nodes):
    """页面上还有脱敏电话框（192****4229），这种历史值不能用来留资。"""
    return any(n["type"] == "XCUIElementTypeTextField"
               and _classify_field(n["placeholder"]) == "phone"
               and "*" in (n["value"] or "") for n in nodes)


def _force_phone(fields):
    """把脱敏电话框清空重填并读回校验。"""
    for f in fields:
        if _classify_field(f["placeholder"]) != "phone":
            continue
        _fill_field(f, gen_phone(), _field_eid(f["placeholder"]))
        time.sleep(0.4)
        nodes = collect.nodes()
        if _masked_phone(nodes):
            continue
        for x in nodes:
            if (x["type"] == "XCUIElementTypeTextField"
                    and _classify_field(x["placeholder"]) == "phone"):
                v = (x["value"] or "").strip()
                if v.isdigit() and len(v) == 11:
                    log.log("电话已重填成完整号 %s****%s" % (v[:3], v[-4:]),
                            page="form", act="force_phone")
                    return True
    return False


# ============ 必选下拉 ============
_SELECT_HINTS = ("请选择", "请选", "选择地区", "选择门店", "选择城市", "选择车型", "选择日期")


def _select_row(nodes):
    """找一行「请选择xxx」的必选项，返回可点的整行坐标。"""
    txt = next((n for n in nodes
                if n["type"] == "XCUIElementTypeStaticText"
                and any(k in (n["name"] or "") for k in _SELECT_HINTS)
                and "请阅读" not in (n["name"] or "")), None)
    if txt is None:
        return None
    row = next((n for n in nodes if n["type"] == "XCUIElementTypeOther"
                and abs(n["center"][1] - txt["center"][1]) <= 4
                and n["w"] > 300 and 30 <= n["h"] <= 70), None)
    return (row or txt)["center"]


def _grant_location(nodes):
    """H5 定位授权浮层：点同意（授权后门店按位置自动带出）。"""
    if not any(("位置信息" in (n["name"] or "")) or ("地理位置" in (n["name"] or ""))
               or ("定位" in (n["name"] or "")) for n in nodes):
        return False
    from ad_flow.pops import _is_allow
    agree = next((n for n in nodes
                  if n["type"] in ("XCUIElementTypeButton", "XCUIElementTypeStaticText")
                  and (_is_allow(n["name"]) or _is_allow(n["value"]))), None)
    if agree is None:
        return False
    log.log("定位授权浮层：点允许／同意", page="form", act="grant_location")
    actions.tap(*agree["center"])
    time.sleep(0.5)
    return True


_LIST_TITLES = ("城市", "省份", "门店", "地区", "车型", "日期")
_PANEL_EXCLUDE = (
    "请选择", "选择", "城市", "省份", "门店", "地区", "车型", "日期",
    "姓名", "电话", "手机", "车系", "车款", "同意", "咨询", "限时",
    "协议", "声明", "查看", "授权", "首付", "利息", "礼遇", "金融",
    "列表", "款", "EV", "DM-i",
)
_RANDOM_LEVELS = 2
_REGION_MARKS = ("省", "市", "自治区", "特别行政区", "州", "盟", "旗")


def _panel_options(items, used):
    """从 OCR 项里筛出下拉面板候选选项。"""
    out = []
    for it in items:
        t = (it.text or "").strip()
        if not t or len(t) > 30:
            continue
        if it.center[1] < 300:
            continue
        if re.fullmatch(r"\d{7,}", t):
            continue
        if any(k in t for k in _PANEL_EXCLUDE):
            continue
        if tuple(int(v) for v in it.center) in used:
            continue
        out.append(it)
    return out


def _pick_panel_option(items, used, prefer=None, rnd=False):
    """字段匹配优先；配不上取最上最左第一项（rnd=True 时省市列表随机）。"""
    opts = _panel_options(items, used)
    if not opts:
        return None
    if prefer:
        hit_it = next((o for o in opts if any(w in (o.text or "") for w in prefer)), None)
        if hit_it is not None:
            return hit_it
    if rnd and len(opts) > 1:
        if sum(1 for o in opts if any(k in (o.text or "") for k in _REGION_MARKS)) * 2 >= len(opts):
            return random.choice(opts)
    return min(opts, key=lambda o: (o.center[1], o.center[0]))


def _panel_open(items):
    """下拉面板是否还开着：顶部标题 / 面包屑行仍在（y 415~490）。"""
    for it in items:
        t = it.text or ""
        if 415 <= it.center[1] <= 490 and (any(k in t for k in _LIST_TITLES) or "/" in t):
            return True
    return False


def _sig(nodes):
    return {(n["type"], n["name"], n["center"]) for n in nodes}


def _new_first(nodes, base):
    """点开下拉后新出现的第一项（y 最小，同 y 取最左）。"""
    fresh = [n for n in nodes
             if n["type"] == "XCUIElementTypeStaticText" and n["name"]
             and n["name"].strip() not in _LIST_TITLES
             and (n["type"], n["name"], n["center"]) not in base
             and 24 <= n["h"] <= 64 and n["center"][1] > 300]
    if not fresh:
        return None
    return min(fresh, key=lambda n: (n["center"][1], n["center"][0]))


def pick_select_first(max_levels=4, prefer=None):
    """点开「请选择xxx」逐级选：OCR 优先，source 兜底，最多 max_levels 级。"""
    nodes = collect.nodes()
    pos = _select_row(nodes)
    if pos is None:
        row = hit(collect.shot_items(), list(_SELECT_HINTS))
        if row is None:
            return False
        pos = row.center
    log.log("必选下拉：点开 %s" % (tuple(int(v) for v in pos),), page="form", act="select")
    actions.tap(*pos)
    time.sleep(0.5)

    used = set()
    base = _sig(collect.nodes())
    for lv in range(max_levels):
        used.clear()
        nodes = collect.nodes()
        if lv == 0:
            for _ in range(6):
                if _grant_location(nodes):
                    time.sleep(0.5)
                    nodes = collect.nodes()
                    if _select_row(nodes) is None:
                        return True
                    pos = _select_row(nodes)
                    if pos is not None:
                        actions.tap(*pos)
                        time.sleep(0.5)
                    nodes = collect.nodes()
                    break
                time.sleep(0.2)
                nodes = collect.nodes()

        items = collect.shot_items()
        if lv > 0 and not _panel_open(items):
            break
        opt = _pick_panel_option(items, used, prefer, rnd=(lv < _RANDOM_LEVELS))
        if opt is not None:
            log.log("下拉第 %d 级选「%s」%s" % (lv + 1, opt.text, tuple(int(v) for v in opt.center)),
                    page="form", act="select")
            used.add(tuple(int(v) for v in opt.center))
            actions.tap(*[int(v) for v in opt.center])
            time.sleep(0.5)
        else:
            first = _new_first(nodes, base)
            if first is None:
                break
            log.log("下拉第 %d 级选「%s」(source 兜底)" % (lv + 1, first["name"]),
                    page="form", act="select")
            used.add(tuple(int(v) for v in first["center"]))
            actions.tap(*first["center"])
            time.sleep(0.5)
        base = _sig(nodes)
        nodes = collect.nodes()
    return True


# ==================== 填表单流程 ====================
# 一页 H5 留资表单按四层走：source 结构 → 词表归类 → 随机执行 → OCR 校验。
# 不用 XCUIElementTypeTextField：WKWebView 里的表单根本不暴露这个类型。

_SCR_X = (8, 406)                  # 屏内可用横向区间
_SCR_Y = (100, 880)                # 屏内可用纵向区间（上面是标题栏，861 往下才是 TabBar）
_CARD_W = (100, 210)               # 选项卡片的宽
_CARD_H = (30, 62)                 # 选项卡片的高
_INPUT_DY = 44                     # 没找到同行空白时，输入区取标题下方这么多

_FIELD_WORDS = {
    "phone": ("手机", "电话", "联系方式", "联系电话", "号码"),
    "name": ("姓名", "名字", "称呼", "联系人"),
    "city": ("城市", "地区", "区域", "所在地", "门店"),
    "degree": ("度数", "近视", "视力"),
    "age": ("年龄", "岁"),
    "skip": ("验证码", "短信", "公司名", "邮箱", "详细地址", "车牌"),
}


def _st(n):
    """这一节点是文本节点。"""
    return n["type"] == "XCUIElementTypeStaticText"


def _txt(n):
    return ((n.get("name") or "") or (n.get("value") or "")).strip()


def _in_screen(n):
    x, y = n["center"]
    return _SCR_X[0] <= x <= _SCR_X[1] and _SCR_Y[0] <= y <= _SCR_Y[1]


def field_kind(title):
    """字段语义：phone / name / city / degree / age / skip / text。

    这里不直接用 _classify_field：旧词表把「城市 / 门店」算 skip（当年的意思是
    交给下拉去点），但这套流程里城市本身就是一行选项，跟 skip 不是一回事。
    """
    t = title or ""
    for kind in ("phone", "name", "city", "degree", "age"):
        if any(w in t for w in _FIELD_WORDS[kind]):
            return kind
    if any(w in t for w in _FIELD_WORDS["skip"]):
        return "skip"
    return "text"


def _scroll_container(nodes):
    """页面内容容器：比屏还高的那个 Other，用来判断这页能不能滚。"""
    big = [n for n in nodes
           if n["type"] == "XCUIElementTypeOther" and (n.get("h") or 0) > 900]
    if not big:
        return None
    return max(big, key=lambda n: (n.get("w") or 0) * (n.get("h") or 0))


_CITY_WORDS = ("城市", "地区", "区县", "所在地", "区域", "门店")


def _scan_fields(nodes, card_rects=None):
    """字段标题：屏内短文本行；左侧同行独立 '*' 记为必填。不靠标题词表枚举。"""
    stars = [n for n in nodes if _st(n) and _txt(n) == "*" and _in_screen(n)]
    card_rects = card_rects or []
    out = []
    for n in nodes:
        if not _st(n) or not _in_screen(n):
            continue
        cx, cy = n["center"]
        if any(rc[0] <= cx <= rc[0] + rc[2] and rc[1] <= cy <= rc[1] + rc[3]
               for rc in card_rects):
            continue                              # 选项卡内的文字，不是标题
        t = _txt(n)
        if not t or len(t) > 20 or t == "*":
            continue
        if _not_option_label(t):
            continue
        w, h = n.get("w") or 0, n.get("h") or 0
        if _CARD_W[0] <= w <= _CARD_W[1] and _CARD_H[0] <= h <= _CARD_H[1]:
            continue                              # 卡片尺寸是选项，不是标题
        req = any(abs(x["center"][1] - n["center"][1]) <= 12
                  and x["center"][0] < n["center"][0] for x in stars)
        same = sorted([x for x in nodes
                       if _st(x) and x is not n
                       and abs(x["center"][1] - n["center"][1]) <= 12
                       and x["center"][0] > n["center"][0] + 10],
                      key=lambda x: x["center"][0])
        value = _txt(same[0]) if same else ""
        kind = "city" if any(w in t for w in _CITY_WORDS) else "text"
        out.append({
            "title": t.lstrip("*").strip(),
            "y": n["center"][1],
            "x": n["center"][0],
            "value": value, "kind": kind, "required": req,
            "center": n["center"],
        })
    out.sort(key=lambda f: f["y"])
    merged = []
    for f in out:                                  # 同一行只留最左那条当标题
        if merged and abs(f["y"] - merged[-1]["y"]) <= 12:
            continue
        merged.append(f)
    return merged


def _label_in(nodes, card):
    """卡片矩形里那条最短的文字就是选项文案。"""
    best = None
    for n in nodes:
        if not _st(n) or not _txt(n):
            continue
        x, y = n["center"]
        if (card["left"] <= x <= card["left"] + card["w"]
                and card["top"] <= y <= card["top"] + card["h"]):
            if best is None or len(_txt(n)) < len(_txt(best)):
                best = n
    return _txt(best) if best else ""


def _collect_cards(nodes):
    """所有可选卡片（Other 容器或短 StaticText），扁平返回，不按同行聚组。"""
    cards = []
    for n in nodes:
        if n["type"] == "XCUIElementTypeOther":
            w, h = n.get("w") or 0, n.get("h") or 0
            if not (_CARD_W[0] <= w <= _CARD_W[1] and _CARD_H[0] <= h <= _CARD_H[1]):
                continue
            label = _label_in(nodes, {"left": n["x"], "top": n["y"], "w": w, "h": h})
            if not label or len(label) > 14 or _not_option_label(label):
                continue
            cards.append({"label": label, "center": n["center"], "w": w, "h": h,
                          "y": n["center"][1], "x": n["center"][0]})
        elif n["type"] == "XCUIElementTypeStaticText":
            t = _txt(n)
            if not t or len(t) > 12 or _not_option_label(t):
                continue
            w, h = n.get("w") or 0, n.get("h") or 0
            if h < _CARD_H[0] or not (_CARD_W[0] <= w <= _CARD_W[1]):
                continue
            cards.append({"label": t, "center": n["center"], "w": w, "h": h,
                          "y": n["center"][1], "x": n["center"][0]})
    return cards


def _bind(fields, cards):
    """卡片按纵向区间挂到上方最近标题；折行卡片同属一块，不要求同行。"""
    fields.sort(key=lambda f: f["y"])
    for c in cards:
        owner = None
        for f in fields:
            if f["y"] <= c["y"] <= f["y"] + 150:
                owner = f                       # 升序遍历，最后一个满足即最近上方标题
        if owner is not None:
            owner.setdefault("group", []).append(c)
    for f in fields:
        if f.get("group"):
            f["group"].sort(key=lambda c: c["x"])


_INPUT_OCR_WORDS = ("请输入", "请填写", "输入手机", "输入姓名", "输入您的")


def _scan_ocr_fields(items, fields):
    """OCR 补输入框：WKWebView 的表单在 source 里连节点都没有，只有占位文字读得到。"""
    out = []
    for it in items or []:
        t = (it.text or "").strip()
        if not t or len(t) > 20:
            continue
        if not any(w in t for w in _INPUT_OCR_WORDS):
            continue
        kind = field_kind(t)
        if kind == "skip":
            continue
        if any(abs(f["y"] - it.center[1]) <= 10 and abs(f["x"] - it.center[0]) <= 40
               for f in fields):
            continue                                   # source 已经认出这条
        out.append({"title": t, "y": int(it.center[1]), "x": int(it.center[0]),
                    "value": "", "kind": kind, "required": False,
                    "center": it.center, "point": (207, int(it.center[1])),
                    "from_ocr": True})
    return out


def _scan_textfields(nodes):
    """source 里直接暴露的输入框（WKWebView 偶尔会给 TextField 节点）。"""
    out = []
    for n in nodes:
        if n["type"] != "XCUIElementTypeTextField":
            continue
        ph = (n.get("placeholder") or n.get("value") or "").strip()
        if not ph:
            continue
        kind = field_kind(ph)
        if kind not in ("phone", "name"):
            continue
        raw_val = n.get("value") or ""
        real_val = "" if _is_placeholder_text(raw_val) else raw_val
        out.append({
            "title": ph, "y": n["center"][1], "x": n["center"][0],
            "value": real_val, "kind": kind,
            "required": False, "center": n["center"], "node": n,
        })
    return out


def _kept_field(f):
    """留控件挂载证据的标题；纯宣传语 / tab 不挂到任何块就丢掉。"""
    if f.get("group"):
        return True
    if f["kind"] in ("phone", "name"):
        return True
    if f["kind"] == "city" and f.get("value"):
        return True
    return bool(f.get("node") or f.get("point"))


def scan(nodes=None, items=None):
    """一帧的结论：字段清单 / 卡片 / 滚动容器。后面所有动作只认这清单。"""
    nodes = nodes if nodes is not None else collect.nodes()
    cards = _collect_cards(nodes)
    rects = [(c["x"], c["y"], c["w"], c["h"]) for c in cards]
    fields = _scan_fields(nodes, rects)
    _bind(fields, cards)
    fields.extend(_scan_textfields(nodes))
    fields.extend(_scan_ocr_fields(items, fields))
    fields = [f for f in fields if _kept_field(f)]
    return {"fields": fields, "groups": cards,
            "scroll": _scroll_container(nodes), "nodes": nodes,
            "loaded": bool(nodes)}


def _input_point(field):
    """输入区落点：source 节点中心优先，其次 OCR 占位行，再否则标题下方。"""
    if field.get("node"):
        return field["node"]["center"]
    if field.get("point"):
        return field["point"]
    nodes = field.get("_nodes") or []
    y = field["y"]
    side = [n for n in nodes
            if _st(n) and abs(n["center"][1] - y) <= 12
            and n["center"][0] > field["x"] + 40
            and not _txt(n)]
    if side:
        return side[0]["center"]
    return (207, int(y + _INPUT_DY))


_KB_DONE_WORDS = ("完成", "done", "收起", "收起键盘")
# 收键盘兜底点：H5 顶部导航栏中间（标题文字）。导航栏除了左返回/右分享没有点击区，
# 点这里一定让输入框失焦、把键盘收掉。
# 原来兜底用的是聊天页的 chat_kb_hide=(207,300)，在表单页那是正文/选项区，
# 8101 上就点到了控件上，键盘不但没收起，还多触发了一次页面行为。
_KB_HIDE_PT = (207, 96)


# 键盘上会出现的动作键名，OCR 见到任意一个、且落在屏幕下半，就认为键盘还挂
# 数字键盘每个键下面都印着 ABC/DEF…，一并当键盘特征：
# 某些 App 的工具条把「完成」改成图标，只靠动作键名会认不出来
_KB_MARKS = ("完成", "换行", "发送", "搜索", "done", "go", "next",
             "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz")


def keyboard_open():
    """键盘是否还挂着：靠 OCR 判断，不用 /wda/keyboard/shown。

    8101 那台标准 WDA 没有这个接口，keyboard_shown() 恒为 False。
    后果是收键盘后永远记「已收起」，而键盘实际占着 592~896：
    提交钮被盖住 → 每帧「本屏无提交钮」，滑动起点也压在键盘上。
    """
    for it in collect.shot_items() or []:
        t = (it.text or "").strip().strip("，。！？、,.:; ")
        if it.center[1] < 520:
            continue
        if t.lower() in _KB_MARKS:
            return True
        if len(t) == 1 and t.isdigit():        # 数字键盘的 0-9
            return True
    return False


def _kb_done():
    """键盘工具条「完成/Done/收起」，返回 {"center": (...)}。

    OCR 优先：WKWebView 的 accessory bar 在 source 里常常整条 toolbar 一个节点，
    rect 宽 414、center 落在屏幕正中 (207,592)，照着点等于点空白 ——
    点完输入框光标还在、键盘照旧（真机截图实测「完成」在 387,592）。
    OCR 读到的 center 是文字真实位置，所以先用它。
    """
    for it in collect.shot_items() or []:
        t = (it.text or "").strip().strip("，。！？、,.:; ")
        if t.lower() in _KB_DONE_WORDS and it.center[1] > 380:
            return {"center": it.center, "text": it.text}
    for n in collect.nodes() or []:
        if n.get("type") != "XCUIElementTypeButton":
            continue
        t = ((n.get("name") or "") + " " + (n.get("value") or "")).replace(" ", "")
        if not (t.lower() in _KB_DONE_WORDS and n["center"][1] > 380):
            continue
        # 宽的就是整条工具条：按钮贴右端，别点中心
        if float(n.get("w") or 0) > 200:
            return {"center": (int(float(n["x"]) + float(n["w"]) - 40),
                               int(n["center"][1])), "text": t}
        return n
    return None


def _center_of(obj):
    return obj["center"] if isinstance(obj, dict) else obj.center


def close_keyboard():
    """收键盘：先点掉压在上面的弹窗，再点「完成」，最后才兜底点空白。

    手机号打完后 H5 常在这一刻补一句授权/提示框（系统 alert）：
    它盖住键盘工具条，不先点掉，「完成」就永远点在弹窗上，键盘一动不动。
    系统 alert 不在 App 的 source 树里，只有 OCR 看得见，所以必须走 pops。
    """
    kind = pops.dismiss(collect.shot_items())
    if kind:
        log.log("收键盘前先点掉弹窗：%s" % kind, page="form", act="pop")
        time.sleep(0.5)
    btn = _kb_done()
    if btn is not None:
        c = _center_of(btn)
        actions.tap(*c)
        log.log("点键盘「完成」收键盘 %s" % (tuple(int(v) for v in c),),
                page="form", act="hide_kb")
    else:
        actions.tap(*_KB_HIDE_PT)
        log.log("没找到键盘「完成」，点顶部导航栏收键盘 %s" % (_KB_HIDE_PT,),
                page="form", act="hide_kb")
    time.sleep(1.0)
    for _ in range(2):                    # OCR 验，别信 /wda/keyboard/shown
        if not keyboard_open():
            break
        actions.tap(*_KB_HIDE_PT)
        time.sleep(1.0)
    # 不能用 actions.keyboard_shown()：标准 WDA 没有 /wda/keyboard/shown，
    # 它恒返 False，日志写着「已收起」而键盘还占着下半屏
    ok = not keyboard_open()
    log.log("键盘已收起" if ok else "键盘收不起来", page="form", act="hide_kb",
            tag="OK" if ok else "WARN")
    return ok


def _norm(t):
    """去空白归一化：同一卡片两轨扫到「13-18岁」/「13-18 岁」算同一个。"""
    return re.sub(r"\s+", "", t or "")


def fill_text(field, text):
    """聚焦 → 清空 → 输入一次。有句柄走标准 clear，没有才坐标落点 + 少量退格。"""
    ph = ""
    if field.get("node"):
        ph = field["node"].get("placeholder") or field["node"].get("value") or ""
    eid = _field_eid(ph)
    if eid:
        actions.fill_element(eid, text)
        time.sleep(0.3)
        return True
    pt = _input_point(field)
    actions.tap(*pt)
    time.sleep(0.5)
    actions.keys(text)
    time.sleep(0.3)
    return True


_AGREED = set()                   # 已点过的协议勾选框坐标（Image 没有 value，判不出勾选态）


def _dot_yellow(box):
    """协议圆点是否已勾：黄=已勾，白/灰=未勾。

    source 的 Image 没有 checked 属性，只能裁圆点判色。圆点中心常压着对勾/深色
    压暗点，只裁中心会落空；改成圆内五点采样，多数偏黄才算已勾。
    """
    if Image is None:
        return False
    data, err = quick.shot_bytes()
    if err or not data:
        return False
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        sc = im.width / 414.0
        x0, y0, w, h = box["x"], box["y"], box["w"], box["h"]
        cx, cy = x0 + w / 2.0, y0 + h / 2.0
        pts = [(cx, cy),
               (x0 + w * 0.25, cy), (x0 + w * 0.75, cy),
               (cx, y0 + h * 0.25), (cx, y0 + h * 0.75)]
        yellow = 0
        for px, py in pts:
            r, g, b = im.getpixel((int(px * sc), int(py * sc)))
            if r > 200 and g > 170 and b < 120:
                yellow += 1
        return yellow >= 2
    except Exception:
        return False


def _agree(nodes):
    """勾隐私协议：已勾（黄点）就不再点，点第二次等于取消。

    H5 的勾选控件是 Image，name/value 全空、source 也没 checked 属性，
    只能靠圆点中心颜色判态；判不出颜色时才退到坐标去重点保护。
    """
    agree = next((n for n in nodes
                  if _st(n) and any(k in _txt(n) for k in AGREEMENT_WORDS)), None)
    if agree is None:
        return False
    box = _agree_dot(nodes, agree)
    if box is not None and (_dot_checked(box) or _dot_yellow(box)):
        return True
    key = (int(box["center"][0]), int(box["center"][1])) if box else \
        (max(24, int(agree["x"] - 12)), int(agree["center"][1]))
    if key in _AGREED:
        return True
    _AGREED.add(key)
    actions.tap(*key)
    log.log("勾选隐私协议 %s" % (key,), page="form", act="agree")
    time.sleep(0.3)
    return True


# 每次只下滑这么多（基准 414x896）。原来一次滑 400pt，接近半屏 45%，
# 真机上直接把中间那行必填项划出视野，等到提交才发现缺字段、又滑回来重填。
# 宁可多滑一次，也不要跨过去。
FORM_TIMEOUT = 30        # 表单页硬时限：填不完就走，别把一条广告全耗在这张表上
SCROLL_DY = 250
MAX_FORM_SCREEN = 6      # 一次只走 250pt，屏数上限跟着放宽

_EDIT_TYPES = ("XCUIElementTypeTextField", "XCUIElementTypeTextView",
               "XCUIElementTypeSecureTextField", "XCUIElementTypeSearchField")


def _free_scroll_y(nodes, prefer=710):
    """挑一个不压在输入框 / 按钮上的滑动起点 y。

    H5 的 input 在 touchstart 就抢焦点，不等抬手。起点只要落在输入框里，
    这一"滑"就变成"点输入框"：页面纹丝不动，键盘弹起来把底部提交钮盖住，
    于是每帧都判「本屏无提交钮」，一路滑到步数用尽。
    真机第4轮 S2 就是这样：起点 710 贴着手机号输入框（中心 746、高 64，
    覆盖 714~778），连滑 6 次，y=812 的「立即获取1v1定制方案」一次都没读到。
    """
    spans = []
    for n in (nodes or []):
        t = n.get("type") or ""
        if t not in _EDIT_TYPES and t != "XCUIElementTypeButton":
            continue
        y, h = float(n.get("y") or 0), float(n.get("h") or 0)
        if h <= 2:
            continue
        spans.append((y - 8, y + h + 8))     # 留 8pt 触摸半径余量
    for d in range(0, 45):
        cands = (prefer,) if d == 0 else (prefer - d * 10, prefer + d * 10)
        for cand in cands:
            if not (120 <= cand <= 780):
                continue
            if not any(a <= cand <= b for a, b in spans):
                return cand
    return prefer


def do_form(ad=None):
    """分段滚动遍历表单：先按清单填选项/文本框，必填齐了再提交。

    返回 {"ok","reason","filled"}；reason ∈ submitted / incomplete / no_source。
    """
    ad = ad if ad is not None else {}
    _AGREED.clear()                       # 上一条广告勾过的框不能带到这条
    filled = []
    used_labels = set()
    used_fields = set()
    phone_done = False
    typed = False          # 本轮是否真的打过字，打过才收键盘

    def pick_block(f):
        g = f.get("group")
        if not g or _norm(f["title"]) in used_fields:
            return
        pool = [c for c in g if _norm(c["label"]) not in used_labels]
        if not pool:
            used_fields.add(_norm(f["title"]))
            return
        c = random.choice(pool)
        used_labels.add(_norm(c["label"]))
        used_fields.add(_norm(f["title"]))
        actions.tap(*c["center"])
        filled.append("%s=%s" % (f["title"], c["label"]))
        log.log("选「%s」（%s）" % (c["label"], f["title"]), page="form", act="pick")
        time.sleep(0.3)

    def fill_input(f):
        nonlocal phone_done, typed
        if f.get("value") or _norm(f["title"]) in used_fields:
            return
        if f["kind"] not in ("phone", "name"):
            return
        text = gen_phone() if f["kind"] == "phone" else gen_name()
        fill_text(f, text)
        used_fields.add(_norm(f["title"]))
        filled.append(f["title"])
        typed = True
        if f["kind"] == "phone":
            phone_done = True
        log.log("%s 填 %s" % (f["title"], f["kind"]), page="form", act="fill")

    def missing_required(st):
        """当前屏还没选的必填单选；手机号另由 phone_done 卡。city 已选下拉跳过。"""
        miss = []
        for f in st["fields"]:
            if f["kind"] == "city":
                continue
            if f.get("group") and f["required"] and _norm(f["title"]) not in used_fields:
                miss.append(f["title"])
        return miss

    prev_sig = None
    stalled = 0
    deadline = time.time() + FORM_TIMEOUT
    for screen in range(MAX_FORM_SCREEN + 1):
        # 表单是广告主的私有页面，字段/必填规则常年变，滑不动、找不到提交钮、
        # 键盘收不起来都会在这里干耗。30 秒拿不下就放手，让引擎退回去换下一条，
        # 别等 6 屏 × 250pt 全滑完才认输（真机上耗过 40 多秒还没交出去）。
        if time.time() > deadline:
            log.log("表单 %d 秒没交成，直接退回去" % FORM_TIMEOUT,
                    page="form", act="submit", tag="WARN")
            return {"ok": False, "reason": "timeout", "filled": filled}
        nodes = collect.nodes()
        if not nodes and screen == 0:
            return {"ok": False, "reason": "no_source", "filled": filled}
        items = collect.shot_items()
        # 任何浮层先点掉再扫：系统 alert 不在 App 的 source 树里，
        # _grant_location 只扒节点永远认不出（真机「号码打完后弹定位」就卡在这）
        kind = pops.dismiss(items, nodes)
        if kind:
            log.log("表单页弹窗：%s 已点掉" % kind, page="form", act="pop")
            time.sleep(0.5)
            nodes, items = collect.nodes(), collect.shot_items()
        st = scan(nodes, items)
        for f in st["fields"]:
            f["_nodes"] = nodes

        for f in st["fields"]:
            pick_block(f)
        for f in st["fields"]:
            fill_input(f)

        if _select_row(nodes) is not None:
            pick_select_first()
            nodes = collect.nodes()

        if typed:                       # 只有真打过字才收键盘；没弹键盘别去点「完成」
            close_keyboard()
            typed = False
            time.sleep(1.0)             # 等键盘动画落完再往下点，不然点到了键盘上
        time.sleep(0.3)
        nodes, items = collect.nodes(), collect.shot_items()
        st = scan(nodes, items)
        _agree(nodes)

        sub = _find_submit_node(nodes)
        if sub is None:
            sub = _hit_submit(items)

        sig = sorted(_norm(f["title"]) for f in st["fields"])
        if sub is not None:
            miss = missing_required(st)
            if not miss and phone_done:
                pos = sub["center"] if isinstance(sub, dict) else sub.center
                actions.tap(*pos)
                log.log("点提交 %s，直接返回" % (tuple(int(v) for v in pos),),
                        page="form", act="submit", tag="OK")
                time.sleep(0.4)
                return {"ok": True, "reason": "submitted", "filled": filled}
            log.log("提交钮在但缺：%s" % ("、".join(miss) or "手机号"),
                    page="form", act="submit", tag="WARN")
        else:
            log.log("本屏无提交钮，继续下滑", page="form", act="submit", tag="WARN")

        if screen < MAX_FORM_SCREEN:
            if sig == prev_sig:
                stalled += 1
                if stalled >= 3:      # 一次只滑 250pt，同一批字段可能连滑两次才翻过去
                    # 滑不动了还找不到提交钮：多半是前面几屏把它顶到屏幕上方去了
                    # （三屏 750pt）。往回捞一把再判一次，捞不到才认输
                    log.log("滑不动了，往回捞一次提交钮", page="form", act="submit")
                    actions.swipe(207, 320, 207, 320 + SCROLL_DY * 2, 0.3)
                    time.sleep(0.4)
                    nodes, items = collect.nodes(), collect.shot_items()
                    if _find_submit_node(nodes) is not None or _hit_submit(items) is not None:
                        stalled = 0
                        continue
                    break
            else:
                stalled = 0
            prev_sig = sig
            # 上一轮拖拽可能把某个输入框弄聚焦了，键盘挂着会挡住底部提交钮。
            # 别用 actions.keyboard_shown()：14 Pro / 8101 这类标准 WDA 恒 False
            if keyboard_open():
                close_keyboard()
            # 起点必须避开输入框：压在 input 上时 touchstart 就抢焦点，
            # 这一滑等于点了输入框，页面不动还把提交钮盖住
            y0 = _free_scroll_y(nodes, 710)
            actions.swipe(207, y0, 207, y0 - SCROLL_DY, 0.25, settle=0.12)
            time.sleep(0.5)

    return {"ok": False, "reason": "incomplete", "filled": filled}
