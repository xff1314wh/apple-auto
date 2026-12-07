# -*- coding: utf-8 -*-
"""自动化流程：快手极速版「看广告得金币」咨询任务

流程（一轮 = 一条广告，走一次状态机）：
  任务中心 → 领福利 → 广告播放页
  → 做转化（留资表单 / 在线咨询，各限一次，两个都做）→ 退回播放页
  → 等倒计时到「已成功领取」→ 胶囊 × → 领取奖励 → 下一条。

结构分四层（见 run_ad 上方说明）：
  observe() 抓一帧 + source + 前台归属 → identify() 返回能力集（可多标签共存）
  → do_*() 做一件事 → run_ad() 按「转化 → 等时长 → 领取」排顺序。
  classify() 保留给点开后的二次判定用；run_once 是入口，旧实现留在 _run_once_legacy。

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
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "core"))

import quick
import screen
import ocr as ocr_mod
import issue_checker as checker_mod
import handoff
from guard import IssueGuard

# ============ 可调配置 ============
# 在线聊天发送的咨询话术（1 句）
CONSULT_TEXT = "你好，课程怎么收费？想了解一下。"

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
# 隐私 / 用户协议勾选文案
AGREEMENT_WORDS = ["已阅读并同意", "阅读并同意", "阅读并接受", "隐私协议", "用户协议", "隐私保护协议", "保护协议",
                   "保护声明", "授权与保护", "个人信息授权"]
# 表单字段语义分类（跨行业通用，按标签 / 占位词判断填什么）
FIELD_PHONE = ["手机", "电话", "联系方式"]
FIELD_NAME = ["姓名", "名字", "称呼"]
FIELD_SKIP = ["验证码", "短信", "城市", "地区", "区县", "所在城市", "城市选择"]
# 随机中文名用字
SURNAMES = ["王", "李", "张", "刘", "陈", "杨", "赵", "黄", "周", "吴", "徐", "孙"]
GIVEN_NAMES = ["伟", "芳", "娜", "敏", "静", "磊", "军", "洋", "勇", "艳", "杰", "涛", "明", "超", "雪", "晨"]
# 提交 / 发送验证码按钮文案
SUBMIT_WORDS = [
    # 提交 / 确认
    "提交", "立即提交", "确认提交", "确认", "确定", "下一步",
    # 验证码
    "发送验证码", "获取验证码",
    # 预约 / 报名
    "立即预约", "免费预约", "在线预约", "马上预约", "预约试听", "预约体验", "预约报名", "立即报名",
    # 领取 / 福利 / 优惠
    "立即领取", "免费领取", "一键领取", "去领取", "领取福利", "领取优惠", "领福利", "领券", "预约好礼",
    # 方案 / 报价 / 名额留资
    "获取方案", "定制方案", "定制报价", "获取报价", "方案报价", "一键获取", "免费获取", "获取1v1", "获取名额", "预留名额",
    # 汽车 / 房产类长句按钮（「同意并获取购车落地方案」这种整句作按钮文案的）
    "落地方案", "获取底价", "获取购车", "获取优惠", "同意并获取", "获取资料", "预约到店",
    # 一键系列
    "一键预约", "一键咨询", "一键获取", "一键报名", "一键提交",
    # 试听 / 体验
    "免费试听", "申请试听", "免费体验", "立即体验",
]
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
ROW_TOL = 60        # 任务标题与同行按钮允许的 y 坐标差（逻辑像素）
BROWSE_SWIPES = 1   # 无咨询入口时，落地页上下滑动浏览次数
LEAD_GAP = 0.06      # 表单内点击 / 输入后的最小间隔（秒，尽量快）
LEAD_SCROLL_WAIT = 0.15  # 表单上滑到下一屏后的起稳等待（秒）
# 播放页底部转化 / 咨询按钮文案变体
CONSULT_BTNS = ["立即咨询", "在线咨询", "免费咨询", "免费预约", "立即预约", "预约咨询",
                "一键购买", "立即购买", "立即下单", "去购买", "立即抢购",
                "点击并浏览", "浏览15秒", "浏览 15 秒"]
# 判定层专用的窄词表：只认「能点进会话」的咨询入口。
# 不含预约（可能弹日期选择）、不含购买/浏览（那属于商品页与激励弹层）。
# 快手自家活动页（每日打卡 / 白拿好礼 / 开启挑战）：超长 H5，左上角只有一个
# 画出来的返回箭头，source 里没有 name，OCR 也读不出，只能按固定坐标退。
_KS_WEB_WORDS = ("白拿好礼", "每日打卡", "打卡365天", "打卡90天", "开启挑战",
                 "爆款推荐", "去看看其他白拿好礼", "完成365天打卡任务")
C_KS_BACK = (26, 70)

_DETAIL_ENDS = ["查看详情", "去看看", "立即查看", "了解更多",
                "免费试听", "免费体验", "到店礼"]
# 应用下载落地页的 CTA：播放页不可能有下载按钮，出现它就说明人已经在落地页
_APP_CTA_WORDS = ("立即下载", "去下载", "免费下载", "下载app", "下载App",
                  "立即安装", "去安装", "打开app", "打开App")

# 落地页「获取专属方案！/ 免费获取方案」这类转化 CTA：点它才进留资表单。
# 「在线咨询」进的多是咨询预约列表 / 空页，点错门就永远填不上表。
LEAD_CTA = ["获取专属方案", "获取方案", "免费获取方案", "领取专属方案",
            "获取定制方案", "免费获取定制", "获取1v1", "1v1定制",
            "获取专属报价", "免费获取报价", "立即获取方案", "获取专属"]

CONSULT_ONLY = ["立即咨询", "在线咨询", "免费咨询", "预约咨询",
                "免费预约", "立即预约", "预约体验", "马上预约",
                "免费申请", "在线申请", "测评申请",
                # 美团/大众点评类落地页右下角只有一颗「咨询」浮动球，没有前缀
                "咨询"]
# 直播页识别特征：source 节点词可直接命中；OCR 走 _ocr_live 加严判定。
# 「说点什么」只是通用评论框占位，普通广告页也有，单凭它会误判成直播页并整轮空转。
# 注意：「说点什么」是通用评论框占位，普通广告播放页也有，不能算直播特征
# （算进去的话每条带评论框的广告都会被判成直播页直接退掉）。
LIVE_SOURCE_WORDS = ["退出直播", "在线观众榜", "关注了主播", "当前直播通用", "快关注我吧"]
LIVE_OCR_STRONG = ["万观看", "主播新人券", "讲解中", "观众榜", "退出直播"]
LIVE_OCR_WEAK = ["说点什么", "在线观众", "进入直播间"]

# ============ 标定坐标（414×896） ============
# L0 任务中心
C_WELFARE = (362, 483)          # 「看广告得金币」行 · 领福利（新版任务中心实测）
C_POPUP_CLOSE = (371, 187)      # 运营弹窗右上角 ×（新版任务中心实测，非顶部栏图标位）
C_RED_BALL = (47, 160)          # 发现页左上红包悬浮球 → 任务中心（H5，实测约 4 秒加载）
# L1 播放页咨询按钮（收起态 / 展开态）
C_CONSULT_FOLDED = (207, 732)
C_CONSULT_OPEN = (207, 834)
# H5 顶部三按钮（source 实测中心）
C_BACK = (31, 70)
# H5 容器导航栏次左「×」：关掉整页（左「<」只退内部一层，弹层页按这个才出得去）
C_H5_CLOSE = (78, 71)
# 第三方 App 顶部「返回快手 / 快手极速版」小字条（左上角固定点，多帧 OCR 实测中心 ≈(46,38)）
C_BACK_KS = (46, 38)
# 播放页胶囊关闭 × 与激励弹窗「领取奖励」
C_CAPSULE_X = (186, 78)
C_REWARD = (207, 514)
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
     "max_rounds": 2, "note": "定位授权一律点「允许」（右侧按钮，真机截图标定 274,508）；"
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


def save_shot():
    """落盘一张待办截图，返回路径；失败返回空串。"""
    data, err = quick.shot_bytes()
    if err or not data:
        return ""
    os.makedirs(SHOT_DIR, exist_ok=True)
    p = os.path.join(SHOT_DIR, f"handoff_{int(time.time() * 1000)}.png")
    try:
        open(p, "wb").write(data)
        return p
    except Exception:
        return ""


def shot_items():
    """截图并识别，返回 OcrItem 列表；失败返回空列表。"""
    data, err = quick.shot_bytes()
    if err or not data:
        return []
    try:
        return ocr_mod.recognize(data)
    except Exception:
        return []


# 标题/分隔语里才会出现的符号：带这些的一律不当按钮
_TITLE_MARKS = ("-", "—", "–", "·", "•", "|", "：")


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


def tap_item(item, fallback):
    """命中点其中心，未命中点兜底坐标。"""
    if item is not None:
        quick.tap2(*[int(v) for v in item.center])
    else:
        quick.tap2(*fallback)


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


def _xml_nodes():
    """解析 source XML，返回可见元素字典列表（type/name/value/placeholder/center/矩形）。

    WebView 内输入框 / 按钮在 source 里带矩形坐标，用于分类与兜底；填值优先走
    element id click + set_value（坐标 tap 常聚焦不上 WebView 输入框）。
    """
    nodes = []
    xml = _source_xml()
    if not xml:
        return nodes
    for tag in re.findall(r"<XCUIElementType\w+\b[^>]*>", xml):
        def num(k):
            v = _xml_attr(tag, k)
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        x, y, w, h = num("x"), num("y"), num("width"), num("height")
        if None in (x, y, w, h):
            continue
        nodes.append({
            "type": _xml_attr(tag, "type") or "",
            "name": _xml_attr(tag, "name") or "",
            "value": _xml_attr(tag, "value") or "",
            "placeholder": _xml_attr(tag, "placeholderValue") or "",
            "center": (int(x + w / 2), int(y + h / 2)),
            "x": x, "y": y, "w": w, "h": h,
        })
    return nodes


# 导航栏广告标识 / 反馈 / 更多图标（不是返回或关闭按钮），名字带这些词直接忽略
# App Store 产品详情 / 截图画廊页特征词（这个页面只认「完成」，别的都不点）
_APPSTORE_WORDS = ("App Store", "AppStore", "获取", "评分", "版本", "查看详情", "预览")


def _looks_appstore(items):
    """OCR 判定 App Store 产品详情页：右上角有「完成」，且画面带商店特征词。"""
    if not any((it.text or "").strip() == "完成" and it.center[1] < 130 for it in items):
        return False
    return any(w in (it.text or "") for it in items for w in _APPSTORE_WORDS)


def _appstore_nodes(nodes):
    """source 里是否出现 App Store 系统页的容器 / 特征。"""
    blob = " ".join((n["name"] or "") + " " + (n["value"] or "") for n in (nodes or []))
    return ("ScreenshotsGalleryView" in blob or "StoreKit" in blob
            or "AppStore" in blob or "App Store" in blob)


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


def _nav_buttons(nodes=None):
    """解析导航栏 back / close 按钮中心坐标；找不到对应项为 None。

    优先按可访问性 name 含 back / close 识别；广告负反馈、信息、更多等图标既不当返回也不当关闭。
    位置兜底：导航栏（y<120）按钮按 x 排序，最左当返回；关闭只取标题左侧候选，最右侧
    图标视为广告标识排除。每帧动态读真实坐标，不依赖死坐标。
    """
    if nodes is None:
        nodes = _xml_nodes()
    back = close = None
    nav_btns = []
    for n in nodes:
        if n["type"] != "XCUIElementTypeButton" or n["center"][1] > 120:
            continue
        low = (n["name"] or "").lower()
        if any(w in low for w in _AD_ICON_WORDS):
            continue
        if "back" in low:
            back = n["center"]
        elif "close" in low or "dismiss" in low or "×" in low or "退出直播" in low:
            close = n["center"]
        else:
            nav_btns.append(n)
    if back is None or close is None:
        nav_btns.sort(key=lambda b: b["center"][0])
        if back is None and nav_btns:
            back = nav_btns.pop(0)["center"]
        if close is None:
            cands = [b for b in nav_btns if b["center"][0] <= 310]
            if cands:
                close = cands[0]["center"]
    return back, close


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
        log("  没找到键盘上的「完成」，跳过收键盘")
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


# 登录墙 / 验证墙：第三方账号登录、滑块/身份核实。这类页面绝不填资料、不提交，直接退出
LOGIN_WORDS = ["手机号快捷登录", "快捷登录", "请输入手机号码", "请输入手机号", "发送验证码",
               "请输入验证码", "第三方账户登录", "我已阅读并同意", "滑块验证", "身份核实",
               "向右滑动滑块", "滑动验证"]
# 商户聚合流：列表页（多张商户卡片 + 去看看/立即领取），不是单页留资表单
AGGREGATE_WORDS = ["去看看", "立即领取", "倾情推荐", "条评价", "免费试听", "到店礼",
                   "商户", "免费体验"]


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


_SYS_ALERT_KW = ("想使用你当前的位置", "想使用您当前的位置", "使用你的位置", "使用您的位置",
                 "获取你的位置", "获取您的位置", "允许访问", "想访问你的位置", "想访问您的位置",
                 "想给您发送通知", "想要发送通知", "想给您推送", "想访问你的")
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


def handle_popup(items=None, kinds=None, verify=None):
    """统一弹窗处理：认弹窗 → 选按钮 → 点 → （首次）确认消失。

    :param items: 复用上层这一帧的 OCR 结果；不给就现截一帧
    :param kinds: 只处理这些 kind（旧函数改壳时限定范围用）
    :param verify: 是否验证消失；默认只在某类弹窗第一次出现时验证
    :return: 处理掉的 kind 字符串；没有弹窗返回 None
    """
    items = items if items is not None else shot_items()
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
            log(f"  弹窗「{kind}」认得但找不到可点按钮，跳过")
            return None
        x, y, label, via = got
        log(f"  弹窗「{kind}」→ 点「{label[:8]}」({x},{y}) via={via}")
        quick.tap2(x, y)
        time.sleep(0.9)
        do_verify = verify if verify is not None else (kind not in _VERIFY_ONCE)
        if do_verify:
            after = shot_items()
            if not _popup_match(rule, after):
                _VERIFY_ONCE.add(kind)
                log(f"  弹窗「{kind}」已消失")
            else:
                log(f"  弹窗「{kind}」点完还在，交给上层重判")
        return kind
    return None


def _is_aggregate_list(nodes=None):
    """source 层识别商户聚合流：多条评价 / 多个评分即视为商户列表，不当单页表单填底部框。"""
    if nodes is None:
        nodes = _xml_nodes()
    if not nodes:
        return False
    review = sum(1 for n in nodes if "条评价" in (n["name"] or ""))
    score = sum(1 for n in nodes if re.search(r"\d\.\d\s*分", n["name"] or ""))
    return review >= 2 or score >= 2


def _is_lead_form(nodes, items):
    """结构判定留资表单：有输入框，且带姓名/电话类字段标签或提交咨询钮。

    词表覆盖不到的行业表单（汽车 / 房产 / 家装等，字段为姓名、电话、车系、门店）靠结构识别，
    避免被判 unknown 走空滑。login 墙、聚合流已在 classify 前面截走，不会落到这里。
    """
    if not nodes:
        return False
    if not any(n["type"] == "XCUIElementTypeTextField" for n in nodes):
        return False
    blob = " ".join((n["name"] or "") + " " + (n["value"] or "") for n in nodes).lower()
    has_field = any(k in blob for k in FIELD_PHONE + FIELD_NAME)
    has_submit = _source_hit(nodes, SUBMIT_WORDS) is not None or hit(items, SUBMIT_WORDS) is not None
    return has_field or has_submit


_LEAD_WORDS = ["立即免费领取", "预约好礼", "请填写联系方式", "请输入您的手机号", "诊疗城市",
               "定制方案", "获取1v1", "隐私保护协议", "意向城市",
               "期望的诊疗城市", "预算范围"]
_CHAT_WORDS = ["你已进入服务咨询会话", "可详细描述您的问题", "在线中", "输入消息",
               "请输入消息", "请输入您想咨询", "请输入您的问题", "咨询客服", "在线客服",
               # 百度系 / 医美系会话页常写「在线老师」+「请您输入」+「发送」
               "在线老师", "请您输入", "在线咨询会话",
               # 百度爱采购 / 本地生活商家页的客服浮层：只有这几句，没有「在线客服」字样
               "客服在线为您服务", "在线为您服务", "有什么可以帮您解答"]
_PHONE_WORDS = ["打电话", "拨打电话", "电话咨询"]
_EMPTY_WORDS = ["未能匹配", "没有找到", "暂无匹配", "暂无结果", "无匹配结果"]


def _ocr_live(items):
    """OCR 侧直播判定：强特征命中任一，或弱特征同时命中两个以上。"""
    text = " ".join((getattr(it, "text", "") or "") for it in items)
    if any(w in text for w in LIVE_OCR_STRONG):
        return True
    return sum(1 for w in LIVE_OCR_WEAK if w in text) >= 2


# 规则说明页：标题在页面顶部才算；广告页底部那行「①规则说明」是入口，不是规则页
_RULES_WORDS = ("规则说明", "活动规则", "金币规则", "规则详情", "活动细则", "任务规则")
_RULES_CLOSE = ("我知道了", "知道了", "关闭", "返回", "返回快手")


def _looks_rules(items):
    t = hit(items, _RULES_WORDS)
    return t is not None and t.center[1] < 240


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


def classify(items, nodes=None):
    """落地页 / 播放页类型判定。返回类型字符串。

    判定顺序：真登录墙（无可填字段）→ 直播 → 在线咨询 → 留资表单 → 聚合列表 → 其他。
    登录墙与留资表单共用「手机号 / 已阅读并同意」文案，靠有没有可填字段 + 提交按钮区分；
    聚合列表页底部常挂手机号表单，这种要填表，不能按列表页跳过。
    词表同时匹配 OCR 文本与 source 节点；source 抓不到（封闭 WebView）时只靠 OCR。
    """
    if nodes is None:
        nodes = _xml_nodes()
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
        if _is_capsule_text(_capsule_zone_text()):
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
    # 商品广告 / 商品详情：有购买入口，不点任何东西，看完视频直接跳过
    if hit(items, GOODS_WORDS) or _source_hit(nodes, GOODS_WORDS):
        return "goods"
    # 留资表单页也常挂「请输入手机号码 / 我已阅读并同意」，有可填字段 + 提交按钮时
    # 不算登录墙，否则表单会被判成 login，只退不填。
    if (hit(items, LOGIN_WORDS) or _source_hit(nodes, LOGIN_WORDS)) and not _is_lead_form(nodes, items):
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
        _looks_landing = (_landing_cta(items) or hit(items, _APP_CTA_WORDS) or _source_hit(nodes, _APP_CTA_WORDS))
        if not (_settled_ocr and _looks_landing):
            return "player"
    # 先看是不是能填的单页留资表单：商户聚合列表页底部常挂「手机号 + 提交」，这种要填表，
    # 不能再按 aggregate 跳过（否则页面明明有输入框却什么都不做）。
    if _is_lead_form(nodes, items) or hit(items, _LEAD_WORDS) or _source_hit(nodes, _LEAD_WORDS):
        return "lead"
    # 一屏挂多个卡片入口（去看看 / 查看详情 / 了解更多）才是列表页；
    # 只有单个入口的是某张卡片的详情页，往下走按咨询 / 表单判。
    # 只有一个「查看详情」的广告落地页（百度系教育广告最常见）也是一条可点的入口，
    # 之前卡在 >=2 上，这类页面全落 unknown 被空滑当死页处理。
    if sum(1 for it in items if any(k in (it.text or "") for k in _DETAIL_ENDS)) >= 1:
        return "aggregate"
    if hit(items, CONSULT_ONLY, skip_titles=True) or _source_hit(nodes, CONSULT_ONLY, skip_titles=True):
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


# ============ 分支处置 ============
def _landing_cta(items):
    """页面带明确的落地页 CTA（咨询按钮 / 查看详情）：说明人已经在落地页，不在播放页。"""
    if hit(items, CONSULT_ONLY, skip_titles=True) is not None:
        return True
    return any(any(k in (it.text or "") for k in _DETAIL_ENDS) for it in items)


def _capsule_from_nodes(nodes=None):
    """从 source 取顶部胶囊，返回 dict(text, center, box) 或 None。

    快手把这条胶囊做成了原生控件（Button / StaticText），name 就是全文案。
    OCR 读它极不稳定：白色细字压在半透明灰条上、字高只有 20px，右边还被视频大字
    盖掉三分之一，实测顶部条放大 2 倍 3 倍全读空、4 倍才勉强读出。节点这条路
    完全不经过图像，大字压不住、放大倍数也不用调。
    """
    nodes = nodes if nodes is not None else _xml_nodes()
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


_CAPSULE_COUNT_RE = re.compile(r"\d+\s*(?:s|S|秒)")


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


def _looks_like_player(items):
    """疑似播放页：底部有广告落地条（AD 角标 / 了解详情）且没有导航栏。"""
    if hit(items, ["任务中心", "金币商城"]) is not None:
        return False
    return hit(items, ["AD", "广告"]) is not None or hit(items, _DETAIL_ENDS) is not None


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


RESUME_WORDS = ["继续观看", "继续播放", "点击继续"]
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
C_WATCH_PROMO_CLOSE = (319, 352)   # 仅当领取奖励无效时兜底
WATCH_PROMO_WORDS = ["再看1个", "再看一个"]


def _capsule_item(items):
    """取顶部那条倒计时胶囊本身（要它的 box 来算 × 的位置）。"""
    for it in items:
        if _is_capsule_text(it.text) and it.center[1] < 130:
            return it
    return None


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


def _countdown_done(items):
    """倒计时是否结束：顶部胶囊变「已成功领取」。

    金币到账提示也是「已成功领取195金币」，从左上角弹出并带「金币」字样，
    不能当成倒计时结束，否则广告没看完就切条。
    """
    for it in items:
        t = (it.text or "").replace(" ", "")
        if "已成功领取" not in t:
            continue
        cx, cy = it.center
        if cy >= 130:
            continue
        # 金币到账提示贴左上角弹出，文字中心 x 更小；倒计时胶囊是居中排列的，
        # 「已成功领取927金币」这颗中心 x 约 120，原来的 150 阈值会把它一起排掉，
        # 结果每条广告都判不出结束、白等满 22 秒上限。
        if "金币" in t and cx < 100:
            continue
        return True
    return False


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


def open_consult():
    """点播放页底部转化 / 咨询按钮；首点常只展开卡片，二次点才跳落地页。"""
    items = shot_items()
    btn = hit(items, CONSULT_BTNS, skip_titles=True)
    # 先按 OCR 命中点；兜底展开态坐标
    tap_item(btn, C_CONSULT_OPEN)
    time.sleep(POST_OPEN)
    # 二次点：若仍是收起卡片，再点一次
    items = shot_items()
    btn = hit(items, CONSULT_BTNS, skip_titles=True)
    if btn is not None:
        # 展开后按钮位置会变，用新帧坐标，不写死
        quick.tap2(*btn.center)
        time.sleep(POST_OPEN)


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
    quick.keys(CONSULT_TEXT)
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
    if box2 is not None and CONSULT_TEXT[:6] in (box2["value"] or ""):
        log("  话术还留在输入框里，没发出去")
        return False
    log(f"  在线咨询已发送（发送键 {send_pos}）：{CONSULT_TEXT}")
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


def _first_option(items, used):
    """取第一个还没点过的单选卡片选项；返回 OcrItem，无则 None。"""
    for it in items:
        t = (it.text or "").strip()
        if not t or len(t) > 10:
            continue
        if any(w in t for w in OPTION_WORDS):
            key = tuple(int(v) for v in it.center)
            if key not in used:
                return it
    return None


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
    """通用留资表单：source 优先定位输入框 / 提交按钮，OCR 占位词兜底。

    字段不固定，按输入框占位 / 标签语义分类：手机电话框填随机手机号，姓名框填随机
    中文名，其余文字框填短文本；协议勾选左侧圆点；提交点到即退，不等结果。
    source 抓不到输入框时（封闭 WebView），退回 OCR 占位词定位。
    """
    used_opts = set()
    used_opt_names = set()   # 已点过的单选选项文字，二次点会取消选中
    tapped_pts = []          # 已点过的选项中心，label 对不上时按坐标兜底去重
    filled_fields = set()    # 已填输入框坐标（同屏兜底去重）
    filled_keys = set()      # 已填输入框语义 key（跨滚动去重）
    filled_kinds = set()     # 已填字段类别：phone / name / text
    agreed = False           # 隐私协议本轮只勾一次
    for screen in range(3):
        items = shot_items()
        GUARD.check_and_handle(items)
        taps_before = len(tapped_pts)

        # 折叠分组（「预算范围  展开」那种）：选项压根不在屏上，先点开再重抓一帧。
        # 真机上这一组默认是收起的，不展开就永远只有标题没有档位。
        exp = hit(items, ["展开"])
        if exp is not None:
            quick.tap2(int(exp.center[0]), int(exp.center[1]))
            log("  点「展开」放出折叠分组")
            time.sleep(0.7)
            items = shot_items()

        nodes = _xml_nodes()

        if nodes:
            # —— source 轨：按字段块归属匹配，标题下的输入框 / 选项各归各字段 ——
            textfields = [x for x in nodes if x["type"] == "XCUIElementTypeTextField"]
            eids = quick.find_elements("//XCUIElementTypeTextField")
            tf_idx = {id(f): i for i, f in enumerate(textfields)}
            blocks = _field_blocks(nodes)

            for b in blocks:
                kind = _classify_field(b["title"])
                if kind == "skip":
                    continue  # 城市 / 地区 / 验证码选择器，不填不点
                for f in b["fields"]:
                    hint = _field_hint(f, nodes)
                    fkind = _classify_field(hint)
                    fkind = kind if fkind == "text" else fkind
                    if fkind == "skip":
                        continue
                    fkey = (fkind, b["title"], hint)
                    if f["center"] in filled_fields or fkey in filled_keys:
                        continue
                    eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                    if _already_filled(f):
                        filled_fields.add(f["center"])
                        filled_kinds.add(fkind)   # 页面本来就有合法值，同样算"填好了"
                        continue
                    _write_textfield(f, fkind, eid, filled_fields, filled_kinds)
                    filled_keys.add(fkey)
                # 块内单选选项（度数 / 年龄 / 性别等）：点第一个，已点过不再点（二次点会取消选中）
                if b["options"]:
                    opts = sorted(b["options"], key=lambda n: (n["center"][1], n["center"][0]))
                    # OPTION_PREFER 命中就先点它，比如填表想统一选"孩子"；没配就点第一个
                    pref = next((o for o in opts
                                 if any(w in (o.get("label") or "") for w in OPTION_PREFER)), None)
                    opt = pref or opts[0]
                    # 卡片容器自身 name 常为空，去重键退化成 label / 坐标，避免空名互相顶掉
                    oname = (opt.get("label") or opt.get("name") or "").strip() or \
                        f"@{int(opt['center'][0])},{int(opt['center'][1])}"
                    if oname in used_opt_names:
                        continue
                    quick.tap2(*opt["center"])
                    used_opt_names.add(oname)
                    tapped_pts.append((int(opt["center"][0]), int(opt["center"][1])))
                    log(f"  source 点选选项 {oname}（{b['title']}）")

            # 未归属到标题的输入框：兜底按占位词分类填
            for f in textfields:
                hint = _field_hint(f, nodes)
                kind = _classify_field(hint)
                if kind == "skip" or kind in filled_kinds:
                    continue
                if f["center"] in filled_fields:
                    continue
                eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                if _already_filled(f):
                    filled_fields.add(f["center"])
                    filled_kinds.add(kind)        # 已有真值计入，避免安全阀误杀
                    continue
                _write_textfield(f, kind, eid, filled_fields, filled_kinds)
                filled_keys.add((kind, "", hint))
                log(f"  source 兜底填入（{kind}）于 {f['center']}")

            # 收键盘，避免遮挡协议行 / 下拉
            _hide_keyboard()

            # 几何兜底：按「一行几个等大卡片」认单选组，补齐词表 / 归属窗口漏掉的组。
            # 必须放在收键盘之后 —— 键盘弹着时整页上移 200pt，卡片坐标是偏的。
            for row in _geom_option_rows(nodes):
                if not _under_form_title(row[0]["center"][1], items):
                    continue      # 商户卡片 / 页头 tab，不是表单档位
                pref = next((o for o in row
                             if any(w in o["label"] for w in OPTION_PREFER)), None)
                o = pref or row[0]
                if o["label"] in used_opt_names:
                    continue
                if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                       for x, y in tapped_pts):
                    continue
                quick.tap2(*o["center"])
                used_opt_names.add(o["label"])
                tapped_pts.append(o["center"])
                log(f"  点选选项 {o['label']}（几何组 y={o['center'][1]}）")

            # OCR 轨补漏：source 里没归属到标题的组会整组落下（真机实测
            # 「需要种植牙齿数量」不在标题词表，它的档位一个都点不到）。
            # 这里按行再补一遍，靠 label / 坐标去重，已点过的不会点第二次。
            for row in _ocr_option_rows(items):
                labels = [o["label"] for o in row]
                if not _under_form_title(row[0]["center"][1], items):
                    continue      # 页头 tab / 商户卡片，不是表单档位
                if any(l in used_opt_names for l in labels):
                    continue      # 这一组已经点过，整行跳过 —— 点第二个会把选择改掉
                o = row[0]
                if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                       for x, y in tapped_pts):
                    continue
                quick.tap2(*o["center"])
                used_opt_names.add(o["label"])
                tapped_pts.append(o["center"])
                log(f"  点选选项 {o['label']}（OCR 补漏 y={o['center'][1]}）")
                time.sleep(0.25)

            # 必选下拉（请选择门店 / 城市 / 车型）：点开逐级选第一项。
            # 必须放在收键盘之后：键盘弹出时整页上移 200pt，按坐标点会点到别的地方
            if _select_row(nodes) is not None:
                pick_select_first()
                nodes = _xml_nodes()

            # 勾选隐私协议：优先取协议文字左侧的小尺寸圆点节点，否则按文字左缘偏移
            if not agreed:
                agree = next((n for n in nodes if any(k in n["name"] for k in AGREEMENT_WORDS)), None)
                if agree is not None:
                    box = _agree_dot(nodes, agree)
                    if box is not None and _dot_checked(box):
                        # 表单常在上面的选项选完后自动勾上协议（8100 实测），
                        # 这时再点一下等于取消勾选，提交会被打回。
                        agreed = True
                        log("  隐私协议默认已勾选，跳过")
                    else:
                        cx, cy = box["center"] if box else (max(24, int(agree["x"] - 12)), agree["center"][1])
                        quick.tap2(cx, cy)
                        agreed = True
                        log("  已勾选隐私协议")
                        # 点完复核：变回未勾选说明刚才点反了（原本就是勾上的），补点回来
                        after = _xml_nodes()
                        box2 = _agree_dot(after, agree)
                        if box2 is not None and not _dot_checked(box2):
                            quick.tap2(*[int(v) for v in box2["center"]])
                            log("  勾选状态点反了，已补点回选中")

            # 本屏还点到新选项 = 表单没走完（下面还有组），先下去把剩下的点掉。
            # 提交按钮一直吸在屏底，不拦这一下，第一屏就提交了，下面两组永远轮不到。
            if len(tapped_pts) > taps_before and screen < 2 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏新增 {len(tapped_pts) - taps_before} 个选择，下滑继续找剩余分组")
                quick.swipe2(207, 700, 207, 350, 260)
                time.sleep(LEAD_SCROLL_WAIT)
                continue

            # 提交按钮：source 定位优先；封闭 WebView 按钮 source 抓不到，退回 OCR 文字定位
            # 电话必须是完整号：脱敏的历史号一律不用
            if _masked_phone(nodes):
                if not _force_phone(textfields):
                    log("  电话改不成完整号，放弃提交（不用历史脱敏号留资）")
                    return False
                nodes = _xml_nodes()

            if not filled_kinds:
                # 一个字段都没填上还点提交，只会跳到别处或提交空表，直接退
                log("  没填到任何字段，放弃提交，直接返回")
                return False
            # 必选项还是「请选择xxx」= 下拉没选上（比如该城市没有可选的店），
            # 这种点了也会被前端校验驳回，不如放过，交给 close_ad 退出
            if _select_row(nodes) is not None:
                log("  必选项仍是「请选择」状态，放弃提交")
                return False
            sub = _find_submit_node(nodes)
            if sub is not None:
                quick.tap2(*sub["center"])
                log("  已点提交（source 定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return
            btn = _hit_submit(items)
            if btn:
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 兜底定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return
        else:
            # —— OCR 兜底轨：按占位词分类填写 ——
            for it in items:
                kind = _classify_field(it.text or "")
                if kind in ("skip", "text") or kind in filled_kinds:
                    continue
                if kind == "phone":
                    # 必须先清空再输入。这里原来是「点一下直接 keys」，框里如果已经
                    # 有东西（常见是运营商前缀留下的一个 "1"，或上次填残的号），
                    # 输入就是往后拼接 —— 拼出 "1138…" 这种 11 开头、12 位的号。
                    # 拿不到元素句柄就没法清，宁可跳过这个字段，也不拼脏号。
                    eid = _field_eid(it.text or "")
                    if eid is None:
                        log("  手机号框拿不到句柄，跳过（避免残留拼接成错误号码）")
                        continue
                    _fill_field({"placeholder": it.text or "", "value": "",
                                 "center": it.center}, gen_phone(), eid)
                    filled_kinds.add("phone")
                    log("  OCR 填入随机手机号（已先清空）")
                elif kind == "name":
                    quick.tap2(*[int(v) for v in it.center])
                    quick.keys(gen_name())
                    filled_kinds.add("name")
                    log("  OCR 填入随机姓名")
            if not agreed:
                agree = hit(items, AGREEMENT_WORDS)
                if agree:
                    quick.tap2(max(24, int(agree.box[0][0] - 24)), int(agree.center[1]))
                    agreed = True
                    log("  OCR 勾选隐私协议")

            # 按行分组点：一行里每个未点过的组各点第一个。
            # 只点第一个（旧 _first_option）的话，年龄之后的组永远轮不到。
            for row in _ocr_option_rows(items):
                for o in row:
                    if o["label"] in used_opt_names:
                        continue
                    if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                           for x, y in tapped_pts):
                        continue
                    quick.tap2(*o["center"])
                    used_opt_names.add(o["label"])
                    tapped_pts.append(o["center"])
                    log(f"  点选选项 {o['label']}（OCR 组 y={o['center'][1]}）")
                    break

            if not filled_kinds:
                log("  没填到任何字段，放弃提交，直接返回")
                return False
            if len(tapped_pts) > taps_before and screen < 2 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏新增 {len(tapped_pts) - taps_before} 个选择，下滑继续找剩余分组")
                quick.swipe2(207, 700, 207, 350, 260)
                time.sleep(LEAD_SCROLL_WAIT)
                continue
            btn = _hit_submit(items)
            if btn:
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 兜底定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return

        # 本屏未到底，上滑看下一屏字段与按钮
        quick.swipe2(207, 700, 207, 350, 260)
        time.sleep(LEAD_SCROLL_WAIT)
    # 三屏走完还没有提交：长表单早被滑过去了，提交按钮在屏外。
    # 先往上拉回表单顶部再找，否则填得再好也交不出去。
    for _ in range(3):
        quick.swipe2(207, 380, 207, 720, 240)
        time.sleep(0.3)
    items = shot_items()
    nodes2 = _xml_nodes()
    sub2 = _find_submit_node(nodes2) if nodes2 else None
    if sub2 is not None:
        quick.tap2(*sub2["center"])
        log("  已点提交（回顶后 source 定位）")
        time.sleep(TAP_GAP)
        return
    btn2 = _hit_submit(items)
    if btn2 is not None:
        quick.tap2(*[int(v) for v in btn2.center])
        log("  已点提交（回顶后 OCR 定位）")
        time.sleep(TAP_GAP)
        return
    log("  表单未找到提交按钮，按兜底返回")


def handle_empty():
    """空结果页：刷新一次，仍空则退出。"""
    quick.tap2(*C_REFRESH)
    time.sleep(POST_OPEN)
    items = shot_items()
    if hit(items, ["未能匹配", "没有找到"]):
        log("  刷新后仍为空结果")


def browse_in_place(swipes=None, quiet=False):
    """无咨询入口的兜底拟人：上滑一下、下滑回一点，不拨号 / 不留资 / 不互动。

    :param swipes: 滑几轮（一轮=上滑+下滑），默认 BROWSE_SWIPES
    :param quiet: 不打印「无咨询入口」那句（聚合页自己有说法）
    """
    for _ in range(swipes if swipes is not None else BROWSE_SWIPES):
        quick.swipe2(207, 640, 207, 300, 280)
        quick.swipe2(207, 300, 207, 560, 240)
    if not quiet:
        log("  无咨询入口：已滑动浏览，准备返回")


# 收银台 / 下单浮层特征（命中即高危，禁止点内容区，只退不点）
PAY_WORDS = ["立即支付", "提交订单", "确认支付", "去支付", "收银台",
             "微信支付", "支付宝支付", "实付款", "立即下单"]
# 商品广告页 / 商品详情页：同样不点，看完视频直接跳过
GOODS_WORDS = ["主播严选", "加入购物车", "立即购买", "购买后确认收货", "确认收货",
               "商品规格", "包装规格", "已售", "领券购买", "店铺优惠"]
# 别把「库存」放进词表：广告文案里的「零库存」「清库存」会让整页误判成商品页，
# 表现是"不点击只等倒计时"，而列表页上滑只会往下滚，整轮卡死。


def _is_pay(items=None):
    """是否停在收银台 / 下单浮层。"""
    return hit(items or shot_items(), PAY_WORDS) is not None


def _is_goods(items=None):
    """是否停在商品广告页 / 商品详情页（有购买动作，一律不点）。"""
    return hit(items or shot_items(), GOODS_WORDS) is not None


def close_pay(max_tries=4):
    """退出收银台 / 下单浮层：只点关闭 × 或返回手势，绝不点任何支付按钮。

    × 位置：先按 source 关闭语义节点，再取浮层容器右上角内缩，最后右上角区域；
    所有点击都限制在 y<700（支付条在底部），点完用支付词是否消失来验证。
    """
    log("  收银台页：只退出，不点支付")
    for i in range(max_tries):
        items = shot_items()
        nodes = _xml_nodes()
        pos = _close_by_name(nodes) or _close_in_zone(items, nodes)
        if pos is not None and pos[1] < 700 and 30 < pos[0] < 396:
            quick.tap2(*pos)
            time.sleep(POST_OPEN)
            if not _is_pay(shot_items()):
                log(f"  已退出收银台（点关闭 {pos}）")
                return True
            log(f"  {pos} 点了没退出（第 {i + 1}/{max_tries} 次）")
            continue
        # 找不到安全的关闭点就只用手势，绝不盲点页面内容
        quick.go_back(448)
        time.sleep(POST_OPEN)
        if not _is_pay(shot_items()):
            log("  已退出收银台（边缘返回手势）")
            return True
        log(f"  手势没退出（第 {i + 1}/{max_tries} 次）")
    return False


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


def _on_player(items):
    """是否已回到播放页：只认顶部快手倒计时胶囊（「Ns后可领取」/「已成功领取」）。

    不能用「立即咨询 / 免费预约」这类按钮判：留资表单页、各类落地页上都有它们，
    会把表单页当成播放页。实测后果是提交完表单没退出，流程就以为"已经回到播放页"
    直接进倒计时等待，白跑一轮。
    在线咨询会话页顶部也挂「已成功领取xx金币」，先按会话特征排除。
    """
    if _is_pay(items) or _is_goods(items):
        return False
    if _looks_rules(items):
        return False
    if hit(items, _CHAT_WORDS) is not None:
        return False
    return _has_countdown_capsule(items)


def _on_center(items, nodes=None):
    """是否退回了任务中心（退过头的标志）。

    新版任务中心的「领福利」按钮常被运营弹窗遮罩压暗、OCR 读不出，
    所以再认一层标题栏结构：「任务中心 + 金币商城/规则」，不依赖列表行文案。
    """
    return _is_center(items, nodes)


def handle_unknown(items, round_no, depth):
    """unknown 页面：台账命中先回放；未命中上报待办记录后直接继续兜底，不挂起等待。

    待办留给人工 / Agent 事后处置并回写台账；脚本不阻塞，随后 close_ad 退出本轮。
    :return: True 已接管回放；False 直接走降级兜底退出。
    """
    global _HANDOFF_DOWN_UNTIL
    humanize_unknown("未知页")
    if not HANDOFF_ENABLED:
        return False
    if time.time() < _HANDOFF_DOWN_UNTIL:
        return False  # 刚探过还没起来，直接降级，不再等
    fp = handoff.fingerprint(items)
    cases = handoff.load_cases()
    hit_case = handoff.match_case(cases, fp)
    if hit_case:
        log(f"  台账命中指纹 {fp}：类型 {hit_case.get('type')}，回放已录动作")
        handoff.replay(hit_case, quick)
        return True
    if fp in _reported_fp:
        log("  该类页面本轮已记录过，不再重复上报")
        return False
    if not handoff.available():
        _HANDOFF_DOWN_UNTIL = time.time() + 120
        log("  handoff 服务未启动，未知页面记录跳过（2 分钟内不再探测），降级兜底退出")
        return False
    shot_path = save_shot()
    try:
        resp = handoff.post_pending(fp, items, shot_path, round_no, depth,
                                    note="落地页类型未识别，待人工处置")
        cid = resp.get("id")
        _reported_fp.add(fp)
        log(f"  未知页面已记录为待办 {cid}（不等待，继续兜底退出），待人工处理后回写台账")
    except Exception as e:
        log(f"  待办记录失败：{type(e).__name__}，降级退出")
    return False


_EXTRA_COIN_WORDS = ("本次有额外", "领取额外金币", "额外多得金币")
_QUIT_CONFIRM_WORDS = ("忍痛离开", "仍然离开", "确定退出", "确认退出", "确认离开")


def dismiss_quit_confirm(items=None):
    """退出直播 / 退出落地页时的二次确认弹窗：点确认键。

    文案是「真的舍得离开吗 / 退出将失去该报名机会，确认退出吗？」，
    确认键叫「忍痛离开」，挽留键叫「我也报名」。不点确认键就退不出去——
    后面的等待和上滑切条全被这层弹窗挡着，现象就是这一条怎么都切不走。
    """
    items = items if items is not None else shot_items()
    if not hit(items, ["真的舍得离开", "退出将失去", "忍痛离开"]):
        return False
    # 必须精确等于按钮文案：提示行「退出将失去该报名机会，确认退出吗？」里也含
    # 「确认退出」这几个字，用子串匹配会点到那行提示上，弹窗根本不关
    norm = lambda t: (t or "").replace(" ", "").strip()
    btn = next((it for it in items if norm(it.text) in _QUIT_CONFIRM_WORDS), None)
    if btn is None:
        return False
    quick.tap2(*btn.center)
    log(f"  二次确认弹窗：点「{btn.text}」退出")
    time.sleep(0.4)
    return True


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

        # 一帧就能认的终止条件
        if _on_player(items) or _on_center(items):
            log("  已在播放页 / 任务中心，停止继续返回")
            return True

        # 胶囊被视频大字压住时整帧读不到，裁顶部条单独认一次（0.4 秒，不是 source 的 10 秒）
        zone = _capsule_zone_text()
        if _is_capsule_text(zone):
            log(f"  顶部胶囊在（{zone[:16]}）→ 已在播放页，停止继续返回")
            return True

        # 结算态广告页：胶囊已经是「已成功领取」，或已弹「再看1个」。
        # 这也是广告链上的页，继续退就掉到任务中心，倒计时白看。
        if hit(items, ["已成功领取", "再看1个", "领取奖励"]) is not None:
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
        if _capsule_from_nodes(nodes) is not None:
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


def handle_opened(kind):
    """聚合页点开的页面处置：留资表单照填，在线咨询发话术（发完即退，不等结果）。

    :return: True 已按表单 / 咨询处置；False 判是咨询类但抓不到输入框，直接退出。
    """
    if kind == "lead":
        log("  点开的是留资表单，按表单流程填")
        handle_lead()
        return True
    if kind == "chat":
        nodes = _xml_nodes() or []
        editable = [n for n in nodes
                    if n["type"] in ("XCUIElementTypeTextField", "XCUIElementTypeTextView")]
        if not editable:
            log("  判为在线咨询但抓不到输入框，不空点，直接退出")
            return False
        log("  点开的是在线咨询，按咨询流程发话术")
        handle_chat()
        return True
    return False


def back_to_player(tries=3):
    """从任意落地状态退回广告播放页，退到任务中心就点「领福利」重进广告链。

    与 close_ad 的区别：close_ad 退到任务中心就算完成，这里继续往下走，直到真的
    停在播放页；中途跳到第三方 App 的点左上返回快手条 + 边缘手势拉回。

    :return: True 已停在广告播放页；False 多轮尝试仍未回链。
    """
    for i in range(tries):
        items = shot_items()
        if _on_player(items):
            return True
        log(f"  返回播放页（第 {i + 1}/{tries} 次尝试）")
        close_ad()                       # 内部逐层退，退到播放页 / 任务中心即停
        items = shot_items()
        if _on_player(items):
            log("  已回到广告播放页")
            return True
        if _on_center(items):
            log("  停在任务中心，点「领福利」重回广告链")
            handle_center()
            time.sleep(POST_OPEN)
            if _on_player(shot_items()):
                log("  已回到广告播放页")
                return True
            continue
        if not _back_to_ks():
            log("  第三方 App 拉不回来，本次放弃")
            return False
    ok = _on_player(shot_items())
    if not ok:
        log(f"  {tries} 次尝试仍没回到播放页")
    return ok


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


def _close_in_zone(items=None, nodes=None):
    """右上角区域兜底：① 小方块节点 ② 弹窗容器右上角内缩 ③ OCR 的 ×/关闭 字符。

    只在按名字找不到时用；每次只给一个候选，由 tap_close 决定点不点、成不成功。
    """
    W, H = 414, 896
    x0, y0, x1, y1 = (CLOSE_ZONE[0] * W, CLOSE_ZONE[1] * H,
                      CLOSE_ZONE[2] * W, CLOSE_ZONE[3] * H)
    # 只认 OCR 里的 × / 关闭 字符：几何猜测（小方块 / 容器内缩）会猜到图标上，已去掉

    for it in (items or []):
        t = (it.text or "").strip()
        cx, cy = it.center
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            continue
        if t in ("×", "✕", "x", "X", "关闭", "关 闭") or "关闭" in t:
            return (int(cx), int(cy))
    return None


def _popup_gone(before, after):
    """点完是否真的关掉了：对比前后文案，消失的占多数才算关成功（防止点错跳页也当成功）。"""
    b = {(it.text or "").strip() for it in before if (it.text or "").strip()}
    a = {(it.text or "").strip() for it in after if (it.text or "").strip()}
    gone = b - a
    return len(gone) >= max(3, int(len(b) * 0.35))


def tap_close(max_tries=3):
    """通用关弹层：按名字定位 → 区域兜底，每次点完验证文案是否消失。

    位置不写死：关闭按钮换到别处也能靠 source 节点 / 容器右上角 / OCR 字符找到。
    :return: True 已关掉一层；False 找不到或点了没效果。
    """
    for i in range(max_tries):
        items = shot_items()
        nodes = _xml_nodes()
        pos = _close_by_name(nodes) or _close_in_zone(items, nodes)
        if pos is None:
            log("  右上角没找到关闭按钮，不盲点")
            return False
        before = items
        quick.tap2(*pos)
        time.sleep(POST_OPEN)
        after = shot_items()
        if _popup_gone(before, after):
            log(f"  已点右上角关闭 {pos}")
            return True
        log(f"  {pos} 点了没关掉（第 {i + 1}/{max_tries} 次），换位置")
    return False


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

# 广告任务行右侧按钮的几种叫法
_WELFARE_BTNS = ("领福利", "去观看", "去完成", "去看看", "立即领取", "去领取")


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
    elif _on_player(items) or _is_capsule_text(_capsule_zone_text()):
        # 结算态 / 大字压住时整帧 OCR 读不到胶囊，补一次顶部条（0.4 秒），
        # 不补就会白跑一轮 close_ad（实测 4~6 秒）
        return
    else:
        close_ad()


def next_ad():
    """播放页 → 胶囊 × → 领取奖励，进入下一条广告。

    胶囊被视频画面遮住时 OCR 读不到，原来直接点写死的 C_CAPSULE_X 会落在画面中央，
    把播放点成暂停并弹出「继续观看」。识别不到就不点，让调用方去恢复/跳过。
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
            return
        if not _looks_like_player(items):
            # 收益页 / 任务中心这类页也会走到这里，盲目点顶部会点出别的页面
            log("  当前页不像播放页，不做顶部候选位尝试")
            return
        log("  没识别到倒计时胶囊（多半被视频大字挡住），按顶部候选位试关")
        _capsule_tap_fallback(items)
        return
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
AD_BUDGET = 150.0        # 单条广告总预算（秒）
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
    if _appstore_nodes(nodes) or _looks_appstore(items):
        caps["blocked"] = "appstore"
        return caps
    if hit(items, GOODS_WORDS) or _source_hit(nodes, GOODS_WORDS):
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
        if _is_capsule_text(_capsule_zone_text()):
            caps["video"] = True

    # 能力层：与 video 共存
    has_tf = any(n["type"] == "XCUIElementTypeTextField" for n in nodes)
    if _is_lead_form(nodes, items) or \
            (has_tf and (hit(items, _LEAD_WORDS) or _source_hit(nodes, _LEAD_WORDS))):
        caps["form"] = True
    if hit(items, _CHAT_WORDS) or _source_hit(nodes, _CHAT_WORDS):
        caps["consult"] = True        # 已经在会话里，按咨询处置
        caps["video"] = False         # 会话页没有倒计时，别在这儿等
    elif hit(items, CONSULT_ONLY, skip_titles=True) or _source_hit(nodes, CONSULT_ONLY, skip_titles=True):
        caps["consult"] = True
    # 与 classify 的 aggregate 判定保持一致（>=1）：只有一张卡片的详情入口也是列表页，
    # 卡在 >=2 会把「点咨询后进的商户列表页」判成无动作，直接白退，
    # 商户详情页里那张留资表单就永远点不到。
    if sum(1 for it in items if any(k in (it.text or "") for k in _DETAIL_ENDS)) >= 1 \
            and not caps["form"]:
        caps["list"] = True
    return caps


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
        if k == "lead":
            return do_form(None)
        if k == "chat" or _in_chat(after):
            return handle_chat()
        log(f"  转化入口点开后判为 {k}，回到常规咨询路径")

    it = hit(page["items"], CONSULT_ONLY)
    if it is None:
        log("  咨询入口：OCR 没找到，不盲点固定坐标")
        return False
    quick.tap2(*[int(v) for v in it.center])
    time.sleep(1.2)          # H5 起稳 ≥0.5s；客服浮层还要拉接口，0.6 秒常是白屏/旧帧
    after = shot_items()
    # 首点常只展开卡片，二次点才真跳；已经在会话里就别再点
    if not _in_chat(after):
        btn = hit(after, CONSULT_ONLY)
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
    if k == "lead":
        return do_form(None)
    if k == "chat":
        return handle_chat()
    return False


