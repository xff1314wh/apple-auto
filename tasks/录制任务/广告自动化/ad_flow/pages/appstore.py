# -*- coding: utf-8 -*-
"""App Store 产品页 / 系统图库：三步退出。

流程（每步引擎重新采帧，按帧状态分支）：
    ① 产品详情页：点蓝色「获取」（不真安装）；
    ② 点获取后弹底部安装确认框，点它右上角灰色 × 关掉，不走侧边按钮确认；
    ③ 回到产品详情页，点左上「完成」退出 App Store。

× 是纯图形，OCR 读不到：frame 里若带 source 节点就优先定位右上角关闭按钮，
找不到用 coords 基准坐标兜底；基准坐标经 tap2 的 screen.scaled 按当前机型等比
换算，不写死物理点。本页不主动拉整棵 source 树（一次约 10 秒，衔接不划算）。
"""
import time

from ad_flow import actions, common, coords, log
from ad_page import _appstore_nodes, _looks_appstore, hit

NAME = "appstore"
PAGE = NAME

# 下载钮文案：精确匹配，排除「获取1V1咨询服务」这类长词
_GET_WORDS = ("获取", "安装", "下载", "打开")
# 底部安装确认框信号：标题「App Store」落到下半屏，或侧边按钮确认提示
_CONFIRM_HINT = ("通过侧边按钮确认", "侧边按钮")
# 确认框 × 在弹窗右上：x 落在右侧 20%，y 在弹窗纵向区间
_CLOSE_X_MIN = 0.80
_CLOSE_Y = (500, 760)


def _get_button(items, nodes):
    """① 产品详情页的下载钮：OCR → source → 基准坐标兜底。"""
    for it in items or []:
        if (it.text or "").strip() in _GET_WORDS:
            return it.center
    for n in nodes or []:
        if (n.get("name") or "").strip() in _GET_WORDS:
            return n["center"]
    return coords.get("appstore_get")


def _is_confirm(items):
    """当前帧是不是点「获取」后弹出的底部安装确认框。"""
    if hit(items, _CONFIRM_HINT) is not None:
        return True
    title = hit(items, ["App Store", "AppStore"])
    return title is not None and title.center[1] > 500


def _confirm_close(nodes):
    """② 确认框右上 ×：source 右上角按钮优先，基准坐标兜底。"""
    for n in nodes or []:
        cx, cy = n["center"]
        if n.get("type") != "XCUIElementTypeButton":
            continue
        if cx >= _CLOSE_X_MIN * 414 and _CLOSE_Y[0] <= cy <= _CLOSE_Y[1]:
            return n["center"]
    return coords.get("appstore_confirm_close")


def match(frame, ad):
    return _looks_appstore(frame["items"]) or bool(_appstore_nodes(frame["nodes"]))


def act(frame, ad):
    items = frame["items"]
    nodes = frame.get("nodes")

    # ② 先处理安装确认框：它盖在产品页上，别点到背景层的「完成 / 安装」
    if _is_confirm(items):
        pos = _confirm_close(nodes)
        actions.tap(*[int(v) for v in pos])
        log.log("关闭安装确认框 (%d,%d)" % (int(pos[0]), int(pos[1])),
                page=PAGE, act="close_confirm")
        time.sleep(0.3)
        return "advanced"

    # ① 产品详情页点「获取」；点过一次就不再点，避免确认框来回弹
    if not ad.get("appstore_get_tapped"):
        get = _get_button(items, nodes)
        actions.tap(*[int(v) for v in get])
        log.log("点击「获取」(%d,%d)" % (int(get[0]), int(get[1])),
                page=PAGE, act="get")
        ad["appstore_get_tapped"] = True
        time.sleep(0.35)
        return "advanced"

    # ③ 已点过获取、确认框也关了：点左上「完成」退出（含 source 兜底与退出校验）
    if common.close_appstore(items, nodes):
        return "advanced"
    log.log("App Store 页无法退出", page=PAGE, act="close", tag="WARN")
    return "fail"
