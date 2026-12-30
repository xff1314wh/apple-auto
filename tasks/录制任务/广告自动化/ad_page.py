# -*- coding: utf-8 -*-
"""页面判定层：给定一帧 OCR 结果 + source 节点，回答「这页是什么 / 这页能做什么」。

边界（改这里之前先读）：
  - 只做判定：不抓图、不点击、不 sleep、不读写文件。
  - 不 import quick / ocr / screen / guard / handoff。需要外部数据只走
    configure() 注入的 provider，未注入时降级为空，绝不抛错。
  - 词表一律从 ad_vocab 取，本模块不自带任何词表。

两个入口：
    classify(items, nodes=None)  返回单一页面类型字符串（点开后的二次判定用）
    identify(page)               返回能力集 dict（多标签共存，主流程用）
"""
import re

from ad_vocab import (
    AGREEMENT_WORDS, CONSULT_BOOK, CONSULT_DIRECT, CONSULT_ONLY, FIELD_NAME,
    FIELD_PHONE, FIELD_SKIP, FORM_FIELD_LABELS,
    FORM_SUBMIT_WORDS, GOODS_WORDS, LIST_FILTER_WORDS, LIVE_OCR_STRONG,
    LIVE_OCR_WEAK, LIVE_SOURCE_WORDS, LOGIN_WORDS, PAY_WORDS, RESUME_WORDS,
    ROW_TOL, SUBMIT_WORDS, WATCH_PROMO_WORDS, _APPSTORE_WORDS, _APP_CTA_WORDS,
    _CAPSULE_COUNT_RE, _CHAT_WORDS, _DETAIL_ENDS, _EMPTY_WORDS, _FORM_SIGNAL_WORDS,
    _KS_WEB_WORDS, _LEAD_WORDS, _PHONE_WORDS, _RULES_WORDS, _TITLE_MARKS, _WELFARE_BTNS,
)

# ============ 外部数据源（由主流程注入）============
_NODES_FN = None    # () -> list[dict]：当前页 WDA source 节点
_ZONE_FN = None     # () -> str：屏幕顶部状态条 OCR 文本


def configure(*, nodes_fn=None, zone_fn=None):
    """注入判定层需要的外部数据源。

    :param nodes_fn: 无参函数，返回 source 节点列表；调用方已给出 nodes 时不会用到。
    :param zone_fn:  无参函数，返回顶部胶囊条 OCR 文本。
    两个都允许为 None：对应能力降级（nodes 当空列表、zone 当空串），判定逻辑不崩。
    """
    global _NODES_FN, _ZONE_FN
    _NODES_FN = nodes_fn
    _ZONE_FN = zone_fn


def _nodes():
    """取 source 节点；provider 未注入返回空列表（等价"封闭 WebView 抓不到"）。"""
    return _NODES_FN() if _NODES_FN is not None else []


def _zone_text():
    """取顶部胶囊条文本；provider 未注入返回空串。"""
    return _ZONE_FN() if _ZONE_FN is not None else ""


# ============ 一、文本匹配 ============
def hit(items, keywords, skip_titles=False):
    """返回第一个关键词命中的 OcrItem；未命中 None。

    skip_titles=True 时跳过标题型文本。落地页上「立即预约-免费咨询」这种大标题
    同时含有「立即预约」和「免费咨询」，按 OCR 顺序会排在最前面，一点就点在标题上，
    看起来就是「咨询按钮点不动」；真正的入口是右下角那颗「咨询」浮动球。
    """
    seq = items
    if skip_titles:
        # 按钮文案通常比标题短：短的优先，避免又命中长标题
        seq = sorted(items, key=lambda it: len((it.text or "").strip()))
    for it in seq:
        t = (it.text or "").lower()
        if skip_titles:
            core = t.strip()
            if any(m in core for m in _TITLE_MARKS):
                continue
        if any(kw and kw.lower() in t for kw in keywords):
            return it
    return None

def _source_hit(nodes, words, skip_titles=False):
    """source 节点 name/value/placeholder 命中关键词；nodes 为空返回 None（交 OCR 兜底）。

    skip_titles=True 时同样跳过标题型节点名，和 OCR 侧的 hit() 保持一致。
    """
    if not nodes:
        return None
    for n in nodes:
        if skip_titles and any(m in (n["name"] or "") for m in _TITLE_MARKS):
            continue
        blob = f"{n['name'] or ''} {n['value'] or ''} {n['placeholder'] or ''}".lower()
        for kw in words:
            if kw and kw.lower() in blob:
                return n
    return None

def _looks_appstore(items):
    """OCR 判定 App Store 产品详情页。

    原来要求「完成」+ 商店特征词同时成立。但产品页刚打开时标题/按钮还没渲染，
    OCR 只读到左上角那个「完成」，特征词一个都没出来，于是被当成未知页，
    后面 12 步只能在原地空点（真机踩过）。
    所以补一条：只要「完成」在左上角（x<100）就认 —— App Store 的返回位就在那儿，
    表单页和网页的「完成」普遍在右上或底部，不会出现在左上。
    """
    done = [it for it in items
            if (it.text or "").strip() == "完成" and it.center[1] < 130]
    if not done:
        return False
    if any(w in (it.text or "") for it in items for w in _APPSTORE_WORDS):
        return True
    return any(it.center[0] < 100 for it in done)

def _appstore_nodes(nodes):
    """source 里是否出现 App Store 系统页的容器 / 特征。"""
    blob = " ".join((n["name"] or "") + " " + (n["value"] or "") for n in (nodes or []))
    return ("ScreenshotsGalleryView" in blob or "StoreKit" in blob
            or "AppStore" in blob or "App Store" in blob)


# ============ 二、结构与页面类型 ============
_EDITABLE_TYPES = ("XCUIElementTypeTextField", "XCUIElementTypeSecureTextField",
                   "XCUIElementTypeTextView", "XCUIElementTypeSearchField")
