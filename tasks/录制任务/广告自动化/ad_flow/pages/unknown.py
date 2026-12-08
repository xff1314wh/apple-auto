# -*- coding: utf-8 -*-
"""兜底页：谁都不认的时候。先当人看一眼，再往上退一级。

退的方式有硬约束（用户口径）：**只点左上角 `<` 返回箭头（或右滑返回），
绝不点 ×**。未知页上的 × 往往是"关闭整个 H5 / 关掉这条广告"，点下去广告链
就断了 —— 表现为"广告突然消失、回到任务中心/首页"，比多退一层难查得多。

流程：
    第 1 次：拟人上下滑一段（随机方向、随机停留），让引擎下一帧重新认页。
    第 2 次起：调 recover，但限定手段为 ("corner", "gesture") 且禁用关闭按钮。
              先 `<` 退一级，再看是不是回播放页了。
    还不行：返回 fail，由 engine 判 unknown_stuck（交 main 清后台），
            engine 不会再拿全套手段（含 ×）退一遍。
"""
import random
import time

from ad_flow import actions, log, recover

NAME = "unknown"
PAGE = NAME

BROWSE_TIMES = 1      # 先拟人浏览几次
RETURN_TRIES = 2      # 之后最多用「只返回」的方式退几次


def match(frame, ad):
    return True          # 只有 registry 走完全部 ORDER 才会轮到这里


def _browse():
    if random.random() < 0.5:
        actions.swipe(207, 660, 207, 360, 0.3)
        return "上滑"
    actions.swipe(207, 360, 207, 660, 0.3)
    return "下滑"


def act(frame, ad):
    n = ad.get("unknown_n", 0)
    ad["unknown_n"] = n + 1

    if n < BROWSE_TIMES:
        log.log("兜底页拟人%s浏览" % _browse(), page=PAGE, act="browse")
        time.sleep(random.uniform(1.0, 2.0))
        return "advanced"

    # 只回上一级：< 箭头 / 右滑，禁掉 × 和 source 里的关闭按钮
    ok = recover.recover("player", bundle=actions.target(),
                         means=("corner", "gesture"), allow_close=False,
                         max_layers=2)
    if ok:
        log.log("未知页已返回上一级，回到广告链", page=PAGE, act="back", tag="OK")
        ad["unknown_n"] = 0
        return "advanced"

    log.log("未知页用 < 退不回去（第 %d 次）" % (n + 1), page=PAGE, act="back", tag="WARN")
    if n + 1 >= BROWSE_TIMES + RETURN_TRIES:
        return "fail"
    return "advanced"
