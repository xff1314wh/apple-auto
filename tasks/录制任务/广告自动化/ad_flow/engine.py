# -*- coding: utf-8 -*-
"""一轮广告的执行引擎：采集 → 清弹窗 → 认页面 → 让页面干活 → 记账。

engine 只做四件事，别的一律不管：
    1. 每步强制校验前台是目标 App（不是就切回，次数有上限）
    2. 记账：tries / errors / route / 里程碑
    3. 判断这条广告什么时候算完（倒计时归零）
    4. 决定何时回退（调 recover），页面自己永远不调回退

页面的返回值只有四种，多一种都不认：
    next      这页还在，接着看（例如倒计时没走完）
    advanced  跳走了 / 这步做完了，下一帧重新认页面
    done      这页的业务目标达成（咨询发了、表单交了、广告看完了）
    fail      这页搞不定（连续两次就回退）
"""
import time

from ad_flow import actions, collect, log, next_flow, pops, recover, registry
from ad_page import _countdown_done

AD_BUDGET = 240          # 一条广告的总时间预算（秒）
CONSULT_BUDGET = 30      # 咨询段允许花的秒数，供页面自查
FORM_BUDGET = 70         # 表单段允许花的秒数
RESERVE_BUDGET = 30      # 临近收尾留的余量，不再开新分支
VIDEO_WAIT_MAX = 22      # 播放页最多等多少秒倒计时
MAX_STEPS = 12           # 一条广告最多走多少步，防死循环
MAX_BACKGROUND = 3       # 同一条广告里切后台的次数上限

VALID = ("next", "advanced", "done", "fail")

RENDER_WAIT = 1.2     # 点完会跳页的动作之后，等页面渲染再采帧
PAGE_WAIT = 0.15      # 每步认页前的小等。原来 0.5，但上一帧已经过了渲染等待，
                      # 这里再等半秒纯属重复；页面没渲染出来由"判出未知页就重采"兜


def _last_resort(bundle):
    """这一轮要作废之前的最后一搏：四种返回手段全用一遍。

    常规退回是 corner-only 两层（只点 <），H5 里 < 退一层根本到不了播放页。
    既然这一轮已经要判死、剩下的预算也留不住，不如把 H5 ×、左上箭头、右缘右滑、
    source 里找按钮全试一次 —— 退回去了本轮继续跑，退不回去才认输。
    """
    log.log("退不回去，收摊前把全部返回手段试一遍", page="engine",
            act="last_resort", tag="WARN")
    ok = recover.recover("player", max_layers=8, bundle=bundle)
    log.log("全套手段退回去了，本轮继续" if ok else "全套手段也没退回去，这轮放弃",
            page="engine", act="last_resort", tag="OK" if ok else "ERR")
    return ok


def new_ad(round_no):
    """一条广告的账本。只有动作真的成功了才置位，失败只增 tries。"""
    pops._LAST_TAP[0] = None      # 换条了，同一个弹窗的日志去重从头算
    return {
        "round": round_no,
        "entered": False,          # 已经点进广告（离开任务中心）
        "consult_done": False,     # 咨询话术确实发出去了
        "form_done": False,        # 表单确实提交了
        "countdown_zero": False,   # 播放页倒计时确实归零
        "detail_clicked": False,   # 播放页的详情入口已经点过了（只点一次）
        "left": None,              # 胶囊上读到的剩余秒数（只有播放页才可信）
        "left_dirty": True,        # 切过后台，秒数作废，下次到播放页重读
        "acted_at": 0.0,           # 上一次动手的时间（判"刚点完就认不出"用）
        "goods_seen": set(),       # 点过的商品栏，防止重复点同一栏
        "goods_taps": 0,
        "sent": 0,                 # 已发出的咨询话术条数
        "scroll": 0,               # 本页下滑次数（落地页找表单 / 列表页刷新）
        "no_task": False,          # 任务中心已无任务，本轮收尾
        "tries": {},               # 每个页面的失败次数
        "route": [],               # 走过的页面轨迹，仅用于日志和防环
        "errors": [],
        "background": 0,           # 切后台次数
        "unknown_n": 0,
        "goods_scrolls": 0,         # 商品页在没商品栏时滑了几屏（滑满就退出）
        "next_n": 0,               # 同一个页面连着几步只会说"交回引擎"
        "next_at": None,            # 兜底页走到第几次（决定"浏览"还是"只返回"）
        "consult_tried": [],       # 已点过的咨询入口坐标（同一位置不点第二次）
        "last_page": None,         # 上一步判出的页面（只在变化时打日志）
        "pop_n": {},               # 每个弹窗点了几次（点不动就止损）
        "pop_skip": (),            # 点了两次还没灭的弹窗类型，后面不再点它
        "src_budget": 2,           # 还能拉几次 source
        "dirty": True,             # 页面在加载：下一帧先等渲染再采
    }


