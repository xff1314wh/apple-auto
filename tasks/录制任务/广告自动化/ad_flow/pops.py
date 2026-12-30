# -*- coding: utf-8 -*-
"""弹窗 / 浮层唯一入口。

一张规则表，一个 dismiss()：认出来、点一下、返回 kind。不验证、不重抓帧——
主循环下一步自然会重抓，那才是唯一可靠的“有没有关掉”的证据。

规则字段：
    kind   类型名（日志用）
    any    命中任意一个词即算
    all    必须全部命中（用于“位置”这类泛词收窄）
    buttons 按顺序找按钮文案（text 动作用）
    y_range 触发词必须出现在这个纵向区间里（OCR 坐标，基准 414x896）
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
# 「再看21秒可得352金币」：提示里的秒数就是还差多少，读完就等这么多再点。
# 读不到秒数（OCR 挡住）按 15 秒兜底。
RESUME_SEC = re.compile(r"再看\s*(\d{1,3})\s*秒")
RESUME_FALLBACK = 15

RULES = (
    # 挽留层优先级最高：倒计时没走完点胶囊 × 会弹「再看N秒」，
    # 这是竞态异常，漏掉就会被后面规则点成关闭，整条广告作废。
    {"kind": "resume", "any": RESUME_WORDS, "buttons": RESUME_WORDS, "act": "text"},
    # 「再看1个·最高领3000金币」：这不是拦路的弹窗，是下一条广告的入口。
    # 点「领取奖励 / 再看1个」接上广告链；点右侧 × 会直接掉回任务中心，链就断了
    # （旧实现踩过：按 coin 规则点掉 ×，整条广告作废）。
    # 触发只认浮层的标题写法；「领取奖励」单独出现不能当触发词——直播间红包层、
    # 底部金币条、任务列表里到处都有这四个字，误点会把主播资料卡弹出来（真机踩过）。
    {"kind": "next_ad", "any": ("再看1个", "再看一个", "再领一次", "再看一段"),
     "buttons": ("再看1个", "再看一个", "再领一次", "领取奖励"),
     "act": "main", "y_range": (300, 820)},
    # 切下一条时偶尔弹的任务页：标题写「点击并体验15秒 额外得300金币」，
    # 底下就一个「领取额外金币」。点它就去别的 App 体验，回来接着走。
    # 触发只认这个专属按钮：不能拿「点击并体验」判，那是美团广告底条的固定文案，
    # 每条美团广告播放页底部都有，会把正常播放页判成任务页（真机踩过）。
    {"kind": "extra_reward", "any": ("领取额外金币",),
     "buttons": ("领取额外金币",), "act": "text"},
    # 付费额外奖励挽留弹窗：「点击看5秒并付费 额外得30000金币」+ 主按钮「领取额外奖励」。
    # 主按钮是付费 / 跳转，绝不能点；点「放弃奖励」关掉回播放页。右上角灰 × 是图形，OCR 读不到。
    # y_range 收窄：底部广告条也写「点击跳转5秒并付费…」，那条在 y>700，不算弹窗。
    {"kind": "paid_prompt", "any": ("领取额外奖励", "并付费"),
     "y_range": (150, 620),
     "buttons": ("放弃奖励", "换一个"), "act": "text"},
    # 系统跳转确认：「"快手极速版"想要打开"千问"」→ 取消 / 打开。
    # 「点击并浏览N秒额外得金币」这类任务必须点「打开」跳过去待够时间，
    # 点取消就停在原地，这条奖励拿不到。
    # 只认「打开」二字：正文里「想要打开XX」也含这两个字，但按最短匹配会选到
    # 按钮那一条；「取消」不含「打开」，不会被误选。
    {"kind": "open_app", "any": ("想要打开", "想打开"), "act": "open_app"},
    # iOS 系统双按钮 alert（定位 / 通知 / 相机）：只认结构 ——
    # 同时出现「不允许」+「允许」两个按钮就是系统 alert，不管正文怎么写。
    # 光靠文案会被 OCR 拆行搞死：真机「"luna.58.com"想」+「使用你当前的位置。」
    # 拆成两行后整词「想使用」不存在，下面 location 规则一条都匹配不上，
    # 弹窗一次没点，后面 recover 拿 H5 × / 左上返回 / 右滑瞎退，整轮作废。
    {"kind": "sys_alert", "all": ("不允许", "允许"), "act": "allow",
     "fallback": coords.get("sys_allow_location")},
    # 系统定位弹窗挡整页，必须点允许；「不允许」里也含「允许」，靠 _is_allow 先排否定。
    # any 里必须放不跨行的短词：OCR 常把「想使用」切成「想」和「使用你…」两行
    {"kind": "location", "all": ("位置",),
     "any": ("想使用", "想访问", "使用你", "使用您", "精确位置",
             "获取你的位置", "获取您的位置", "允许访问位置"),
     "act": "allow", "fallback": coords.get("sys_allow_location")},
    {"kind": "notify", "any": ("想给您发送通知", "想给你发送通知", "想要发送通知",
                               "想推送通知", "发送通知"),
     "act": "allow", "fallback": coords.get("sys_allow_location")},
    {"kind": "paste", "any": ("允许粘贴", "粘贴自"), "act": "allow"},
    # 直播间的挽留层：「忍痛离开 / 仍然离开 / 确定退出」都不是每次都出现，
    # 所以放在这里当异常兜底，页面自己不管
    {"kind": "quit", "any": ("确定要退出", "确认退出", "忍痛离开", "仍然离开"),
     "buttons": ("忍痛离开", "仍然离开", "确定退出", "确认退出", "确定", "退出"), "act": "text"},
    # 详情页挽留层（"确定放弃学习机会吗"）：按钮是「继续浏览 / 查看课程详情」，
    # 正确动作是点「继续浏览」留在页面上接着浏览。
    # 原来这里只有 leave 规则、只认「确定放弃/忍痛离开」这类认输键，
    # OCR 里根本没有那两个词 → 整条弹窗没人处理，落地页浏览直接废掉。
    # 放在 leave 前面：先想办法留下来，留不下来才走后面的认输路径。
    {"kind": "stay", "all": ("学习机会吗",),
     "buttons": ("继续浏览", "继续观看", "继续阅读", "留在本页", "暂不离开"),
     "act": "text"},
    {"kind": "leave", "any": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"),
     "buttons": ("忍痛离开", "确定放弃", "仍然离开", "确定离开"), "act": "text"},
    # 协议弹窗只认「同意并继续」这类按钮；协议行文字（我已阅读…）归表单自己勾，
    # 「请先阅读并同意协议」是提交被拦的提示气泡，绝不能当按钮点（真机踩过连点 5 次）。
    {"kind": "privacy", "any": ("同意并继续", "同意并接受", "同意并同意"),
     "buttons": ("同意并继续", "同意并接受", "同意", "我知道了"), "act": "text"},
    # 直播间「主播新人券」红包浮层：模态层，压住整个直播间，没有文字关闭按钮，
    # 关闭 × 只在浮层底部中央（截图实测：浮层 78~336pt 宽，× 在 (208,603)）。
    # 触发认浮层标题 / 最后一行承诺，不认「领」「立即领取」——直播间底部任务条
    # 到处是这些字，点了会领券 + 自动关注，等于替用户做业务动作（真机踩过）。
    # 锚点用「领取后自动关注」：它就是浮层最后一行，× 在它正下方约 40pt，
    # 浮层文案行数一变，死坐标 y=606 就点空了，所以优先按锚点算。
    {"kind": "live_promo",
     "any": ("主播新人券", "新人专享券", "领取后自动关注"),
     "act": "anchor_below",
     "anchor": ("领取后自动关注", "领取后自动"),
     "offset": 40,
     "fallbacks": ("live_promo_close", "live_promo_close_alt")},
    {"kind": "welfare", "any": ("被福利砸中", "被好运砸中", "试听课程机会", "恭喜您！被福利"),
     "buttons": ("查看详情", "立即领取", "免费领取", "立即咨询", "立即预约", "马上领取"),
     "act": "main"},
    {"kind": "coin", "any": ("瓜分金币", "开心收下", "恭喜获得", "金币已到账"),
     "buttons": ("开心收下", "知道了", "立即领取"), "act": "text"},
    # 落地页空状态：「抱歉，未能匹配到合适的课程 / 您可以点击刷新重试」，
    # 整页只有一颗「刷新」（截图实测 (207,603)）。点一次刷新，刷出内容就正常走；
    # 刷不出来说明这家 H5 后台确实没课，不是弹窗也不是广告页，引擎那侧会把它拉黑。
    {"kind": "refresh", "any": ("未能匹配到合适的课程", "点击刷新重试"),
     "buttons": ("刷新",), "act": "text"},
    # 活动邀请浮层（瓜分百亿金币 / 奖池）：不是到账奖励，右上角 × 关掉，
    # 不点「立即参与」，点了会跳进活动 H5 跑偏。
    # 出口是图形 ×（不是字），OCR 读不出来，只能点坐标。
    # 这类浮层没有"关闭/取消"文字按钮，走 OCR 反而会读空、卡死在浮层上。
    # 触发词「瓜分百亿金币」在任务中心的日常任务里就是一条任务名 ——
    # 「投币瓜分百亿金币」在 y≈760，页面天然含这四个字。光按文字判，任务中心每帧
    # 都被当成活动浮层，一直点 (374,185)（那儿什么都没有，真机 16:13 连点 4 次，
    # 起点重判全被它吃掉）。活动浮层是居中弹的，标题在上半屏，所以按位置收窄。
    {"kind": "activity", "any": ("瓜分百亿金币", "百亿金币奖池", "瓜分大额金币"),
     "y_range": (100, 620),
     "act": "coord", "point": coords.get("activity_popup_close")},
    {"kind": "rate", "any": ("给我们评分", "请为快手评分", "喜欢快手吗", "前往 App Store 评分"),
     "buttons": ("以后再说", "暂不", "关闭"), "act": "text"},
    # 「是否切换城市」：出口是「取消」，照 OCR 认
    {"kind": "city_switch", "any": ("是否切换",), "act": "exit",
     "fallback": coords.get("center_city_cancel")},
    # 详情页挽留层（"就这样放弃这个学习机会吗"）：出口同样是 OCR 认。
    # 触发词收紧成「学习机会吗」：「查看课程详情」是普通入口文案，课程卡、
    # 商品页、广告底条到处都有，拿它当"挽留弹窗"的触发词等于每页都去点 ×，
    # 一点就是关掉整个 H5（原来这条就是这么干的，还配了一个死坐标）。
    # 「确定放弃」本身归上面的 leave 规则，这里不重复管。
    {"kind": "detail_leave", "any": ("学习机会吗",), "act": "exit",
     "fallback": coords.get("h5_detail_close")},
)

_TAP_GAP = 0.5
_LAST_TAP = [None]      # 上次点的（kind,x,y）：连点同一个位置时不再重复喊

# 出口按钮：一律靠 OCR 认，不点死坐标。同一串坐标换个页面就是别的按钮，
# 页面上只要出现「查看课程详情」这句话就去点死坐标，点空算轻的，点到别的按钮
# 就是白跑一步（用户口径：出口全部 OCR 识别）。
# 只收文字按钮。图形 × 不算 —— OCR 读不出图形，硬认只会读空或读错。
_EXIT_MARKS = ("×", "✕", "✖")
_EXIT_WORDS = _EXIT_MARKS + ("关闭", "取消", "返回", "我知道了", "知道了",
                             "跳过", "暂不", "以后再说", "稍后再看", "收起",
                             "close", "Close", "cancel", "Cancel", "dismiss")
# 这些是"放弃这条广告"的认输键，归 leave / quit 规则管，出口规则绝不碰
_EXIT_DENY = ("确定放弃", "忍痛离开", "仍然离开", "确定离开")
# 按钮文字不带问号/感叹号，也不会一长串。标题句和按钮常常共用同一个词
# （「确定放弃学习机会吗」vs 按钮「确定放弃」），子串匹配会把整行标题当按钮点，
# 点在卡片正中、什么反应都没有 —— 真机就是这么卡住的。
_TITLE_MARKS = ("吗", "？", "?", "！", "!")


def _button_like(t):
    t = (t or "").strip()
    if not t or len(t) > 10:
        return False
    return not any(m in t for m in _TITLE_MARKS)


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
    # any 为空时不能再按 any() 求值：空元组的 any() 是 False，
    # 只写了 all 的规则会永远匹配不上（stay 这条就是这么静默失效的）
    any_words = rule.get("any", ())
    if not any_words:
        return True
    rg = rule.get("y_range")
    if rg and rule["act"] != "source":
        # 位置判定：命中词那一条文字的 y 必须落在区间里。
        # 任务中心底部任务名「投币瓜分百亿金币」在 y≈760，浮层标题在上半屏，
        # 拿区间把两者分开，比堆排除词可靠（任务名换写法也不用跟着改）。
        lo, hi = rg
        for it in items or []:
            if not any(k in (it.text or "") for k in any_words):
                continue
            if lo <= it.center[1] <= hi:
                return True
        return False
    return any(k in blob for k in any_words)


_OPEN_BTNS = ("打开", "Open", "继续", "允许")


def _button_of(rule, items):
    """按规则选按钮，返回 (x, y, 文案, 来源)；找不到 None。"""
    act = rule["act"]
    if act == "open_app":
        # 系统确认框「A 想要打开 B」：按钮就排在标题正下方，「取消」在左、「打开」在右。
        # 这一帧 OCR 本来就带坐标，直接按位置取，不再截一次图。
        anchor = next((i for i in items
                       if any(k in (i.text or "") for k in rule["any"])), None)
        ay = anchor.center[1] if anchor is not None else 0
        cands = [i for i in items
                 if (i.text or "").strip() in _OPEN_BTNS and i.center[1] > ay]
        if cands:
            it = max(cands, key=lambda i: i.center[0])      # 「打开」在右侧
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
        return None
    if act == "anchor_below":
        # 以浮层最后一行文字为锚点，× 在它正下方 offset 点。
        # x 取锚点自己的 x（「领取后自动关注」居中，× 也在浮层水平中心），
        # 这样浮层换文案、换高度都不用重新量坐标。
        anchor = next((i for i in items
                       if any(k in (i.text or "") for k in rule.get("anchor", ()))), None)
        if anchor is not None:
            return (int(anchor.center[0]), int(anchor.center[1] + rule["offset"]),
                    "锚点下方", "ocr")
        for name in rule.get("fallbacks", ()):
            try:
                x, y = coords.get(name)
            except KeyError:
                continue
            return x, y, "固定坐标", "coord"
        return None
    if act == "exit":
        # 出口 = 关闭那一类按钮。按文案挑，按「像不像叉 / 在不在右上」打分，
        # 死坐标只做 OCR 一个都认不出时的兜底（浮层的 × 只有十几像素，OCR 常读空，
        # 完全不留兜底就会被一个关不掉的活动浮层卡住整条广告）。
        cands = []
        for it in items or []:
            t = (it.text or "").strip()
            if not t or len(t) > 8:
                continue
            if any(w in t for w in _EXIT_DENY):
                continue
            if not any(w in t for w in _EXIT_WORDS):
                continue
            x, y = it.center
            if y < 100 or y > 860:
                continue
            score = 40
            if t in _EXIT_MARKS:
                score = 100
            elif "关闭" in t:
                score = 80
            elif "取消" in t:
                score = 70
            elif "返回" in t:
                score = 50
            if x >= 240 and y <= 420:      # 右上角那颗默认是 ×
                score += 15
            cands.append((score, it))
        if cands:
            it = max(cands, key=lambda p: p[0])[1]
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
        fb = rule.get("fallback")
        if fb:
            if isinstance(fb, str):
                try:
                    fb = coords.get(fb)
                except KeyError:
                    return None
            return int(fb[0]), int(fb[1]), "固定坐标", "coord"
        return None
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
        lo, hi = rule.get("y_range", (380, 760))
        cands = [i for i in items
                 if any(k in (i.text or "") for k in rule["buttons"])
                 and lo <= i.center[1] <= hi]
        if not cands:
            return None
        it = max(cands, key=lambda i: i.center[1])          # 主按钮在弹窗底部
        return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    for kw in rule.get("buttons", ()):
        cands = [i for i in items
                 if kw in (i.text or "") and _button_like(i.text)
                 and not any(d in (i.text or "") for d in _ALLOW_DENY)]
        if cands:
            it = min(cands, key=lambda i: len(i.text or ""))
            return int(it.center[0]), int(it.center[1]), it.text, "ocr"
    return None


def detect(items, nodes=None, skip=()):
    """这一帧有没有要处理的弹窗；有返回 {"kind","x","y","label","via"}。

    :param skip: 这次不处理的 kind。退页面时传 ("next_ad",)，否则点「领取奖励」
                 等于一边往外退一边接新广告，越退越深（真机踩过）。
    """
    if not items and not nodes:
        return None
    for rule in RULES:
        if rule["kind"] in skip:
            continue
        if not _rule_match(rule, items, nodes):
            continue
        got = _button_of(rule, items)
        if not got:
            continue
        x, y, label, via = got
        return {"kind": rule["kind"], "x": x, "y": y, "label": label, "via": via}
    return None


def dismiss(items, nodes=None, skip=()):
    """认一个弹窗并点掉，返回 kind；没有弹窗返回 None。"""
    hit = detect(items, nodes, skip=skip)
    if not hit:
        return None
    if hit["kind"] == "resume":
        # 「再看N秒可得X金币」：先点「继续观看」把挽留层关掉，再等 N 秒让倒计时走完，
        # 下一帧 player 再去点胶囊 ×。顺序反过来：先等后点会一直被浮层压着。
        m = RESUME_SEC.search(_text_of(items))
        wait = int(m.group(1)) if m else RESUME_FALLBACK
        wait = max(1, min(wait, 40))
        log.log("「再看 %d 秒」：点击「继续观看」，等待 %d 秒" % (wait, wait),
                page="pop", act="resume_wait")
        sent = actions.tap(hit["x"], hit["y"])
        if not sent:
            # tap 被 guard 静默拦掉时返回 False，日志上看不出区别：
            # 分不清「没点出去」和「点出去了但页面没反应」，真机上两种都见过
            log.log("弹窗「%s」点击未送达（前台异常或 WDA 断开）"
                    % hit["kind"], page="pop", act="tap", tag="ERR")
        actions.sleep(_TAP_GAP)
        actions.sleep(wait)
        return hit["kind"]
    key = (hit["kind"], int(hit["x"]), int(hit["y"]))
    if key != _LAST_TAP[0]:
        # 同一个弹窗连点只留第一行。后面引擎会补一句「点了 N 次页面没变」，
        # 那一句才是结论，前面每帧喊一遍纯属刷屏。
        if hit["kind"] == "next_ad":
            log.log("点击「%s」，切换下一条 (%d,%d)"
                    % ((hit["label"] or "")[:8], hit["x"], hit["y"]))
        else:
            log.log("弹窗「%s」：点击「%s」(%d,%d)"
                    % (hit["kind"], (hit["label"] or "")[:10], hit["x"], hit["y"]))
        _LAST_TAP[0] = key
    actions.tap(hit["x"], hit["y"])
    actions.sleep(_TAP_GAP)
    return hit["kind"]
