# -*- coding: utf-8 -*-
"""一帧采集：截图 + OCR + 可选 source + 前台归属。

本模块纯读：不点击、不滑动、不清弹窗。弹窗处置在 pops.py，页面处置在 pages/。
"""
import io
import re
import time

import quick
import ocr as ocr_mod
import screen

try:
    from PIL import Image
except Exception:          # 没有 PIL 时顶部条识别降级为空串
    Image = None

KUAISHOU_BUNDLES = {"com.kuaishou.nebula", "com.jiangjia.gif"}


def shot():
    """截一次图，返回 (OCR 条目, 图片字节)。失败给 ([], None)。

    顶部胶囊和整帧判定本来各截一次图，一次要两秒多；退回流程每层都跑，
    叠起来就是十几秒的"卡住"。截一次两边共用，省掉一半时间。
    """
    data, err = quick.shot_bytes()
    if err or not data:
        return [], None
    try:
        return ocr_mod.recognize(data), data
    except Exception:
        return [], data


def _rescale_items(items, y0, y1):
    """把裁剪图上识别出的 OcrItem y 坐标还原回 414×896 全屏基准。"""
    span = y1 - y0
    base_y = y0 * 896.0
    out = []
    for it in items or []:
        cx, cy = it.center
        new_box = [[p[0], base_y + p[1] * span] for p in (it.box or [])]
        out.append(ocr_mod.OcrItem(it.text, (cx, base_y + cy * span), new_box, it.score))
    return out


def shot_items(y_range=None):
    """截图 + OCR。y_range=(y0, y1) 时只裁纵向 ROI 区域并还原全屏坐标。"""
    if y_range is None or Image is None:
        return shot()[0]
    y0, y1 = y_range
    if not (0.0 <= y0 < y1 <= 1.0):
        return shot()[0]
    data, err = quick.shot_bytes()
    if err or not data:
        return []
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        top, bot = int(h * y0), int(h * y1)
        if bot <= top:
            return ocr_mod.recognize(data)
        crop = im.crop((0, top, w, bot))
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        return _rescale_items(ocr_mod.recognize(buf.getvalue()), y0, y1)
    except Exception:
        try:
            return ocr_mod.recognize(data)
        except Exception:
            return []


def source_xml():
    """拉当前页面 WDA source XML；失败返回空串。"""
    try:
        r = quick._req("GET", "/session/%s/source" % quick.session(), timeout=15)
        return r.get("value", "") if isinstance(r, dict) else ""
    except Exception:
        return ""


def _attr(tag, key):
    m = re.search(r'%s="([^"]*)"' % key, tag)
    return m.group(1) if m else None


def _to_base(pt):
    """source 给的是设备自身 points，换算回 414x896 基准。

    OCR 那边在 ocr.recognize 里已经归一化到基准，tap 出口再统一放大；
    source 不能例外 —— 不换的话在 iPhone 11 上碰巧 1:1 看不出问题，
    换到 375x667 就变成"节点坐标按设备算、点击又乘一次 0.9"，整体点偏 10%。
    探测失败就按基准处理（iPhone 11 上是恒等）。
    """
    try:
        w, h = screen.size()
    except Exception:
        return pt
    # 只有探测值落在真实手机逻辑尺寸区间才换算。落到截图尺寸（828×1792）
    # 或任何垃圾值时宁可不动 —— 不换算最多是换机型点偏，换算错了是全盘点偏。
    if not (320 <= w <= 460 and 560 <= h <= 1000):
        return pt
    if abs(w - screen.BASE_W) <= 1 and abs(h - screen.BASE_H) <= 1:
        return pt
    return (pt[0] * screen.BASE_W / w, pt[1] * screen.BASE_H / h)