def _cycle(ad):
    """A→B→A→B 这种横跳：每次都没失败，但一直在原地转。

    必须是 ABAB 四步交替。同一页连着出现（player,player,player,player）不是横跳，
    那是正常的等倒计时，早先漏了 r[-1] != r[-2] 这一条，播放页每两帧就被判成横跳。
    """
    r = ad["route"]
    if len(r) < 4:
        return None
    if r[-1] == r[-2] or r[-1] != r[-3] or r[-2] != r[-4]:
        return None
    return "在「%s」和「%s」之间来回跳" % (registry.label(r[-2]), registry.label(r[-1]))


def run_ad(bundle, round_no=1, budget=AD_BUDGET):
    """跑一条广告。返回 {"ok", "reason", "ad"}。

    reason 取值：finished / budget / steps / background / offline / bad_return /
                 no_center / no_player / unknown_stuck
    """
    ad = new_ad(round_no)
    deadline = time.time() + budget
    log.start_round(round_no)

    # 起点有两种：
    #   已在广告播放页               → 直接接管（上一条结束时点了「领取奖励」，人已经到下一条）
    #   其他                         → 回任务中心领新任务
    # 浮层上没有 ×，只能点「领取奖励」；硬要回中心会在浮层上反复空点（实测 8 次层数用尽）。
    start = collect.frame()
    kind = pops.dismiss(start["items"], start["nodes"])
    if kind == "next_ad":
        # 起点是结算浮层 = 上一条的「领取奖励」还没点，点掉就进了新广告。
        # 这里必须走 next_flow 验一次新胶囊：旧账本里的 countdown_zero /
        # detail_clicked / capsule_taps 全是上一条的值，拿去跑新广告会在第一次
        # done 就收工，等于新广告根本没看（真机踩过）。
        # 验通过就结束本轮，main 下一轮用干净账本从"已在播放页"接管。
        ok, why = next_flow.to_next(bundle=bundle)
        log.log("起点是结算浮层，已接下一条（%s）" % ("已确认" if ok else log.plain(why)),
                page="engine", act="enter", tag="OK" if ok else "WARN")
        return {"ok": ok, "reason": "finished" if ok else "no_next", "ad": ad}
    # 新广告刚接上时页面还在渲染：胶囊、底部广告条都还没出来。这时候判不出播放页
    # 就去回退，等于把还没渲染完的播放页当"别的页"往外退（回退第一条手段点 78,71，
    # 正好落在左上角那颗胶囊上，看着像"重复点胶囊"）。所以先等一轮再判。
    for i in range(2):
        if registry.match(start, ad).NAME == "player":
            break
        log.log("起点判不出播放页，等渲染后重判 %d/2" % (i + 1))
        pops.dismiss(start["items"], start["nodes"] or None)   # 浮层压着也会判不出
        actions.sleep(RENDER_WAIT)
        start = collect.frame()
    if registry.match(start, ad).NAME != "player":
        if not recover.recover("center", bundle=bundle):
            log.log("回不到任务中心，本条跳过")
            return {"ok": False, "reason": "no_center", "ad": ad}

    for step in range(MAX_STEPS):
        left = int(max(0, deadline - time.time()))
        log.start_step(step + 1, left)
        if left <= 0:
            log.log("本条广告预算用完", page="engine", act="budget", tag="WARN")
            return {"ok": False, "reason": "budget", "ad": ad}

        # ① 前台必须是目标 App：不是就切回，绝不隔 App 操作
        if not actions.guard(force=True):
            if not actions.bundle():
                # 取不到前台 = WDA 掉线 / 设备拔线；这不是"切后台"，重试没有意义，
                # 直接交给 main 去自愈，不要拿预算在这里空转
                ad["errors"].append("和手机断开了")
                log.log("和手机断开了，这条广告没法做（连当前页面都读不到）",
                        page="engine", act="foreground", tag="ERR")
                return {"ok": False, "reason": "offline", "ad": ad}
            ad["background"] += 1
            log.log("第 %d 次发现前台不是目标 App，已尝试切回" % ad["background"],
                    page="engine", act="foreground", tag="WARN")
            if ad["background"] >= MAX_BACKGROUND:
                ad["errors"].append("被切到别的 App %d 次" % ad["background"])
                return {"ok": False, "reason": "background", "ad": ad}
            actions.sleep(0.3)
            ad["dirty"] = True
            continue

        # 上一步发生过跳转 / 弹窗 / 切后台：页面还在加载，先等一轮渲染再采帧；
        # 稳态循环（next）才用短等，不白白堆时间。
        if ad.get("dirty"):
            # 刚动作完只等 0.35s 就给一帧；剩下的靠下面"刚点完就判出未知页"重采兜住
            actions.sleep(0.35)
            ad["dirty"] = False
        else:
            actions.sleep(PAGE_WAIT)
        frame = collect.frame()
        if not frame["items"] and not frame["nodes"]:
            log.log("空帧（黑屏/正在切换），重采", page="engine", act="frame", tag="WARN")
            actions.sleep(0.3)
            ad["dirty"] = True
            continue

        # ② 弹窗先清掉，清完重新采一帧再判页面，避免拿被遮挡的坐标去点
        kind = pops.dismiss(frame["items"], frame["nodes"],
                            skip=tuple(ad.get("pop_skip") or ()))
        if kind:
            if kind == "next_ad":
                # 点了「领取奖励」= 已经接上下一条广告，人现在就在它的播放页上。
                # 本轮到此为止，下一轮 run_ad 开头会直接接管，不再回任务中心。
                ad["next_taken"] = True
                log.log("已接下一条广告")
                return {"ok": True, "reason": "finished", "ad": ad}
            if kind == "refresh":
                # 「刷新」是空状态页的重试按钮，只点一次：刷出内容下一帧就不命中；
                # 刷不出来说明这页本来就没课，再点也是空转，直接拉黑让它走返回。
                ad["pop_skip"] = tuple(ad.get("pop_skip") or ()) + ("refresh",)
            # 点了不验证是这个分支的老毛病：那一下要是没生效（坐标偏到按钮边缘、
            # 被遮罩层挡住、H5 自己没响应），下一帧还是同一个弹窗，就会一路点到
            # 步数用尽 —— 真机上「继续浏览」被连点 22 次，一条广告烧光。
            # 所以同一个弹窗点两次还在原位，就把这个 kind 拉黑，让后面的规则
            # （× / 返回箭头 / 冷启动归位）接手。
            n = ad["pop_n"].get(kind, 0) + 1
            ad["pop_n"][kind] = n
            if n >= 2:
                ad["pop_skip"] = tuple(ad.get("pop_skip") or ()) + (kind,)
                log.log("「%s」点了 %d 次页面没变，这个按钮对它没用，换别的办法"
                        % (kind, n), page="engine", act="pop", tag="WARN")
            # 点完弹窗页面往往在跳转：立刻采帧会读到半渲染画面，判错页后
            # 就会走回退，回退里再点一次胶囊 ×（真机踩过"点了两次胶囊"）。
            actions.sleep(0.4)
            ad["acted_at"] = time.time()
            ad["dirty"] = True
            continue

        page = registry.match(frame, ad)
        # 刚点完就判出未知页：十有八九是页面还在渲染（半帧上按钮没出来，
        # 拿它当未知页处理就会去点 < 退回去，越退越乱）。这里只在"判出 unknown
        # 且距离上次动作不到 RENDER_WAIT"时补等重采，正常页面一步都不多等。
        if page.NAME == "unknown" and \
                time.time() - ad.get("acted_at", 0) < RENDER_WAIT:
            actions.sleep(0.3)
            ad["dirty"] = True
            continue
        ad["route"].append(page.NAME)
        # 同一个页面连着好几步时不再每步喊一遍：12 步里 10 行「广告播放页」，
        # 真正有用的那几行会被挤到屏幕外。只在页面真的变了才打。
        if ad.get("last_page") != page.NAME:
            log.log(registry.label(page.NAME))
            ad["last_page"] = page.NAME

        key = _cycle(ad)
        if key:
            ad["tries"][key] = ad["tries"].get(key, 0) + 1
            log.log("%s，第 %d 次" % (key, ad["tries"][key]),
                    page="engine", act="cycle", tag="WARN")
            if ad["tries"][key] >= 2:
                ad["errors"].append(key)
                if not recover.recover("player", bundle=bundle) \
                        and not _last_resort(bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
                ad["route"].clear()

        res = page.act(frame, ad)

        # ③ 记账 + 分支
        if res == "advanced":
            ad["dirty"] = True
            ad["acted_at"] = time.time()
            continue

        if res == "next":
            # 页面说"交回引擎"却什么都没干。正常情况下 1~2 步就会换页。
            # 连着 4 步还是同一个页面在交回，说明它其实没辙了 —— 再 continue
            # 就是纯空转，把 12 步和 240 秒预算一起烧光（goods 逛完一直 match
            # 就是这么转的）。这时退回去重新认页，让别的页面接手。
            if ad.get("next_at") == page.NAME:
                ad["next_n"] = ad.get("next_n", 0) + 1
            else:
                ad["next_at"] = page.NAME
                ad["next_n"] = 1
            if ad["next_n"] >= 4 and page.NAME != "unknown":
                log.log("%s 连着 %d 步没动作，退回去重新认页"
                        % (registry.label(page.NAME), ad["next_n"]), tag="WARN")
                ad["next_n"] = 0
                ad["next_at"] = None
                ad["errors"].append("%s 一直空转" % registry.label(page.NAME))
                if not recover.recover("player", bundle=bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
                continue
            actions.sleep(0.2)
            continue

        if res == "done":
            if ad["no_task"]:
                log.log("任务中心已无可领任务，本轮结束", page="engine", act="no_task", tag="OK")
                return {"ok": True, "reason": "no_task", "ad": ad}
            if page.NAME == "player":
                ad["countdown_zero"] = True
            if ad["countdown_zero"]:
                # 倒计时归零只说明"这条看完了"，不等于"换到下一条了"。
                # 旧实现拿前者当后者，日志里出现"没换条却进下一轮"就是这么来的。
                # 换条只走 next_flow 的两个出口，并验到新胶囊才算数。
                ok, why = next_flow.to_next(bundle=bundle)
                if not ok:
                    log.log("倒计时走完了，但没换到新广告（%s），清后台重来" % log.plain(why),
                            page="engine", act="next", tag="ERR")
                    return {"ok": False, "reason": "no_next", "ad": ad}
                log.log("本条广告结束，已换到下一条", page="engine", act="next", tag="OK")
                return {"ok": True, "reason": "finished", "ad": ad}
            log.log("%s 的事做完了，倒计时还没走完，回播放页" % registry.label(page.NAME),
                    page="engine", act="done")
            # 商品页退回去只认左上角 `<`，不给 × 也不给右滑：
            # 商品页多半是被误判进来的，拿全套手段退会点到 H5 ×（78,71），
            # 那一下把整条广告关掉，金币也一起没了（用户口径：回退只能 <）。
            if page.NAME == "goods":
                ok = recover.recover("player", means=("corner",), allow_close=False,
                                     max_layers=2, bundle=bundle)
            else:
                ok = recover.recover("player", bundle=bundle)
            if not ok and not _last_resort(bundle):
                return {"ok": False, "reason": "no_player", "ad": ad}
            continue

        if res == "fail":
            n = ad["tries"].get(page.NAME, 0) + 1
            ad["tries"][page.NAME] = n
            if page.NAME == "unknown":
                # 兜底页已经用「只点 <、不点 ×」的方式退过了，engine 不能再拿
                # 全套手段退一遍 —— 那一步会点 H5 ×，把整条广告关掉（禁止）。
                # 一条链路只留一句话：过程（退不出去）由 unknown 自己说，
                # 这里只说结论 + 交接，不再重复"第 N 次搞不定 / 认输"。
                ad["errors"].append("卡在认不出的页面")
                log.log("这条广告卡在一个认不出来的页面上，跳过", tag="ERR")
                return {"ok": False, "reason": "unknown_stuck", "ad": ad}
            log.log("%s 这页第 %d 次没搞成" % (registry.label(page.NAME), n))
            if n == 2:
                ad["errors"].append("%s 没能处理" % registry.label(page.NAME))
                if page.NAME == "consult":
                    # 咨询点两次都没进去：这页别再抢页面，交给下游。
                    # 否则每帧都判成咨询入口 → 又 fail → 又退 → 日志刷屏四遍。
                    ad["consult_done"] = True
                # 退回播放页只点左上角 <：咨询/列表多是 H5，点 × 会把整条广告
                # 连金币一起关掉（用户口径：退回去只能按箭头）。
                # 表单页例外：它是已知页，× 关掉的是广告主这个 H5 本身，不碰广告；
                # 而且京东/58 的 < 退一步常常只落到咨询页/列表页，corner-only 两层
                # 走不到播放页，白判 no_player 去清后台重开（一次 12 秒，整轮作废）。
                if page.NAME == "form":
                    ok = recover.recover("player", max_layers=4, bundle=bundle)
                else:
                    ok = recover.recover("player", means=("corner",),
                                         allow_close=False, max_layers=2, bundle=bundle)
                if not ok and not _last_resort(bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
            elif n >= 3:
                # 退回又回来第三次：这页真过不去，别再拿预算在它身上转
                log.log("%s 退回去又回来了，这条不再耗在它身上"
                        % registry.label(page.NAME), tag="ERR")
                if not _last_resort(bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
            continue

        log.log("页面给了看不懂的结果：%r" % (res,), tag="ERR")
        ad["errors"].append("页面给了看不懂的结果")
        return {"ok": False, "reason": "bad_return", "ad": ad}

    # 步数用尽是防死循环的兜底，不等于广告卡死：先认一眼当前帧。
    # 已在播放页 / 结算态就走正常收尾，不清后台重拉；真在退不掉的页面才退中心。
    log.log("步数用尽（%d 步），先核对当前页面" % MAX_STEPS,
            page="engine", act="steps", tag="WARN")
    frame = collect.frame()
    kind = pops.dismiss(frame["items"], frame["nodes"],
                        skip=tuple(ad.get("pop_skip") or ()))
    if kind == "next_ad":
        ok, why = next_flow.to_next(bundle=bundle)
        log.log("结算浮层已接下一条（%s）" % ("已确认" if ok else log.plain(why)),
                page="engine", act="submit", tag="OK" if ok else "WARN")
        return {"ok": ok, "reason": "finished" if ok else "no_next", "ad": ad}

    page = registry.match(frame, ad)
    if page.NAME == "player":
        if ad["countdown_zero"] or _countdown_done(frame["items"]):
            ok, why = next_flow.to_next(bundle=bundle)
            log.log("倒计时走完，换条%s" % ("成功" if ok else "没成：" + log.plain(why)),
                    page="engine", act="done", tag="OK" if ok else "ERR")
            return {"ok": ok, "reason": "finished" if ok else "no_next", "ad": ad}
        log.log("步数用尽但人在播放页等倒计时，退回播放页继续，不清后台",
                page="engine", act="steps", tag="WARN")
        recover.recover("player", bundle=bundle)
        return {"ok": True, "reason": "player_left", "ad": ad}

    recover.recover("center", bundle=bundle)
    return {"ok": ad["countdown_zero"], "reason": "steps", "ad": ad}
