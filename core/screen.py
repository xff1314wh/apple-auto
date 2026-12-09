# -*- coding: utf-8 -*-
"""设备逻辑分辨率与坐标基准换算。

全项目坐标统一以 BASE_W x BASE_H 为基准：
    - 第一台 iPhone 11（iPhone12,1）逻辑 414x896，脚本内所有 C_* 常量都按这套量过；
    - OCR 归一化同样落在 414x896；
    - source 节点坐标是设备自身 points，读出来要先反算回基准。

运行时探测当前设备真实逻辑尺寸（WDA /wda/window/size，失败退回截图+scale），
在 tap / swipe 出口按 (W/BASE_W, H/BASE_H) 等比换算。
探测结果按 quick.BASE 缓存，切设备时 reset() 即可。
"""
import base64
import io

BASE_W, BASE_H = 414, 896

_cache = {"src": None, "w": None, "h": None}


def _probe():
    """探测当前设备逻辑尺寸；取不到返回基准。"""
    try:
        from . import quick
    except ImportError:  # 直接当脚本跑的场景
        import quick
    # 没有 session 就不可能问出尺寸：单元测试 / 离线跑时直接按基准算，
    # 否则每个探测路径都要等 6 秒超时，一次 parse_nodes 能耗掉半分钟。
    try:
        if not quick.session():
            return float(BASE_W), float(BASE_H)
    except Exception:
        return float(BASE_W), float(BASE_H)
    def _ok(w, h):
        """尺寸合理性校验。

        8101 那台标准 WDA 会把 /window/size 报成 5x852（宽度是状态栏的宽度），
        不校验就会拿 5 当屏宽，所有点击的 x 被压到 0.01 倍，点哪都没反应。
        """
        try:
            w, h = float(w), float(h)
        except Exception:
            return None
        if 280 <= w <= 1300 and 480 <= h <= 2200:
            return w, h
        # 宽是垃圾值、高像手机（8101 报 5 x 852）：按 iPhone 宽高比反推宽度。
        # 393/852 ≈ 0.461，414/896 ≈ 0.462，各代机型都在 0.44~0.47 之间。
        try:
            hh = float(h)
            if 480 <= hh <= 2200:
                ww = round(hh * 0.462)
                if 280 <= ww <= 1300:
                    return float(ww), hh
        except Exception:
            pass
        return None

    # 1) window/size：session 级，最快。安卓/旧 WDA 用 /wda/ 前缀，
    # 8101 那台标准 WDA 只认 /window/size 与 /window/rect，必须都试
    for path in ("/session/{sid}/window/size",
                 "/session/{sid}/window/rect",
                 "/session/{sid}/wda/window/size"):
        try:
            r = quick._req("GET", path.format(sid=quick.session()), None, 6)
            v = r.get("value") or {}
            got = _ok(v.get("width"), v.get("height"))
            if got:
                return got
        except Exception:
            continue
    # 2) /wda/screen 直接给 screenSize（比截图再除 scale 稳）
    try:
        rs = quick._req("GET", "/wda/screen", None, 6)
        ss = (rs.get("value") or {}).get("screenSize") or {}
        got = _ok(ss.get("width"), ss.get("height"))
        if got:
            return got
    except Exception:
        pass
    # 3) 截图尺寸 / scale
    try:
        rs = quick._req("GET", "/wda/screen", None, 6)
        sc = float((rs.get("value") or {}).get("scale") or 3.0)
        b = quick.shot_bytes()
        b = b[0] if isinstance(b, tuple) else b
        if b:
            from PIL import Image
            im = Image.open(io.BytesIO(b))
            got = _ok(im.size[0] / sc, im.size[1] / sc)
            if got:
                return got
    except Exception:
        pass
    return float(BASE_W), float(BASE_H)


def _ensure():
    try:
        from . import quick
    except ImportError:
        import quick
    src = getattr(quick, "BASE", "")
    if _cache["src"] == src and _cache["w"]:
        return _cache["w"], _cache["h"]
    w, h = _probe()
    _cache.update({"src": src, "w": w, "h": h})
    return w, h


def size():
    """(W, H)：当前设备逻辑分辨率。"""
    return _ensure()


def reset():
    """切设备 / 重连后调用，强制下次重新探测。"""
    _cache.update({"src": None, "w": None, "h": None})


def is_base():
    w, h = _ensure()
    return abs(w - BASE_W) < 0.5 and abs(h - BASE_H) < 0.5


def scaled(pt):
    """基准 414x896 -> 当前设备逻辑坐标。"""
    w, h = _ensure()
    return (pt[0] * w / BASE_W, pt[1] * h / BASE_H)


def inv(pt):
    """设备逻辑坐标 -> 基准 414x896（source 节点坐标回填用）。"""
    w, h = _ensure()
    return (pt[0] * BASE_W / w, pt[1] * BASE_H / h)


def sx(x):
    return x * _ensure()[0] / BASE_W


def sy(y):
    return y * _ensure()[1] / BASE_H