def do_form(page):
    """留资表单：字段语义分类后逐块填，提交到即退。"""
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


def run_ad(round_no):
    """一条广告的状态机：观察 → 认能力 → 做一件 → 再观察。

    和旧 run_once 的区别：
      1. 每步只做一件事，做完必须重新 observe，不靠一次 if-else 走到底；
      2. 转化进度记在 ad 里，跳第三方 App 再切回来也不丢；
      3. 有步数上限和总时长预算，认不出的页面不会空转。
    """
    log(f"--- 第 {round_no} 轮开始 ---")
    ensure_unlocked()
    if not _back_to_ks():
        log("  切不回目标 App，本轮跳过")
        return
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
        page = observe()

        if page["platform"] != "ks":
            log(f"  前台 {page['bundle'] or '未知'}，先切回 {TASK_BUNDLE}")
            if not _back_to_ks():
                log("  切不回来，本轮跳过")
                return
            continue

        if not page["items"] and not page["nodes"]:
            time.sleep(POLL_GAP)
            continue

        # 弹窗 / 暂停 / 系统 Alert：先解掉，页面变了就重新观察，不在旧帧上硬判
        acted = False
        if grant_system_alert(page["items"]) is True:
            acted = True
        if _resume_play(page["items"]):
            acted = True
            if _hold_seconds(page["items"]) is not None:
                # 「再看Ns」挽留弹窗：说明倒计时压根没走完，之前的"等过了"作废
                ad["waited"] = False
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
                return_to_chain(ad)
                return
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
                  "waited": False, "claimed": False}
            t0 = time.time()
            last_key, repeat = None, 0
            src_fill = 0
            continue

        if caps["center"]:
            handle_center()
            continue

        if caps["blocked"]:
            if caps["blocked"] in ("pay", "goods"):
                log(f"  {caps['blocked']} 页：不点任何内容，等倒计时后下一条")
                wait_countdown()
                next_ad()
                return
            if caps["blocked"] == "appstore":
                close_appstore(page["items"], page["nodes"])
                continue
            handle_block(caps["blocked"], page)
            continue

        # —— 转化（重点）：留资 > 咨询。两个都做，各限一次 ——
        # 预算不够就整条跳过，不做半截；剩下的时间留给等倒计时和领取，保证链不断
        if caps["form"] and ad["form"] < MAX_FORM:
            if left() >= FORM_BUDGET + RESERVE_BUDGET:
                ad["form"] += 1
                do_form(page)
                return_to_chain(ad)
            else:
                log(f"  留资页：剩余 {left():.0f}s 不够填表，跳过，保链优先")
                if not return_to_chain(ad):
                    return
            continue

        if caps["consult"] and ad["consult"] < MAX_CONSULT:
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
                    return
            continue

        if caps["video"]:
            if not ad["waited"]:
                if do_wait(page):
                    ad["waited"] = True
                    continue
                # 两帧没胶囊：多半退到中间层了，退回链上重来（不算等过）
                if not return_to_chain(ad):
                    return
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
                log("  还在已结算页，没切到下一条，退回链上重试")
                return_to_chain(ad)
                return
            log(f"--- 第 {round_no} 轮结束 ---")
            return

        if caps["list"]:
            if only_live_cards(page["items"]):
                log("  卡片全是直播入口，等倒计时后下一条")
                wait_countdown()
                next_ad()
                return
            if not tap_in_aggregate(page["items"]):
                do_browse(page, 1)
            continue

        # 转化已经做完，页面上只剩残留的咨询 / 表单入口：不要浏览 ——
        # 上下滑会把已经回到的播放页滑走，这条广告就白看了。直接回链等倒计时。
        if caps["consult"] or caps["form"]:
            log("  转化已做过，剩余入口忽略，直接回链")
            if not return_to_chain(ad):
                return
            continue

        unknown_hits += 1
        if unknown_hits >= 2:
            log("  连续两页都认不出，本轮收工")
            return_to_chain(ad)
            return
        log("  没有可做的动作，拟人浏览后退回广告链")
        humanize_unknown(f"未知页 第{unknown_hits}次")
        if not return_to_chain(ad):
            return

    log(f"  步数用完（{MAX_STEPS} 步 / 剩{left():.0f}s），本轮收工")
    return_to_chain(ad)
    log(f"--- 第 {round_no} 轮结束 ---")