# 命中这些文案的按钮一律不算表单提交（验证码 / 返回关闭 / 下载抢购 / 支付 / 领福利）
_EXCLUDE_SUBMIT_WORDS = ("验证码", "短信", "返回", "关闭", "下载", "安装", "抢购", "支付",
                         "领福利", "去领取", "立即领取", "领券")


def _onscreen(center):
    """节点 / 条目是否落在屏内有效操作区（8–406, 100–850）。无几何信息时不丢弃。"""
    if not center:
        return True
    x, y = center
    return 8 <= x <= 406 and 100 <= y <= 850


def _node_visible(n):
    return n.get("visible", True) is not False


def _box_width(box):
    """OCR 框宽度。真机 box 是四个点 [[x,y],...]，不是 [x1,y1,x2,y2]：

    直接写 box[2] - box[0] 会拿两个点相减，抛 unsupported operand type(s) for -: 'list' and 'list'。
    两种形状都兼容，取不到就返回 0。
    """
    try:
        if not box:
            return 0.0
        a, b = box[0], box[2]
        if isinstance(a, (list, tuple)):
            return abs(float(b[0]) - float(a[0]))
        return abs(float(b) - float(a))
    except (TypeError, ValueError, IndexError, KeyError):
        return 0.0


def _has_form_signal(items):
    """同屏有没有留资表单信号（手机号框 / 联系方式 / 请输入 / 留资话术等）。

    用来区分预约/申请类按钮的两种身份：有这些信号时它是留资提交钮，不是客服咨询入口；
    没有任何表单信号的落地页，预约钮才按咨询入口处理。
    """
    text = " ".join((it.text or "") for it in (items or []))
    return any(w in text for w in _FORM_SIGNAL_WORDS)


def _submit_cta(items, nodes):
    """证据一：屏内可见、文案命中表单提交主按钮；排除验证码 / 返回 / 下载 / 支付 / 咨询裸入口。"""
    def bad(text):
        t = (text or "").lower()
        if any(w.lower() in t for w in _EXCLUDE_SUBMIT_WORDS):
            return True
        # 纯咨询词（立即咨询/在线咨询…）不是表单提交钮；预约/申请类词在有留资信号时
        # 算提交钮（婚礼/教育留资页的「立即预约」），无信号时才当咨询裸入口排除。
        if any(w.lower() in t for w in CONSULT_DIRECT):
            return True
        if any(w.lower() in t for w in CONSULT_BOOK) and not _has_form_signal(items):
            return True
        return False

    def good(text):
        t = (text or "").lower()
        if any(k.lower() in t for k in FORM_SUBMIT_WORDS):
            return True
        # 有留资信号时，预约/申请类宽钮也是提交钮（封闭 WebView 抓不到 TextField 的兜底）
        return _has_form_signal(items) and any(k.lower() in t for k in CONSULT_BOOK)

    # 输入区最上面那行提示："请输入手机号 / 请输入验证码"
    hint_y = None
    for it in items or []:
        if "请输入" in (it.text or "") or "输入手机号" in (it.text or ""):
            if hint_y is None or it.center[1] < hint_y:
                hint_y = it.center[1]

    for it in items or []:
        if not _onscreen(it.center) or bad(it.text) or not good(it.text):
            continue
        wide = _box_width(getattr(it, "box", None)) >= 240
        if it.center[1] >= 560 or wide:
            return it
        # 小表单（保险 H5 的「登录」页就是）：OCR 框只框住两个字，宽 70pt，
        # 按钮 y=530 也没过 560，两条经验阈值全落空，明明有输入框有提交钮
        # 却判不出表单，整页掉 unknown 空滑。补一条结构证据：
        # 按钮就在"请输入xx"那行下面 200pt 以内 —— 这就是输入框配提交钮的样子。
        if hint_y is not None and 0 < it.center[1] - hint_y <= 200:
            return it
    for n in nodes or []:
        if not _node_visible(n) or not _onscreen(n.get("center")):
            continue
        blob = f"{n['name']} {n['value']} {n['placeholder']}"
        if bad(blob) or not good(blob):
            continue
        if n.get("y", 0) >= 560 or n.get("w", 0) >= 240:
            return n
    return None


