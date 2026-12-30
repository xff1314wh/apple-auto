# -*- coding: utf-8 -*-
"""广告播放页：唯一要等的页面。倒计时只在播放页往前走。

秒数只从胶囊文字上读（「12秒后可领取」「剩余 12 秒」）。读不到就按"还没走完"处理，
绝不用旧值硬判 —— 切过后台之后旧值一律作废（ad["left_dirty"]），读到新的才清标记。
"""
import re
import time

from ad_flow import actions, collect, coords, log
from ad_page import (_capsule_from_nodes, _capsule_item, _capsule_pending,
                     _countdown_done, _is_goods, _is_pay, _on_player, hit)
from ad_vocab import _CHAT_WORDS

NAME = "player"
PAGE = NAME
NEXT = ["再看1个", "领取奖励", "去领取", "再领一次"]
# 挽留层：「再看N秒可得X金币」+「继续观看」。它盖在播放页上，本身就是播放页的一部分，
# 拿它当判据才不会把"播放页+挽留层"判成未知页（真机踩过：判不出就回退，
# 回退的 H5 ×/左上箭头 在播放页上全是误点，越退越乱）。
RESUME = ("继续观看", "继续播放", "点击继续")
WAIT = 1.0           # 每圈等多久再看一眼；太小浪费帧，太大拖时间
SEC_FALLBACK = 15    # 胶囊秒数读不出来时兜底等多少秒
POLL = 2.0           # 倒计时期间每隔多久自己 OCR 一眼胶囊（用户口径：一直 2s 去 OCR）
MAX_WAIT = 45        # 单次倒计时最多自己看多久，超了就不再干等
RENDER_WAIT = 2.0    # 点完入口/页面跳转后，等落地页渲染完再认页（半渲染帧会被判 unknown）

# 底部广告条的详情入口。任务要求：播放页的广告条都要点进去看，不是等倒计时结束才点。
# 文案每条都不一样（查看详情 / 立即下载 / 看详情 / 点击并浏览15秒 额外得300金币…），
# 枚举永远追不上，所以按语义特征认：底部条里出现"看/浏览/下载/安装/详情/逛"这类
# 动作词，那一条就是入口。
_DETAIL_RE = re.compile(r"详情|下载|安装|浏览|查看|了解|逛逛|逛一逛|去逛|体验|咨询|免费预约|美团商增学培|热门推荐不要错过|想学运动技能")
# 「点击并浏览15秒 额外得300金币」这类：点了会跳到淘宝/天猫，要求在里面待够 N 秒
# 再切回快手，不待够拿不到这条奖励。
_BROWSE_RE = re.compile(r"浏览\s*(\d{1,2})\s*秒")
DETAIL_Y = 500       # 只认屏幕下半部分的广告条；顶部胶囊一带不算


_SEC = re.compile(r"(\d{1,3})\s*(?:s|秒)")
_MORE_RE = re.compile(r"(?:再看|继续观看|继续浏览|观看)\s*(\d{1,2})\s*(?:s|秒)")


def _seconds(items):
    """从顶部胶囊读剩余秒数；读不到返回 None。

    数字后面必须跟 s/秒：「已成功领取260金币」里的 260 是金币数，取它会得到
    剩 260 秒，引擎就会干等四分钟（真机实测踩过）。
    """
    cap = _capsule_item(items)
    if cap is None:
        return None
    m = _SEC.search(cap.text or "")
    return int(m.group(1)) if m else None


def _capsule_x(items, nodes=None):
    """胶囊右上角 × 的位置。

    ① source 原生节点优先：胶囊是快手原生控件，节点 frame 就是胶囊本身，
       不会被背景广告大字撑宽。
    ② OCR 兜底：OCR 常把胶囊白字和视频背景大字连成一条，框被撑宽；
       这种右边界不可信，框宽超过 130pt 就按固定兜底点，不再拿框边当 ×。
    """
    if nodes:
        cap = _capsule_from_nodes(nodes)
        if cap and cap.get("box"):
            nx, ny, nw, nh = cap["box"]
            return int(nx + nw - 12), int(ny + nh / 2)
    cap = _capsule_item(items)
    if cap is None or not cap.box:
        return coords.get("player_capsule_x")
    xs = [p[0] for p in cap.box]
    wide = max(xs) - min(xs) > 130
    has_x = any(x in (cap.text or "") for x in ("×", "✕", "✖"))
    # 框里读到 × 就说明 × 在框内，右端可信；只有框被背景大字撑宽、又读不到 × 时才兜底。
    if wide and not has_x:
        return coords.get("player_capsule_x")
    return int(max(xs) - 8), int(cap.center[1])


