# -*- coding: utf-8 -*-
"""自动化流程：快手切换账号（录制回放 · 普适化）

来源：动作录制导出的 7 步操作。已把裸坐标改成基准 414×896 内的比例计算式，
位置用语义比例常量表达；换分辨率由 ``screen.scaled`` 等比换算，不再写死绝对点。

流程（一轮，对应录制步骤）：
  底部「我」 → 顶部右上入口 → 侧边/设置项 → 列表上滑两次 → 点账号项 → 确认/登录页按钮

说明：
- 账号由人工预先登录好，本任务只回放这套固定操作，不做账号选择与验证码填写；
- 组合编排可按分钟循环；不传 ``--minutes`` 时跑一遍即退；
- 每步后走 GUARD 识别常见弹窗并按分支处置，处置闭环与养号任务一致。
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "core"))

import quick  # noqa: E402
import screen  # noqa: E402
import ocr as ocr_mod  # noqa: E402
import issue_checker as checker_mod  # noqa: E402
from guard import IssueGuard  # noqa: E402

# ============ 任务常量 ============
TASK_NAME = "切换账号"
APP_BUNDLES = {"kuaishou": "com.jiangjia.gif", "nebula": "com.kuaishou.nebula"}
BUNDLE = APP_BUNDLES["nebula"]   # 默认极速版，--app 可覆盖

# —— 节奏（秒）——
POST_TAP = 0.8          # 点击后停顿，等 UI 反应
POST_SWIPE = 1.0        # 上滑后停顿
ROUND_GAP = 2.0         # 两轮之间间隔
SETTLE = 4.0            # 冷启动起稳等待
MINUTES = 0.0           # >0 按时间循环；0 = 跑一遍即退

# 基准分辨率（比例计算式的分母）
BASE_W, BASE_H = screen.BASE_W, screen.BASE_H

# ============ 录制步骤 · 比例坐标（基准 414×896） ============
# 每个点存 (fx, fy)，fx/fy 为相对屏宽/屏高的比例；动作出口再乘基准尺寸交给 tap2。
# 语义名对应录制时的页面位置，真机页面变动时只改这里的比例，不动流程代码。
P_PROFILE_TAB = (0.903, 0.934)   # 底部「我」tab
P_TOP_ENTRY = (0.915, 0.075)     # 顶部右上入口（菜单/设置图标）
P_SIDE_ITEM = (0.836, 0.922)     # 侧边栏 / 设置项
P_ACCOUNT_ITEM = (0.611, 0.868)  # 账号 / 切换账号项
P_CONFIRM_BTN = (0.659, 0.357)   # 确认弹窗 / 登录页按钮

# 两次列表上滑：(起 fx, 起 fy, 终 fx, 终 fy, 毫秒)
S_LIST_UP_1 = (0.594, 0.798, 0.597, 0.173, 1029)
S_LIST_UP_2 = (0.367, 0.838, 0.374, 0.154, 795)

# ============ 异常弹窗兜底配置（GUARD） ============
ISSUES = [
    {"name": "面容登录推荐", "keywords": ["面容登录", "开通面容", "登录成功"],
     "points": [{"action": "tap", "x": 380, "y": 62, "label": "关闭"}],
     "max_rounds": 2, "note": "登录后推荐开通面容，点右上关闭"},
    {"name": "定位授权弹窗", "keywords": ["想使用你当前的位置", "精确位置", "允许定位"],
     "points": [{"action": "tap", "x": 140, "y": 517, "label": "不允许"}],
     "max_rounds": 2, "note": "定位授权，点不允许拒绝"},
    {"name": "红包福利弹窗", "keywords": ["爆红包", "红包可使用", "去使用", "限时免费领取"],
     "points": [{"action": "tap", "x": 207, "y": 685, "label": "关闭"}],
     "max_rounds": 2, "note": "第三方红包福利卡，点底部 × 关闭"},
    {"name": "版本更新提示", "keywords": ["立即更新", "新版本", "检查更新"],
     "points": [{"action": "tap", "x": 207, "y": 685, "label": "稍后"}],
     "max_rounds": 1, "note": "更新提示，点稍后暂不更新"},
]
GUARD = IssueGuard(ISSUES, quick, ocr_mod=ocr_mod, checker_mod=checker_mod,
                   post_action_sleep=0.1, recheck_gap=0.1)

# ============ 日志 ============
_LOG_RULES = (
    ("ERR", ("失败", "异常", "错误", "不可达", "抓不到", "没生效", "不可用", "超时")),
    ("WARN", ("未找到", "没有", "为空", "跳过", "放弃", "无进展", "仍是", "过头",
              "未确认", "不够", "超过", "降级", "未回")),
    ("PAGE", ("判为", "类型", "页面", "落地", "层级", "判成")),
    ("ACT", ("已点", "已填", "已勾", "已滑", "已清理", "已回", "点击", "随机点",
             "滑动", "填入", "退回", "发送", "点开", "点选")),
    ("OK", ("完成", "结束", "成功", "跑满")),
)


def log(msg, tag=None):
    """统一日志行：``[时:分:秒] [级别] 正文``，级别按内容自动归类。"""
    txt = str(msg)
    if tag is None:
        if txt.strip().startswith(("---", "===", ">>>")):
            tag = "SEP"
        else:
            tag = next((t for t, words in _LOG_RULES if any(w in txt for w in words)), "INFO")
    depth = max(0, (len(txt) - len(txt.lstrip(" "))) // 2)
    print(f"[{time.strftime('%H:%M:%S')}] [{tag:<4}] {'  ' * depth}{txt.strip()}", flush=True)


def shot_items():
    """截图并识别，返回 OcrItem 列表；失败返回空列表。"""
    data, err = quick.shot_bytes()
    if err or not data:
        return []
    try:
        return ocr_mod.recognize(data)
    except Exception as e:
        log(f"OCR 异常：{type(e).__name__}: {str(e)[:60]}")
        return []


# ============ 比例坐标动作 ============
def _pt(fx, fy):
    """比例 → 基准 414×896 坐标（tap2 出口再按当前设备等比换算）。"""
    return fx * BASE_W, fy * BASE_H


def tap_ratio(fx, fy, label):
    x, y = _pt(fx, fy)
    log(f"点击 {label}（比例 {fx:.3f},{fy:.3f}）", tag="ACT")
    quick.tap2(x, y)


def swipe_ratio(fx1, fy1, fx2, fy2, dur_ms, label):
    x1, y1 = _pt(fx1, fy1)
    x2, y2 = _pt(fx2, fy2)
    log(f"滑动 {label}（{fx1:.3f},{fy1:.3f} → {fx2:.3f},{fy2:.3f}，{dur_ms}ms）", tag="ACT")
    quick.swipe2(x1, y1, x2, y2, dur_ms)


# ============ 子流程 ============
def prepare():
    """冷启动到目标 App 主界面，关掉开屏 / 运营弹窗。"""
    log(f"准备：冷启动 {BUNDLE}")
    quick.ensure_session()
    quick.open_app(BUNDLE, clean=True)
    time.sleep(SETTLE)
    quick.ensure_session()
    time.sleep(1.0)
    GUARD.check_and_handle(shot_items())


def run_once():
    """回放录制的一轮固定操作。"""
    log("--- 本轮切换流程开始 ---")

    tap_ratio(*P_PROFILE_TAB, label="底部「我」")
    time.sleep(POST_TAP)
    GUARD.check_and_handle(shot_items())

    tap_ratio(*P_TOP_ENTRY, label="顶部右上入口")
    time.sleep(POST_TAP)
    GUARD.check_and_handle(shot_items())

    tap_ratio(*P_SIDE_ITEM, label="侧边栏 / 设置项")
    time.sleep(POST_TAP)
    GUARD.check_and_handle(shot_items())

    swipe_ratio(*S_LIST_UP_1, label="列表上滑 1")
    time.sleep(POST_SWIPE)
    GUARD.check_and_handle(shot_items())

    swipe_ratio(*S_LIST_UP_2, label="列表上滑 2")
    time.sleep(POST_SWIPE)
    GUARD.check_and_handle(shot_items())

    tap_ratio(*P_ACCOUNT_ITEM, label="账号 / 切换账号项")
    time.sleep(POST_TAP)
    GUARD.check_and_handle(shot_items())

    tap_ratio(*P_CONFIRM_BTN, label="确认 / 登录页按钮")
    time.sleep(POST_TAP)
    GUARD.check_and_handle(shot_items())

    log("本轮切换流程结束", tag="OK")


# ============ 命令行参数 ============
def _apply_cli():
    """解析命令行可选参数，覆盖顶部默认值（GUI / 组合编排透传用）。"""
    global MINUTES, BUNDLE
    p = argparse.ArgumentParser()
    p.add_argument("rounds", nargs="?", default=None)  # 兼容旧 GUI 位置参数
    p.add_argument("--minutes", dest="minutes", default=None)
    p.add_argument("--app", dest="app", default=None, choices=["kuaishou", "nebula"])
    a = p.parse_args()
    if a.app:
        BUNDLE = APP_BUNDLES[a.app]
    if a.minutes:
        MINUTES = float(a.minutes)


def main():
    _apply_cli()
    log(f"=== {TASK_NAME} 启动（Ctrl+C 停止）===")
    log(f"平台 {BUNDLE}｜{'按 ' + str(MINUTES) + ' 分钟循环' if MINUTES > 0 else '跑一遍即退'}")

    conn = quick.ensure_session()
    if conn.get("error"):
        log(f"连接 WDA 失败：{conn['error']}", tag="ERR")
        return
    if conn.get("reconnected"):
        log("WDA 会话已重建")

    cur = quick.active_bundle()
    if MINUTES > 0 or cur != BUNDLE:
        prepare()

    deadline = time.time() + MINUTES * 60 if MINUTES > 0 else 0.0
    rounds = 0
    try:
        while True:
            if deadline and time.time() >= deadline:
                log(f"跑满 {MINUTES:g} 分钟，退出", tag="OK")
                break
            rounds += 1
            try:
                run_once()
            except Exception as e:
                log(f"第 {rounds} 轮异常：{type(e).__name__}: {str(e)[:90]}", tag="ERR")

            if MINUTES <= 0:
                break
            if deadline and time.time() >= deadline:
                break
            time.sleep(ROUND_GAP)
    except KeyboardInterrupt:
        log("手动停止")


if __name__ == "__main__":
    main()