def _form_structure(items, nodes):
    """证据二：source 可见节点 + OCR 兜底里的常见表单结构。

    返回 {信号: 值}；editable 为屏内可编辑控件数量，其余为布尔命中。
    """
    struct = {"editable": 0, "label_pair": False, "agreement": False,
              "option_row": False, "ocr_hint": False, "required_label": False,
              "ocr_row": False, "contact_hint": False}
    vis = [n for n in (nodes or []) if _node_visible(n) and _onscreen(n.get("center"))]

    editables = [n for n in vis if n["type"] in _EDITABLE_TYPES]
    struct["editable"] = len(editables)

    # 字段标签对：标签文本下方 60pt 内有可编辑控件
    label_nodes = [n for n in vis if any(k in (n["name"] or "") for k in FORM_FIELD_LABELS)]
    for lab in label_nodes:
        for ctl in editables:
            if -20 <= ctl.get("y", 0) - lab.get("y", 0) <= 60 \
                    and abs(ctl.get("x", 0) - lab.get("x", 0)) < 160:
                struct["label_pair"] = True
    label_items = [it for it in (items or [])
                    if any(k in (it.text or "") for k in FORM_FIELD_LABELS)]
    for lab in label_items:
        for ctl in editables:
            if -20 <= ctl["y"] - lab.center[1] <= 60:
                struct["label_pair"] = True

    # 协议行 + 勾选圆点（source 轨圆点 / OCR 轨协议文案）
    if _source_hit(vis, AGREEMENT_WORDS) is not None:
        struct["agreement"] = True
    if hit(items, AGREEMENT_WORDS) is not None:
        struct["agreement"] = True

    # 成行 ≥2 等宽卡片（选项按钮组）
    cards = [n for n in vis if n["type"] in ("XCUIElementTypeOther", "XCUIElementTypeButton")
             and 55 <= n.get("w", 0) <= 260 and 26 <= n.get("h", 0) <= 64]
    rows = {}
    for c in cards:
        rows.setdefault(int(c.get("y", 0) // ROW_TOL), []).append(c)
    if any(len(r) >= 2 for r in rows.values()):
        struct["option_row"] = True

    # OCR 兜底：封闭 WebView 抓不到 source 时，靠文字排布认表单
    ocr_text = " ".join((it.text or "") for it in items or [])
    if any(k in ocr_text for k in ("请输入", "手机号")):
        struct["ocr_hint"] = True

    # 必填字段标签：留资表单字段几乎都带 * 前缀（*意向城市 / *您的年龄）
    stars = [it for it in (items or []) if (it.text or "").strip().startswith(("*", "＊"))]
    if len(stars) >= 2:
        struct["required_label"] = True

    # 成行选项组：同一行 ≥2 个短文本（300度以内 / 301-600度 / 601-1200度）
    struct["ocr_row"] = len(_ocr_rows(items)) >= 1

    # 留资文案：落地页才有的话术，商户页 / 列表页不会出现
    if any(k in ocr_text for k in ("预约后商户", "仅商户可见", "联系方式仅")):
        struct["contact_hint"] = True
    return struct


_ROW_NOISE = ("￥", "¥", "km", "公里", "评分", "★", "分", "已售", "人均", "预约")


def _ocr_rows(items):
    """同一行 ≥2 个短文本 = 一组并排选项（含数字档位那种）。

    商户卡片的 ★4.4 / 11.7km / ￥1 也是成行，但都带 _ROW_NOISE 里的符号，先剔掉。
    """
    rows = {}
    for it in items or []:
        t = (it.text or "").strip()
        if not t or len(t) > 12:
            continue
        if any(w in t for w in _ROW_NOISE):
            continue
        if re.match(r"^[\d.,%]+$", t):
            continue
        rows.setdefault(int(it.center[1] // 12), []).append(it)
    return [r for r in rows.values() if len(r) >= 2]


def _listish(items, nodes):
    """列表 / 筛选 / 商户流：直接排除出表单判定。"""
    detail = sum(1 for it in (items or [])
                 if any(k in (it.text or "") for k in _DETAIL_ENDS))
    if detail >= 2:
        return True
    review = sum(1 for n in (nodes or []) if "条评价" in (n["name"] or ""))
    score = sum(1 for n in (nodes or []) if re.search(r"\d\.\d\s*分", n["name"] or ""))
    if review >= 2 or score >= 2:
        return True
    filters = [it for it in (items or [])
               if any(k in (it.text or "") for k in LIST_FILTER_WORDS)]
    return len(filters) >= 2


def is_lead_form(items, nodes):
    """共识裁决：提交按钮 × 任一结构证据；大表兜底屏内可编辑 ≥2；其余 False。"""
    if _listish(items, nodes):
        return False
    struct = _form_structure(items, nodes)
    if struct["editable"] >= 2:
        return True
    # 单输入框 + 明确字段标签对：旧基线口径保留（标签证据本身足以认定表单）
    if struct["label_pair"] and struct["editable"] >= 1:
        return True
    # 必填标签 + 成行选项组：表单上半屏（手机号 / 提交按钮还在下面没滚到）
    if struct["required_label"] and (struct["ocr_row"] or struct["option_row"]):
        return True
    if _submit_cta(items, nodes) is not None and any(
            [struct["label_pair"], struct["agreement"], struct["option_row"],
             struct["ocr_hint"], struct["contact_hint"], struct["editable"] >= 1]):
        return True
    return False


def is_lead_landing(items, nodes):
    """留资落地页（类型判定用）：能填的表单，或有表单必填结构 / 留资文案的落地页。

    和 is_lead_form 的区别：这个回答"这页是不是留资页"，is_lead_form 回答
    "这一帧真的能填吗"。填不填一律只认 is_lead_form，不再靠类型猜。
    """
    if is_lead_form(items, nodes):
        return True
    struct = _form_structure(items, nodes)
    return bool(struct["required_label"] or struct["contact_hint"])


def _is_lead_form(nodes, items):
    """兼容旧签名：旧调用点按 (nodes, items) 传入。"""
    return is_lead_form(items, nodes)

def _is_aggregate_list(nodes=None):
    """source 层识别商户聚合流：多条评价 / 多个评分即视为商户列表，不当单页表单填底部框。"""
    if nodes is None:
        nodes = _nodes()
    if not nodes:
        return False
    review = sum(1 for n in nodes if "条评价" in (n["name"] or ""))
    score = sum(1 for n in nodes if re.search(r"\d\.\d\s*分", n["name"] or ""))
    return review >= 2 or score >= 2

def _ocr_live(items):
    """OCR 侧直播判定：强特征命中任一，或弱特征同时命中两个以上。"""
    text = " ".join((getattr(it, "text", "") or "") for it in items)
    if any(w in text for w in LIVE_OCR_STRONG):
        return True
    return sum(1 for w in LIVE_OCR_WEAK if w in text) >= 2

def _looks_rules(items):
    t = hit(items, _RULES_WORDS)
    return t is not None and t.center[1] < 240


# ============ 三、顶部倒计时胶囊 / 播放页 ============
def _is_capsule_text(t):
    """胶囊文案有四种写法：「17s后可领取1875金币」「16s后领取观看福利」
    「5s后可领取福利」（不带金币数）、以及结算后的「已成功领取福利」。

    「后可领取 / 后领取」只覆盖前两种，不带金币数的那条会整条漏掉；
    只认「已成功领取」又会漏掉播放中的那条，所以两种都收。
    """
    t = (t or "").replace(" ", "")
    if not t:
        return False
    # 识别结果常把「已成功领取」的头一个字漏掉，所以只认「成功领取」
    if "成功领取" in t or "已领取" in t or "可领取" in t:
        return True
    # 有倒计时也认：数字 + s/秒，并要求带「领取 / 福利」，免得把视频里的时间码当胶囊
    return bool(_CAPSULE_COUNT_RE.search(t)) and ("领取" in t or "福利" in t)

def _capsule_from_nodes(nodes=None):
    """从 source 取顶部胶囊，返回 dict(text, center, box) 或 None。

    快手把这条胶囊做成了原生控件（Button / StaticText），name 就是全文案。
    OCR 读它极不稳定：白色细字压在半透明灰条上、字高只有 20px，右边还被视频大字
    盖掉三分之一，实测顶部条放大 2 倍 3 倍全读空、4 倍才勉强读出。节点这条路
    完全不经过图像，大字压不住、放大倍数也不用调。
    """
    nodes = nodes if nodes is not None else _nodes()
    best = None
    for n in nodes or []:
        cy = (n.get("center") or (0, 999))[1]
        if cy >= 140:
            continue
        txt = ((n.get("name") or "") + " " + (n.get("value") or "")).strip()
        if not txt or not _is_capsule_text(txt):
            continue
        typ = n.get("type") or ""
        if typ.endswith("Button"):
            best = n
            break
        if best is None:
            best = n
    if best is None:
        return None
    txt = (best.get("name") or best.get("value") or "").strip()
    return {"text": txt, "center": best.get("center"),
            "box": (best.get("x"), best.get("y"), best.get("w"), best.get("h")),
            "type": best.get("type")}

def _capsule_pending(text):
    """顶部胶囊还有没有在倒计时。

    「17s后可领取1875金币」「16s后领取观看福利」→ True（真播放页，视频没看完）。
    「已成功领取1073金币」→ False：这是结算后的残留。人已经点进落地页、或从
    App Store 点完「完成」退回来，胶囊还挂在顶部，这时候判播放页会白等一轮
    （wait_countdown 读不到倒计时，两帧就返回，日志就是那条"两帧都没有倒计时胶囊"）。
    """
    t = (text or "").replace(" ", "")
    return not ("成功领取" in t or "已领取" in t)

def _has_countdown_capsule(items):
    """顶部有没有快手倒计时胶囊。

    这颗胶囊只出现在广告播放页，是判断"当前到底是不是播放页"最硬的信号。
    """
    return any(_is_capsule_text(it.text) and it.center[1] < 130 for it in items)

def _capsule_item(items):
    """取顶部那条倒计时胶囊本身（要它的 box 来算 × 的位置）。"""
    for it in items:
        if _is_capsule_text(it.text) and it.center[1] < 130:
            return it
    return None

def _countdown_done(items):
    """倒计时是否结束：顶部胶囊变「已成功领取」。

    金币到账提示也是「已成功领取195金币」，从左上角弹出、不带 ×，
    不能当成倒计时结束，否则广告没看完就切条。结算胶囊末尾带 ×，
    用 × 区分比靠 x 坐标稳：实测居中结算胶囊中心 x 能到 97，压坐标阈值会被误排。
    """
    for it in items:
        t = (it.text or "").replace(" ", "")
        if "已成功领取" not in t:
            continue
        cx, cy = it.center
        if cy >= 130:
            continue
        if "×" not in t and cx < 100:
            continue
        return True
    return False

def _looks_like_player(items):
    """疑似播放页：底部有广告落地条（AD 角标 / 了解详情）且没有导航栏。"""
    if hit(items, ["任务中心", "金币商城"]) is not None:
        return False
    return hit(items, ["AD", "广告"]) is not None or hit(items, _DETAIL_ENDS) is not None


# ============ 四、高危页（收银台 / 商品页） ============
def _is_pay(items):
    """是否停在收银台 / 下单浮层。"""
    return hit(items or [], PAY_WORDS) is not None


# 付费额外奖励挽留弹窗：「点击看5秒并付费 额外得30000金币」+ 主按钮「领取额外奖励」。
# 顶部虽挂着上一条的结算胶囊残影，但中间这层模态弹窗不是播放页；认成播放页就会
# 去点胶囊 ×，被弹窗遮罩拦住反复点空。出口在 pops（点「放弃奖励」），这里只做排除。
_PAID_PROMPT_TITLE_RE = re.compile(r"看\s*\d+\s*秒并付费|跳转\s*\d+\s*秒并付费")
_PAID_PROMPT_Y = (150, 620)   # 底部广告条也写「跳转N秒并付费…」，在 y>700，不算弹窗


def _is_paid_prompt(items):
    """是否压着付费额外奖励挽留弹窗（模态层，不是播放页）。"""
    lo, hi = _PAID_PROMPT_Y
    for it in items or []:
        t = it.text or ""
        if not (lo <= it.center[1] <= hi):
            continue
        if "领取额外奖励" in t or _PAID_PROMPT_TITLE_RE.search(t):
            return True
    return False

_BARE_CONSULT = ("咨询", "咨询TA", "问客服")


# 播放页底部是快手广告组件：它自带「免费预约 / 立即预约」预约挂件，
# 但那不是客服入口，点了只会把 H5 拉起来再退回去，白烧 20 秒。
# 真要进会话的咨询只认这几个明确客服词（真 H5 落地页同样认）。
_STRONG_CONSULT = ("立即咨询", "在线咨询", "免费咨询", "咨询客服",
                   "问客服", "在线客服", "咨询老师")


def strong_consult(items):
    """明确的客服入口；广告组件的「免费预约」不算。"""
    return hit(items, _STRONG_CONSULT)


def consult_cta(items):
    """挑真正的咨询按钮：无前缀的「咨询」只认右下角那颗浮动球。

    CONSULT_ONLY 里有裸「咨询」，而美团落地页会印「上海汉涛信息咨询有限公司」
    （11 个字、x≈208）。子串命中后 do_consult 会把公司名当按钮点，点完什么都没
    发生，日志还显示"点了咨询入口"（真机实测）。

    规则：裸「咨询」必须在屏幕右侧（x>320）且不在标题区（y>150）；
    带前缀的（立即咨询 / 免费预约 …）照旧直接认。
    预约/申请类词在有留资表单信号时是提交钮，跳过，不当咨询入口。
    """
    form_signal = _has_form_signal(items)
    for it in items or []:
        t = (it.text or "").strip()
        if not t or len(t) > 12:
            continue
        if t in _BARE_CONSULT:
            if it.center[0] < 320 or it.center[1] < 150:
                continue
            return it
        if any(w in t for w in CONSULT_DIRECT if w not in _BARE_CONSULT):
            return it
        if not form_signal and any(w in t for w in CONSULT_BOOK):
            return it
    return None


# 咨询入口的「像按钮」判定：同样的三个字，浮球、底部 CTA、大标题、公司名里都有。
# 只按关键字点，就会点在标题上（「【线上咨询】自闭症筛查」）和公司名上
# （「xx信息咨询有限公司」），点完什么都没发生（真机踩过）。所以先按形状筛，再打分挑一条。
_CONSULT_ACT = ("立即咨询", "在线咨询", "免费咨询", "咨询客服", "问客服",
                "在线客服", "咨询老师", "去咨询", "预约咨询", "我要咨询",
                "开始咨询", "免费预约咨询", "立即预约咨询", "点我咨询", "咨询一下")
_CONSULT_ORG = ("咨询有限公司", "信息咨询", "咨询中心", "咨询服务", "咨询机构",
                "心理咨询", "咨询热线", "健康咨询", "教育咨询", "咨询管理")


def consult_entry(items, nodes=None):
    """挑一条最像客服入口的文字，挑不到返回 None。

    和 consult_cta 的区别：不再要求裸「咨询」必须在屏幕右侧。真实页面上咨询
    可能是一颗浮球、一条底部 CTA、一张卡片里的入口，位置不固定；位置不固定就
    只能用「像不像按钮」来筛 —— 短、不在导航/标题区、不是机构名，再按像的程度
    打分挑最高的一条。

    打分口径（越大越先点）：
        裸词「咨询 / 咨询TA / 问客服」      +40   （浮球最常见，也最不会点错）
        带动作词「立即咨询 / 预约咨询 …」    +25
        屏幕右半边 x>=320                  +12
        屏幕下半区 y>=560                  +12
        四个字以内                          +6
    """
    best, top = None, 0
    for it in items or []:
        t = (it.text or "").strip()
        if not t or len(t) > 12:
            continue
        if not (t in _BARE_CONSULT or "咨询" in t):
            continue
        # 「电话咨询 / 拨打电话 / 打电话」不是留资入口：点下去会拉起系统电话 App
        # 并弹「是否呼叫 400-xxx」，WDA 的 session 卡在等 App idle 上直接僵死，
        # 之后所有 /session/... 请求全部超时（实测点一次，后面每次判活白等 60.8 秒）。
        if any(w in t for w in _PHONE_WORDS):
            continue
        if any(w in t for w in _CONSULT_ORG):
            continue
        x, y = it.center
        if y < 110:
            continue
        if "【" in t or "】" in t or "（" in t or "）" in t:
            continue
        score = 60
        if t in _BARE_CONSULT:
            score += 40
        elif any(w in t for w in _CONSULT_ACT):
            score += 25
        if x >= 320:
            score += 12
        if y >= 560:
            score += 12
        if len(t) <= 4:
            score += 6
        if score > top:
            best, top = it, score
    return best


# 「点击并体验15秒 额外得300金币」：切下一条时偶尔弹的异常分支页，
# 顶部挂着上一条的结算胶囊，但它不是播放页。
# 商品页证据分强弱。「购买后确认收货」在金币任务弹层上原样出现
# （真机：半屏商品卡 + 顶部「已成功领取599金币×」，文案「购买后确认收货再得199999金币」），
# 单凭它判商品页，会把播放页的结算态否成未知页，5 步全烧在同一个页面上。
_GOODS_WEAK = ("购买后确认收货", "确认收货")
_GOODS_STRONG = tuple(w for w in GOODS_WORDS if w not in _GOODS_WEAK)


def _is_goods(items):
    """是否停在商品广告页 / 商品详情页（有购买动作，一律不点）。

    团购列表页（美团「商户倾情推荐」+ 一排 ￥69.9 / ￥8.9 的商品卡）一个字都不在
    GOODS_WORDS 里，但每个卡片右侧都有「预约」——点下去就是下单。所以再补一条：
    一屏出现 >=2 个价格标签就当商品页处理，只滑不点。
    """
    items = items or []
    # 顶部挂胶囊（倒计时 / 结算态）= 播放页。下半屏带货词（主播严选 / 抢购 / 收货文案 /
    # 价格签）都是广告素材，一律不算商品页——真点进商品详情页顶部不会有快手金币胶囊。
    if _has_countdown_capsule(items):
        return False
    # 强证据：只有商品页才有的动作词
    if hit(items, _GOODS_STRONG) is not None:
        return True
    if hit(items, _GOODS_WEAK) is not None:
        return True
    prices = [it for it in items
              if "￥" in (it.text or "") or "¥" in (it.text or "")]
    return len(prices) >= 2

def _on_player(items):
    """是否已回到播放页：只认顶部快手倒计时胶囊（「Ns后可领取」/「已成功领取」）。

    不能用「立即咨询 / 免费预约」这类按钮判：留资表单页、各类落地页上都有它们，
    会把表单页当成播放页。实测后果是提交完表单没退出，流程就以为"已经回到播放页"
    直接进倒计时等待，白跑一轮。
    在线咨询会话页顶部也挂「已成功领取xx金币」，先按会话特征排除。
    """
    if _is_pay(items) or _is_goods(items):
        return False
    if _is_paid_prompt(items):
        return False
    if _looks_rules(items):
        return False
    if hit(items, _CHAT_WORDS) is not None:
        return False
    return _has_countdown_capsule(items)


# ============ 五、任务中心 ============
def locate_welfare(items):
    """锚定「看广告得金币」任务行，取同行右侧按钮；找不到返回 None。

    标题优先完整词「看广告得金币」；兜底「看广告」但须落在日常任务列表区（y>230）。
    新版任务中心把这行标题画成图标+小字，OCR 只稳定读出左侧「AD」角标，这时用
    角标 y 当行锚点（角标略高于按钮中线，+18 补偿）。按钮必须与锚点同一水平带
    （y 差 <= ROW_TOL）且在行右侧，避免误点顶部卡片 / 宝箱。
    """
    title = hit(items, ["看广告得金币"])
    if title is None:
        title = next((it for it in items
                      if "看广告" in (it.text or "") and it.center[1] > 230), None)
    ty = title.center[1] if title is not None else None
    if ty is None:
        ad = next((it for it in items
                   if (it.text or "").strip().upper() == "AD"
                   and it.center[0] < 90 and it.center[1] > 360), None)
        if ad is None:
            return None
        ty = ad.center[1] + 18
    left = title.center[0] if title is not None else 120
    btn = next((it for it in items
                if any(k in (it.text or "") for k in _WELFARE_BTNS)
                and abs(it.center[1] - ty) <= ROW_TOL
                and it.center[0] > left), None)
    if btn is None:
        return None
    return (int(btn.center[0]), int(btn.center[1]))

def _center_title(items, nodes=None):
    """标题轨证据：OCR 顶部 y<160 的「任务中心」，或 source 节点里出现它。"""
    it = hit(items, ["任务中心"])
    if it is not None and it.center[1] < 160:
        return True
    blob = " ".join(str(n.get("name") or "") for n in (nodes or []))
    return "任务中心" in blob

def center_state(items, nodes=None):
    """返回 "center_clean" / "center_popup" / "none"，见本段开头的说明。"""
    if not _center_title(items, nodes):
        return "none"
    if locate_welfare(items) is not None:
        return "center_clean"
    return "center_popup"

def _is_center(items, nodes=None):
    """只要在任务中心就算（clean / popup 都算），判页面归属时用。"""
    return center_state(items, nodes) != "none"


# ============ 六、「再看1个」浮层 ============
def _promo_open(items, nodes=None):
    """「再看1个 · 最高领3000金币」浮层是否在屏上。

    这是广告链的正常接续环节（领完这条接下一集），不是异常弹窗：它压在结算页上，
    顶部「已成功领取」胶囊还在。若当成播放页处理，run_ad 会反复等倒计时 / 点胶囊，
    胶囊点不到，12 步 × 22 秒全空转 —— 现象就是"这一页卡死了"。
    """
    if hit(items, WATCH_PROMO_WORDS) is None:
        return False
    return (hit(items, ["领取奖励", "立即领取", "立即观看"]) is not None
            or _source_hit(nodes or [], ["领取奖励", "立即领取"]))


# ============ 七、汇总判定 ============
def classify(items, nodes=None):
    """落地页 / 播放页类型判定。返回类型字符串。

    判定顺序：真登录墙（无可填字段）→ 直播 → 在线咨询 → 留资表单 → 聚合列表 → 其他。
    登录墙与留资表单共用「手机号 / 已阅读并同意」文案，靠有没有可填字段 + 提交按钮区分；
    聚合列表页底部常挂手机号表单，这种要填表，不能按列表页跳过。
    词表同时匹配 OCR 文本与 source 节点；source 抓不到（封闭 WebView）时只靠 OCR。
    """
    if nodes is None:
        nodes = _nodes()
    # 快手任务中心：标题栏固定是「任务中心 + 金币商城 + 规则」，这一页里挂的第三方
    # 广告任务文案（如「去支付宝芭芭农场施肥」）会整条命中收银台词表里的「去支付」，
    # 让整页被判成收银台然后"不点击、等倒计时"，直接卡死在任务中心。页面本身先认出来。
    if _is_center(items, nodes):
        return "center"
    # 规则说明层：广告页底部那个「①规则说明」点开后会盖一层规则页。它顶部没有
    # 胶囊也没有返回文字，但底下的倒计时胶囊仍在，光看胶囊会判成播放页，于是每轮
    # 只会上滑切条 —— 上滑被规则层挡住，切不走也退不掉，就是死循环。
    # 只认「标题在顶部」的那种：广告页底部那行「①规则说明」y 在 800 以上，不算。
    if _looks_rules(items):
        return "rules"
    # 播放被暂停会弹「再看N秒可得X金币 / 继续观看」：本质还是播放页。
    # 不先认出来，底部那行「免费咨询预约」会把它判成 consult，暂停弹窗永远没人点。
    if hit(items, RESUME_WORDS) is not None:
        return "player"
    # 胶囊被视频大字压住时整帧读不到，光靠 OCR 会把这页判成 consult；
    # 只在"长得像播放页"时多认一次顶部条，避免给每页都加一次 OCR。
    # 顶部挂胶囊就是播放页，这条优先走 source：快手把胶囊做成原生按钮，name 就是
    # 全文案，OCR 读不到（白细字 + 被大字压住）时节点照样拿得到。
    _cap = _capsule_from_nodes(nodes)
    if _cap is not None and _capsule_pending(_cap.get("text")):
        return "player"
    if not _has_countdown_capsule(items) and _looks_like_player(items):
        _zone = _zone_text()
        if _zone and _is_capsule_text(_zone):
            return "player"
    # 顶部右上角挂「广告」角标（y<130）就是快手广告播放页。这类页面胶囊常被视频大字
    # 整条压住，连顶部条都认不出字来，但页面确实是播放页；判成 unknown 会被当死页
    # 反复返回，播放页上又没有返回箭头，就卡死在这页出不来。
    _ad_mark = hit(items, ["广告", "AD"])
    if _ad_mark is not None and _ad_mark.center[1] < 130:
        # 应用下载类广告落地页（点「完成」从 App Store 退回来就是它）右上角同样挂
        # 「广告」角标，顶部还留着「已成功领取xx金币」的结算胶囊。这种页没有倒计时，
        # 判播放页只会让 wait_countdown 两帧读空直接返回，白跑一轮。
        _cap2 = _cap if _cap is not None else _capsule_from_nodes(nodes)
        _settled = _cap2 is not None and not _capsule_pending(_cap2.get("text"))
        if not (_settled and (hit(items, _APP_CTA_WORDS) or _source_hit(nodes, _APP_CTA_WORDS))):
            return "player"
    # 收银台 / 下单浮层优先级最高：任何交互都可能触发付款
    if hit(items, PAY_WORDS) or _source_hit(nodes, PAY_WORDS):
        return "pay"
    # App Store 产品详情 / 截图画廊：系统 sheet 盖在落地页上，长相和落地页几乎一样
    # （也有「获取 / 查看详情」）。必须在这里先认出来交给 close_appstore 点「完成」，
    # 否则会被判成 detail/unknown 去空滑，怎么都退不出去。
    if _appstore_nodes(nodes) or _looks_appstore(items):
        return "appstore"
    # 快手自家活动页（每日打卡/白拿好礼）：页面底部挂着「去看看其他白拿好礼」，
    # 会被下面的 _DETAIL_ENDS 判成聚合列表页，然后一路点入口往里钻，退不出来。
    if hit(items, _KS_WEB_WORDS) or _source_hit(nodes, _KS_WEB_WORDS):
        return "ksweb"
    # 一屏挂 3 个以上卡片入口（了解更多 / 查看详情 / 去看看）一定是列表页，
    # 先认列表，别被某条广告文案里的商品词带到"不点击、只等倒计时"的死路
    if sum(1 for it in items if any(k in (it.text or "") for k in _DETAIL_ENDS)) >= 3:
        return "aggregate"
    # 商品广告 / 商品详情：有购买入口，不点任何东西，看完视频直接跳过。
    # 顶部挂胶囊（倒计时 / 结算态）= 播放页，带货词是素材，先排除——真商品详情页没有胶囊。
    if not (_has_countdown_capsule(items) or _capsule_from_nodes(nodes)):
        if hit(items, GOODS_WORDS) or _source_hit(nodes, GOODS_WORDS):
            return "goods"
    # 留资表单页也常挂「请输入手机号码 / 我已阅读并同意」，有可填字段 + 提交按钮时
    # 不算登录墙，否则表单会被判成 login，只退不填。
    if (hit(items, LOGIN_WORDS) or _source_hit(nodes, LOGIN_WORDS)) \
            and not _is_lead_form(nodes, items):
        return "login"
    if _source_hit(nodes, LIVE_SOURCE_WORDS) or _ocr_live(items):
        return "live"
    if hit(items, _CHAT_WORDS) or _source_hit(nodes, _CHAT_WORDS):
        return "chat"
    # 普通广告播放页 / 广告底页：底部只有通用评论框「说点什么」，不是直播也不是咨询，
    # 按播放页处理（继续等倒计时），不要空滑上报。
    if hit(items, ["说点什么"]) or _source_hit(nodes, ["说点什么"]):
        return "player"
    # 顶部挂着快手倒计时胶囊（「17s后可领取1875金币」/「已成功领取」）就是广告播放页：
    # 底下的广告推广组件常带「立即咨询」，不先认播放页就会被判成咨询页再跑一轮。
    # 胶囊里的「已成功领取」说明奖励早就领完了，人已经点进落地页、胶囊只是残留在顶部；
    # 这种页面再判播放页会白等一轮 20 秒。只有还在倒计时（「后可领取」）才是真播放页。
    if _has_countdown_capsule(items):
        # 胶囊已结算（已成功领取）= 这条广告看完了，人可能已经在广告落地页上
        _settled_ocr = _countdown_done(items)
        _looks_landing = (_landing_cta(items) or hit(items, _APP_CTA_WORDS)
                          or _source_hit(nodes, _APP_CTA_WORDS))
        if not (_settled_ocr and _looks_landing):
            return "player"
    # 先看是不是能填的单页留资表单：商户聚合列表页底部常挂「手机号 + 提交」，这种要填表，
    # 不能再按 aggregate 跳过（否则页面明明有输入框却什么都不做）。
    if is_lead_landing(items, nodes):
        return "lead"
    # 一屏挂多个卡片入口（去看看 / 查看详情 / 了解更多）才是列表页；
    # 只有单个入口的是某张卡片的详情页，往下走按咨询 / 表单判。
    # 只有一个「查看详情」的广告落地页（百度系教育广告最常见）也是一条可点的入口，
    # 之前卡在 >=2 上，这类页面全落 unknown 被空滑当死页处理。
    if sum(1 for it in items if any(k in (it.text or "") for k in _DETAIL_ENDS)) >= 1:
        return "aggregate"
    elif (hit(items, CONSULT_DIRECT, skip_titles=True) is not None
          or (not _has_form_signal(items)
              and hit(items, CONSULT_BOOK, skip_titles=True) is not None)):
        # 只认 OCR 看得见的文字：H5 的 DOM 里常留着一堆隐藏的「咨询」节点，
        # _source_hit 照样匹配得到，于是团购列表页也被判成咨询入口，
        # do_consult 再去点却 OCR 找不到按钮，白等两轮。真按钮一定看得见。
        return "consult"
    # 只认结构（多条评价 / 多个评分）；「商户」「倾情推荐」「立即领取」这类文案
    # 在单张卡片的详情页里也有，按词表判会把详情页当成列表页去乱点。
    if _is_aggregate_list(nodes):
        return "aggregate"
    # 任务中心（常叠一层翻倍/奖励弹层）：别落进 unknown 去空滑上报
    if hit(items, ["看广告得金币"]) and hit(items, ["领福利"]):
        return "center"
    if hit(items, ["任务中心"]) is not None:
        return "center"
    if hit(items, _PHONE_WORDS) or _source_hit(nodes, _PHONE_WORDS):
        return "phone"
    if hit(items, _EMPTY_WORDS) or _source_hit(nodes, _EMPTY_WORDS):
        return "empty"
    return "unknown"

def _landing_cta(items):
    """页面带明确的落地页 CTA（咨询按钮 / 查看详情）：说明人已经在落地页，不在播放页。"""
    if hit(items, CONSULT_ONLY, skip_titles=True) is not None:
        return True
    return any(any(k in (it.text or "") for k in _DETAIL_ENDS) for it in items)

def identify(page):
    """返回能力集（多标签，互不排斥）。

    和旧 classify 的根本区别：不回答"这是什么页"，只回答"这页能做什么"。
    「播放中」和「有咨询入口」可以同时为真 —— 播放页底部本来就常挂咨询按钮，
    旧流程互斥只能二选一，于是要么错过咨询、要么把播放页判成落地页白等。
    """
    items, nodes = page["items"], page["nodes"]
    caps = {"center": False, "video": False, "consult": False,
            "form": False, "list": False, "promo": False, "blocked": None}

    if _is_center(items, nodes):
        caps["center"] = True
        return caps

    # 障碍层：只解障，一句转化都不做（收银台点错一下就是下单）
    if hit(items, PAY_WORDS) or _source_hit(nodes, PAY_WORDS):
        caps["blocked"] = "pay"
        return caps
    # 付费额外奖励挽留弹窗（模态层）：顶部胶囊只是残影，不能标成播放中，交弹窗分支处置。
    if _is_paid_prompt(items):
        caps["blocked"] = "popup"
        return caps
    if _appstore_nodes(nodes) or _looks_appstore(items):
        caps["blocked"] = "appstore"
        return caps
    if _is_goods(items) or _source_hit(nodes, GOODS_WORDS):
        caps["blocked"] = "goods"
        return caps
    if _looks_rules(items):
        caps["blocked"] = "rules"
        return caps
    if _source_hit(nodes, LIVE_SOURCE_WORDS) or _ocr_live(items):
        caps["blocked"] = "live"
        return caps
    if (hit(items, LOGIN_WORDS) or _source_hit(nodes, LOGIN_WORDS)) \
            and not _is_lead_form(nodes, items):
        caps["blocked"] = "login"
        return caps
    if hit(items, _KS_WEB_WORDS) or _source_hit(nodes, _KS_WEB_WORDS):
        caps["blocked"] = "ksweb"
        return caps

    # 浮层优先：它盖在结算页上，下面还有「已成功领取」胶囊。先认浮层，
    # 否则 video 成立，run_ad 去等一个已经走完的倒计时，永远等不出来。
    if _promo_open(items, nodes):
        caps["promo"] = True
        return caps

    # 播放中：胶囊倒计时 / 暂停恢复 / 播放页样貌，任一成立即算
    cap = _capsule_from_nodes(nodes)
    if cap is not None and _capsule_pending(cap.get("text")):
        caps["video"] = True
    elif hit(items, RESUME_WORDS) is not None:
        caps["video"] = True
    elif _has_countdown_capsule(items) and not _countdown_done(items):
        caps["video"] = True
    elif _countdown_done(items):
        # 倒计时已结束（胶囊变「已成功领取」）仍然算在这条播放页上：
        # 不算的话 waited 之后 video 变 False，领取那步永远进不去，整轮卡在这里。
        # 转化（form / consult）在这条之前判，所以落地页上的残留胶囊不会抢走转化。
        caps["video"] = True
    elif _on_player(items):
        caps["video"] = True

    if not caps["video"]:
        # 整帧 OCR 常把胶囊和视频大字合并吞掉，裁顶部条单独认一次（0.4 秒）。
        # 「已成功领取」也算在这条广告上，否则结算页会被判成 unknown 空转。
        _zone = _zone_text()
        if _zone and _is_capsule_text(_zone):
            caps["video"] = True

    # 能力层：与 video 共存。表单认定走「提交按钮 × 结构证据」共识，
    # 不再单凭一个隐藏输入框 + 词表命中就放行。
    if is_lead_form(items, nodes):
        caps["form"] = True
    # 区分「真在会话页」和「播放页挂着客服文案」，只看顶部胶囊是不是还在倒计时：
    #   播放页：「17s后可领取」→ 在倒计时，客服文案只是广告组件说明，不算会话
    #   会话页：顶部只剩「已成功领取189金币」残留，输入框写着「输入消息」
    # 美团商家会话页底部还有一排「查看详情」，以前会被判成 list 再点进详情页。
    cap_item = _capsule_item(items)
    counting = cap_item is not None and _capsule_pending(cap_item.text)
    _chat = hit(items, _CHAT_WORDS) or _source_hit(nodes, _CHAT_WORDS)
    is_chat_page = False
    if _chat and not counting:
        caps["consult"] = True        # 真在会话里，按咨询处置
        caps["video"] = False         # 那句「已成功领取」是上一条的残留，别在这儿等倒计时
        is_chat_page = True
    elif consult_cta(items) is not None and (
            not caps["video"] or strong_consult(items) is not None):
        # 播放页上那颗「免费预约」是快手广告组件自带的预约挂件，点它只会
        # 拉起 H5 再退回来。用户口径：播放页只等倒计时，换条只有两个出口，
        # 所以播放页（video 成立）只认明确客服词；真 H5 落地页（无胶囊）照判。
        # 裸「咨询」只认右下角浮动球，不认公司名里的「咨询」
        caps["consult"] = True
    # 与 classify 的 aggregate 判定保持一致（>=1）：只有一张卡片的详情入口也是列表页，
    # 卡在 >=2 会把「点咨询后进的商户列表页」判成无动作，直接白退，
    # 商户详情页里那张留资表单就永远点不到。
    # 会话页底部也有「查看详情」快捷按钮，不能据此判列表页；
    # 落地页上的「免费预约」虽然算咨询，但它仍是列表/详情页，照样判 list
    # 播放页底部广告组件自带「查看详情 / 点击查看更多好物」，那不是列表页；
    # 判成 list 会让 run_ad 白补一次 source（10 秒），还抢在等倒计时前面。
    if sum(1 for it in items if any(k in (it.text or "") for k in _DETAIL_ENDS)) >= 1 \
            and not caps["form"] and not is_chat_page and not caps["video"]:
        caps["list"] = True
    return caps
