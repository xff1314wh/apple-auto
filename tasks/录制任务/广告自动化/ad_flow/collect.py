# -*- coding: utf-8 -*-
"""一帧采集：截图 + OCR + 可选 source + 前台归属。

本模块纯读：不点击、不滑动、不清弹窗。弹窗处置在 pops.py，页面处置在 pages/。
"""
import io
import re

import quick
import ocr as ocr_mod

try:
    from PIL import Image
except Exception:          # 没有 PIL 时顶部条识别降级为空串
    Image = None

KUAISHOU_BUNDLES = {"com.kuaishou.nebula", "com.jiangjia.gif"}


def shot_items():
    """截图 + 整帧 OCR。失败返回空列表（调用方按“这一帧没读到”处理）。"""
    data, err = quick.shot_bytes()
    if err or not data:
        return []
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
        out.append({
            "type": _attr(tag, "type") or "",
            "name": _attr(tag, "name") or "",
            "value": _attr(tag, "value") or "",
            "placeholder": _attr(tag, "placeholderValue") or "",
            "visible": True,
            "center": (int(x + w / 2), int(y + h / 2)),
            "x": x, "y": y, "w": w, "h": h,
        })
    return out


def nodes():
    """解析当前页面 source，返回可见节点列表。"""
    return parse_nodes(source_xml())


def zone_text():
    """单独识别顶部胶囊条（y 4.5%~12.5%，左侧 60% 宽，放大两倍）。

    整帧 OCR 会把胶囊和视频大字合并吞掉，这块裁出来才读得到。
    """
    if Image is None:
        return ""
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


def frame(need_nodes=False, target_bundle=None):
    """抓齐一帧判定所需的数据。

    :param need_nodes: 是否同时拉 source（一次约 10 秒，按预算用）
    :param target_bundle: 本轮目标 App，用于判断前台归属
    :return: {"items","nodes","ocr","src","bundle","platform"}
    """
    items = shot_items()
    src_nodes = nodes() if need_nodes else []
    bundle = quick.active_bundle()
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