# -*- coding: utf-8 -*-
"""自动化流程：快手极速版「看广告得金币」咨询任务

流程（一轮 = 一条广告，走一次状态机）：
  任务中心 → 领福利 → 广告播放页
  → 做转化（留资表单 / 在线咨询，各限一次，两个都做）→ 退回播放页
  → 等倒计时到「已成功领取」→ 胶囊 × → 领取奖励 → 下一条。

本文件是编排层，页面判定与词表已经拆成独立模块（依赖方向单向，不回头 import）：
  同目录（tasks/录制任务/广告自动化/）：
    ad_vocab.py   页面判定词表，纯数据，零依赖
    ad_page.py    页面判定 classify() / identify()，不碰 WDA；数据源在文件末尾由
                  configure() 注入 —— source 节点、顶部胶囊条 OCR 两路
    ad_lead.py    留资表单填写，依赖由本文件 bind() 注入
    广告咨询.py   observe() 抓帧取 source → identify() 拿能力集 → do_*() 做一件事
                  → run_ad() 按「转化 → 等时长 → 领取」排顺序；run_once 是一轮入口

坐标均按 iPhone 11 逻辑分辨率 414×896 标定；换机型需重新标定。
分支判定靠 OCR 关键词；不可由 WDA source 定位的 WebView 悬浮按钮用 OCR 中心兜底坐标。
"""
import os
import re
import sys
import time
import json
import random

HERE = os.path.dirname(os.path.abspath(__file__))
# 本文件在 tasks/录制任务/广告自动化/ 下，往上三级才是项目根（core/、data/ 所在）
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "core"))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ad_lead as _ad_lead

from ad_vocab import (
    FIELD_PHONE, FIELD_NAME, FIELD_SKIP, SUBMIT_WORDS, ROW_TOL, _KS_WEB_WORDS,
    _DETAIL_ENDS, _APP_CTA_WORDS, CONSULT_ONLY, LIVE_SOURCE_WORDS, LIVE_OCR_STRONG,
    LIVE_OCR_WEAK, _TITLE_MARKS, _APPSTORE_WORDS, LOGIN_WORDS, _LEAD_WORDS,
    _CHAT_WORDS, _PHONE_WORDS, _EMPTY_WORDS, _RULES_WORDS, _CAPSULE_COUNT_RE,
    RESUME_WORDS, WATCH_PROMO_WORDS, PAY_WORDS, GOODS_WORDS, _WELFARE_BTNS,
    AGREEMENT_WORDS, FORM_SUBMIT_WORDS, FORM_FIELD_LABELS, LIST_FILTER_WORDS,
)

from ad_page import (
    configure, hit, _source_hit, _looks_appstore, _is_capsule_text,
    _capsule_from_nodes, _capsule_pending, _has_countdown_capsule, _capsule_item, _countdown_done,
    _looks_like_player, _on_player, locate_welfare, center_state, _is_center, consult_cta, _is_goods, strong_consult,
    _promo_open, classify, identify, is_lead_form,
)

import quick
import screen
import ocr as ocr_mod
import issue_checker as checker_mod
import handoff
from guard import IssueGuard

# ============ 可调配置 ============
# 在线聊天发送的咨询话术池：通用于教育 / 医美 / 汽车 / 本地生活等各类广告，
# 不写行业词（课程、老师、楼盘…），也不留电话微信。按顺序轮着用，一轮用完再洗牌，
# 同一进程里不会连着发同一句。
CONSULT_TEXTS = [
    "你好，这个怎么收费？",
    "在吗？想了解下详情",
    "这个现在有活动吗？",
    "价格大概多少呀？",
    "我想咨询一下流程",
    "需要提前预约吗？",
    "有优惠吗？怎么领",
    "具体位置在哪？怎么去",
    "你们几点下班？",
    "这个包含哪些内容？",
    "大概多久能办好？",
    "可以先了解再决定吗？",
    "有体验价吗？想先试",
    "现在下单有赠品吗？",
    "这个和别的有啥区别",
    "有没有更划算的方案",
    "支持分期吗？",
    "能开发票吗？",
    "效果怎么样？有案例吗",
    "这周还有名额吗？",
    "需要带什么材料？",
    "有售后保障吗？",
    "支持退换吗？",
    "我先了解下，不着急",
    "方便留个联系方式吗",
    "你们地址发我一下",
    "这个套餐包含几次？",
    "到店再付款可以吗？",
    "我是第一次了解，麻烦说下",
    "想问问具体怎么弄",
]

_CONSULT_USED = set()     # 本轮已经发过的，用完一轮再清空
_CONSULT_LAST = [""]      # 上一句，保证不连续重复


def pick_consult_text():
    """挑一句话术：优先本轮没用过的，避免和上一句相同。"""
    pool = [t for t in CONSULT_TEXTS
            if t not in _CONSULT_USED and t != _CONSULT_LAST[0]]
    if not pool:
        _CONSULT_USED.clear()
        pool = [t for t in CONSULT_TEXTS if t != _CONSULT_LAST[0]] or list(CONSULT_TEXTS)
    text = random.choice(pool)
    _CONSULT_USED.add(text)
    _CONSULT_LAST[0] = text
    return text

# 通用留资表单：随机手机号号段。只放真实在用的段（移动 / 联通 / 电信 / 广电），
# 原来那 10 个全是移动、且集中在 13x/15x/188，连着填几条一眼就是假的。
PHONE_PREFIXES = [
    # 移动
    "134", "135", "136", "137", "138", "139", "150", "151", "152",
    "157", "158", "159", "182", "183", "184", "187", "188",
    # 联通
    "130", "131", "132", "155", "156", "185", "186",
    # 电信
    "133", "153", "180", "181", "189",
]
# 说明：147/178/195/198（移动数据卡、新段）、145/166/167/175/176/196（联通新段）、
# 149/173/177/191/199（电信数据卡、新段）、192（广电）都是真实号段，但日常少见，
# 填表时会显得不像真人手机号，所以不放进随机池。
# 一眼假的尾号：豹子号、顺子号、回文顺子。真实号码里几乎不会连着出现
_PHONE_BAD_TAIL = {
    "0000", "1111", "2222", "3333", "4444", "5555", "6666", "7777", "8888", "9999",
    "1234", "2345", "3456", "4567", "5678", "6789", "0123",
    "4321", "5432", "6543", "7654", "8765", "9876", "3210",
}
_PHONE_USED = set()   # 本次进程里已经用过的号，重试/多轮也不会重复提交
# 单选卡片常见选项文案关键词
OPTION_WORDS = ["本人", "孩子", "岁", "度", "颗", "以内", "以上", "不确定", "男性", "女性", "男", "女", "是", "否"]
# 同一块单选里想优先点哪个：命中这些词就点它，否则点第一个。留空 = 一律点第一个。
OPTION_PREFER = []
# 随机中文名用字
SURNAMES = ["王", "李", "张", "刘", "陈", "杨", "赵", "黄", "周", "吴", "徐", "孙"]
GIVEN_NAMES = ["伟", "芳", "娜", "敏", "静", "磊", "军", "洋", "勇", "艳", "杰", "涛", "明", "超", "雪", "晨"]
# 真正的提交/确认类：表单填完后优先点它，别去点旁边的「获取验证码」
_COMMIT_STRICT = ["提交", "确认提交", "立即提交", "确定", "确认", "下一步",
                  # 留资表单底部的「获取××方案」就是提交动作，必须放进严格组：
                  # 否则同一屏既有「获取验证码」时，宽词表会先命中验证码，表格提交不出去
                  "获取方案", "定制方案", "获取1v1", "获取报价", "获取底价",
                  "获取名额", "落地方案", "获取资料", "获取优惠"]

# 「获取××方案」太长、行业变体太多（获取1v1定制方案 / 免费领专属报价 / 获取爱牙方案），
# 词表列不完，用动词 + 宾语组合兜底。
_CTA_ACT = ("获取", "领取", "免费领", "一键", "立即获取", "立即领取", "预约", "申请")
_CTA_NOUN = ("方案", "报价", "底价", "名额", "资料", "定制")
_CTA_SKIP = ("验证码", "下载", "安装")


def _is_lead_cta(t):
    """是不是「获取××方案」这类提交按钮。

    长度卡 22 字：这类按钮文案短，卡的目的是别命中正文里的长句说明。
    """
    t = (t or "").strip()
    if not t or len(t) > 22:
        return False
    if any(k in t for k in _CTA_SKIP):
        return False
    return any(a in t for a in _CTA_ACT) and any(n in t for n in _CTA_NOUN)


def _find_submit_node(nodes):
    """source 轨定位提交按钮：严格组 → 组合判据 → 宽词表，全程排除验证码按钮。"""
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

# 验证码按钮靠「动词 + 名词」组合定位，不用完整短语：OCR 常把「获取验证码」拆成
# 「获取」「验证码」两行，完整短语就永远匹配不到。
_CODE_ACT = ("获取", "发送", "重发", "重新获取", "免费获取", "立即获取")
_CODE_NOUN = ("验证", "动态码")
# 输入框占位一律排除：「请输入验证码」点下去只会把光标放进输入框
_CODE_SKIP_HINTS = ("请输入", "请填写", "输入手机", "输入验证")


def _find_code_btn(items, nodes=None):
    """定位「获取验证码」类按钮，返回坐标；找不到返回 None。

    整行命中优先；OCR 拆行时把同一水平带的动词行与名词行合成一个按钮，取中点。
    """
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

DEFAULT_ROUNDS = 10  # 0 = 一直跑
TASK_NAME = "快手广告咨询"
APP_BUNDLES = {"kuaishou": "com.jiangjia.gif", "nebula": "com.kuaishou.nebula"}
TASK_BUNDLE = APP_BUNDLES["nebula"]   # 默认极速版，--app 可覆盖
MINUTES = 0.0         # >0 时按时间跑（轮次不参与），到点跑完当前一轮退出

# unknown 页面是否走人在环介入（上报 handoff 服务等标注）；False 则直接兜底退出
HANDOFF_ENABLED = True

# 节奏（秒）——动作后仅留最小起稳时间，间隔尽量短
TAP_GAP = 0.08      # 单次点击 / 输入后最小停顿
POST_OPEN = 0.15    # 跳转 / 进落地页后的起稳等待（底线，再短易误判白屏）
ROUND_GAP = 0.1     # 两轮之间间隔
CLEAN_START = True      # 启动时是否清后台重开 App（GUI 可切，见 --clean-start）
VIDEO_WAIT_MAX = 22.0  # 播放页倒计时最长等待（业务必须看完，不可压）
POLL_GAP = 0.2      # 状态轮询间隔
BROWSE_SWIPES = 1   # 无咨询入口时，落地页上下滑动浏览次数
LEAD_SCROLL_WAIT = 0.15  # 表单上滑到下一屏后的起稳等待（秒）
# 播放页底部转化 / 咨询按钮文案变体
CONSULT_BTNS = ["立即咨询", "在线咨询", "免费咨询", "免费预约", "立即预约", "预约咨询",
                "一键购买", "立即购买", "立即下单", "去购买", "立即抢购",
                "点击并浏览", "浏览15秒", "浏览 15 秒"]
C_KS_BACK = (26, 70)


# 落地页「获取专属方案！/ 免费获取方案」这类转化 CTA：点它才进留资表单。
# 「在线咨询」进的多是咨询预约列表 / 空页，点错门就永远填不上表。
LEAD_CTA = ["获取专属方案", "获取方案", "免费获取方案", "领取专属方案",
            "获取定制方案", "免费获取定制", "获取1v1", "1v1定制",
            "获取专属报价", "免费获取报价", "立即获取方案", "获取专属"]


# ============ 标定坐标（414×896） ============
# L0 任务中心
C_POPUP_CLOSE = (371, 187)      # 运营弹窗右上角 ×（新版任务中心实测，非顶部栏图标位）
C_RED_BALL = (47, 160)          # 发现页左上红包悬浮球 → 任务中心（H5，实测约 4 秒加载）
# L1 播放页咨询按钮（收起态 / 展开态）
C_CONSULT_OPEN = (207, 834)
# H5 顶部三按钮（source 实测中心）
C_BACK = (31, 70)
# H5 容器导航栏次左「×」：关掉整页（左「<」只退内部一层，弹层页按这个才出得去）
C_H5_CLOSE = (78, 71)
# 第三方 App 顶部「返回快手 / 快手极速版」小字条（左上角固定点，多帧 OCR 实测中心 ≈(46,38)）
C_BACK_KS = (46, 38)
# 播放页胶囊关闭 × 与激励弹窗「领取奖励」
C_CAPSULE_X = (186, 78)
# 在线聊天
C_INPUT = (107, 826)
C_RETURN = (361, 794)
C_KB_HIDE = (207, 300)      # 会话页点消息区空白收键盘，键盘收回后发送键回到底栏           # 键盘换行/Return = 发送
# 空结果页
C_REFRESH = (207, 594)
# 快手系前台 App bundleId（普通快手 + 极速版）；不在此集合即视为跳到第三方 App
KUAISHOU_BUNDLES = {"com.kuaishou.nebula", "com.jiangjia.gif"}

# ============ 异常弹窗兜底配置（GUARD） ============
ISSUES = [
    {"name": "城市切换询问", "keywords": ["是否切换"],
     "points": [{"action": "tap", "x": 127, "y": 509, "label": "取消"}],
     "max_rounds": 2, "note": "定位城市弹窗，点取消保持原城市"},
    {"name": "详情页挽留卡", "keywords": ["确定放弃", "学习机会吗", "查看课程详情"],
     "points": [{"action": "tap", "x": 339, "y": 415, "label": "关闭"}],
     "max_rounds": 3,
     "note": "H5 落地页「确定放弃学习机会吗」卡：点右上角 × 关掉就走，"
             "不点「继续浏览」，那会留在详情页里耗时间"},
    {"name": "离开挽留弹窗", "keywords": ["继续浏览"],
     "points": [{"action": "tap", "x": 137, "y": 612, "label": "继续浏览"}],
     "max_rounds": 2, "note": "只给广告页那张挽留卡用：点继续浏览关掉"},
    {"name": "定位授权弹窗", "keywords": ["想使用你当前的位置", "精确位置", "使用你的位置",
                                     "获取你的位置", "允许访问位置", "想访问你的位置"],
     "points": [{"action": "tap", "x": 274, "y": 508, "label": "允许"}],
     "max_rounds": 50, "note": "定位授权一律点「允许」（真机标定 274,508）；系统弹窗挡整页，不做轮次上限"
                              "主路径走 handle_popup 的 location 规则（纯 OCR 判定）"},
    {"name": "再看1个金币弹窗", "keywords": ["再看1个", "再看一个"],
     "points": [{"action": "tap", "x": 208, "y": 515, "label": "领取奖励接下一"}],
     "max_rounds": 30, "note": "「再看1个·最高领3000金币」浮层的兜底处置（正常路径由 run_ad 的 promo 分支接管）；点 × 会回任务中心断链"},
]
GUARD = IssueGuard(ISSUES, quick, ocr_mod=ocr_mod, checker_mod=checker_mod,
                   post_action_sleep=0.1, recheck_gap=0.1)


# ============ 辅助 ============
SHOT_DIR = os.path.join(ROOT, "data", "shobs")
_reported_fp = set()  # 本轮已上报待办的页面指纹（去重）
_HANDOFF_DOWN_UNTIL = 0.0  # handoff 服务不可达后的冷却截止，避免每轮白等一次探测


# 日志级别归类：ERR 失败 > WARN 异常但继续 > PAGE 页面判定 > ACT 动作 > OK 完成
_LOG_RULES = (
    ("ERR", ("失败", "异常", "错误", "不可达", "抓不到", "没生效", "不可用", "超时")),
    ("WARN", ("未找到", "没有", "为空", "跳过", "放弃", "无进展", "仍是", "过头",
              "未确认", "不够", "超过", "降级", "未回")),
    ("PAGE", ("判为", "类型", "页面", "落地", "层级", "判成")),
    ("ACT", ("已点", "已填", "已勾", "已滑", "已清理", "已回", "点击", "随机点",
             "滑动", "填入", "退回", "发送", "点开", "点选")),
    ("OK", ("完成", "结束", "成功", "跑满")),
)


