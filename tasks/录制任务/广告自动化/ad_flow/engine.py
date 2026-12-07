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

from ad_flow import actions, collect, log, pops, recover, registry

AD_BUDGET = 240          # 一条广告的总时间预算（秒）
CONSULT_BUDGET = 30      # 咨询段允许花的秒数，供页面自查
FORM_BUDGET = 70         # 表单段允许花的秒数
RESERVE_BUDGET = 30      # 临近收尾留的余量，不再开新分支
VIDEO_WAIT_MAX = 22      # 播放页最多等多少秒倒计时
MAX_STEPS = 12           # 一条广告最多走多少步，防死循环
MAX_BACKGROUND = 3       # 同一条广告里切后台的次数上限

VALID = ("next", "advanced", "done", "fail")


def new_ad(round_no):
    """一条广告的账本。只有动作真的成功了才置位，失败只增 tries。"""
    return {
        "round": round_no,
        "entered": False,          # 已经点进广告（离开任务中心）
        "consult_done": False,     # 咨询话术确实发出去了
        "form_done": False,        # 表单确实提交了
        "countdown_zero": False,   # 播放页倒计时确实归零
        "left": None,              # 胶囊上读到的剩余秒数（只有播放页才可信）
        "left_dirty": True,        # 切过后台，秒数作废，下次到播放页重读
        "goods_seen": set(),       # 点过的商品栏，防止重复点同一栏
        "goods_taps": 0,
        "sent": 0,                 # 已发出的咨询话术条数
        "scroll": 0,               # 本页下滑次数（落地页找表单 / 列表页刷新）
        "no_task": False,          # 任务中心已无任务，本轮收尾
        "tries": {},               # 每个页面的失败次数
        "route": [],               # 走过的页面轨迹，仅用于日志和防环
        "errors": [],
        "background": 0,           # 切后台次数
        "src_budget": 2,           # 还能拉几次 source
    }


def _cycle(ad):
    """A→B→A→B 这种横跳：每次都没失败，但一直在原地转。"""
    r = ad["route"]
    if len(r) < 4 or r[-1] != r[-3] or r[-2] != r[-4]:
        return None
    return "cycle:%s>%s" % (r[-2], r[-1])


def run_ad(bundle, round_no=1, budget=AD_BUDGET):
    """跑一条广告。返回 {"ok", "reason", "ad"}。

    reason 取值：finished / budget / steps / background / offline / bad_return /
                 no_center / no_player / unknown_stuck
    """
    ad = new_ad(round_no)
    deadline = time.time() + budget
    log.start_round(round_no)

    # 领任务前必须在任务中心；不在就先退回去（这是唯一一次主动回退）
    if not recover.recover("center", bundle=bundle):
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
                ad["errors"].append("offline")
                log.log("WDA / 设备掉线，本条广告中止（前台都读不到，做什么都无意义）",
                        page="engine", act="foreground", tag="ERR")
                return {"ok": False, "reason": "offline", "ad": ad}
            ad["background"] += 1
            log.log("第 %d 次发现前台不是目标 App，已尝试切回" % ad["background"],
                    page="engine", act="foreground", tag="WARN")
            if ad["background"] >= MAX_BACKGROUND:
                ad["errors"].append("background x%d" % ad["background"])
                return {"ok": False, "reason": "background", "ad": ad}
            actions.sleep(0.3)
            continue

        frame = collect.frame()
        if not frame["items"] and not frame["nodes"]:
            log.log("空帧（黑屏/正在切换），重采", page="engine", act="frame", tag="WARN")
            actions.sleep(0.3)
            continue

        # ② 弹窗先清掉，清完重新采一帧再判页面，避免拿被遮挡的坐标去点
        if pops.dismiss(frame["items"], frame["nodes"]):
            continue

        page = registry.match(frame, ad)
        ad["route"].append(page.NAME)
        log.log("命中页面 %s" % page.NAME, page=page.NAME, act="match")

        key = _cycle(ad)
        if key:
            ad["tries"][key] = ad["tries"].get(key, 0) + 1
            log.log("页面来回横跳 %s，第 %d 次" % (key, ad["tries"][key]),
                    page="engine", act="cycle", tag="WARN")
            if ad["tries"][key] >= 2:
                ad["errors"].append(key)
                if not recover.recover("player", bundle=bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
                ad["route"].clear()

        res = page.act(frame, ad)

        # ③ 记账 + 分支
        if res == "advanced":
            continue

        if res == "next":
            actions.sleep(0.2)
            continue

        if res == "done":
            if ad["no_task"]:
                log.log("任务中心已无可领任务，本轮结束", page="engine", act="no_task", tag="OK")
                return {"ok": True, "reason": "no_task", "ad": ad}
            if page.NAME == "player":
                ad["countdown_zero"] = True
            if ad["countdown_zero"]:
                log.log("倒计时归零，本条广告结束", page="engine", act="finished", tag="OK")
                recover.recover("center", bundle=bundle)
                return {"ok": True, "reason": "finished", "ad": ad}
            log.log("%s 的业务做完，倒计时没走完 → 回播放页" % page.NAME,
                    page="engine", act="done")
            if not recover.recover("player", bundle=bundle):
                return {"ok": False, "reason": "no_player", "ad": ad}
            continue

        if res == "fail":
            ad["tries"][page.NAME] = ad["tries"].get(page.NAME, 0) + 1
            n = ad["tries"][page.NAME]
            log.log("%s 第 %d 次搞不定" % (page.NAME, n), page="engine", act="fail", tag="WARN")
            if n >= 2:
                ad["errors"].append("%s x%d" % (page.NAME, n))
                if not recover.recover("player", bundle=bundle):
                    return {"ok": False, "reason": "no_player", "ad": ad}
            if ad["tries"].get("unknown", 0) >= 3:
                log.log("兜底页反复命中 3 次，这条认输", page="engine", act="give_up", tag="ERR")
                return {"ok": False, "reason": "unknown_stuck", "ad": ad}
            continue

        log.log("页面返回了合同外的结果 %r" % (res,), page="engine", act="bad_return", tag="ERR")
        ad["errors"].append("bad_return:%r" % (res,))
        return {"ok": False, "reason": "bad_return", "ad": ad}

    log.log("步数用尽（%d 步）" % MAX_STEPS, page="engine", act="steps", tag="WARN")
    recover.recover("center", bundle=bundle)
    return {"ok": ad["countdown_zero"], "reason": "steps", "ad": ad}
