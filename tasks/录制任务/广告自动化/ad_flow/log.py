# -*- coding: utf-8 -*-
"""统一日志：一行一件事，只写关键信息。

    [20:52:03] [第1轮 第1步 还剩231s] 领任务：点任务行按钮 (362, 483)
    [20:52:04] [第1轮 第2步 还剩231s] 广告播放页，还剩 21 秒
    [20:52:25] [第1轮 第3步 还剩210s] ✗ 和手机断开了，这条广告没法做

刻意不打的：模块名、动作名、函数名、每一步的原始 OCR 列表。
"""
import time

_CTX = {"round": 0, "step": 0, "left": None}

_RULES = (
    ("ERR", ("失败", "异常", "错误", "不可达", "抓不到", "没生效", "不可用", "掉线", "放弃")),
    ("WARN", ("未找到", "没有", "为空", "跳过", "无进展", "仍是", "过头",
              "未确认", "不够", "超过", "降级", "未回", "不在")),
    ("OK", ("完成", "结束", "成功", "跑满", "已勾选", "已点提交")),
)


# 内部代号 → 一句人话。日志里绝不再出现 ok=False / reason=unknown_stuck 这种写法。
_PLAIN = {
    # 换条（next_flow.to_next）的结论
    "capsule": "看到新广告的倒计时了",
    "center_stuck": "任务中心点不动",
    "center_empty": "任务中心没有可领的任务",
    "no_capsule_pos": "页面上找不到新广告的倒计时",
    "recover_failed": "退不回广告页",
    "timeout": "等太久，也没等到新广告",
    # 一条广告的结局
    "finished": "这条看完了，已经换到下一条",
    "no_next": "倒计时走完，但没换到新广告",
    "budget": "这条广告的时间用完了",
    "steps": "这条广告的步骤走完了",
    "no_player": "回不到广告播放页",
    "no_center": "回不到任务中心",
    "unknown_stuck": "卡在一个认不出来的页面上",
    "background": "被切到别的 App 太多次",
    "offline": "和手机断开了",
    "bad_return": "页面给了看不懂的结果",
    "no_task": "任务中心已经没有新任务了",
    "player_left": "还在看这条广告，先跳过",
}


def plain(code):
    """内部代号翻成人话；不认识的代号原样返回，不会吞掉信息。"""
    return _PLAIN.get(str(code or "").strip(), code)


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
    parts = []
    if _CTX["round"]:
        parts.append("第%d轮" % _CTX["round"])
    if _CTX["step"]:
        parts.append("第%d步" % _CTX["step"])
    if _CTX["left"] is not None:
        parts.append("还剩%.0fs" % _CTX["left"])
    return " ".join(parts)


def _tag(msg, tag):
    if tag:
        return tag
    for name, words in _RULES:
        if any(w in msg for w in words):
            return name
    return "INFO"


def banner(msg, tag=None):
    """分隔横幅：只在时间戳后面输出，不带轮/步/剩余时间这些中间上下文。

    「第 1 轮结束」这类话本身已经说清了轮次，前面再挂一串 [第1轮 第4步 还剩217s]
    只会让人多读一遍。
    """
    saved = dict(_CTX)
    _CTX.update(round=0, step=0, left=None)
    try:
        log(msg, tag=tag)
    finally:
        _CTX.update(saved)


def log(msg, page="", act="", tag=None):
    """打印一行。page / act 只为兼容旧调用，不再出现在输出里。"""
    text = str(msg).strip()
    level = _tag(text, tag)
    mark = "✗ " if level == "ERR" else ""
    ctx = _ctx_text()
    head = "[%s]" % time.strftime("%H:%M:%S")
    if ctx:
        head += " [%s]" % ctx
    print("%s %s%s" % (head, mark, text), flush=True)