def _run_once_legacy(round_no):
    log(f"--- 第 {round_no} 轮开始 ---")
    # 上一轮可能停在第三方 App / 落地层里，先把快手切回前台再判断：
    # 否则第一帧抓的是别人家的页面，后面必然判 unknown
    ensure_unlocked()
    _back_to_ks()
    ensure_chain()
    # 广告刚打开即进咨询 / 落地页填表，不等播放倒计时；落地页操作与播放并行
    open_consult()

    fallback_reset = False  # 本轮 App 内未退回广告链（True 则跳过本条领取）

    # 逐层处置落地页（聚合流可能再进一层，最多 4 层）
    for depth in range(4):
        items = shot_items()
        grant_system_alert(items)     # 系统定位 / 通知弹窗每进一层都会重弹，先过掉
        if _resume_play(items):       # 暂停弹窗优先恢复，否则整页会被判成落地页跑偏
            items = shot_items()
        if open_popup_main(items):    # 营销福利弹窗：能点主按钮就点，多数直接进咨询会话
            items = shot_items()      # 弹窗点掉了页面会变，才需要再取一帧
        GUARD.check_and_handle(items)
        nodes = _xml_nodes()
        kind = classify(items, nodes)
        # 刚点完入口时页面还在渲染，第一帧常常判不出类型：现在取帧只要 0.5 秒，
        # 比页面加载还快，固定睡 0.15 秒不够。改成连判三次（条件轮询，不是盲等），
        # 页面 200ms 就绪的第一次重判就能认出来，真正不认识的只多花两帧。
        for _ in range(2):
            if kind != "unknown":
                break
            time.sleep(POLL_GAP)
            items = shot_items()
            nodes = _xml_nodes()
            kind = classify(items, nodes)
        if kind == "unknown":
            blob = " | ".join((it.text or "").replace("|", "/")[:24] for it in items)
            log(f"  unknown 帧文字：{blob}")
        log(f"  落地页类型：{kind}（第 {depth + 1} 层）")

        if kind == "rules":
            # 规则说明层：关掉后重新判这一层，别继续往下走（下面的上滑会被它挡住）
            close_rules(items)
            continue
        if kind == "live":
            # 直播页夹在广告链里很常见：没有倒计时、没有返回箭头，必须主动退，
            # 否则就是空等 20 秒 + 卡死。退了落到任务中心就顺手接下一条。
            if _exit_live():
                after = shot_items()
                if _on_center(after):
                    log("  退出后落在任务中心，接着点领福利")
                    handle_center()
                elif not _on_player(after):
                    # 回桌面再切回 App 通常落在内容流：不是播放页也不是任务中心，
                    # 直接点入口归位到任务中心接广告链，别让 wait_countdown 白等
                    if _goto_center():
                        log("  已从内容流回到任务中心，点领福利接广告链")
                        handle_center()
                    else:
                        log("  回任务中心没成功，本轮跳过")
                        fallback_reset = True
            else:
                fallback_reset = True
            break
        if kind == "ksweb":
            # 快手活动页：点左上返回箭头退出；退到任务中心就顺手接广告链。
            log("  快手活动页（打卡/白拿），点左上返回")
            quick.tap2(*C_KS_BACK)
            time.sleep(1.1)
            after = shot_items()
            if _on_center(after):
                log("  已回任务中心，点领福利接广告链")
                handle_center()
            else:
                quick.tap2(*C_KS_BACK)
                time.sleep(1.0)
                after = shot_items()
                if _on_center(after):
                    handle_center()
                else:
                    log("  活动页退不出去，重开 App 归位")
                    quick.open_app(TASK_BUNDLE, clean=True)
                    time.sleep(2.0)
                    _goto_center()
            break
        if kind in ("pay", "goods"):
            # 商品购买 / 商品详情 / 直播页：一律不点击任何内容（不点商品、不下单、不互动），
            # 只等这条广告的倒计时走完，再切下一条。
            # 但这几类页常常先弹一层「真的舍得离开吗」二次确认，不点「忍痛离开」
            # 退不出去，后面的等待和上滑都会被它挡住。
            if dismiss_quit_confirm(items):
                items = shot_items()
                log(f"  确认退出后判为 {classify(items, _xml_nodes())}")
            log(f"  {kind} 页：不点击，等倒计时走完直接下一条")
            wait_countdown()
            next_ad()
            # 兜底：切条没生效、还停在收银台，才走安全退出（依然不碰支付按钮）
            if _is_pay(shot_items()) and not close_pay():
                fallback_reset = True
            break
        if kind == "appstore":
            # 点「详情」跳进 App Store 了：这一层只做一件事——点「完成」收掉。
            # 退掉后页面会变（回落地页 / 播放页），continue 让循环重新判一层。
            if close_appstore(items, nodes):
                # 点完「完成」这条广告就算看完了：直接去等倒计时切下一条。
                # 以前这里 continue 重新判层，退回的是广告落地页，于是又走一遍
                # 浏览 / 点入口 / 退层那一整套 —— 都是多余动作。
                break
            fallback_reset = True
            break
        if kind == "login":
            log("  登录/验证墙：不填资料，直接退出")
            if not close_ad():
                fallback_reset = True
            break
        if kind == "phone":
            log("  电话咨询型：不拨号，浏览后返回")
            browse_in_place()
            if not close_ad():
                fallback_reset = True
            break
        if kind == "empty":
            browse_in_place()
            if not close_ad():
                fallback_reset = True
            break
        if kind == "lead":
            handle_lead()
            if not close_ad():
                fallback_reset = True
            break
        if kind == "chat":
            handle_chat()
            if not close_ad():
                fallback_reset = True
            break
        if kind == "consult":
            # 挂着咨询入口的落地页：点开它，进了会话就发话术，发完即退。
            log("  有咨询入口：点开进会话")
            open_consult()
            time.sleep(random.uniform(0.6, 1.0))
            after = shot_items()
            k2 = classify(after, _xml_nodes())
            log(f"  点开后判为 {k2}")
            if k2 in ("lead", "chat"):
                handle_opened(k2)
            elif k2 == "pay":
                close_pay()
            if not close_ad():
                fallback_reset = True
            break
        if kind == "aggregate":
            # 聚合列表页：滑一滑、随机点一个卡片进去看看，然后一律退回广告播放页。
            # 点开后可能是商户详情 / 表单 / 第三方 App / 又一个落地页，统一由
            # back_to_player 逐层退，退到任务中心也会点「领福利」重新回链。
            if depth == 0:
                after = shot_items()
                if only_live_cards(after):
                    log("  卡片全是直播入口，不点详情，等倒计时切下一条")
                    wait_countdown()
                    next_ad()
                    break
                if not tap_in_aggregate(after):
                    # 第一轮没点中卡片，才滑一轮（上滑+下滑共两次）兜底，再点一次
                    browse_in_place(1, quiet=True)
                    after = shot_items()
                    tap_in_aggregate(after)
                time.sleep(random.uniform(0.6, 1.2))
                after = shot_items()
                kind_after = classify(after, _xml_nodes())
                log(f"  点开后判为 {kind_after}")
                if kind_after == "appstore":
                    # 点「查看详情」直接跳进 App Store：就地收掉，别再交给 back_to_player
                    # （那条路会在返回手段和画廊判定之间来回打转）
                    if close_appstore(after):
                        # 同上：点完「完成」直接进倒计时，别回来再操作落地页
                        break
                    fallback_reset = True
                    break
                if kind_after in ("lead", "chat"):
                    # 点开的正是留资表单 / 在线咨询，按对应流程走完再退
                    handle_opened(kind_after)
                if not back_to_player():
                    fallback_reset = True
            else:
                log("  仍是聚合页，直接再退一层")
                if not close_ad():
                    fallback_reset = True
            break
        if kind == "center":
            log("  任务中心（可能叠着弹层）：关弹窗后点「领福利」回广告链")
            handle_center()
            break
        if kind == "player":
            if claim_extra_coin(items):
                items = shot_items()
                nodes = _xml_nodes()
                kind = classify(items, nodes)
                log(f"  领完额外金币，当前判为 {kind}")
            if kind == "player":
                log("  仍在播放页，无需落地处置")
                break
        if kind == "unknown":
            handle_unknown(items, round_no, depth)
            browse_in_place()
            if not close_ad():
                fallback_reset = True
            break
        # 兜底关闭，避免卡死
    else:
        log("  落地页层级超出预期，关闭当前页")
        if not close_ad():
            fallback_reset = True

    if fallback_reset:
        log("  本轮 App 内未退回广告链，跳过本条领取，下一轮继续返回")
    else:
        # 落地页操作完成后回到播放页，补齐倒计时再切下一条。
        # 倒计时没走完就切条 = 这条白看，所以等不到就退回广告链再等一次，
        # 回不去就本轮收工，绝不带着没走完的倒计时切下一条。
        if not wait_countdown():
            if close_ad() and wait_countdown():
                next_ad()
            else:
                fallback_reset = True
        else:
            next_ad()
    log(f"--- 第 {round_no} 轮结束 ---")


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
                run_once(rounds)
            except Exception as e:
                log(f"第 {rounds} 轮异常：{type(e).__name__}: {str(e)[:90]}")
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


if __name__ == "__main__":
    main()
