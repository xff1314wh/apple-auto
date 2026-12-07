# -*- coding: utf-8 -*-
"""页面注册表：决定"这一帧是什么页面"，以及压住谁。

ORDER 就是优先级，从上往下第一个 match 为真的页面接管这一帧。顺序不是随手排的：

    promo 压 center   开屏/插屏盖在任务中心上面，先关掉才能点任务
    goods 压 landing  商品详情页比落地页证据更硬（有价格/SKU）
    chat  压 landing  落地页底部浮着客服条时，先认成会话页，别去点 CTA
    player 必须靠后   只有拿到胶囊证据才算播放页，否则会把落地页认成播放页

新增一种页面：在 pages/ 下加一个文件，导出 NAME / match / act，再加进下面的
ORDER 和 _MODULES 即可，其它文件一行都不用改。
"""
from ad_flow import log
from ad_flow.pages import (
    appstore, center, chat, form, goods, landing, list as list_page, live,
    login, player, promo, rules, unknown,
)

ORDER = (
    "promo",      # 开屏 / 插屏 / 倒计时跳过
    "center",     # 任务中心 / 领福利 / 看广告得金币
    "appstore",   # App Store 产品页、系统图库
    "goods",      # 商品详情、SKU、价格
    "live",       # 直播间
    "rules",      # 规则说明 / 金币细则
    "login",      # 登录、手机号授权
    "chat",       # 客服会话
    "form",       # 留资表单
    "landing",    # 广告落地页（含转化 CTA）
    "list",       # 咨询预约列表 / 空列表
    "player",     # 广告播放页（只认胶囊证据）
    "unknown",    # 兜底：match 恒为真，必须排最后
)

_MODULES = {
    m.NAME: m
    for m in (promo, center, appstore, goods, live, rules, login, chat,
              form, landing, list_page, player, unknown)
}


def match(frame, ad):
    """返回这一帧由哪个页面模块接管；都不认就是 unknown。"""
    for name in ORDER:
        mod = _MODULES[name]
        try:
            if mod.match(frame, ad):
                return mod
        except Exception as exc:                  # 单个页面的判定出错不该拖垮整轮
            log.log("%s.match 抛异常：%s" % (name, exc), page="registry", act=name, tag="ERR")
            ad["errors"].append("%s.match:%s" % (name, exc))
    return _MODULES["unknown"]


def check():
    """自检：ORDER 和模块表对得上，且每个模块都有 NAME/match/act。"""
    problems = []
    if set(ORDER) != set(_MODULES):
        problems.append("ORDER 与 _MODULES 不一致：%s" % (set(ORDER) ^ set(_MODULES)))
    for name in ORDER:
        mod = _MODULES[name]
        if getattr(mod, "NAME", None) != name:
            problems.append("%s 的 NAME 是 %r" % (name, getattr(mod, "NAME", None)))
        for attr in ("match", "act"):
            if not callable(getattr(mod, attr, None)):
                problems.append("%s 缺 %s" % (name, attr))
    return problems
