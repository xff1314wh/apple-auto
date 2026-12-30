# -*- coding: utf-8 -*-
"""咨询入口页：屏幕上任何位置出现「像按钮」的咨询词，就点进去。

为什么要单独一页：以前咨询只是 landing.act() 里的一个小动作，必须先被判成
落地页才有资格点（landing.match 只看表单结构和留资文案）。大众点评 / 美团
这类商户 H5 只有一颗客服浮球、没有任何表单结构，底下那行「预约后商户将通过
电话尽快联系你」又是浅灰小字，OCR 常读不到，整页就落到 unknown —— 明明有咨询
却没有任何页面认领它（真机实测：18 条 OCR，13 个页面全部 match=False）。

判定只有一条硬条件：consult_entry 挑得出「像按钮」的咨询词。
另外挡四种情况，都是踩过的坑：
  1. 顶部倒计时胶囊还在 = 人还在播放页。底部那排「立即咨询 / 免费预约」是快手
     广告组件的挂件，点了只会把 H5 拉起来再退回去，白烧 20 秒；
  2. 已经在会话页 = 交给 chat 发话术。这里再点一次会点到自己刚发的那句话；
  3. 收银台 = 点错就是下单；
  4. App Store = 点了就跳系统页，得从「完成」退回来。
优先级：registry.ORDER 第一条，压在所有页面之上（用户口径：咨询等级最高）。
遇到新的页面形态再往 match 里补适配。
"""
import time

from ad_flow import actions, log
from ad_page import _has_countdown_capsule, _is_pay, _looks_appstore, consult_entry

NAME = "consult"
PAGE = NAME
MAX_TRY = 2          # 一条广告最多试 2 个不同位置的咨询入口，不在一页上磨


def _in_real_chat(items):
    """真在会话里：有发送键 + 有输入区。

    不能直接用 common.in_chat —— _CHAT_WORDS 里收了「咨询客服 / 在线客服」这种
    按钮文案，落地页上出现这两个字就会被当成会话页，然后 chat 去找输入框找不到，
    直接 fail。这里只认「发送 + 输入」这套会话三件套。
    """
    txt = " ".join((it.text or "") for it in items or [])
    return "发送" in txt and ("输入" in txt or "解答" in txt)


# 快手原生客服会话页（海之声助听器、装修、医美这类）底部没有「发送」键，
# 只有一行占位「可详细描述您的问题~」。这类页 _in_real_chat 认不出来，
# 于是被 consult 抢走，把底部那颗「电话咨询」当入口点了 —— 点下去跳系统电话、
# 弹「是否呼叫 400-xxx」，WDA session 卡死（真机实测）。
# 输入框占位符只在真会话页出现，落地页的「在线客服」按钮不会写这一整句，用它最干净。
_COMPOSER_HINTS = ("可详细描述您的问题", "可详细描述", "输入消息", "请输入消息")


def _has_composer(items):
    txt = " ".join((it.text or "") for it in items or [])
    return any(h in txt for h in _COMPOSER_HINTS)


def match(frame, ad):
    items = frame["items"]
    if ad.get("consult_done"):           # 咨询已经做过，这页别再抢，交给下游页面
        return False
    if _has_countdown_capsule(items):    # 还在播放页：咨询是广告挂件，不能点
        return False
    if _in_real_chat(items) or _has_composer(items):
        # 已经在会话页，让 chat 去发话术；这里再点会把页面的电话咨询按钮点掉
        return False
    if _is_pay(items) or _looks_appstore(items):
        return False
    return consult_entry(items) is not None


def act(frame, ad):
    cand = consult_entry(frame["items"], frame["nodes"])
    if cand is None:
        return "fail"

    tried = ad.setdefault("consult_tried", [])
    pos = (int(cand.center[0]), int(cand.center[1]))
    if any(abs(pos[0] - p[0]) <= 40 and abs(pos[1] - p[1]) <= 40 for p in tried):
        log.log("「%s」已点击但未跳转，放弃本页" % (cand.text or ""),
                page=PAGE, act="stuck", tag="WARN")
        return "fail"
    if len(tried) >= MAX_TRY:
        log.log("已尝试 %d 个咨询入口，均未进入" % len(tried),
                page=PAGE, act="give_up", tag="WARN")
        return "fail"

    tried.append(pos)
    actions.tap(*pos)
    log.log("点击咨询入口「%s」(%d,%d)" % ((cand.text or "")[:8], pos[0], pos[1]),
            page=PAGE, act="open")
    time.sleep(1.2)
    # 点完不猜落到哪一页，交给下一帧重新认（页面插件的铁律）。
    # 真进了会话，chat 页会接住并发话术；没进去下一帧还是 consult，走上面的去重。
    return "advanced"