def _detail_target(items):
    """在底部广告条里找可点的详情入口；找不到返回 None。

    只认屏幕下半部分（y > DETAIL_Y），避开顶部胶囊和正文大字。
    同一行往往同时读出广告主名和按钮文案，取最靠下那条 —— 按钮贴在卡片底边。
    """
    cands = [it for it in items
             if it.center[1] > DETAIL_Y and _DETAIL_RE.search(it.text or "")]
    if not cands:
        return None
    return max(cands, key=lambda it: it.center[1])


def match(frame, ad):
    ad.pop("_src_nodes", None)
    items = frame["items"]
    if _on_player(items) or hit(items, RESUME) is not None:
        return True
    # OCR 被广告大字压住时，用 source 原生胶囊节点兜底（大字压不住 source）。
    # 会话 / 商品 / 支付页顶部也可能挂胶囊，先按这些特征排除。
    nodes = frame.get("nodes") or collect.nodes_with_budget(ad)
    if _capsule_from_nodes(nodes) is None:
        return False
    if hit(items, _CHAT_WORDS) is not None:
        return False
    if _is_goods(items) or _is_pay(items):
        return False
    ad["_src_nodes"] = nodes
    return True


def act(frame, ad):
    matched_nodes = ad.pop("_src_nodes", None)
    # ① 先把详情点掉（每条广告只点一次，点完回来倒计时接着走）
    if not ad.get("detail_clicked"):
        btn = _detail_target(frame["items"])
        if btn is not None:
            ad["detail_clicked"] = True
            actions.tap(*btn.center)
            log.log("点击「%s」进入详情，重新识别页面" % (btn.text or "")[:10])

            # 「点击并浏览15秒」这种，点了就跳到淘宝/天猫，要在它规定的秒数里待够，
            # 不待够拿不到这条的奖励。等完自己切回快手，回来继续倒计时。
            m = _BROWSE_RE.search(btn.text or "")
            if m:
                dwell = int(m.group(1))
                time.sleep(1.0)                       # 等跳转提示出来
                log.log("跳转其他 App 浏览 %d 秒" % dwell)
                # 这段只能纯等。等待里一旦去点弹窗，actions.tap 出门前会校验前台，
                # 一发现前台是京东/淘宝就把人拉回快手，15 秒实际只待了几秒（真机踩过）。
                time.sleep(dwell)
                actions.activate(actions.target())
                log.log("浏览结束，已返回快手（停留 %d 秒）" % dwell)
                time.sleep(0.6)
                ad["left_dirty"] = True
                return "advanced"

            # 等页面先渲染完再让引擎采帧。刚跳过去就 OCR 读到的是半渲染页面，
            # App Store 的标题/按钮还没出来，会被判成未知页（真机踩过）。
            time.sleep(RENDER_WAIT)
            return "advanced"

    # ② 读胶囊上的剩余秒数。显示多少就等多少，等完再点胶囊 ×。
    #    秒数只信 OCR —— OCR 每帧都是当场拍的。source 快照不能拿来读秒：
    #    ad["_src_nodes"] 是 match 那一刻存下的旧快照（frame() 默认 need_nodes=False，
    #    每步的 nodes 是空列表，所以这里一直取到那份旧的），里面的胶囊文字停在
    #    采帧那一秒，读出来永远同一个数。真机踩过：卡在「19s」不动，等完 19 秒再读
    #    还是 19，一圈 20 秒，转到预算烧光还在打「等它走完再点」。
    sec = _seconds(frame["items"])
    node_cap = None
    avail_nodes = frame.get("nodes") or matched_nodes
    if sec is None:
        # OCR 被广告大字挡住、读不到时才拉 source 精细判（优先复用 match 刚拿到的节点）
        if not avail_nodes:
            avail_nodes = collect.nodes_with_budget(ad)
        node_cap = _capsule_from_nodes(avail_nodes)
        if node_cap is not None:
            m = _SEC.search(node_cap["text"] or "")
            sec = int(m.group(1)) if m else None

    if sec is None:
        done = _countdown_done(frame["items"])
        if not done and node_cap is not None:
            done = not _capsule_pending(node_cap["text"])
        if done:
            # 胶囊已经是「已成功领取」= 这条播完了，点 × 接下一条
            ad["countdown_zero"] = True
            cap = _capsule_item(frame["items"])
            same = cap is not None and ad.get("capsule_last") == (cap.text or "")
            n = ad.get("capsule_taps", 0)
            if same and n >= 1:
                # 同一个胶囊刚点过还没反应，再点就是重复点（真机踩过连点两次）。
                # 返回 done 交给 engine：countdown_zero 已置位，engine 会调
                # next_flow 走换条状态机（它按帧决定再点 × 还是改走任务中心出口）。
                # 这里返回 next 就是空转 —— 连续 player 不算横跳，能一直烧到爆预算。
                time.sleep(1.0)
                return "done"
            pos = _capsule_x(frame["items"], avail_nodes)
            if pos is not None and n < 2:
                ad["capsule_taps"] = n + 1
                if cap is not None:
                    ad["capsule_last"] = cap.text or ""
                actions.tap(*pos)
                log.log("已领取，点击胶囊关闭按钮切换下一条")
                time.sleep(1.0)
                return "advanced"
            log.log("结算态无关闭按钮，切换下一条")
            return "done"

        # 15s 兜底只在：点过详情、且已经在播放页读到过一轮秒数之后。
        # 刚回退 / 跳详情回来（left_dirty=True）胶囊还没渲染出来，先短等一帧
        # 重判，不一上来就干等 15 秒。
        if ad.get("detail_clicked") and not ad.get("left_dirty"):
            log.log("胶囊倒计时不可读，等待 %d 秒" % SEC_FALLBACK)
            ad["left_dirty"] = True
            time.sleep(SEC_FALLBACK)
            return "next"
        time.sleep(WAIT)
        return "next"

    ad["left"] = sec
    ad["left_dirty"] = False

    if sec <= 1:
        return _settle(ad, frame["items"], avail_nodes)

    return _wait_countdown(ad, sec)


