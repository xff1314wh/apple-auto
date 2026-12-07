# -*- coding: utf-8 -*-
"""动作原语：所有写屏幕的动作都从这里出，且出门前先确认前台是目标 App。

硬约束（这一条是所有页面安全的底座）：
    一旦 set_target(bundle)，tap / keys / swipe / press_home / back_gesture /
    fill_element / find_* 在执行前都会校验前台 bundle。不是目标 App 就
    app_activate 切回来；两次还切不回来，这次动作直接作废（返回 False），
    绝不在别的 App 上点一下、打一个字。

    唯一不校验的是 bundle / activate / open_app —— 它们本身就是切回的手段。

校验带 0.5 秒缓存：一段连续动作（点输入框→打字→收键盘）只查一次，不至于
每个动作都多花一次 WDA 往返；engine 每步开头用 guard(force=True) 强制查一次。
"""
import time

import quick
from ad_flow import log

TARGET = [None]          # 本轮目标 bundle；None = 不校验（单元测试 / 干跑）
_TTL = 0.5
_cache = [0.0, True]     # [查询时间, 结果]


def set_target(bundle_id):
    """设置本轮目标 App；传 None 关闭校验。"""
    TARGET[0] = bundle_id or None
    _cache[0] = 0.0


def target():
    return TARGET[0]


def bundle():
    """当前前台 bundleId（不校验，切回流程要用）。

    读不到不是"App 切后台"：WDA 掉线、设备拔线、session 失效都会返回空。
    先重建一次 session 再读，还读不到就返回空串，让 guard 明确报掉线。
    """
    for attempt in (0, 1):
        try:
            bid = quick.active_bundle() or ""
        except Exception as exc:                 # WDA 抖一下就返回空，交给上层重试
            log.log("读前台 bundle 失败：%s" % exc, page="guard", act="bundle", tag="WARN")
            bid = ""
        if bid:
            return bid
        if attempt == 0:
            try:
                quick.ensure_session()
            except Exception:
                pass
    return ""


def activate(bundle_id):
    """把已在运行的 App 切到前台（不重启、不新建 session）。"""
    quick.app_activate(bundle_id)


def open_app(bundle_id, clean=False):
    quick.open_app(bundle_id, clean=clean)


def guard(force=False):
    """确认前台是目标 App。True = 可以动手。"""
    want = TARGET[0]
    if not want:
        return True
    now = time.time()
    if not force and now - _cache[0] < _TTL:
        return _cache[1]

    cur = bundle()
    if not cur:
        log.log("取不到前台 App：WDA / 设备掉线，本次动作作废",
                page="guard", act="bundle", tag="ERR")
        _cache[0] = time.time()
        _cache[1] = False
        return False

    ok = cur == want
    if not ok:
        log.log("前台是 %s，不是 %s，切回" % (cur, want), page="guard", act="bundle", tag="WARN")
        for i in range(2):
            activate(want)
            time.sleep(0.6)
            if bundle() == want:
                ok = True
                break
            log.log("第 %d 次切回没成功" % (i + 1), page="guard", act="bundle", tag="WARN")
        if not ok:
            log.log("切不回来，本次动作丢弃", page="guard", act="bundle", tag="ERR")

    _cache[0] = time.time()
    _cache[1] = ok
    return ok


# ---------------------------------------------------------------- 写操作

def tap(x, y):
    """点一个点。坐标一律取整，避免 WDA 收到浮点报错。"""
    if not guard():
        return False
    quick.tap2(int(x), int(y))
    return True


def tap_item(it):
    """点 OCR 条目 / source 节点的中心。"""
    cx, cy = (it["center"] if isinstance(it, dict) else it.center)
    return tap(cx, cy)


def keys(text):
    """走真实键盘输入（H5 表单只认键盘事件）。"""
    if not guard():
        return False
    quick.keys(text)
    return True


def swipe(x1, y1, x2, y2, dur=0.3):
    if not guard():
        return False
    quick.swipe2(int(x1), int(y1), int(x2), int(y2), dur)
    return True


def press_home():
    if not guard():
        return False
    quick.press_home()
    return True


def back_gesture():
    """屏幕右缘右滑返回（H5 内层级用）。"""
    if not guard():
        return False
    quick.go_back(448)
    return True


def fill_element(eid, text):
    """清空元素再输入：H5 框只认真实按键，粘贴会丢事件。

    click → set_value("") → 原生 clear → keys(text)，四步都在前台校验之后。
    """
    if not guard():
        return False
    try:
        quick.click(eid)
        quick.set_value(eid, "")
        quick._req("POST", "/session/%s/element/%s/clear" % (quick.session(), eid),
                   None, timeout=10)
    except Exception as exc:
        log.log("清空输入框失败（%s），改为直接打字" % exc, page="guard", act="fill", tag="WARN")
    quick.keys(text)
    return True


# ---------------------------------------------------------------- 读操作（也校验）

def find_elements(xpath):
    """查元素列表。前台不对时返回空表，不把别的 App 的节点当自己的。"""
    if not guard():
        return []
    try:
        return quick.find_elements(xpath) or []
    except Exception:
        return []


def find_xpath(xpath):
    if not guard():
        return None
    try:
        return quick.find_by_xpath(xpath)
    except Exception:
        return None


def keyboard_shown():
    if not guard():
        return False
    try:
        return bool(quick.keyboard_shown())
    except Exception:
        return False


def sleep(sec):
    time.sleep(sec)