def parse_nodes(xml):
    """解析 source XML 为节点列表；visible=false 的隐藏层直接丢弃。"""
    out = []
    for tag in re.findall(r"<XCUIElementType\w+\b[^>]*>", xml or ""):
        def num(key):
            try:
                return float(_attr(tag, key))
            except (TypeError, ValueError):
                return None

        x, y, w, h = num("x"), num("y"), num("width"), num("height")
        if None in (x, y, w, h):
            continue
        if (_attr(tag, "visible") or "true").lower() == "false":
            continue
        ax, ay = _to_base((x, y))
        bx, by = _to_base((x + w, y + h))
        out.append({
            "type": _attr(tag, "type") or "",
            "name": _attr(tag, "name") or "",
            "value": _attr(tag, "value") or "",
            "placeholder": _attr(tag, "placeholderValue") or "",
            "visible": True,
            "center": (int((ax + bx) / 2), int((ay + by) / 2)),
            "x": ax, "y": ay, "w": bx - ax, "h": by - ay,
        })
    return out


def nodes():
    """解析当前页面 source，返回可见节点列表。"""
    return parse_nodes(source_xml())


def nodes_with_budget(ad=None):
    """受 ad['src_budget'] 约束的 source 拉取；保持零参调用 nodes() 兼容测试打桩。"""
    if ad is not None:
        rem = ad.get("src_budget", 2)
        if rem <= 0:
            return []
        ad["src_budget"] = rem - 1
    return nodes()


def zone_text(data=None):
    """单独识别顶部胶囊条（y 4.5%~12.5%，左侧 60% 宽，放大两倍）。

    整帧 OCR 会把胶囊和视频大字合并吞掉，这块裁出来才读得到。
    :param data: 已有的截图字节；不传就现截一张。
    """
    if Image is None:
        return ""
    if data is None:
        data, err = quick.shot_bytes()
        if err or not data:
            return ""
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        crop = im.crop((0, int(h * 0.045), int(w * 0.60), int(h * 0.125)))
        crop = crop.resize((crop.width * 2, crop.height * 2))
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        return " ".join(it.text or "" for it in ocr_mod.recognize(buf.getvalue()))
    except Exception:
        return ""


def platform_of(bundle, target_bundle):
    """前台归属：ks / ks_other / third。取不到 bundle 按 ks 处理。"""
    if not bundle or bundle == target_bundle:
        return "ks"
    if bundle in KUAISHOU_BUNDLES:
        return "ks_other"
    return "third"


_AB = [0.0, ""]          # [上次查询时间, bundleId]；2 秒内复用，省一次 WDA 往返


def _bundle():
    """当前前台 bundle，2 秒内复用上次结果。

    engine 每步开头已经用 actions.guard(force=True) 查过一次前台，
    frame() 里再查一次纯粹是重复往返（每次 0.2~0.4 秒，一条广告 12 步）。
    """
    now = time.time()
    if _AB[1] and now - _AB[0] <= 2.0:
        return _AB[1]
    try:
        bid = quick.active_bundle() or ""
    except Exception:
        bid = ""
    _AB[:] = [now, bid]
    return bid


def frame(need_nodes=False, target_bundle=None):
    """抓齐一帧判定所需的数据。

    :param need_nodes: 是否同时拉 source（一次约 10 秒，按预算用）
    :param target_bundle: 本轮目标 App，用于判断前台归属
    :return: {"items","nodes","ocr","src","bundle","platform"}
    """
    items = shot_items()
    src_nodes = nodes() if need_nodes else []
    bundle = _bundle()
    return {
        "items": items,
        "nodes": src_nodes,
        "ocr": " ".join((it.text or "") for it in items),
        "src": " ".join(str(n["name"] or "") for n in src_nodes),
        "bundle": bundle or "",
        "platform": platform_of(bundle, target_bundle),
    }

# 判定层（ad_page）要的两路证据只有这里能拿到：source 节点、顶部胶囊条 OCR。
# 在这里注入一次，页面/引擎/表单都不用再手工 configure。
import ad_page as _ad_page          # noqa: E402

_ad_page.configure(nodes_fn=nodes, zone_fn=zone_text)