def _more_seconds(items):
    """挽留层要求再等多少秒：「再看 15 秒可得 300 金币」「继续观看 8s」。"""
    for it in items or []:
        m = _MORE_RE.search(it.text or "")
        if m:
            return int(m.group(1))
    return 0


def _settle(ad, items, nodes=None):
    """倒计时已经走完：点胶囊 × 接下一条，点不到就交引擎收尾。"""
    ad["countdown_zero"] = True
    cap = _capsule_item(items)
    same = cap is not None and ad.get("capsule_last") == (cap.text or "")
    n = ad.get("capsule_taps", 0)
    if same and n >= 1:
        # 同一个胶囊刚点过还没反应，再点就是重复点（真机踩过连点两次）。
        # 返回 done 交给 engine：countdown_zero 已置位，engine 会调
        # next_flow 走换条状态机（它按帧决定再点 × 还是改走任务中心出口）。
        # 这里返回 next 就是空转 —— 连续 player 不算横跳，能一直烧到爆预算。
        time.sleep(1.0)
        return "done"
    pos = _capsule_x(items, nodes)
    if pos is not None and n < 2:
        ad["capsule_taps"] = n + 1
        if cap is not None:
            ad["capsule_last"] = cap.text or ""
        actions.tap(*pos)
        log.log("倒计时结束，点击胶囊关闭按钮切换")
        time.sleep(0.8)
        return "advanced"

    btn = hit(items, NEXT)
    if btn is not None:
        actions.tap(*btn.center)
        log.log("点击「%s」继续观看" % (btn.text or "")[:8])
        time.sleep(0.4)
        return "advanced"

    log.log("倒计时归零，无可点击项")
    return "done"


def _wait_countdown(ad, sec):
    """倒计时还没走完：每 2 秒自己 OCR 一眼胶囊，不一口气闷睡。

    闷睡 sec 秒有三个坑（真机都踩过）：
    ① 中途弹「再看 15 秒可得金币」的挽留层，闷睡期间看不见，等完再点 × 白等一遍；
    ② 胶囊冻住（读到的数字一直不变），闷睡一圈回来还是同一个数，一圈 20 秒，
       能一直转到预算烧光（就是日志里连打四遍「胶囊还剩 19s」那种）；
    ③ 胶囊被广告大字压住读不到，闷睡期间不知道，醒来早就该走 source 兜底了。
    所以按 POLL 秒一段一段看：读到更小的数就继续等，读到「继续 N 秒」就把
    等待延长 N 秒，读到同一个数连续两次就判它不是倒计时，直接按播完处置。
    """
    left = sec
    same = 0
    end = time.time() + min(sec, MAX_WAIT)
    items = None
    while time.time() < end:
        time.sleep(POLL)
        items = collect.shot_items(y_range=(0.03, 0.70))
        now = _seconds(items)
        if now is None:
            # 胶囊被挡住或没了：不再自己猜，回引擎重判（引擎在 OCR 判不出时才拉 source）
            return "next"
        if now <= 1:
            log.log("倒计时结束")
            return _settle(ad, items)
        if now == left:
            same += 1
            if same >= 2:
                log.log("胶囊计时停在 %d 秒，判定播放结束" % now)
                return _settle(ad, items)
        else:
            same = 0
            left = now
        extra = _more_seconds(items)
        if extra:
            end = max(end, time.time() + min(extra, MAX_WAIT))
            log.log("提示再看 %d 秒，继续等待" % extra)
    log.log("等待 %d 秒仍未归零，停止等待" % min(sec, MAX_WAIT))
    return _settle(ad, items or collect.shot_items(y_range=(0.03, 0.70)))