def log(msg, tag=None):
    """统一日志行：``[时:分:秒] [级别] 正文``，缩进按 2 空格层级对齐。

    级别按内容自动归类，也可显式传 ERR / WARN / PAGE / ACT / OK / SEP / INFO。
    """
    txt = str(msg)
    if tag is None:
        if txt.strip().startswith(("---", "===", ">>>")):
            tag = "SEP"
        else:
            tag = next((t for t, words in _LOG_RULES if any(w in txt for w in words)), "INFO")
    depth = max(0, (len(txt) - len(txt.lstrip(" "))) // 2)
    print(f"[{time.strftime('%H:%M:%S')}] [{tag:<4}] {'  ' * depth}{txt.strip()}", flush=True)




def shot_items(settle=True):
    """截图并识别，返回 OcrItem 列表；失败返回空列表。

    settle=True 时顺手把弹窗类异常清掉（见 _settle_frame）：弹窗在任何页面都可能冒出来，
    挂在唯一 OCR 出口上，所有调用点自动都有这层保护，不用各自记得处理。
    内部需要"只看一帧不要动"的地方传 settle=False。
    """
    data, err = quick.shot_bytes()
    if err or not data:
        return []
    try:
        items = ocr_mod.recognize(data)
    except Exception:
        return []
    return _settle_frame(items) if settle else items








def _source_xml():
    """拉取当前页面 WDA source XML 文本；失败返回空串。"""
    try:
        r = quick._req("GET", f"/session/{quick.session()}/source", timeout=15)
        return r.get("value", "") if isinstance(r, dict) else ""
    except Exception:
        return ""


def _xml_attr(tag, key):
    m = re.search(rf'{key}="([^"]*)"', tag)
    return m.group(1) if m else None


def _parse_nodes(xml):
    """解析 source XML 标签为节点列表；visible=false 的隐藏层直接丢弃。

    WebView 常整层复制一份隐藏副本，不过滤会让隐藏输入框 / 卡片污染结构统计。
    """
    nodes = []
    for tag in re.findall(r"<XCUIElementType\w+\b[^>]*>", xml or ""):
        def num(k):
            v = _xml_attr(tag, k)
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        x, y, w, h = num("x"), num("y"), num("width"), num("height")
        if None in (x, y, w, h):
            continue
        visible = (_xml_attr(tag, "visible") or "true").lower() != "false"
        if not visible:
            continue
        nodes.append({
            "type": _xml_attr(tag, "type") or "",
            "name": _xml_attr(tag, "name") or "",
            "value": _xml_attr(tag, "value") or "",
            "placeholder": _xml_attr(tag, "placeholderValue") or "",
            "visible": visible,
            "center": (int(x + w / 2), int(y + h / 2)),
            "x": x, "y": y, "w": w, "h": h,
        })
    return nodes


def _xml_nodes():
    """解析 source XML，返回可见元素字典列表（type/name/value/placeholder/center/矩形）。"""
    return _parse_nodes(_source_xml())








def close_appstore(items=None, nodes=None):
    """App Store 产品详情 / 截图画廊：只点「完成」退出，不做返回 / 手势。

    「完成」的位置每版都不同（产品详情页实测在左侧 (35,103)，画廊页在右上
    (383,85)），所以一律取 OCR 文字中心；OCR 漏字才退回 source 的 Button。
    点完必须复核一次：还在 App Store 就返回 False 让上层放弃这一层，
    绝不原地重试——原地反复点「完成」正是之前卡成死循环的原因。
    """
    items = items if items is not None else shot_items()
    nodes = nodes if nodes is not None else _xml_nodes()
    pos = None
    cands = [it for it in items if (it.text or "").strip() == "完成"]
    if cands:
        pos = min(cands, key=lambda it: it.center[1]).center
    if pos is None:
        pos = next((n["center"] for n in nodes
                    if n["type"] == "XCUIElementTypeButton"
                    and "完成" in (n["name"] or "")), None)
    if pos is None:
        log("  App Store 页：没找到「完成」，不乱点")
        return False
    quick.tap2(int(pos[0]), int(pos[1]))
    log(f"  App Store 页：点「完成」({int(pos[0])},{int(pos[1])}) 退出")
    time.sleep(0.6)
    if _looks_appstore(shot_items()):
        log("  「完成」点了页面没退掉，放弃这层，不在原地重试")
        return False
    return True


_AD_ICON_WORDS = ("negative", "feedback", "report", "warn", "alert", "info", "more", "share")


# 占位特征词：旁挂文字只有含这些才视为输入框占位，避免误关联到标题 / 评分
_PLACEHOLDER_HINTS = ["请输入", "手机", "电话", "姓名", "名字", "称呼", "联系方式", "验证码", "城市", "地区"]


def _is_placeholder_text(t):
    t = t or ""
    return any(k in t for k in _PLACEHOLDER_HINTS)


def _field_hint(n, nodes):
    """取输入框的占位 / 标签提示词：优先自身属性，其次同行旁挂占位文字。"""
    h = (n["placeholder"] + n["name"] + n["value"]).strip()
    if h:
        return h.lower()
    sib = next((s["name"] or s["value"] for s in nodes
                if s["type"] == "XCUIElementTypeStaticText"
                and abs(s["y"] - n["y"]) < 12 and _is_placeholder_text(s["name"] or s["value"])), "")
    return sib.lower()


def _field_eid(placeholder):
    """按占位词用 xpath 定位 TextField element id；查不到返回 None。

    依次匹配 value / name / label 属性；placeholderValue 属性 xpath 查不到，不查。
    """
    if not placeholder:
        return None
    # 脱敏回显的框 value 已是 192****4229，只有 placeholderValue 还留着「请输入您的电话」，
    # 所以这个属性必须查（实测能查到，旧注释说查不到是错的）
    for attr in ("placeholderValue", "value", "name", "label"):
        eid = quick.find_by_xpath(f'//XCUIElementTypeTextField[@{attr}="{placeholder}"]')
        if eid:
            return eid
    return None


# 本轮有没有聚焦过输入框（= 有没有把键盘弹出来）。只有弹过才需要收，
# 没弹过还去点「完成」，容易点到页面自己的按钮。
_KB_OPENED = False


def _kb_done_button(nodes):
    """找键盘自带工具条上的「完成 / Done」。

    iOS 键盘上方那条 accessory bar 固定带一个「完成」，点它是最干净的方式：
    不用点空白、不会误触页面元素。约束 y > 380（屏幕下半部分），避免命中的是
    页面自己的「完成」（App Store 左上角那个）。
    """
    for n in nodes or []:
        if n.get("type") != "XCUIElementTypeButton":
            continue
        t = ((n.get("name") or "") + " " + (n.get("value") or "")).replace(" ", "")
        if t in ("完成", "Done", "收起", "收起键盘") and n["center"][1] > 380:
            return n
    return None


def _hide_keyboard(settle=0.6):
    """前置动作弹过键盘，就点键盘上的「完成」把它收起来，然后等一下。

    只做这一件事：不点空白、也不信 keyboard/dismiss 的返回值（实测它返回成功
    但键盘不动）。键盘弹着时整页上移 200pt，提交按钮要么被盖住、要么坐标对不上，
    这时候点提交就是空点。
    """
    global _KB_OPENED
    if not _KB_OPENED:
        return True                          # 这轮没弹过键盘，不用收
    _KB_OPENED = False
    btn = _kb_done_button(_xml_nodes())
    if btn is None:
        # 有的表单键盘上没有「完成」，只点输入框外侧空白收键盘
        log("  没找到键盘上的「完成」，点空白处收键盘")
        quick.tap2(207, 300)
        time.sleep(0.4)
        if quick.keyboard_shown():
            quick.tap2(207, 260)
            time.sleep(0.4)
        return True
    quick.tap2(*[int(v) for v in btn["center"]])
    log("  键盘收起了（点「完成」%d,%d）" % (int(btn["center"][0]), int(btn["center"][1])))
    time.sleep(settle)
    return True


def _fill_field(n, text, eid=None):
    """聚焦并写入一个输入框，成功返回 True。

    H5 表单的值由前端 JS 托管：WDA 的 set_value 改了 DOM 会被覆盖回去（实测返回成功
    但读回没变）。可靠链路是「标准 clear 端点清空 → 真实键盘输入」，
    set_value 只在拿不到 element id、只能按坐标时作兜底。
    """
    global _KB_OPENED
    _KB_OPENED = True          # 聚焦输入框 → 键盘弹出来了，收尾要记得收
    target = _field_eid(n["placeholder"] or n["value"]) or eid
    if target:
        quick.click(target)
        quick.set_value(target, "")                       # 普通框这一步就清干净了
        quick._req("POST", f"/session/{quick.session()}/element/{target}/clear",
                   None, timeout=10)                     # 受控框只能靠这个端点清
        quick.keys(text)                                 # 真实按键，前端才会收到
        return True
    quick.tap2(*n["center"])
    quick.keys(text)
    return True






# 「允许」按钮的文案每版 iOS 都不一样，必须用包含匹配；
# 但 "不允许" 里也含 "允许"，所以先排掉否定词，否则会把弹窗点成拒绝。
_ALLOW_DENY = ("不允许", "拒绝", "暂不", "以后", "Don't", "Never", "不允许一次")

_ALLOW_OK = ("使用App时允许", "使用App期间允许", "使用期间允许", "仅使用期间",
             "允许一次", "允许使用", "允许", "同意", "好", "确定", "Allow", "OK")


def _is_allow(name):
    """这个文案是不是「允许」类按钮。"""
    t = (name or "").strip()
    if not t:
        return False
    if any(d in t for d in _ALLOW_DENY):
        return False
    return any(k in t for k in _ALLOW_OK)


def grant_system_alert(items=None):
    """关掉 iOS 系统弹窗（定位 / 通知）。

    这类 Alert 是系统的，不属于落地页正文；每点一次「去看看」进一层 H5 都会重弹一次，
    不处理会把后面的滑动、点击全挡住，表现就是"这一页怎么都不动"。

    先用现成的 OCR 结果筛一遍：Alert 文案会出现在 OCR 里，没有就不去拉 source
    （source 一次约 1.1s，整帧 OCR 约 3.3s，这个顺序能省一次 source）。

    :return: True 已点掉；False 找到了但点不动；None 当前没有系统弹窗。
    """
    # 系统弹窗不进 /source 元素树（WKWebView 的定位框尤其如此），旧实现靠
    # XCUIElementTypeAlert 判定，树里找不到就 return None，于是弹窗一直挡着。
    # 统一改走 handle_popup：纯 OCR 判定 + OCR 定位 + 固定坐标兜底。
    return True if handle_popup(items, kinds=("location", "notify", "paste")) else None


_POPUP_MARKS = ("被福利砸中", "被好运砸中", "试听课程机会", "恭喜您！被福利")
_POPUP_BTNS = ("查看详情", "立即领取", "免费领取", "立即咨询", "立即预约", "马上领取")


def open_popup_main(items=None):
    """落地页营销弹窗（「恭喜您！被福利砸中了」）优先点主按钮。

    这类弹窗的主按钮基本都直接进广告主的咨询会话，比关掉有价值；找到主按钮就点，
    点完让上层重新判页面。按钮找不到才交给 close_popup 的关闭逻辑。

    :return: True 点过；False 有弹窗但没有可点主按钮；None 当前没有这类弹窗。
    """
    # 统一走 handle_popup（规则表里的 welfare 分支，点主按钮进咨询，不是关掉）
    return True if handle_popup(items, kinds=("welfare",), verify=False) else None


# ============ 统一弹窗处理：所有弹窗一个入口 ============
# 系统弹窗（定位 / 通知 / 粘贴）是系统层 UI，不进 /source 元素树，
# 所以这里一律靠 OCR 文案判定、OCR 找按钮、固定坐标兜底，不依赖 source。
# 位置类一律点「允许」：_is_allow() 已把「不允许 / 拒绝 / 暂不」排在前面排除，
# 不会出现 "允许" in "不允许" 而点成拒绝的情况。
C_ALLOW_LOC = (274, 508)   # 系统定位弹窗右按钮「允许」中心（414x896，真机截图标定）

POPUP_RULES = (
    # 挽留弹窗优先级最高：倒计时没走完就点了胶囊 × 会弹「再看N秒可得X金币」+「继续观看」，
    # 这是竞态异常，不是营销弹窗。这里必须点「继续观看」把播放接回去；
    # 一旦漏掉（或被后面的 coin/marketing 分支点 × / 关闭），广告会被整条关掉，
    # 链断在这儿，收尾换条也换不动，主循环只能退出。
    {"kind": "resume",
     "any": ("继续观看", "继续播放", "点击继续"),
     "buttons": ("继续观看", "继续播放", "点击继续"), "act": "text"},
    # 位置授权优先级最高：它挡住整页，还会把页面误判成 goods / unknown
    {"kind": "location", "all": ("位置",),
     "any": ("想使用", "想访问", "获取你的位置", "获取您的位置", "允许访问位置"),
     "act": "allow", "fallback": C_ALLOW_LOC},
    {"kind": "notify",
     "any": ("想给您发送通知", "想给你发送通知", "想要发送通知", "想推送通知", "发送通知"),
     "act": "allow", "fallback": C_ALLOW_LOC},
    {"kind": "paste", "any": ("允许粘贴", "粘贴自"), "act": "allow"},
    {"kind": "quit", "any": ("确定退出", "退出直播", "确定要退出"),
     "buttons": ("确定", "退出"), "act": "text"},
    {"kind": "leave", "any": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"),
     "buttons": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"), "act": "text"},
    {"kind": "privacy", "any": ("我已阅读并同意", "阅读并同意", "同意并继续"),
     "buttons": ("同意并继续", "同意", "我知道了"), "act": "text"},
    {"kind": "welfare", "any": _POPUP_MARKS, "buttons": _POPUP_BTNS, "act": "main"},
    {"kind": "coin", "any": ("瓜分金币", "开心收下", "恭喜获得", "金币已到账"),
     "buttons": ("开心收下", "知道了", "立即领取"), "act": "text"},
    {"kind": "rate", "any": ("给我们评分", "请为快手评分", "喜欢快手吗", "前往 App Store 评分"),
     "buttons": ("以后再说", "暂不", "关闭"), "act": "text"},
)

_VERIFY_ONCE = set()   # 已确认「点了会消失」的弹窗类型，之后不再重复验证（省一次 3 秒 OCR）

# 同一弹窗连点几次还在，就当它点不动，别在每一帧上反复点
_POPUP_STUCK = {"kind": None, "n": 0}


def _settle_frame(items):
    """每次 OCR 之后顺手清一层弹窗；命中就点掉并重抓一帧（最多两轮）。

    弹窗在任何页面都可能出现，所以放在唯一 OCR 出口上，而不是散在各流程里。
    没弹窗时只是一次词表匹配，微秒级；命中才多花一帧截图。
    resume（倒计时被提前掐断的挽留层）只点不睡：等待交给 wait_countdown / 主循环，
    否则填表途中会平白卡十几秒。
    """
    for _ in range(2):
        if not items:
            return items
        h = _match_popup(items)
        if not h:
            _POPUP_STUCK["kind"], _POPUP_STUCK["n"] = None, 0
            return items
        kind = h["kind"]
        if _POPUP_STUCK["kind"] == kind:
            _POPUP_STUCK["n"] += 1
            if _POPUP_STUCK["n"] >= 3:
                log(f"  弹窗「{kind}」连点 {_POPUP_STUCK['n']} 次还在，先不动它")
                return items
        else:
            _POPUP_STUCK["kind"], _POPUP_STUCK["n"] = kind, 1
        log(f"  弹窗「{kind}」→ 点「{h['label'][:8]}」({h['x']},{h['y']}) via={h['via']}")
        quick.tap2(h["x"], h["y"])
        time.sleep(0.9)
        items = shot_items(settle=False)
    return items


def _popup_text(items):
    return " ".join((i.text or "") for i in items)


def _popup_match(rule, items):
    txt = _popup_text(items)
    if rule.get("all") and not all(k in txt for k in rule["all"]):
        return False
    return any(k in txt for k in rule.get("any", ()))


def _popup_button(rule, items):
    """按规则选按钮 → (x, y, 文案, 来源)；找不到返回 None。"""
    act = rule["act"]
    if act == "allow":
        # 「允许」「使用App时允许」「允许一次」都算；「不允许」被 _is_allow 排掉。
        # 两个按钮都在时取最靠右的（iOS 的「允许」在右）。
        cands = [i for i in items if _is_allow(i.text)]
        if cands:
            it = max(cands, key=lambda i: i.center[0])
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
        if rule.get("fallback"):
            return rule["fallback"][0], rule["fallback"][1], "允许", "coord"
        return None
    if act == "main":
        cands = [i for i in items
                 if any(k in (i.text or "") for k in rule["buttons"])
                 and 380 <= i.center[1] <= 760]
        if not cands:
            return None
        it = max(cands, key=lambda i: i.center[1])   # 主按钮在弹窗底部
        return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    for kw in rule.get("buttons", ()):
        cands = [i for i in items
                 if kw in (i.text or "") and not any(d in (i.text or "") for d in _ALLOW_DENY)]
        if cands:
            it = min(cands, key=lambda i: len(i.text or ""))
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    return None


def _match_popup(items, kinds=None):
    """纯判定：这一帧里有没有要处理的弹窗。返回 {kind,x,y,label,via} 或 None。

    不抓帧、不点击、不睡眠 —— 判定和执行分开，才能挂在每次 OCR 后面白跑一次。
    """
    if not items:
        return None
    for rule in POPUP_RULES:
        kind = rule["kind"]
        if kinds and kind not in kinds:
            continue
        if not _popup_match(rule, items):
            continue
        got = _popup_button(rule, items)
        if not got:
            continue          # 认得但没按钮：跳过这条规则，别挡住后面的
        x, y, label, via = got
        return {"kind": kind, "x": x, "y": y, "label": label, "via": via}
    return None


def handle_popup(items=None, kinds=None, verify=None):
    """统一弹窗处理：认弹窗 → 选按钮 → 点 → （首次）确认消失。

    :param items: 复用上层这一帧的 OCR 结果；不给就现截一帧
    :param kinds: 只处理这些 kind（旧函数改壳时限定范围用）
    :param verify: 是否验证消失；默认只在某类弹窗第一次出现时验证
    :return: 处理掉的 kind 字符串；没有弹窗返回 None
    """
    items = items if items is not None else shot_items(settle=False)
    h = _match_popup(items, kinds)
    if not h:
        return None
    kind = h["kind"]
    log(f"  弹窗「{kind}」→ 点「{h['label'][:8]}」({h['x']},{h['y']}) via={h['via']}")
    quick.tap2(h["x"], h["y"])
    time.sleep(0.9)
    do_verify = verify if verify is not None else (kind not in _VERIFY_ONCE)
    if do_verify:
        after = shot_items(settle=False)
        rule = next(r for r in POPUP_RULES if r["kind"] == kind)
        if not _popup_match(rule, after):
            _VERIFY_ONCE.add(kind)
            log(f"  弹窗「{kind}」已消失")
        else:
            log(f"  弹窗「{kind}」点完还在，交给上层重判")
    return kind


# 商户聚合流：列表页（多张商户卡片 + 去看看/立即领取），不是单页留资表单








_RULES_CLOSE = ("我知道了", "知道了", "关闭", "返回", "返回快手")




def close_rules(items=None):
    """退出规则说明层：先点「我知道了 / 关闭」，没有就点左上返回。"""
    items = items if items is not None else shot_items()
    btn = hit(items, _RULES_CLOSE)
    if btn is not None and btn.center[1] > 120:
        quick.tap2(*[int(v) for v in btn.center])
        log(f"  规则说明：点「{btn.text[:10]}」关闭")
    else:
        quick.tap2(*C_BACK)
        log("  规则说明：点左上返回")
    time.sleep(0.7)
    return True












def _capsule_zone_text():
    """单独识别屏幕顶部胶囊条（y 4.5%~12.5%、左侧 60% 宽）。

    全屏 OCR 会把胶囊和视频顶部的大字标题合并/吞掉，这一块裁出来放大两倍还能读出来。
    """
    import io as _io
    from PIL import Image
    data, err = quick.shot_bytes()
    if err or not data:
        return ""
    try:
        im = Image.open(_io.BytesIO(data))
        w, h = im.size
        crop = im.crop((0, int(h * 0.045), int(w * 0.60), int(h * 0.125)))
        crop = crop.resize((crop.width * 2, crop.height * 2))
        buf = _io.BytesIO()
        crop.save(buf, format="PNG")
        return " ".join(it.text or "" for it in ocr_mod.recognize(buf.getvalue()))
    except Exception:
        return ""








_CAPSULE_X_CANDIDATES = (151, 270)   # 胶囊文字长短不同，× 落在这两个位置之一（实测）
CAPSULE_Y = 78
RESUME_HOLD = 10.0     # 恢复播放后先让倒计时重新走这么久，再去关胶囊，别刚恢复就掐掉
# 直播间「主播新人券」红包弹窗：模态层，它在的时候任何点击都被吃掉（右上角 ×、
# 弹窗自己的 ×、底部按钮全无反应）。实测 (207,606) 是它 × 的响应区，(207,625) 是备位。
C_LIVE_PROMO_X = (207, 606)
C_LIVE_PROMO_X_ALT = (207, 625)
LIVE_PROMO_WORDS = ["主播新人券", "新人券", "领取后自动关注"]
# 直播间右上角 × = source 里的 name='退出直播' 原生按钮（24×24，中心实测 (391,67)）。
# 点它确实生效：会弹出「再看1个·最高领3000金币」浮层压在直播画面上——
# 因为浮层是盖着的、直播文字还读得到，只判 classify 会以为"没退"，这点踩过坑。
# 所以点完 X 必须接着看浮层、点「领取奖励」，那条广告接上了才算真的走了。
C_LIVE_EXIT_X = (391, 67)
LIVE_EXIT_X_ALTS = ((391, 55), (385, 61))

# 「再看1个 · 最高领3000金币」浮层：**别点它的 ×**。实测 × 会把浮层连同广告一起关掉、
# 直接掉回任务中心，广告链断在这里。要点「领取奖励」——领完这条才接得上下一条广告，
# 它打开的往往就是下一条咨询类广告的落地页。
C_WATCH_PROMO_REWARD = (208, 515)




def _page_key(items):
    return "|".join((it.text or "")[:12] for it in items[:6])


def _capsule_tap_fallback(items):
    """胶囊被视频顶部大字压住、整帧 OCR 读不到时：在顶部文字带试两个 × 位置。

    y≈78 在文字带上，点不中也不会落到画面中央，不会把播放点成暂停弹「继续观看」。
    上滑这条路在这类广告页实测无效，别用。
    """
    key = _page_key(items)
    for x in _CAPSULE_X_CANDIDATES:
        quick.tap2(int(x), CAPSULE_Y)
        time.sleep(POST_OPEN + 0.4)
        after = shot_items()
        if _page_key(after) != key:
            log(f"  胶囊读不到，点顶部 ({x},{CAPSULE_Y}) 生效，页面已切换")
            return True
    log("  顶部两个候选位都没生效，本条不再硬试")
    return False


def _capsule_close_pos(it):
    """胶囊 × 的真实位置：整条文字右边缘往里收，写死坐标在胶囊变短/换行时会点偏。"""
    xs = [p[0] for p in (it.box or [])]
    if xs:
        return max(xs) - 10, it.center[1]
    return it.center[0] + 40, it.center[1]


def _resume_play(items=None):
    """播放被暂停会弹「继续观看」：不点掉它，倒计时永远不走，白等满上限。"""
    items = items if items is not None else shot_items()
    btn = hit(items, RESUME_WORDS)
    if btn is None:
        return False
    quick.tap2(int(btn.center[0]), int(btn.center[1]))
    time.sleep(POST_OPEN)
    log("  点到「继续观看」，已恢复播放")
    return True


def _hold_seconds(items):
    """「再看11秒可得508金币」挽留弹窗里的剩余秒数；没有这个弹窗返回 None。

    倒计时没走完就点胶囊 ×，快手会把这个弹窗甩出来。它不是失败，是一句
    "还差 11 秒"——读出来，等够再点，这条就还能领到，不用白扔掉整轮。
    """
    # 正常倒计时胶囊也写「18s后可领取758金币」，那不是挽留弹窗。
    # 唯一的区别是有没有「继续观看」按钮 —— 必须同时命中才算，否则整条链会被
    # 误判成"倒计时没走完"，每条广告都卡在等待里。
    if hit(items, ["继续观看", "继续播放", "继续看"]) is None:
        return None
    for it in items:
        t = (it.text or "").replace(" ", "")
        m = (re.search(r"再看(\d+)秒", t)
             or re.search(r"(\d+)秒后可得", t)
             or re.search(r"(\d+)s后", t))
        if m:
            return int(m.group(1))
    return None


def _resume_hold(items):
    """点「继续观看」关掉挽留弹窗，把剩下的秒数等完，返回剩余秒数。"""
    sec = _hold_seconds(items)
    btn = hit(items, ["继续观看", "继续播放", "继续看"])
    if btn is None:
        return sec
    quick.tap2(*[int(v) for v in btn.center])
    wait = min((sec if sec is not None else 5) + 2, 40)
    log(f"  胶囊点早了，弹「再看{sec}秒」：点继续观看，等 {wait} 秒再领")
    time.sleep(wait)
    return sec




def wait_countdown(max_wait=None):
    """等播放页倒计时结束。

    走完胶囊变「已成功领取」才往下走。不额外 sleep：截一帧 + OCR 本身就要 3 秒多，
    那就是天然的轮询间隔，再叠 2 秒只会把每轮拖到 5 秒多，22 秒上限里只能看 4 次。

    连看两帧都没有倒计时胶囊，说明当前根本不是播放页（多半退到了中间页），
    这时直接返回，别在非播放页空等满 22 秒。

    :return: True 倒计时走完或等满上限（一直在播放页）；False 当前不在播放页。
    """
    deadline = time.time() + (max_wait or VIDEO_WAIT_MAX)
    items = shot_items()
    frames = 0
    src_probes = 0      # /source 一次 10 秒：等待期最多探两次，其余靠 OCR + 顶部条
    while time.time() < deadline:
        # 弹窗（定位/通知/营销）会盖住胶囊，导致「两帧没胶囊 → 判不是播放页 → 切下一条」白扔广告
        if handle_popup(items, verify=False):
            items = shot_items()
            continue
        if _resume_play(items):
            items = shot_items()
            continue
        if _countdown_done(items):
            log("  倒计时已结束")
            return True
        if not _has_countdown_capsule(items):
            # OCR 读不到胶囊时先问 source：胶囊是原生 Button，name 就是全文案，
            # 视频大字压不住它。OCR 读空、source 里却明摆着「6s后可领取575金币」，
            # 那就是还在倒计时 —— 这时候绝不能当成"不是播放页"直接返回，
            # 否则 6 秒没走完就切下一条，这一条白看。
            src_probes += 1
            cap = _capsule_from_nodes() if src_probes <= 2 else None
            if cap is not None:
                if not _capsule_pending(cap.get("text")):
                    log("  倒计时已结束（source：%s）" % (cap.get("text") or "")[:16])
                    return True
                frames = 0            # 还在倒计时，只是 OCR 没读到，继续等
                items = shot_items()
                continue
            # 全帧读不到胶囊（被视频大字压住）时补一次顶部条识别，否则只能空等到超时
            zone = _capsule_zone_text()
            if "成功领取" in zone:
                log(f"  倒计时已结束（顶部条：{zone[:18]}）")
                return True
            if _is_capsule_text(zone):
                frames = 0        # 胶囊确实还在，只是整帧没读到，继续等
        frames += 1
        if frames >= 2 and not _has_countdown_capsule(items):
            log("  两帧都没有倒计时胶囊，当前不是播放页，停止等待")
            return False
        items = shot_items()
    log("  倒计时等待超时，继续往下走")
    return True




def _in_chat(items):
    """是不是已经在咨询会话里。

    词表优先；百度系客服浮层只有「客服在线为您服务 / 请您输入 / 发送」三件套，
    OCR 常读不全，所以再用「有发送键 + 有输入或欢迎语」兜一层。
    裸「发送」不进 _CHAT_WORDS（播放页评论区也有），只在这里组合判定。
    """
    if hit(items, _CHAT_WORDS) is not None:
        return True
    txt = " ".join((i.text or "") for i in items)
    return "发送" in txt and ("输入" in txt or "解答" in txt)


def handle_chat():
    """在线聊天：source 定位输入框（取屏幕下半部可编辑节点）→ 注入话术 → 回车发送。

    会话页输入框横跨整条底栏，固定坐标可能点在文字提示上，所以优先按节点定位，
    抓不到再退回固定坐标。
    """
    nodes = _xml_nodes() or []
    box = next((n for n in nodes
                if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField")
                and n["center"][1] > 700), None)
    pos = box["center"] if box else C_INPUT
    quick.tap2(*pos)
    text = pick_consult_text()
    quick.keys(text)
    # 先把键盘收回去：键盘弹起时整页上移，「发送」的位置跟着键盘高度变；收回去后
    # 输入栏回到底栏固定位置，点它才是真正的发送键（C_RETURN 那个位置是「换行」）。
    quick.tap2(*C_KB_HIDE)
    time.sleep(0.9)
    nodes = _xml_nodes() or []
    send = next((n for n in nodes if (n["name"] or "").strip() in ("发送", "发送消息", "Send")), None)
    if send is not None:
        send_pos = send["center"]
    else:
        btn = hit(shot_items(), ["发送", "Send"])
        send_pos = btn.center if btn is not None else C_RETURN
    quick.tap2(int(send_pos[0]), int(send_pos[1]))
    time.sleep(0.3)
    # 发出去后输入框会回到占位符；还留着话术说明没发成功
    tail = _xml_nodes() or []
    box2 = next((n for n in tail
                 if n["type"] in ("XCUIElementTypeTextView", "XCUIElementTypeTextField")
                 and n["center"][1] > 400), None)
    if box2 is not None and text[:6] in (box2["value"] or ""):
        log("  话术还留在输入框里，没发出去")
        return False
    log(f"  在线咨询已发送（发送键 {send_pos}）：{text}")
    time.sleep(POST_OPEN)
    return True


def gen_phone():
    """随机生成 11 位手机号，尽量贴近真实号码。

    真号结构是 3 位号段 + 4 位 HLR 地区码 + 4 位用户号：
      - 号段取真实在用的（移动/联通/电信/广电都有），不再清一色 138/139；
      - 4-7 位地区码取 1000-9999，真实号里这段几乎不会是 0000 这种；
      - 末 4 位排除 0000 / 8888 / 1234 这类豹子顺子；
      - 进程内去重，同一轮里不会两次填同一个号。
    """
    for _ in range(50):
        num = (random.choice(PHONE_PREFIXES)
               + "%04d" % random.randint(1000, 9999)
               + "%04d" % random.randint(0, 9999))
        if num[-4:] in _PHONE_BAD_TAIL or num in _PHONE_USED:
            continue
        _PHONE_USED.add(num)
        return num
    # 极端情况（连续 50 次都撞）兜一个不带豹子尾的
    num = (random.choice(PHONE_PREFIXES)
           + "%04d" % random.randint(1000, 9999)
           + "%04d" % random.randint(1, 9998))
    _PHONE_USED.add(num)
    return num


def gen_name():
    """随机生成中文名。"""
    return random.choice(SURNAMES) + random.choice(GIVEN_NAMES)




_NOISE_WORDS = ("km", "公里", "￥", "¥", "预约", "收藏", "导航", "电话", "评分",
                "★", "已售", "人均", "营业", "评价", "推荐", "详情", "抢购")


def _not_option_label(t):
    """商户卡片 / 价格 / 距离这类同排等宽文字不是选项，别误点。

    真机踩到的坑：留资表单下面紧接「为您精选推荐」的商户卡片，★4.4 / 11.7km /
    ￥1 / 预约 也排成整齐一行，几何分组会把它们当成一组，第一下就点到「预约」。
    """
    tl = (t or "").lower()
    if any(w in tl for w in _NOISE_WORDS):
        return True
    if re.match(r"^[\d.,%]+$", t or ""):     # 4.4 / 11.7 / 220 这种纯数字
        return True
    return False


# 表单字段标题词：只用来确认"这一行确实是某字段的档位"，不参与选项识别
_FORM_TITLE_WORDS = ("年龄", "预算", "时间", "数量", "性别", "意向", "城市", "方案",
                     "收入", "职业", "学历", "程度", "面积", "车型", "品牌", "门店",
                     "姓名", "人数", "区域", "部位", "症状")


def _under_form_title(y, items):
    """这一行选项正上方 22~115pt 有没有表单标题（带 * 或含字段词）。

    真机踩到的坑：页头「齿科答疑 / 定制服务 / 官方导购」和下面的商户卡片
    「★4.4 / 11.7km / 预约」也排成整齐一行，纯几何会把它们当成单选组点下去。
    """
    for it in items:
        t = (it.text or "").strip()
        dy = y - it.center[1]
        if not (22 <= dy <= 115):
            continue
        if t.startswith("*") or any(w in t for w in _FORM_TITLE_WORDS):
            return True
    return False


def _ocr_option_rows(items):
    """从 OCR 结果里按「同一行几个等宽短文本」聚出单选组，不依赖 source。

    和 source 轨的 _geom_option_rows 同一个思路，只是坐标来源换成文字框。
    表单档位文案列不完（1-3颗 / 5千-1万 / 1年以上），但排布是同一行等距几列。
    封闭 WebView 抓不到 source 时，这是唯一能一次把每组都点上的路径 ——
    原来只取「第一个命中选项词的」，点完年龄之后，数量 / 预算 / 时间三组永远轮不到。
    """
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
        if max(ws) - min(ws) > 40:          # 「标题 + 右侧值」这种宽度差很大
            continue
        gaps = [row[i + 1]["l"] - row[i]["r"] for i in range(len(row) - 1)]
        if any(g < 6 or g > 200 for g in gaps):
            continue
        if max(gaps) - min(gaps) > 16:      # 选项是等距排列，标题 + 值不会
            continue
        out.append(row)
    return out


# 必填标签（标题）排除词，避免把字段标题当成选项点
_OPTION_TITLE_WORDS = ["您", "意向", "目前", "请选择", "选择", "城市", "地区", "度数", "年龄"]


def _is_option_text(t):
    t = (t or "").strip()
    if not t or len(t) > 12:
        return False
    if any(k in t for k in _OPTION_TITLE_WORDS):
        return False
    return any(w in t for w in OPTION_WORDS)


# 字段标题词：用于把下方输入框 / 选项归属到对应字段
FIELD_TITLE_WORDS = (FIELD_PHONE + FIELD_NAME + FIELD_SKIP
                      + ["度数", "年龄", "性别", "意向", "预算", "方案"])


# 疑问式字段标题（"请问是本人还是给孩子做矫正"这种 13 字长文案）优先当标题。
# 它们往往自带选项词（本人/孩子），若先按选项判就会把整条标题漏掉，它的选项于是被
# 就近挂到上一个短标题下；而每块只点第一个，后面的选项就永远轮不到——这是 H5 表单
# 里"选项点不上"的通用病根。
_TITLE_QUESTION_WORDS = ["请问", "是否", "还是", "吗", "？", "?", "请选择", "选填"]


def _is_title_text(t):
    t = (t or "").strip()
    if not t or len(t) > 20:
        return False
    if any(k in t for k in _TITLE_QUESTION_WORDS):
        return True
    if _is_option_text(t):
        return False
    return any(w in t for w in FIELD_TITLE_WORDS)


def _card_of(nodes, s):
    """找包住这段文字的「卡片容器」，点它比点文字更稳。

    H5 的单选卡片是一层空名 Other（比如 120×44），文字挂在内层 StaticText 上，
    而文字在卡片里常常不居中（左内边距、圆角阴影），按文字中心点容易落在卡片边上。
    取包围该文字、尺寸像卡片的最小 Other，用它的几何中心点。
    """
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
    """按几何形状找「一行几个等大卡片」的单选组，完全不看文案。

    H5 表单的档位是列不完的：1-3颗 / 5千-1万 / 1年以上 / 没听过 / 已婚 / 二胎 …
    只认词表的实现在遇到词表外的档位时，整组一个都不点，提交时被前端必填校验
    打回（实测美团种植牙：年龄点上了，数量 / 预算 / 时间三组全空）。但它们的布局
    是同一个模子：同一行 2~4 个宽高相近的圆角卡片。这里只认形状，标题认不出也能点。
    """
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
        # 比例判定：太扁是普通文字行，太宽是输入框 / 整条大按钮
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
        if max(ws) - min(ws) > 36:      # 宽度不齐，多半是标题 + 值这种行，不是选项组
            continue
        out.append(sorted(row, key=lambda c: c["center"][0]))
    return out


def _field_blocks(nodes):
    """按纵向把 source 节点切成字段块：标题下方最近的输入框 / 单选选项归属到该标题。

    返回 [{"title", "y", "fields": [TextField], "options": [StaticText]}]；
    归属规则：标题 y <= 控件 y，取最靠上的最近标题。
    """
    titles = [n for n in nodes
              if n["type"] == "XCUIElementTypeStaticText" and _is_title_text(n["name"])]
    titles.sort(key=lambda n: n["center"][1])
    blocks = [{"title": t["name"], "y": t["center"][1], "fields": [], "options": []}
              for t in titles]

    def owner(y):
        # 只归属到距离 <=100px 的最近标题；超距（如下方无标题的独立输入框）留作兜底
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
                    # 卡片容器本身 name 是空的，把内层文字记成 label，供去重和按词表选择用
                    card = dict(card)
                    card["label"] = (n.get("name") or "").strip()
                    b["options"].append(card)
                else:
                    b["options"].append(n)
    return blocks


def _classify_field(hint):
    """输入框语义分类：phone / name / skip / text。

    skip 框不填（验证码、城市选择器等）；text 为其余自由文本框，填短文本。
    """
    h = (hint or "").lower()
    if any(k in h for k in FIELD_PHONE):
        return "phone"
    if any(k in h for k in FIELD_NAME):
        return "name"
    if any(k in h for k in FIELD_SKIP):
        return "skip"
    return "text"


def _already_filled(n):
    """输入框已有真实值（非占位提示、非脱敏号）视为已填，不再覆盖。"""
    v = (n["value"] or "").strip()
    if not v or "*" in v:
        return False
    return not any(k in v for k in ("请输入", "请选择", "请填写", "请完善"))


def _write_textfield(f, fkind, eid, filled_fields, filled_kinds):
    """填入一个 source 输入框并登记去重集合；电话填随机号，其余填随机中文名。"""
    text = gen_phone() if fkind == "phone" else gen_name()
    _fill_field(f, text, eid)
    filled_fields.add(f["center"])
    filled_kinds.add(fkind)


def _agree_dot(nodes, agree):
    """协议文字左侧那个勾选控件。

    iOS 上它可能是 Button / Other / Image 任意一种，尺寸都不大，所以按
    「同一行、在文字左边、宽高 ≤ 40」来找，取离文字最近（最靠右）的那个。
    """
    cands = [x for x in nodes
             if abs(x["y"] - agree["y"]) < 16
             and x["x"] + x["w"] <= agree["x"] + 8
             and 0 < x["w"] <= 40 and 0 < x["h"] <= 40]
    if not cands:
        return None
    return max(cands, key=lambda x: x["x"])


def _dot_checked(n):
    """勾选控件的选中状态：value 为 1/true/checked 视为已勾选。"""
    v = (n.get("value") or "").strip().lower()
    return v in ("1", "true", "yes", "on", "checked", "已选中", "已勾选")


def _masked_phone(nodes):
    """页面上还有脱敏电话框（192****4229）。这种号是系统带出来的历史值，
    脚本没填过、也看不到中间四位，绝不能当"已填"拿去留资。"""
    return any(n["type"] == "XCUIElementTypeTextField"
               and _classify_field(n["placeholder"]) == "phone"
               and "*" in (n["value"] or "") for n in nodes)


def _force_phone(fields):
    """把脱敏电话框清空重填成新号并读回校验，成功返回 True。

    读回按 placeholder 找同一个框，不按坐标：键盘弹出会让整页上移 200pt，
    用 center 比对必然错位（第一版就是这么失败的）。
    """
    for f in fields:
        if _classify_field(f["placeholder"]) != "phone":
            continue
        _fill_field(f, gen_phone(), _field_eid(f["placeholder"]))
        time.sleep(0.4)
        nodes = _xml_nodes()
        if _masked_phone(nodes):
            continue
        for x in nodes:
            if (x["type"] == "XCUIElementTypeTextField"
                    and _classify_field(x["placeholder"]) == "phone"):
                v = (x["value"] or "").strip()
                if v.isdigit() and len(v) == 11:
                    log(f"  电话已重填成完整号 {v[:3]}****{v[-4:]}")
                    return True
    return False


# ——— 必选下拉（请选择门店 / 城市 / 车型）：点开逐级选第一项 ———
_SELECT_HINTS = ("请选择", "请选", "选择地区", "选择门店", "选择城市", "选择车型", "选择日期")


def _select_row(nodes):
    """找一行「请选择xxx」的必选项，返回可点的整行坐标（没有就 None）。"""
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
    """H5 定位授权浮层（「获取你的位置信息」+ 拒绝/同意）：点同意。

    同意后系统会按定位自动带出最近的店，比手动逐级选省事。
    """
    if not any(("位置信息" in (n["name"] or "")) or ("地理位置" in (n["name"] or ""))
               or ("定位" in (n["name"] or "")) for n in nodes):
        return False
    agree = next((n for n in nodes
                  if n["type"] in ("XCUIElementTypeButton", "XCUIElementTypeStaticText")
                  and (_is_allow(n["name"]) or _is_allow(n["value"]))), None)
    if agree is None:
        return False
    log("  定位授权浮层：点允许／同意（授权后门店按位置自动带出）")
    quick.tap2(*agree["center"])
    time.sleep(POST_OPEN + 0.4)
    return True


_LIST_TITLES = ("城市", "省份", "门店", "地区", "车型", "日期")

# 下拉面板里要排除的非选项文字：字段标签、标题、面包屑、按钮/协议/倒计时、表单残留
_PANEL_EXCLUDE = (
    "请选择", "选择", "城市", "省份", "门店", "地区", "车型", "日期",
    "姓名", "电话", "手机", "车系", "车款", "同意", "咨询", "限时",
    "协议", "声明", "查看", "授权", "首付", "利息", "礼遇", "金融",
    "列表", "款", "EV", "DM-i",
)


def _panel_options(items, used):
    """从 OCR 项里筛出下拉面板候选选项（内容区、非排除词、未点过）。"""
    out = []
    for it in items:
        t = (it.text or "").strip()
        if not t or len(t) > 30:
            continue
        if it.center[1] < 300:                      # 顶部导航 / 表单上半区不算面板项
            continue
        if re.fullmatch(r"\d{7,}", t):             # 电话号等纯数字残留
            continue
        if any(k in t for k in _PANEL_EXCLUDE):
            continue
        if tuple(int(v) for v in it.center) in used:
            continue
        out.append(it)
    return out


# 省市两级选择加随机性：从 OCR 可见候选里随机挑，避免每条广告都选同一个城市
_RANDOM_LEVELS = 2
# 判定"这一级是省市列表"的特征字：省/市/自治区/特别行政区
_REGION_MARKS = ("省", "市", "自治区", "特别行政区", "州", "盟", "旗")


def _pick_panel_option(items, used, prefer=None, rnd=False):
    """字段匹配优先；配不上取最上最左第一项（rnd=True 时在可见候选中随机）。"""
    opts = _panel_options(items, used)
    if not opts:
        return None
    if prefer:
        hit = next((o for o in opts if any(w in (o.text or "") for w in prefer)), None)
        if hit is not None:
            return hit
    if rnd and len(opts) > 1:
        # 只对省市这类地区列表随机；车系、门店这类必须稳定的不掺随机
        if sum(1 for o in opts if any(k in (o.text or "") for k in _REGION_MARKS)) * 2 >= len(opts):
            return random.choice(opts)
    return min(opts, key=lambda o: (o.center[1], o.center[0]))


def _panel_open(items):
    """下拉面板是否还开着：顶部标题 / 面包屑行仍在（y 415~490）。

    门店选完面板关闭、选择写回表单后，这条面包屑消失；再 OCR 到的就是表单残留，
    不能当选项继续点。
    """
    for it in items:
        t = it.text or ""
        if 415 <= it.center[1] <= 490 and (any(k in t for k in _LIST_TITLES) or "/" in t):
            return True
    return False


def _sig(nodes):
    """节点签名集合，用来判断"这一级新出现了什么"。"""
    return {(n["type"], n["name"], n["center"]) for n in nodes}


def _new_first(nodes, base):
    """点开下拉后新出现的选项里取第一项（y 最小，同 y 取最左）。

    用"相对上一级新增"认列表，不靠等间距猜：
    不会把原页面的表单标签、底部公司名当选项，某个省只有一两个城市也能选中。
    """
    fresh = [n for n in nodes
             if n["type"] == "XCUIElementTypeStaticText" and n["name"]
             and n["name"].strip() not in _LIST_TITLES
             and (n["type"], n["name"], n["center"]) not in base
             and 24 <= n["h"] <= 64 and n["center"][1] > 300]
    if not fresh:
        return None
    return min(fresh, key=lambda n: (n["center"][1], n["center"][0]))


def pick_select_first(max_levels=4, prefer=None):
    """点开「请选择xxx」，逐级选列表第一项：OCR 识别 + 字段匹配优先，配不上点第一个。

    流程：点开 → 授权浮层优先同意 → OCR 取候选点第一项 → sleep 0.5 → 再 OCR 下一级，
    最多 max_levels 级。source 节点轨作兜底（WebView 封闭、OCR 漏字时）。
    """
    nodes = _xml_nodes()
    pos = _select_row(nodes)
    if pos is None:
        # source 拿不到行（封闭 WebView）：OCR 找「请选择」占位词整行
        items = shot_items()
        row = hit(items, list(_SELECT_HINTS))
        if row is None:
            return False
        pos = row.center
    log(f"  必选下拉：点开 {tuple(int(v) for v in pos)}")
    quick.tap2(*pos)
    time.sleep(0.5)

    used = set()
    base = _sig(_xml_nodes())
    for lv in range(max_levels):
        used.clear()                     # 已点项只在本级内去重，跨级同名（省/市同名）不误杀
        nodes = _xml_nodes()
        # 定位授权浮层只在首级点开时可能出现：轮询等待，出现就点同意（同意后按定位自动带出店）
        if lv == 0:
            for _ in range(6):
                if _grant_location(nodes):
                    time.sleep(0.5)
                    nodes = _xml_nodes()
                    if _select_row(nodes) is None:
                        return True        # 授权后门店已按位置自动带出
                    pos = _select_row(nodes)
                    if pos is not None:
                        quick.tap2(*pos)
                        time.sleep(0.5)
                    nodes = _xml_nodes()
                    break
                time.sleep(0.2)
                nodes = _xml_nodes()

        items = shot_items()
        if lv > 0 and not _panel_open(items):
            break                        # 上一级选完面板已关闭、选择已写回，停止继续选
        opt = _pick_panel_option(items, used, prefer, rnd=(lv < _RANDOM_LEVELS))
        if opt is not None:
            log(f"  下拉第 {lv + 1} 级选「{opt.text}」{tuple(int(v) for v in opt.center)}")
            used.add(tuple(int(v) for v in opt.center))
            quick.tap2(*[int(v) for v in opt.center])
            time.sleep(0.5)
        else:
            # OCR 漏识别：source 兜底取新出现的第一项
            first = _new_first(nodes, base)
            if first is None:
                break
            log(f"  下拉第 {lv + 1} 级选「{first['name']}」(source 兜底)")
            used.add(tuple(int(v) for v in first["center"]))
            quick.tap2(*first["center"])
            time.sleep(0.5)

        base = _sig(nodes)
        nodes = _xml_nodes()
    return True


def handle_lead():
    """留资表单：实现已拆到 ad_lead.py（约 300 行），依赖在模块加载末尾注入。"""
    return _ad_lead.handle_lead()




def browse_in_place(swipes=None, quiet=False, pause=0.0, max_seconds=5.0):
    """兜底拟人：上滑一下、下滑回一点，不拨号 / 不留资 / 不点任何按钮。

    先上滑再下滑是为了避开 H5 的下拉刷新：页顶再往下拉会整页 reload，
    上滑一次之后页面已离开顶部，回滑就只是往回滚。

    整段动作有硬上限（默认 5 秒）：每条广告的预算是固定的，拟人只是"看起来像人"，
    不能把等倒计时和领取的时间吃掉；超时就停在原地，由上层立刻退页。

    :param swipes: 滑几轮（一轮=上滑+下滑），默认 BROWSE_SWIPES
    :param quiet: 不打印「无咨询入口」那句（聚合页 / 商品页自己有说法）
    :param pause: 每个动作之间的停顿秒数，0 表示不额外等（拟人节奏用）
    :param max_seconds: 整段动作的时间上限（秒）
    """
    n = swipes if swipes is not None else BROWSE_SWIPES
    t0 = time.time()

    def _budget():
        """剩余可用秒数。"""
        return max_seconds - (time.time() - t0)

    for i in range(n):
        if _budget() <= 0:
            break
        # 距离 / 时长 / 停顿都抖一点：固定参数连滑十几次，手势曲线一模一样，很假。
        # 抖动只在"像人"这一层，总量仍受 max_seconds 卡死。
        x = 207 + random.randint(-8, 8)
        quick.swipe2(x, 640 + random.randint(-24, 24), x + random.randint(-5, 5),
                     300 + random.randint(-24, 24), random.randint(220, 380))
        if pause:
            time.sleep(min(pause * random.uniform(0.75, 1.35), max(0.0, _budget())))
        if _budget() <= 0:
            break
        quick.swipe2(x, 300 + random.randint(-24, 24), x + random.randint(-5, 5),
                     560 + random.randint(-24, 24), random.randint(190, 320))
        if pause and i < n - 1:
            time.sleep(min(pause * random.uniform(0.75, 1.35), max(0.0, _budget())))
    if not quiet:
        log("  无咨询入口：已滑动浏览，准备返回")










_PLAYER_SRC_WORDS = ("说点什么", "已成功领取", "后可领取", "后可领")
# 挽留卡里「真的要走」的那些按钮：只认名字明确是退出的，绝不点「继续浏览」
_LEAVE_CONFIRM = ("仍然离开", "仍要退出", "仍然退出", "确定退出", "确认离开")


def _dismiss_leave_dialog(nodes):
    """退出流程里碰上「继续浏览」挽留卡：点「仍然离开」把它过掉。

    平时 GUARD 遇到这张卡点「继续浏览」（意思是不走了），但在退出流程里那样点等于
    自己取消退出，页面会一直原地打转。这里只点名字明确是退出的按钮，找不到就不动，
    交给后面的手段兜。

    :return: True 已点掉；False 没找到退出按钮。
    """
    for n in nodes:
        name = n["name"] or ""
        if n["type"] == "XCUIElementTypeButton" and any(w in name for w in _LEAVE_CONFIRM):
            quick.tap2(*n["center"])
            log(f"  挽留弹窗点「{name}」继续退出")
            time.sleep(0.2)
            return True
    return False




def _on_center(items, nodes=None):
    """是否退回了任务中心（退过头的标志）。

    新版任务中心的「领福利」按钮常被运营弹窗遮罩压暗、OCR 读不出，
    所以再认一层标题栏结构：「任务中心 + 金币商城/规则」，不依赖列表行文案。
    """
    return _is_center(items, nodes)




_EXTRA_COIN_WORDS = ("本次有额外", "领取额外金币", "额外多得金币")
_QUIT_CONFIRM_WORDS = ("忍痛离开", "仍然离开", "确定退出", "确认退出", "确认离开")


def claim_extra_coin(items=None):
    """广告播完后盖在页面上的「额外金币任务」弹层：点「领取额外金币」去逛 15 秒。

    这个弹层是全屏覆盖的：点空白关不掉、下滑也只收起一半，不处理就会挡住上滑切条，
    整轮卡在同一页（现象是"这条怎么都切不走"）。点「领取额外金币」会跳到天猫逛 15 秒
    换 300 金币；天猫是从快手内部打开的，顶部有「返回快手」条，退回来实测 2.9s。

    :return: True 已领并回到快手；False 当前没有这个弹层。
    """
    items = items if items is not None else shot_items()
    if not hit(items, _EXTRA_COIN_WORDS):
        return False
    btn = hit(items, ["领取额外金币", "领金币"])
    if btn is None:
        return False
    quick.tap2(*btn.center)
    log(f"  额外金币弹层：点「{btn.text}」，逛 15 秒")
    time.sleep(15.5)
    if quick.active_bundle() not in KUAISHOU_BUNDLES:
        quick.tap2(*C_BACK_KS)
        time.sleep(0.6)
    if quick.active_bundle() not in KUAISHOU_BUNDLES:
        log("  顶部返回快手条没生效，回桌面切前台")
        quick.press_home()
        time.sleep(0.4)
        quick.open_app(TASK_BUNDLE)
        time.sleep(1.2)
    log("  额外金币已领，回到快手")
    return True


def _confirm_quit_by_nodes(nodes):
    """退出流程里碰上「真的舍得离开吗」二次确认：按「忍痛离开」。

    空页 / 落地页 / 直播页都可能叠这层，它盖住整屏，后面的滑动和返回全落不到页面上。
    close_ad 每一步只有 source（没有整帧 OCR），这里只认名字正好等于确认键的 Button，
    避免点到「退出将失去该报名机会，确认退出吗？」那行提示。
    """
    if not _source_hit(nodes, ["真的舍得离开", "退出将失去", "忍痛离开"]):
        return False
    for n in nodes:
        name = (n["name"] or "").replace(" ", "").strip()
        if n["type"] == "XCUIElementTypeButton" and name in _QUIT_CONFIRM_WORDS:
            quick.tap2(*n["center"])
            log(f"  退出确认弹窗（source）：点「{name}」")
            time.sleep(0.3)
            return True
    return False


def _unlock_pin():
    """当前手机的锁屏密码。

    优先级：环境变量 UNLOCK_PIN > data/unlock.json 的 pins[UDID] > pins[slotN] > pin。
    两台机密码不同，按键区分，不能只放一个 pin。
    """
    pin = os.environ.get("UNLOCK_PIN", "").strip()
    if pin:
        return pin
    try:
        cfg = json.load(open(os.path.join(ROOT, "data", "unlock.json"), encoding="utf-8"))
    except Exception:
        return ""
    pins = cfg.get("pins") or {}
    udid = (getattr(quick, "UDID", "") or "").strip()
    if udid and pins.get(udid):
        return str(pins[udid]).strip()
    slot = None
    try:
        reg = json.load(open(os.path.join(ROOT, "data", "devices.json"), encoding="utf-8"))
        for d in reg:
            if d.get("udid") == udid:
                slot = d.get("slot")
                break
    except Exception:
        pass
    if slot is not None and pins.get("slot%s" % slot):
        return str(pins["slot%s" % slot]).strip()
    return str(cfg.get("pin") or "").strip()


def ensure_unlocked():
    """锁屏时先解锁。密码取环境变量 UNLOCK_PIN，没配就只点亮屏幕。

    锁屏状态下 active_bundle() 报 springboard、app_activate 直接 400，
    页面截出来是锁屏壁纸，OCR 什么都读不到——表现就是「连任务中心都认不出来」。
    """
    try:
        if quick.is_locked() is False:
            return True
    except Exception:
        pass
    pin = _unlock_pin()
    log("  手机处于锁屏" + ("，自动解锁" if pin else "（没有锁屏密码配置，只点亮屏幕）"))
    try:
        quick.wake()
    except Exception as e:
        log(f"  点亮失败：{type(e).__name__}")
    time.sleep(1.0)
    try:
        if quick.is_locked() is False:
            log("  已解锁")
            return True
    except Exception:
        pass
    if not pin:
        return False
    r = quick.unlock(pin)
    time.sleep(0.5)
    try:
        if quick.is_locked() is False:
            log("  已解锁")
            return True
    except Exception:
        return True
    log(f"  解锁未确认：{str(r)[:80]}")
    log("  ！！手机锁着，后面所有页面判定都会失败：请设 UNLOCK_PIN 或写 data/unlock.json")
    return False


def _back_to_ks():
    """第三方 App 里回快手：只能回桌面再把快手切前台。

    bundle 已经不是快手，说明快手容器根本不在前台，页面顶部不会有「返回快手」小条，
    点固定坐标只会打到对方 App 自己的控件（实测 (46,38) 打在状态栏上，纯空耗）。
    这里只切前台、不重拉，不影响账号权重。

    :return: True 已在快手系内（含取不到 bundle 的情况）；False 两次都切不回来。
    """
    cur = quick.active_bundle()
    if not cur:
        # 取不到 ≠ 在快手。原来这里直接 return True，人其实还在第三方 H5 里，
        # close_ad 就会一直点 H5 的 × / 箭头空转（每层只点一次，8 层烧完就卡死）。
        log("  取不到前台 App，按不在目标 App 处理，强切一次前台")
        try:
            quick.app_activate(TASK_BUNDLE)
            time.sleep(0.6)
        except Exception:
            pass
        return True
    # 严格只认本轮任务的 App：停在「另一个快手」也算走错场，必须切回来
    if cur == TASK_BUNDLE:
        return True
    log(f"  当前前台是 {cur}，切回本轮目标 App {TASK_BUNDLE}")
    for attempt in range(2):
        # 只做前台切换，不新建 session：新建等于 launch，会重启 App、把页面状态丢光
        quick.app_activate(TASK_BUNDLE)
        time.sleep(0.6)
        if quick.active_bundle() == TASK_BUNDLE:
            log("  已切回目标 App")
            return True
        log(f"  第 {attempt + 1} 次切回快手未成功")
    # 前台停在桌面说明 App 根本没在跑（被系统回收 / 表单页崩了），只切前台叫不醒，
    # 只能真拉起来；宁可丢页面状态，也不能整轮空转
    log("  App 已不在前台，重新拉起")
    quick.open_app(TASK_BUNDLE)
    time.sleep(1.6)
    if quick.active_bundle() == TASK_BUNDLE:
        log("  已重新拉起目标 App")
        return True
    return False


def _residual_landing(items, zone_text=""):
    """顶部只剩「已成功领取」残留 + 落地页 CTA → 人还在落地页，不是播放页。

    美团 / 点评系落地页会一直挂着上一条的结算胶囊（「已成功领取189金币」），
    以前 close_ad 见胶囊就 return True，一步都没退，整轮卡在落地页上点不动。
    真正的结算态广告页没有「免费预约 / 查看详情」这种转化按钮，所以用 CTA 区分。

    :param zone_text: 顶部条单独 OCR 出来的胶囊文案，传空则只看整帧
    """
    if zone_text and _capsule_pending(zone_text):
        return False                      # 还在倒计时，铁定播放页
    cap = _capsule_item(items)
    if cap is not None and _capsule_pending(cap.text):
        return False
    if cap is None and not zone_text:
        return False                      # 压根没有胶囊，不归这条管
    # 只认真正只在 H5 里出现的证据：商品卡 / 明确客服按钮。
    # 「免费预约」「查看详情」快手广告组件自己也有，播放页上就挂着，
    # 拿它们当证据会在播放页上一路往后退，最后退到任务中心。
    return _is_goods(items) or strong_consult(items) is not None


def close_ad(max_layers=8):
    """退出落地页 / 聊天窗 / 第三方页，退到播放页或任务中心为止。

    性能约定（实测）：WDA 的 /source 一次要 **10 秒**，而截图 0.2 秒、整帧 OCR 0.7 秒、
    顶部条局部 OCR 0.4 秒。旧实现在每一层都拉一次 source 找按钮，退 4 层就是 40 秒，
    这就是整条流程慢的主因。

    所以这里改成「每层只看一帧」：
      - 是否已回到播放页 / 任务中心：OCR 胶囊 + 顶部条局部 OCR 双重判，不用 source；
      - 退出手段全部用固定坐标 + 边缘手势，不依赖元素树；
      - 只有固定坐标全试完还没退出去，才补一次 source 找页面自己的返回/关闭按钮，
        每条广告最多两次，把 10 秒花在真正卡住的页面上。

    :return: True 已回到广告链（播放页 / 任务中心）；False 手段用尽仍未回链。
    """
    # 一、先把第三方 App 甩掉：回桌面 → 快手切前台，不点对方 App 的任何控件
    if not _back_to_ks():
        log("  第三方 App 切不回来，放弃本次返回")
        return False

    tried = set()
    src_used = 0
    for step in range(max_layers):
        if not _back_to_ks():
            return False

        items = shot_items()
        if not items:
            time.sleep(POLL_GAP)

        # 系统画廊 / App Store 产品页：只认「完成」，OCR 就够判
        if _looks_appstore(items):
            if not close_appstore(items, None):
                return False
            continue

        # 一帧就能认的终止条件（残留胶囊 + 落地页 CTA 时不算，继续退）
        if (_on_player(items) or _on_center(items)) and not _residual_landing(items):
            log("  已在播放页 / 任务中心，停止继续返回")
            return True

        # 胶囊被视频大字压住时整帧读不到，裁顶部条单独认一次（0.4 秒，不是 source 的 10 秒）
        zone = _capsule_zone_text()
        # 「已成功领取189金币」在美团商家会话页顶部也挂着。只看胶囊会把会话页当播放页，
        # close_ad 立刻 return True，一步都没退（真机实测）。会话特征优先。
        if _is_capsule_text(zone) and not hit(items, _CHAT_WORDS) \
                and not _residual_landing(items, zone):
            log(f"  顶部胶囊在（{zone[:16]}）→ 已在播放页，停止继续返回")
            return True

        # 结算态广告页：胶囊已经是「已成功领取」，或已弹「再看1个」。
        # 这也是广告链上的页，继续退就掉到任务中心，倒计时白看。
        # 会话页 / 落地页顶部都有「已成功领取」，只有真的没有其他入口才算结算态广告页
        if hit(items, ["已成功领取", "再看1个", "领取奖励"]) is not None \
                and not hit(items, _CHAT_WORDS) \
                and not _residual_landing(items):
            log("  页面是结算态广告页，停止继续返回")
            return True

        # 挽留卡 / 二次确认：先点「忍痛离开 / 确定放弃」这类明确文字，交给 GUARD 兜底其余
        leave = hit(items, ["忍痛离开", "确定放弃", "仍然离开", "确定离开"])
        if leave is not None:
            quick.tap2(*[int(v) for v in leave.center])
            log(f"  点「{leave.text[:8]}」继续退出")
            time.sleep(0.25)
            continue
        GUARD.check_and_handle(items)
        # GUARD 有轮次上限会放手，但系统弹窗（定位/通知）挡着时，
        # 后面所有固定坐标点击都落空 —— 这类弹窗每次出现都点掉
        if handle_popup(items, kinds=("resume", "location", "notify")):
            time.sleep(0.2)
            continue

        # 固定坐标手段，每种只用一次（不依赖元素树）
        acts = [("h5x", C_H5_CLOSE, "固定坐标 H5 容器 × 关闭整页"),
                ("corner", C_BACK, "固定坐标左上箭头"),
                ("g448", None, "边缘右滑返回"),
                ("capsule", C_CAPSULE_X, "固定坐标胶囊 ×")]
        pending = [a for a in acts if a[0] not in tried]
        if pending:
            key, ctr, label = pending[0]
            tried.add(key)
            if key == "g448":
                quick.go_back(448)
            else:
                quick.tap2(*ctr)
            log("  " + label)
            time.sleep(0.25)
            continue

        # 固定坐标全试完仍没退出去：才拉 source 找页面自己的按钮（每条最多两次）
        if src_used >= 2:
            log("  返回手段全部试完，页面仍没动，停止空点")
            return False
        src_used += 1
        nodes = _xml_nodes() or []
        blob = " ".join(str(n["name"] or "") for n in nodes)
        if "退出直播" not in blob and any(k in blob for k in _PLAYER_SRC_WORDS) \
                and not any(k in blob for k in _CHAT_WORDS):
            return True
        if "领福利" in blob and "看广告得金币" in blob:
            return True
        if _capsule_from_nodes(nodes) is not None \
                and not any(k in blob for k in _CHAT_WORDS) \
                and not _residual_landing(items):
            if "规则说明" in blob:
                close_rules(shot_items())
                continue
            log("  顶部胶囊在 → 已在播放页，停止继续返回")
            return True
        if _source_hit(nodes, ["继续浏览"]) and _dismiss_leave_dialog(nodes):
            continue
        if _confirm_quit_by_nodes(nodes):
            continue

        navs = [n for n in nodes
                if n["type"] == "XCUIElementTypeButton" and n["center"][1] <= 110
                and not any(w in (n["name"] or "") for w in _AD_ICON_WORDS)]
        names = [(n, (n["name"] or "").lower()) for n in navs]
        done_ctr = next((n["center"] for n, low in names if "完成" in low), None)
        cls_ctr = next((n["center"] for n, low in names
                        if any(w in low for w in ("close", "dismiss", "×", "关闭"))), None)
        bck_ctr = next((n["center"] for n, low in names
                        if any(w in low for w in ("back", "返回"))), None)
        if bck_ctr is None:
            # iOS 导航栏最左那个按钮就是返回箭头（实测 (31,70)，名字常为空）；
            # 只接受 x<=60，右边 380 附近都是页面自己的图标
            bck_ctr = next((n["center"] for n in navs if n["center"][0] <= 60), None)

        for _k, ctr in (("系统画廊「完成」", done_ctr),
                        ("source 关闭按钮", cls_ctr),
                        ("source 返回箭头", bck_ctr)):
            if ctr:
                quick.tap2(*[int(v) for v in ctr])
                log(f"  {_k} {tuple(int(v) for v in ctr)}")
                time.sleep(0.25)
                break
        else:
            btn = hit(shot_items(), ["返回", "关闭", "完成", "跳过"])
            if btn is None:
                log("  WebView 也没有返回文字按钮，停止空点")
                return False
            quick.tap2(*[int(v) for v in btn.center])
            log("  点 WebView 返回/关闭文字按钮")
            time.sleep(0.25)

    # 层数用尽：最后只看一帧
    items = shot_items()
    return _on_player(items) or _on_center(items)


# 聚合页随机点击要绕开的按钮 / 表单 / 导航类文案
_AGG_AVOID = ["立即领取", "领福利", "已领取", "返回", "关闭", "跳过", "下载",
              "立即下载", "打开", "立即打开", "查看更多", "查看详情", "同意并提交", "提交",
              "获取验证码", "免费试听", "到店礼", "去购买", "立即抢购", "领券", "预约",
              # 商品类一律不点：点进去就是商品详情 / 下单收银台，有付款风险
              "￥", "¥", "包邮", "现货", "发货", "购买", "下单", "支付", "团购", "套餐",
              "人均", "销量", "评价", "抢购", "秒杀", "优惠券", "已售"]
_AGG_SHAPE = ["学校", "店", "馆", "中心", "教育", "医院", "门诊", "培训", "画室", "基地",
              "机构", "咨询"]


# 卡片上的直播标志：出现任一就说明点进去是直播间，不是真好落地页
_LIVE_CARD_WORDS = ("直播中", "正在直播", "进直播间", "进入直播间", "人正在看",
                    "万观看", "直播", "LIVE")


def live_card_hit(items, anchor, up=170, down=60):
    """按钮所在的那张卡是不是直播卡。

    只取按钮上方 up 像素、下方 down 像素内的文字（卡片标题 / 标签都在按钮上方），
    避免把隔壁卡片的「直播中」带到这张卡上。
    """
    y = anchor.center[1]
    for it in items:
        txt = (it.text or "").strip()
        if not txt:
            continue
        if not (y - up <= it.center[1] <= y + down):
            continue
        if any(w in txt for w in _LIVE_CARD_WORDS):
            return True
    return False


def only_live_cards(items):
    """这一屏的详情入口全都挂在直播卡上：一条都别点，直接切下一条。"""
    ends = [it for it in items
            if any(k in (it.text or "") for k in _DETAIL_ENDS)
            and 40 <= it.center[0] <= 390 and 200 <= it.center[1] <= 1150]
    return bool(ends) and all(live_card_hit(items, it) for it in ends)


def tap_in_aggregate(items):
    """聚合列表页随机点一个商户 / 商品卡片，进去看看再交给返回流程。

    只在内容区取候选，绕开顶部导航、底部表单和各类行动按钮；优先点标题形似的条目
    （含店名 / 人均 / 团购等字样），没有就随机挑一个中等长度的文本块。

    :return: True 已点击；False 没有可用候选（页面只有按钮 / 导航）。
    """
    # 卡片上的行动按钮（查看详情 / 去看看 / 了解更多）优先点：进详情页才有机会看到
    # 咨询 / 表单入口，随机点卡片标题容易点到无关内容。取屏幕最靠上的一个。
    ends = [it for it in items
            if any(k in (it.text or "") for k in _DETAIL_ENDS)
            and 40 <= it.center[0] <= 390 and 200 <= it.center[1] <= 1150]
    # 直播卡片的详情按钮点进去就是直播间：直播间会弹「主播新人券」模态层，
    # 遮罩吞掉所有点击，App 内退不出来。这里先剔掉，能换一张就换。
    ends = [it for it in ends if not live_card_hit(items, it)]
    if ends:
        btn = min(ends, key=lambda i: i.center[1])
        log(f"  列表页点「{btn.text[:12]}」{btn.center}")
        quick.tap2(int(btn.center[0]), int(btn.center[1]))
        time.sleep(random.uniform(0.5, 0.9))
        return True
    cands = []
    for it in items:
        t = (it.text or "").strip()
        if not (5 <= len(t) <= 30):
            continue
        if any(w in t for w in _AGG_AVOID):
            continue
        x, y = it.center
        if not (40 <= x <= 380 and 200 <= y <= 1150):
            continue
        cands.append(it)
    if not cands:
        log("  聚合页没有可点的卡片，直接返回")
        return False
    prefer = [c for c in cands if any(k in (c.text or "") for k in _AGG_SHAPE)]
    it = random.choice(prefer or cands)
    log(f"  聚合页随机点「{it.text[:18]}」{it.center}")
    quick.tap2(int(it.center[0]), int(it.center[1]))
    time.sleep(random.uniform(0.4, 0.8))
    return True






CLOSE_ZONE = (0.60, 0.05, 0.995, 0.45)   # 右上角候选区（占屏比例，414×896 换算）
CLOSE_WORDS = ("关闭弹窗", "关闭", "close", "Close", "dismiss", "取消")


def _close_by_name(nodes):
    """source 里带关闭语义的节点：位置随页面自动变，不依赖固定坐标。"""
    if not nodes:
        return None
    cands = []
    for n in nodes:
        blob = (n["name"] or "") + (n["value"] or "")
        # 「离开 / 退出」不是关闭键：点了会直接离开任务中心，整轮白跑
        if any(k in blob for k in ("离开", "退出直播", "退出")):
            continue
        if any(k in blob for k in CLOSE_WORDS):
            cands.append(n)
    if not cands:
        return None
    # 多个命中时取最靠右上的那个（关闭按钮的常规位置）
    n = min(cands, key=lambda x: (x["center"][1], -x["center"][0]))
    return n["center"]








# ==================== 任务中心：判定与处置（唯一入口） ====================
#
# 页面和任务中心的关系只有三种，全项目一律用 center_state() 取，不再各写条件：
#
#   center_clean  在任务中心，任务列表可读（能锚到广告任务那一行的按钮）
#   center_popup  在任务中心，列表被运营弹窗的遮罩压暗，字读不出来
#   none          不在任务中心
#
# 「在不在任务中心」两条证据，任一成立即可：
#   标题轨  OCR 在 y<160 读到「任务中心」（标题栏，别的页面不会有）；
#           或 source 节点里出现「任务中心」（OCR 漏读时兜底）
#   列表轨  locate_welfare() 能锚到广告任务按钮
#
# 「列表可不可读」只看一件事：locate_welfare() 有没有结果。快手会把遮罩下的
# 整张列表压暗，OCR 只剩「日常 / 最高 / AD」几个大字，「领福利」整行读空，
# 这时就是 center_popup —— 这时点任务行、点 × 全都不可靠。

# 运营弹窗标题词：只放弹窗独有、任务列表正文里不会出现的文案。
# 列表里常驻的「投币瓜分百亿金币」不能放进来，否则普通任务中心就被判成弹窗。
POPUP_WORDS = ["翻倍任务开启", "看内容领取金币", "百亿金币奖池"]

# 弹窗主按钮：点它直接接上广告链，比点 × 更贴合任务目标。
# 不放「看广告」单独两字：任务行标题「看广告得金币最高4500000」会被误命中。
_POPUP_CTA = ("去看内容", "去看广告", "去看看", "立即查看",
              "领取奖励", "开始翻倍", "去翻倍", "立即观看")











def popup_cta(items):
    """弹窗自带进广告主按钮时返回其中心坐标，否则 None。

    三个条件必须同时成立，少一条就会把任务中心常驻行当成弹窗：
      1. 列表已被压暗到锚不到领福利（locate_welfare 为 None）；
      2. 读到弹窗标题词；
      3. 主按钮落在标题下方 320 点以内。
    """
    if locate_welfare(items) is not None:
        return None
    t_pop = hit(items, POPUP_WORDS)
    if t_pop is None:
        return None
    for w in _POPUP_CTA:
        it = hit(items, [w])
        if it is not None and it.center[1] > 300 \
                and abs(it.center[1] - t_pop.center[1]) < 320:
            return (int(it.center[0]), int(it.center[1]))
    return None


def close_popup(items=None):
    """关掉遮住任务列表的弹窗，返回 True 表示关掉了一个。

    只在 center_popup 状态下才有意义：列表可读时直接返回 False，
    避免把任务行里的「关闭 / 取消」当成弹窗关闭键。
    """
    items = items if items is not None else shot_items()
    if handle_popup(items, kinds=("coin",), verify=False):
        return True
    if locate_welfare(items) is not None:
        return False
    pos = _close_by_name(_xml_nodes())
    if pos is not None:
        quick.tap2(*pos)
        time.sleep(POST_OPEN)
        log(f"  已关闭弹窗（source 关闭节点 {pos}）")
        return True
    # 快手自家弹窗的 × 是无名 Image：source 认不出、OCR 读不出，只能按右上角点一次，
    # 点完用「标题词是否消失」验证；失败就留给下一轮，不在这里反复点。
    if hit(items, POPUP_WORDS) is None:
        return False
    quick.tap2(*C_POPUP_CLOSE)
    time.sleep(POST_OPEN)
    if hit(shot_items(), POPUP_WORDS) is not None:
        log(f"  弹窗点 {C_POPUP_CLOSE} 没关掉，留给下轮")
        return False
    log(f"  已关闭运营弹窗（右上角 {C_POPUP_CLOSE}）")
    return True


def _any_welfare_btn(items):
    """列表区（y>360）任意一个广告任务按钮，作 locate_welfare 的兜底。"""
    it = next((x for x in items
               if any(k in (x.text or "") for k in _WELFARE_BTNS)
               and x.center[1] > 360), None)
    if it is None:
        return None
    return (int(it.center[0]), int(it.center[1]))


def _tap_welfare_row(items):
    """在可读的任务列表里点广告任务按钮；找不到就滑一次再找，绝不盲点坐标。"""
    pos = locate_welfare(items) or _any_welfare_btn(items)
    if pos is not None:
        quick.tap2(*pos)
        log(f"  任务中心：已点广告任务按钮 {pos}")
        time.sleep(POST_OPEN)
        return True
    # 绝不按固定坐标盲点：任务中心改版后 (362,483) 正好落在底部发布按钮上，
    # 一点就进拍摄页（实测整轮废掉）。
    quick.swipe(207, 700, 207, 320, 0.3)
    time.sleep(POST_OPEN)
    pos = _any_welfare_btn(shot_items())
    if pos is not None:
        quick.tap2(*pos)
        log(f"  任务中心：滑动后找到广告任务按钮 {pos}")
        time.sleep(POST_OPEN)
        return True
    log("  任务中心：列表里找不到广告任务按钮，不乱点")
    return False


def handle_center(max_popup=3):
    """任务中心处置，按 center_state() 三种状态走固定路径。

    center_clean → 锚「看广告得金币」那一行右侧按钮
    center_popup → 先点弹窗主按钮直接进广告；点不到就关弹窗，关掉后按 clean 走
    none         → 什么都不做，交给调用方归位
    """
    state = center_state(shot_items(), _xml_nodes())
    if state == "none":
        log("  当前不在任务中心，不做处置")
        return False
    if state == "center_popup":
        for _ in range(max_popup):
            items = shot_items()
            cta = popup_cta(items)
            if cta is not None:
                quick.tap2(*cta)
                log(f"  任务中心：弹窗主按钮 {cta} 直接进广告")
                time.sleep(POST_OPEN)
                return True
            if not close_popup(items):
                break
        items = shot_items()
        if center_state(items, _xml_nodes()) == "center_popup":
            log("  任务中心：弹窗关不掉，本轮放弃（遮罩下点哪里都不可靠）")
            return False
    else:
        items = shot_items()
    return _tap_welfare_row(items)


def prepare():
    """冷启动 → 归位到「任务中心」（本任务起始页）；已在位直接返回，可重复调用。"""
    log(f"准备起始页：任务中心（{TASK_BUNDLE}）")
    quick.ensure_session()
    ensure_unlocked()
    quick.open_app(TASK_BUNDLE, clean=CLEAN_START)
    time.sleep(1.8)                  # 冷启动起稳
    quick.ensure_session()           # App 被杀后旧会话失效，必须重建
    time.sleep(0.3)
    for i in range(3):
        items = shot_items()
        text = " ".join(it.text or "" for it in items)
        # 「看广告得金币」这行标题在新版 UI 被画成图标+小字，OCR 常整行读空，
        # 只用它判位会把已经在任务中心的页面当成没进来、反复点红包球重进。
        # 标题栏「任务中心 + 金币商城」是结构固定的硬坐标，用它更稳。
        if _is_center(items, _xml_nodes() or []):
            log("已在任务中心")
            return True
        log(f"不在任务中心（第 {i + 1} 次），点红包球入口")
        quick.tap2(*C_RED_BALL)
        time.sleep(1.8)             # H5 活动页加载，后面紧接 OCR 判位
        GUARD.check_and_handle()
    log("归位未确认，按当前页面继续执行")
    return False


def ensure_chain():
    """每轮开头确认在广告链上：中心→点领福利回链；残留落地层→先退回；播放页→直接继续。"""
    items = shot_items()
    if close_popup(items):
        items = shot_items()
    if _on_center(items):
        handle_center()
    elif _on_player(items) or (_is_capsule_text(_capsule_zone_text())
                               and not hit(items, _CHAT_WORDS)):
        # 结算态 / 大字压住时整帧 OCR 读不到胶囊，补一次顶部条（0.4 秒），
        # 不补就会白跑一轮 close_ad（实测 4~6 秒）
        return
    else:
        close_ad()


def _on_next_ad(timeout=6.0):
    """确认真的站在下一条广告上（只有两个合法出口能到这）。

    出口1：播放页点胶囊 × / 「领取奖励」→ 切下一条；
    出口2：任务中心点「观看广告」→ 进下一条。
    两者成功后的可观测结果一样：离开任务中心，顶部重新挂上**还在倒计时**的胶囊。

    「已成功领取189金币」不算：那是上一条的结算残留，美团商家会话页顶部也挂着它。
    只看"有没有胶囊"会把会话页判成"已经进下一条"，整轮以为换条成功，实际还在
    会话里，后面所有点击都落在这一页上（真机实测）。

    :return: True 已进下一条；False 超时没观察到
    """
    # 用轮次上限而不是 time.time() 兜底：测试里 time 被换成假时钟时也不会死循环
    for _ in range(max(1, int(timeout / POLL_GAP) + 2)):
        items = shot_items()
        if items and not _is_center(items):
            cap = _capsule_item(items)
            if cap is not None and _capsule_pending(cap.text):
                return True
            zone = _capsule_zone_text()      # 大字压住整帧时补一次顶部条（0.4s）
            if _is_capsule_text(zone) and _capsule_pending(zone):
                return True
        time.sleep(POLL_GAP)
    log(f"  {timeout:.0f}s 内没等到下一条广告的倒计时胶囊，判为没换条")
    return False


def next_ad():
    """播放页 → 胶囊 × → 领取奖励，进入下一条广告。

    胶囊被视频画面遮住时 OCR 读不到，原来直接点写死的 C_CAPSULE_X 会落在画面中央，
    把播放点成暂停并弹出「继续观看」。识别不到就不点，让调用方去恢复/跳过。

    :return: True 已点掉胶囊并完成接续；False 没识别到胶囊 / 不在播放页 / 退不回来
    """
    items = shot_items()
    if _resume_play(items):
        log(f"  刚恢复播放，先把倒计时放 {RESUME_HOLD:g} 秒再关胶囊")
        time.sleep(RESUME_HOLD)
        items = shot_items()
    cap = _capsule_item(items)
    if cap is None:
        # 整帧 OCR 读不到胶囊时先走 source：胶囊是原生控件，name 就是全文案，
        # 大字压不住。× 在胶囊 box 右缘往里 19 个点（实测 (151,78) 就是这么来的）。
        src_cap = _capsule_from_nodes()
        if src_cap is not None:
            bx, by, bw, bh = src_cap["box"]
            px, py = int(bx + bw - 19), int(by + bh / 2)
            log(f"  胶囊整帧读不到，用 source 的「{src_cap['text']}」点 × ({px},{py})")
            quick.tap2(px, py)
            time.sleep(POST_OPEN + 0.5)
            # 结算态胶囊点 × 会弹「再看1个」浮层。这里绝不能点它的 ×：× 会把浮层和广告
            # 一起关掉、直接掉回任务中心，链就断在这。点「领取奖励」领完这条再看下一条。
            after = shot_items()
            if _hold_seconds(after) is not None:
                _resume_hold(after)
                after = shot_items()
                cap2 = _capsule_item(after)
                if cap2 is not None:
                    cx2, cy2 = _capsule_close_pos(cap2)
                    quick.tap2(int(cx2), int(cy2))
                    time.sleep(POST_OPEN + 0.5)
                    after = shot_items()
            if hit(after, WATCH_PROMO_WORDS) is not None:
                log(f"  弹出「再看1个」浮层，点「领取奖励」接下一 {C_WATCH_PROMO_REWARD}")
                quick.tap2(*C_WATCH_PROMO_REWARD)
                time.sleep(POST_OPEN + 0.8)
            return _on_next_ad()
        if not _looks_like_player(items):
            # 收益页 / 任务中心这类页也会走到这里，盲目点顶部会点出别的页面
            log("  当前页不像播放页，先退回播放页再切条")
            if close_ad():
                _it2 = shot_items()
                _cap2 = _capsule_item(_it2)
                if _cap2 is not None:
                    _x2, _y2 = _capsule_close_pos(_cap2)
                    quick.tap2(int(_x2), int(_y2))
                    time.sleep(POST_OPEN)
                    return _on_next_ad()
            log("  退回来也没有胶囊，本轮不切条")
            return False
        log("  没识别到倒计时胶囊（多半被视频大字挡住），按顶部候选位试关")
        _capsule_tap_fallback(items)
        return _on_next_ad()  # 盲点已尝试，但必须验到新倒计时胶囊才算换条成功
    x, y = _capsule_close_pos(cap)
    quick.tap2(int(x), int(y))
    time.sleep(POST_OPEN)
    items = shot_items()
    GUARD.check_and_handle(items)

    # 点早了：弹「再看Ns可得N金币」。别当失败丢掉整轮，等够秒数再点一次胶囊
    for _ in range(2):
        if _hold_seconds(items) is None:
            break
        _resume_hold(items)
        items = shot_items()
        cap = _capsule_item(items)
        if cap is None:
            break
        cx, cy = _capsule_close_pos(cap)
        quick.tap2(int(cx), int(cy))
        time.sleep(POST_OPEN)
        items = shot_items()

    btn = hit(items, ["领取奖励"])
    if btn is not None:
        quick.tap2(int(btn.center[0]), int(btn.center[1]))
    else:
        # 找不到领取按钮就别按固定坐标乱点：商品/收银台页那一带全是可下单区域
        log("  没找到「领取奖励」按钮，跳过领取，不乱点")
    time.sleep(POST_OPEN)
    return _on_next_ad()


def _live_promo_alive(items=None, nodes=None):
    """直播间「主播新人券」红包弹窗是否还在。"""
    if hit(items if items is not None else shot_items(), LIVE_PROMO_WORDS) is not None:
        return True
    return bool(nodes) and _source_hit(nodes, LIVE_PROMO_WORDS)


def _exit_live():
    """退出直播间：点右上角 ×，再顺着弹出的「再看1个」浮层接下一条广告。

    实测链路（快手主App 与极速版都一致）：
        直播页 → 点右上角 X(391,67) → 「再看1个·最高领3000金币」浮层
              → 点「领取奖励」(208,515) → 下一条广告播放页（classify 直接变 player）

    两个坑：
    1. 直播间若有「主播新人券」红包（模态层），它在的时候点什么都不应，得先关掉。
    2. 点完 X 直播画面**还在**（浮层是盖上去的），只判 classify 会当成"没退"白跑一轮，
       所以这里显式等浮层、点领取奖励，再看是不是真换了页。
    直播页没有倒计时胶囊，不主动退 wait_countdown 会白等一轮再卡死。
    """
    if _live_promo_alive():
        log(f"  直播页：先关「主播新人券」模态弹窗 {C_LIVE_PROMO_X}")
        quick.tap2(*C_LIVE_PROMO_X)
        time.sleep(POST_OPEN + 0.6)
        if _live_promo_alive():
            log(f"  弹窗没关掉，换备位 {C_LIVE_PROMO_X_ALT}")
            quick.tap2(*C_LIVE_PROMO_X_ALT)
            time.sleep(POST_OPEN + 0.6)
        if _live_promo_alive():
            # 「主播新人券」是模态层：弹窗外的一切（包括下方那个 ×，它属于
            # 「快***进入直播间」提示浮层）都会被透明遮罩吞掉，实测连点三下、
            # 空等 30 秒都关不掉；弹窗里只有一个「领」，点了会自动关注主播。
            # 干净的办法是让 App 进一次后台再回来：不杀进程、不关注，直播页和
            # 弹窗都不在了（实测回到内容流）。
            # 先按一次 home 再切回来：弹窗会被清掉（页面还在直播），
            # 下面继续点右上角 × 退直播。
            log("  新人券模态弹窗关不掉，回桌面再切回 App 清弹窗")
            quick.press_home()
            time.sleep(0.9)
            quick.app_activate(TASK_BUNDLE)
            time.sleep(1.8)
            if _live_promo_alive():
                log("  弹窗又弹回来了（券会重新下发），App 内无解，重开 App 归位")
                quick.open_app(TASK_BUNDLE, clean=True)
                time.sleep(2.0)
                _goto_center()
                return False

    for pt in (C_LIVE_EXIT_X, ) + LIVE_EXIT_X_ALTS:
        log(f"  直播页：点右上角 × {pt}")
        quick.tap2(*pt)
        time.sleep(POST_OPEN + 0.9)
        items = shot_items()
        # 弹了「再看1个」就说明确实点中了 X：领完这条才算接上下一条，别点它的 ×
        if hit(items, WATCH_PROMO_WORDS) is not None:
            log(f"  点 X 后弹「再看1个」浮层，点「领取奖励」接下一 {C_WATCH_PROMO_REWARD}")
            quick.tap2(*C_WATCH_PROMO_REWARD)
            time.sleep(POST_OPEN + 0.9)
            items = shot_items()
            kind = classify(items, _xml_nodes())
            log(f"  退出直播后 -> {kind}")
            return kind != "live"
        kind = classify(items, _xml_nodes())
        if kind != "live":
            log(f"  已离开直播间 -> {kind}")
            return True
    log("  右上角 × 点了三次都没反应，仍在直播间")
    # 直播间会反复弹「主播新人券」模态弹窗，弹窗外的一切点击（含下面那个 ×）
    # 都被透明遮罩吞掉；实测空等 30 秒不消失、边缘右滑也退不出去。
    # 这里重开一次 App 归位——和 prepare 的冷启动是同一条路径，不是新增伤害。
    log("  直播页无解，重开 App 归位到任务中心")
    quick.open_app(TASK_BUNDLE, clean=True)
    time.sleep(2.0)
    _goto_center()
    return False


def _goto_center(tries=2):
    """从内容流回任务中心：只点左上红包球入口，不重开 App。"""
    for _ in range(tries):
        quick.tap2(*C_RED_BALL)
        time.sleep(1.6)
        if _on_center(shot_items()):
            return True
    return False


# ============ 流程骨架：观察 → 识别 → 动作 → 状态机 ============
# 旧流程的问题是结构性的，不是某一行写错：
#   1. classify 用 23 个 if 的先后顺序表达业务优先级，一个页面只能是一种类型。
#      「既有详情入口又有咨询按钮」必须二选一，顺序错一位就整类失效 ——
#      consult 排在 aggregate 后面，带「查看详情」的页面就永远点不到咨询。
#   2. run_once 的 for depth in range(4) 除了 rules/appstore 全 break，实际只处理一层。
#   3. 没有任何对象记得"这条广告的咨询点没点"，一跳第三方 App 再切回来，进度全丢。
# 新骨架四层，各自只干一件事：
#   observe()   只抓：一帧 OCR + 一棵 source + 前台归属
#   identify()  只认：返回能力集，多标签可同时成立，不排序、不互斥
#   do_*()      只做：一件事一个函数，只返回成没成，内部自己复核
#   run_ad()    只排：一条广告 = 做转化（留资 / 咨询）→ 看够时长 → 领取 → 下一条
#
# 时间预算：每个动作开始前先看剩余预算，不够就不开始。宁可少做一个转化，
# 绝不做半截（半填的表单比没填更糟：可能提交空表 / 卡在键盘态）。
AD_BUDGET = 240.0        # 单条广告总预算（秒）：4 分钟
MAX_TIMEOUT_RECOVER = 5  # 连续几条跑满预算才认设备有问题（0 = 永不退出）
CONSULT_BUDGET = 30.0    # 咨询动作预算：点开 + 发话术 + 退
FORM_BUDGET = 70.0       # 留资表单预算（字段多，给足）
RESERVE_BUDGET = 30.0    # 留给「等倒计时 + 领取」的保底，任何转化都不能吃掉
MAX_STEPS = 12           # 单条广告最多「观察-动作」轮次
MAX_CONSULT = 1          # 每条广告最多点开几次咨询
MAX_FORM = 1             # 每条广告最多填几次表单


def observe(need_nodes=False):
    """一次抓齐判定所需的一切，返回 page 字典。

    need_nodes=False（默认）只截一帧做 OCR：一帧 0.7 秒，而 source 一次 10 秒，
    日常判定靠 OCR 足够；只有要填表 / 要精判落地页时才传 True 取元素树。

    platform 在这里一次算清，后面不再各问一遍"前台是谁"：
      ks       = 本轮目标 App
      ks_other = 另一个快手系 App（走错场，要切回来）
      third    = 第三方 App（微信 / 浏览器 / 商家自己的 App）
    取不到 bundle 时按 ks 处理：宁可少切一次前台，也不在自家 App 里瞎 activate。
    """
    items = shot_items()
    # source 一次 10 秒，默认不拉：只有调用方明确要看结构（填表 / 精判落地页）才取
    nodes = (_xml_nodes() or []) if need_nodes else []
    cur = quick.active_bundle()
    if not cur or cur == TASK_BUNDLE:
        platform = "ks"
    elif cur in KUAISHOU_BUNDLES:
        platform = "ks_other"
    else:
        platform = "third"
    return {"items": items, "nodes": nodes,
            "ocr": " ".join((it.text or "") for it in items),
            "src": " ".join(str(n["name"] or "") for n in nodes),
            "platform": platform, "bundle": cur or ""}




def do_promo(page):
    """「再看1个」浮层：点「领取奖励」接下一条。

    绝不能点浮层的 ×：实测 × 会把浮层连同广告一起关掉，直接掉回任务中心，链断在这。
    """
    it = hit(page["items"], ["领取奖励", "立即领取", "立即观看"])
    if it is not None:
        quick.tap2(*[int(v) for v in it.center])
        log(f"  点「{it.text[:8]}」接下一集")
    else:
        log("  没读到「领取奖励」文字，用固定坐标兜底")
        quick.tap2(*C_WATCH_PROMO_REWARD)
    time.sleep(1.2)
    return True




# ---- 动作层：只回答"成没成"，内部自己循环复核 ----
def do_consult(page):
    """咨询：已在会话里就直接发话术；否则点咨询入口进会话。

    只认 CONSULT_ONLY 窄表，不碰购买 / 浏览类按钮：旧 open_consult 用宽表
    （含「立即购买 / 去购买 / 立即抢购」）还带固定坐标兜底，落在商品页就是下单风险。
    """
    if _in_chat(page["items"]) or _source_hit(page["nodes"], _CHAT_WORDS):
        log("  已在咨询会话页，直接发话术")
        return handle_chat()
    # 落地页上的转化 CTA 才是进留资表单的门，优先走它；点错了会落到咨询预约列表 / 空页。
    cta = hit(page["items"], LEAD_CTA)
    if cta is not None:
        log(f"  落地页转化入口「{cta.text}」，点它进留资表单")
        quick.tap2(*[int(v) for v in cta.center])
        time.sleep(0.9)
        after = shot_items()
        k = classify(after, [])
        if k == "lead" and is_lead_form(after, []):
            return do_form(None)
        if k == "chat" or _in_chat(after):
            return handle_chat()
        log(f"  转化入口点开后判为 {k}，回到常规咨询路径")

    it = consult_cta(page["items"])
    if it is None:
        log("  咨询入口：OCR 没找到，不盲点固定坐标")
        return False
    quick.tap2(*[int(v) for v in it.center])
    time.sleep(1.2)          # H5 起稳 ≥0.5s；客服浮层还要拉接口，0.6 秒常是白屏/旧帧
    after = shot_items()
    # 首点常只展开卡片，二次点才真跳；已经在会话里就别再点
    if not _in_chat(after):
        btn = consult_cta(after)
        if btn is not None:
            quick.tap2(*[int(v) for v in btn.center])
            time.sleep(1.2)
            after = shot_items()
    # 会话页判定只走 OCR：为一帧判定付 10 秒的 source 不值得，
    # 会话页顶部本来就有「你已进入服务咨询会话」这行字
    # 客服浮层要等接口回来才渲染。原来一帧不是会话就判失败，等于把「正在加载」
    # 的咨询入口直接扔掉（日志「点开后判为 consult」连出现两次就是这么来的）。
    for i in range(2):
        if _in_chat(after):
            break
        k_now = classify(after, [])
        # 页面已经稳定成别的形态（团购/商户列表/表单），再等会话纯属白等 5 秒
        if k_now not in ("unknown", "consult"):
            log(f"  页面已稳定为 {k_now}，不再等会话")
            break
        time.sleep(1.5)
        after = shot_items()
        log(f"  会话等待 {i + 1}/2：{'已进会话' if _in_chat(after) else '还不是'}")
    if _in_chat(after):
        return handle_chat()
    k = classify(after, [])
    if k == "unknown":
        # 页面还在加载 / 刚换页那一帧常是白屏，再抓一次，别急着判失败退回去
        time.sleep(1.5)
        after = shot_items()
        k = classify(after, [])
    log(f"  点开后判为 {k}")
    if k == "lead" and is_lead_form(after, []):
        return do_form(None)
    if k == "chat":
        return handle_chat()
    return False


def do_form(page):
    """留资表单：按字段语义填，提交到即退。

    表单判定只在进表前做一次（identify 的 caps["form"] / do_consult 的 is_lead_form），
    这里不再复核，避免"判了又否"导致白跑一屏。
    """
    log("  留资表单：按字段语义填")
    t = time.time()
    ok = handle_lead()
    ok = True if ok is None else ok
    log(f"  表单动作耗时 {time.time() - t:.1f}s（{'成功' if ok else '失败'}）")
    return ok


def do_browse(page, swipes=None):
    """没有入口时拟人浏览：上下滑几下，不点击。"""
    browse_in_place(swipes, quiet=True)
    return True


def humanize_unknown(reason=""):
    """未知页面：先像人一样看两眼再退，别直挺挺地机械返回。

    只做不会产生业务后果的动作：随机幅度上下滑 + 随机停留，**绝不点击** ——
    认不出的页面可能正盖着收银台 / 购买按钮，碰一下就是下单。
    时长控制在 1.5~3.5 秒，别把认不出的页面拖成预算黑洞。
    """
    logs = []
    r = random.random()
    if r < 0.62:
        dy = random.randint(110, 190)
        quick.swipe2(207, 660, 207, 660 - dy, random.randint(220, 320))
        logs.append(f"上滑{dy}pt")
    elif r < 0.86:
        dy = random.randint(100, 170)
        quick.swipe2(207, 420, 207, 420 + dy, random.randint(240, 340))
        logs.append(f"下滑{dy}pt")
    else:
        logs.append("只看不动")
    time.sleep(random.uniform(0.7, 1.5))

    if random.random() < 0.35:
        # 人看不到东西会再扒拉一下
        quick.swipe2(207, 640, 207, random.randint(500, 560), random.randint(220, 300))
        time.sleep(random.uniform(0.4, 0.9))
        logs.append("再扒一下")

    log(f"  拟人浏览：{'，'.join(logs)}（{reason or '未知页'}）")


def do_wait(page):
    """等倒计时到「已成功领取」。"""
    return wait_countdown()


def do_claim(page):
    """胶囊 × → 领取奖励 → 下一条。"""
    next_ad()
    return True


def handle_block(blocked, page):
    """障碍层处置：只解障，不转化。"""
    if blocked == "rules":
        close_rules(page["items"])
        return True
    if blocked == "live":
        return _exit_live()
    if blocked == "ksweb":
        log("  快手活动页：点左上返回")
        quick.tap2(*C_KS_BACK)
        time.sleep(1.1)
        return True
    if blocked == "login":
        log("  登录/验证墙：不填资料，直接退")
        return close_ad()
    log(f"  未处置的障碍类型 {blocked}，直接退回")
    return close_ad()


def return_to_chain(ad=None):
    """只负责回到广告链（播放页 / 任务中心），不做转化动作。

    退出函数只管退；点不点咨询由 run_ad 按 ad 里的进度决定，
    不再像之前那样把业务动作塞进 close_ad。
    """
    t = time.time()
    ok = close_ad()
    log(f"  退回耗时 {time.time() - t:.1f}s")
    if not ok:
        return False
    after = shot_items()
    if _on_center(after):
        log("  退到任务中心，点领福利重新接广告链")
        handle_center()
    return True


def exit_round():
    """一轮的唯一换条出口：把页面落到"下一条广告"上，为下一轮准备起点。

    合法起点只有两个：任务中心（点「领福利」进广告）、播放页（等完倒计时 → 点胶囊 ×
    接下一集）。所以先 close_ad 归位——它第一帧就会判，如果人已经在播放页，一拍即回，
    不会多点一下；只有停在上轮遗留的落地页 / 列表页 / 第三方 App 时才真的逐层退。

    商品页 / 收银台也走这条：close_ad 退回播放页之后才允许点胶囊，绝不在购物页上点。

    :return: True 已站在下一条广告上；False 退不回去 / 任务中心点不进，主循环收尾
    """
    if not close_ad():
        return False
    items = shot_items()
    if _is_center(items):
        if not handle_center():
            return False
        return _on_next_ad()          # 点完「观看广告」必须真的进了播放页才算换条
    wait_countdown()
    return bool(next_ad())


def run_ad(round_no):
    """一条广告的状态机：观察 → 认能力 → 做一件 → 再观察。

    :return: "advanced" 本条看完且已接上下一条；"done" 本条处理完、换条交给 exit_round；
             "timeout" 单条预算 AD_BUDGET 跑满

    和旧 run_once 的区别：
      1. 每步只做一件事，做完必须重新 observe，不靠一次 if-else 走到底；
      2. 转化进度记在 ad 里，跳第三方 App 再切回来也不丢；
      3. 有步数上限和总时长预算，认不出的页面不会空转。
    """
    log(f"--- 第 {round_no} 轮开始 ---")
    ensure_unlocked()
    if not _back_to_ks():
        log("  切不回目标 App，本轮跳过")
        return "done"
    ensure_chain()

    t0 = time.time()
    ad = {"round": round_no, "consult": 0, "form": 0,
          "waited": False, "claimed": False}
    unknown_hits = 0
    last_key, repeat = None, 0
    src_fill = 0        # 本广告已补拉 source 的次数（一次 10 秒，最多两次）
    t_step = time.time()

    def left():
        return AD_BUDGET - (time.time() - t0)

    for step in range(MAX_STEPS):
        if left() <= 0:
            log(f"  本条广告跑满 {AD_BUDGET:.0f}s，本轮超时")
            return "timeout"
        page = observe()

        if page["platform"] != "ks":
            log(f"  前台 {page['bundle'] or '未知'}，先切回 {TASK_BUNDLE}")
            if not _back_to_ks():
                log("  切不回来，本轮跳过")
                return "done"
            continue

        if not page["items"] and not page["nodes"]:
            time.sleep(POLL_GAP)
            continue

        # 弹窗 / 暂停 / 系统 Alert：先解掉，页面变了就重新观察，不在旧帧上硬判
        # 异常层统一入口：系统弹窗 / 挽留弹窗 / 营销浮层都从这里过一遍，
        # 不再各处自己拼。挽留弹窗一旦漏掉，广告会被整条关掉导致本轮无法换条。
        acted = False
        if _hold_seconds(page["items"]) is not None:
            # 「再看Ns」挽留弹窗：说明倒计时压根没走完，之前的"等过了"作废
            ad["waited"] = False
        if handle_popup(page["items"], kinds=("resume", "location", "notify", "paste"),
                        verify=False):
            acted = True
        if open_popup_main(page["items"]):
            acted = True
        GUARD.check_and_handle(page["items"])
        if acted:
            continue

        caps = identify(page)

        # 落地页候选（有咨询 / 详情 / 表单入口）值得花一次 source：留资表单必须靠
        # 结构识别，这是重点路径，不能为省 10 秒漏掉一条；认不出的页面也补一次精判。
        # 每条广告最多补两次，播放页（只有 video）不补。
        _todo = ((caps["form"] and ad["form"] < MAX_FORM)
                 or (caps["consult"] and ad["consult"] < MAX_CONSULT)
                 or caps["list"]
                 or not (caps["center"] or caps["video"] or caps["blocked"]
                         or caps["consult"] or caps["form"] or caps["list"]))
        if not page["nodes"] and _todo and src_fill < 2:
            src_fill += 1
            log("  补一次 source 精判")
            page = observe(need_nodes=True)
            caps = identify(page)

        # 同一组能力连续 3 次没变 = 动作没生效（弹窗关不掉 / 返回点不动），
        # 再试只是白烧预算，直接收工去下一条
        _key = (caps["center"], caps["video"], caps["consult"], caps["form"],
                caps["list"], caps["promo"], caps["blocked"])
        if _key == last_key:
            repeat += 1
            if repeat >= 3:
                log("  同一页面连续 3 次没变化，本轮收工")
                return "done"
        else:
            last_key, repeat = _key, 0

        _dt = time.time() - t_step
        t_step = time.time()
        log(f"  [第{step + 1}步 剩{left():.0f}s 上步{_dt:.1f}s] center={int(caps['center'])} "
            f"video={int(caps['video'])} consult={int(caps['consult'])} "
            f"form={int(caps['form'])} list={int(caps['list'])} "
            f"blocked={caps['blocked'] or '-'}")

        if caps["promo"]:
            # GUARD 可能已经把这个浮层点掉了，旧帧不能直接用：先确认还在，
            # 否则固定坐标会落在页面中央（那儿常常是「在线咨询」）
            now = observe()
            if not _promo_open(now["items"], now["nodes"]):
                log("  浮层已消失，重新观察")
                continue
            do_promo(now)
            # 接的是新一条广告：本条的等待 / 领取进度作废，预算重新计时
            ad = {"round": round_no, "consult": 0, "form": 0,
                  "waited": False, "claimed": False, "entered": False}
            t0 = time.time()
            last_key, repeat = None, 0
            src_fill = 0
            continue

        if caps["center"]:
            handle_center()
            continue

        if caps["blocked"]:
            if caps["blocked"] in ("pay", "goods"):
                if caps["blocked"] == "goods":
                    # 商品 / 团购页也当"看一眼"：上下滑两轮，节奏放慢，只滑不点。
                    # 页面上全是「立即抢购」「加入购物车」，任何点击都可能是下单。
                    browse_in_place(swipes=2, quiet=True, pause=0.3,
                                    max_seconds=5.0)
                    log("  goods 页：只滑动浏览，不点任何按钮，随后退回播放页")
                else:
                    log("  pay 页：不点任何内容，先退回播放页再等倒计时")
                # 团购/收银台是 H5 里的一层：不先退出去，倒计时胶囊永远读不到，
                # 等满超时再 next_ad 也是空转，下一轮还是同一条广告（看着就是死循环）。
                # 换条统一交给本轮收尾 exit_round：这里只标记"这条处理完了"
                return "done"
            if caps["blocked"] == "appstore":
                close_appstore(page["items"], page["nodes"])
                continue
            handle_block(caps["blocked"], page)
            continue

        # —— 转化（重点）：咨询 > 留资。两个都做，各限一次 ——
        # 同一页两者都成立时先走咨询：落地页常把「咨询」做成右浮球/底部按钮，
        # 而表单只是同一页里的手机号框；先填表会把咨询入口一起带走（页面跳走后
        # 回来已是别的页），咨询这一步就永远做不成。
        # 预算不够就整条跳过，不做半截；剩下的时间留给等倒计时和领取，保证链不断
        # 播放页上那颗「查看详情 / 咨询」是进落地页的门，要点；但一条广告只点开一次：
        # 填完表退回播放页后再点，就是把同一条广告的详情页又拉一遍（实测第3步）。
        if caps["consult"] and ad["consult"] < MAX_CONSULT \
                and not (caps["video"] and ad.get("entered")):
            if caps["video"]:
                ad["entered"] = True
            if left() >= CONSULT_BUDGET + RESERVE_BUDGET:
                if do_consult(page):
                    ad["consult"] += 1   # 真进会话/发过话术才算做过
                    return_to_chain(ad)
                # 咨询没做成：点「在线咨询」常落到商户聚合列表页 / 空页。
                # 以前无条件退回，等于把这条广告白扔；留在页上重判，
                # 列表页会走 tap_in_aggregate 进商户详情，那儿才是留资表单的门。
                # 失败不扣配额（否则第 2 步就被判「转化已做过」直接扔回链）；连错两次才放过
                ad["consult_try"] = ad.get("consult_try", 0) + 1
                if ad["consult_try"] >= 2:
                    ad["consult"] = MAX_CONSULT
                    log("  咨询入口连点两次没进会话，本条放弃咨询")
                continue
            else:
                log(f"  咨询页：剩余 {left():.0f}s 不够发话术，跳过，保链优先")
                if not return_to_chain(ad):
                    return "done"
            continue

        if caps["form"] and ad["form"] < MAX_FORM:
            if left() >= FORM_BUDGET + RESERVE_BUDGET:
                ad["form"] += 1
                do_form(page)
                return_to_chain(ad)
            else:
                log(f"  留资页：剩余 {left():.0f}s 不够填表，跳过，保链优先")
                if not return_to_chain(ad):
                    return "done"
            continue

        if caps["video"]:
            if not ad["waited"]:
                if do_wait(page):
                    ad["waited"] = True
                    continue
                # 两帧没胶囊：多半退到中间层了，退回链上重来（不算等过）
                if not return_to_chain(ad):
                    return "done"
                continue
            # 播完后盖的「额外金币」弹层会挡住切条，有就领（15s），没有立即返回；
            # 预算不够就直接跳过，别为额外金币把这一条拖到超时
            if left() >= 25.0:
                claim_extra_coin(page["items"])
            do_claim(page)
            ad["claimed"] = True
            after = shot_items()
            if _hold_seconds(after) is not None:
                log("  倒计时还没走完，等够秒数再领，不结束本轮")
                _resume_hold(after)
                ad["waited"] = False
                continue
            if _promo_open(after):
                log("  点完胶囊弹「再看1个」浮层，点领取奖励接下一集")
                do_promo({"items": after, "nodes": []})
                ad["waited"] = False
                ad["claimed"] = False
                continue
            if hit(after, ["已成功领取"]) is not None:
                log("  还在已结算页，没切到下一条，交给收尾换条")
                return "done"
            log(f"--- 第 {round_no} 轮结束 ---")
            return "advanced"

        if caps["list"]:
            if only_live_cards(page["items"]):
                log("  卡片全是直播入口，本轮收工交给收尾换条")
                return "done"
            if not tap_in_aggregate(page["items"]):
                do_browse(page, 1)
            continue

        # 转化已经做完，页面上只剩残留的咨询 / 表单入口：不要浏览 ——
        # 上下滑会把已经回到的播放页滑走，这条广告就白看了。直接回链等倒计时。
        # 已经在播放页（胶囊/倒计时在）时不要回链：close_ad 一眼就判"已在播放页"
        # 直接 return，页面一步没动，连着 3 步就是"同一页面连续没变化"收工。
        # 交给下面的 video 分支正常等倒计时 / 领金币。
        if (caps["consult"] or caps["form"]) and not caps["video"]:
            log("  转化已做过，剩余入口忽略，直接回链")
            if not return_to_chain(ad):
                return "done"
            continue

        unknown_hits += 1
        if unknown_hits >= 2:
            log("  连续两页都认不出，本轮收工")
            return "done"
        log("  没有可做的动作，拟人浏览后退回广告链")
        _txt = " / ".join(i.text for i in page["items"] if (i.text or "").strip())[:90]
        log(f"  页面文字：{_txt}")
        humanize_unknown(f"未知页 第{unknown_hits}次")
        if not return_to_chain(ad):
            return "done"

    log(f"  步数用完（{MAX_STEPS} 步 / 剩{left():.0f}s），本轮收工")
    return "done"




def run_once(round_no):
    """入口：一条广告 = 一次状态机跑完。旧实现留在 _run_once_legacy 备查。"""
    return run_ad(round_no)


def _apply_cli():
    """解析命令行：位置参数 rounds，可选 --minutes / --app / --clean-start。

    --clean-start on|off：启动时是否清后台重开 App（默认 on）。
    off 只把 App 切到前台，省掉冷启动那 3~5 秒，代价是停在不干净的页面要多退几层。
    """
    global DEFAULT_ROUNDS, MINUTES, TASK_BUNDLE, CLEAN_START
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("rounds", nargs="?", default=None)
    p.add_argument("--minutes", default=None)
    p.add_argument("--app", default=None, choices=["kuaishou", "nebula"])
    p.add_argument("--clean-start", default="on", choices=["on", "off"])
    p.add_argument("--ocr-device", default=None, choices=["cpu", "gpu"])
    a = p.parse_args()
    if a.rounds:
        DEFAULT_ROUNDS = int(a.rounds)
    if a.app:
        TASK_BUNDLE = APP_BUNDLES[a.app]
    if a.minutes:
        MINUTES = float(a.minutes)
        DEFAULT_ROUNDS = 0        # 按时间跑时，轮次不参与
    CLEAN_START = (a.clean_start != "off")
    if a.ocr_device:
        ocr_mod.set_device(a.ocr_device)


def hard_recover(reason=""):
    """终极大兜底：清后台把 App 重新拉起并归位任务中心。

    单条广告跑满 AD_BUDGET 不再结束整场，清一次后台让页面状态、卡死的
    WebView、黑掉的 cap 全部重置，然后接着做下一条。
    这里强制走 CLEAN_START=True 的 prepare()，不受 --clean-start off 影响。

    :return: True 已重拉（不管有没有确认到任务中心，都继续跑）；False 重拉抛错。
    """
    global CLEAN_START
    log(f"  ！！兜底恢复（{reason or '未知'}）：清后台重拉 {TASK_BUNDLE}")
    saved = CLEAN_START
    CLEAN_START = True
    try:
        prepare()
        return True
    except Exception as e:
        log(f"  重拉失败：{type(e).__name__}: {str(e)[:70]}")
        return False
    finally:
        CLEAN_START = saved


def main():
    global TASK_BUNDLE
    _apply_cli()
    OCR_DEVICE = getattr(ocr_mod, "OCR_DEVICE", "cpu")
    max_rounds = DEFAULT_ROUNDS
    rounds = 0
    print(f"=== {TASK_NAME} 启动（Ctrl+C 停止）===")
    conn = quick.ensure_session()
    if conn.get("error"):
        print(f"连接 WDA 失败：{conn['error']}")
        return
    if conn.get("reconnected"):
        print("WDA 会话已重建")

    # 预热 OCR 并把实际生效的设备打出来。引擎是懒加载的：不预热的话首次识别要等
    # 1.5~10 秒；而且只有真跑过一帧，device_info() 才知道 GPU 到底起没起来
    # （--ocr-device gpu 只是请求，CUDA 不可用时会静默回落到 CPU）。
    _t = time.time()
    _frame, _ferr = quick.shot_bytes()
    if _frame:
        try:
            ocr_mod.recognize(_frame)
        except Exception as _e:
            log(f"OCR 预热失败：{type(_e).__name__}: {str(_e)[:60]}")
    _dev = ocr_mod.device_info()
    _want = (OCR_DEVICE or "cpu").lower()
    if _want != _dev:
        log(f"OCR 设备：{_dev}（请求的是 {_want}，已回落）预热 {time.time() - _t:.1f}s")
    else:
        log(f"OCR 设备：{_dev}，预热 {time.time() - _t:.1f}s")
    # 前台已经停在快手系某个 App 时跟随它：用户在快手做任务，不能按默认参数把他切到极速版
    cur_app = quick.active_bundle()
    if cur_app in KUAISHOU_BUNDLES and cur_app != TASK_BUNDLE:
        log(f"当前前台是 {cur_app}，跟随它（参数给的是 {TASK_BUNDLE}）")
        TASK_BUNDLE = cur_app

    # 同上：单跑停在快手系里就接着跑，别重开 App 把手机带回桌面。
    if MINUTES > 0 or quick.active_bundle() not in KUAISHOU_BUNDLES:
        prepare()
    deadline = 0.0
    if MINUTES > 0:
        deadline = time.time() + MINUTES * 60
        print(f"按时间跑 {MINUTES:g} 分钟，到点跑完当前一轮退出", flush=True)

    timeouts = 0
    try:
        while True:
            if deadline and time.time() >= deadline:
                print(f"跑满 {MINUTES:g} 分钟，退出", flush=True)
                break
            if max_rounds and rounds >= max_rounds:
                print(f"跑满 {rounds} 轮，退出")
                break
            rounds += 1
            try:
                status = run_once(rounds)
            except Exception as e:
                log(f"第 {rounds} 轮异常：{type(e).__name__}: {str(e)[:90]}")
                status = "done"
            if status == "timeout":
                print(f"第 {rounds} 轮超时（{AD_BUDGET:.0f}s），清后台重拉后继续", flush=True)
                if not hard_recover("单条广告跑满预算"):
                    print("重拉失败，收尾退出", flush=True)
                    break
                timeouts += 1
                if timeouts >= MAX_TIMEOUT_RECOVER:
                    print(f"连续 {timeouts} 条广告都跑满预算，设备或网络可能有问题，收尾退出", flush=True)
                    break
                time.sleep(ROUND_GAP)
                continue
            timeouts = 0                     # 这轮正常出结果，超时计数清零
            if status != "advanced" and not exit_round():
                print(f"第 {rounds} 轮找不到换条出口，清后台重拉后继续", flush=True)
                if not hard_recover("换条失败"):
                    print("重拉失败，收尾退出", flush=True)
                    break
                timeouts += 1
                if timeouts >= MAX_TIMEOUT_RECOVER:
                    print(f"连续 {timeouts} 轮都换不了条，收尾退出", flush=True)
                    break
                continue
            if max_rounds and rounds >= max_rounds:
                break
            time.sleep(ROUND_GAP)
    except KeyboardInterrupt:
        print("手动停止")
    finally:
        # 收尾：跑满轮次 / 手动停止都走这里，把快手带回前台并退回播放页，
        # 别把手机停在第三方 App 或落地页上
        _back_to_ks()
        if close_ad(max_layers=3):
            log("  收尾完成，已回到快手广告链")
        else:
            log("  收尾未退到播放页，已切回快手")


# 判定层的外部数据源：source 节点 + 顶部胶囊条 OCR
configure(nodes_fn=_xml_nodes, zone_fn=_capsule_zone_text)

_ad_lead.bind(globals())   # 用 globals 而非 sys.modules：非脚本方式加载也不会 KeyError


if __name__ == "__main__":
    main()
