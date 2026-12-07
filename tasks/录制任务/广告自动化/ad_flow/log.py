# -*- coding: utf-8 -*-
"""统一日志。

格式固定为四段，方便直接 grep：

    [时:分:秒] [R轮次 S步号 剩N秒] [页面.动作] 正文

- 页面.动作 只有页面插件里才传，主循环/底层不传就省略这一段；
- 级别由内容自动归类（失败→ERR，未找到/跳过→WARN，完成→OK），也能显式传；
- 缩进按正文前导空格换算成层级，保持原有的层次感。
"""
import time

_CTX = {"round": 0, "step": 0, "left": None}

_RULES = (
    ("ERR", ("失败", "异常", "错误", "不可达", "抓不到", "没生效", "不可用", "超时", "放弃")),
    ("WARN", ("未找到", "没有", "为空", "跳过", "无进展", "仍是", "过头",
              "未确认", "不够", "超过", "降级", "未回", "不在")),
    ("OK", ("完成", "结束", "成功", "跑满", "已勾选", "已点提交")),
)


def start_round(round_no):
    """新一轮开始，清掉步号。"""
    _CTX["round"] = round_no
    _CTX["step"] = 0
    _CTX["left"] = None


def start_step(step_no, left=None):
    """记录当前步号与剩余秒数，后续日志自动带上。"""
    _CTX["step"] = step_no
    _CTX["left"] = left


def _ctx_text():
    parts = ["R%d" % _CTX["round"]]
    if _CTX["step"]:
        parts.append("S%d" % _CTX["step"])
    if _CTX["left"] is not None:
        parts.append("剩%.0fs" % _CTX["left"])
    return " ".join(parts)


def _tag(msg, tag):
    if tag:
        return tag
    for name, words in _RULES:
        if any(w in msg for w in words):
            return name
    return "INFO"


def log(msg, page="", act="", tag=None):
    """打印一行日志。

    :param page: 页面插件名，如 "player"；底层日志留空。
    :param act:  动作名，如 "wait_video"；与 page 同时给出时打印成 `player.wait_video`。
    :param tag:  显式级别，默认按内容归类。
    """
    text = str(msg)
    depth = max(0, (len(text) - len(text.lstrip(" "))) // 2)
    body = text.strip()
    where = ""
    if page and act:
        where = "[%s.%s]" % (page, act)
    elif page:
        where = "[%s]" % page
    prefix = "[%s] [%s] %s " % (time.strftime("%H:%M:%S"), _ctx_text(), where)
    print("%s%s%s" % (prefix, "  " * depth, body), flush=True)
