# -*- coding: utf-8 -*-
"""留资表单的字段填写工具库。

从 广告咨询.py 原样搬出来的「能填表的那一套」：手机号/姓名生成、输入框定位与写入、
单选组识别、必选下拉、协议勾选、提交按钮定位。只读判定在 ad_page.py，
多屏填写循环在 ad_lead.py，本文件只提供可复用的小函数。

依赖方向：forms → collect / actions / ad_page / ad_vocab / coords，不 import 页面模块。
"""
import random
import re
import time

from ad_flow import actions, coords, log
from ad_flow import collect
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
_COMMIT_STRICT = ["提交", "确认提交", "立即提交", "确定", "确认", "下一步",
                  "获取方案", "定制方案", "获取1v1", "获取报价", "获取底价",
                  "获取名额", "落地方案", "获取资料", "获取优惠"]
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


def _find_submit_node(nodes):
    """source 轨定位提交按钮：严格组 → 组合判据 → 宽词表，排除验证码。"""
    types = ("XCUIElementTypeButton", "XCUIElementTypeStaticText", "XCUIElementTypeOther")
    cand = []
    for n in (nodes or []):
        if n["type"] not in types:
            continue
        t = (n.get("name") or "") + " " + (n.get("value") or "")
        if any(k in t for k in _CTA_SKIP):
            continue
        cand.append((n, t))
    for pick in (lambda t: any(k in t for k in _COMMIT_STRICT),
                 _is_lead_cta,
                 lambda t: any(k in t for k in SUBMIT_WORDS)):
        for n, t in cand:
            if pick(t):
                return n
    return None


def _hit_submit(items):
    """OCR 轨同上：严格组 → 组合判据 → 宽词表，排除验证码。"""
    cand = []
    for it in (items or []):
        t = it.text or ""
        if any(k in t for k in _CTA_SKIP):
            continue
        cand.append((it, t))
    for pick in (lambda t: any(k in t for k in _COMMIT_STRICT),
                 _is_lead_cta,
                 lambda t: any(k in t for k in SUBMIT_WORDS)):
        for it, t in cand:
            if pick(t):
                return it
    return None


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


def _hide_keyboard(settle=0.6):
    """本轮弹过键盘才收；点键盘自带「完成」，没有就点空白。"""
    global _KB_OPENED
    if not _KB_OPENED:
        return True
    _KB_OPENED = False
    btn = _kb_done_button(collect.nodes())
    if btn is None:
        log.log("没找到键盘上的「完成」，点空白处收键盘", page="form", act="hide_kb")
        actions.tap(*coords.get("chat_kb_hide"))
        time.sleep(0.4)
        if actions.keyboard_shown():
            actions.tap(207, 260)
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
