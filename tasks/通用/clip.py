"""截图送剪贴板：把手机当前屏幕直接放进 Windows 剪贴板，不落盘。

用法：python tasks/通用/clip.py
截完在任意能粘贴图片的地方 Ctrl+V 就行（微信、飞书、浏览器、画图…）。
截出来是 828x1792 像素，像素除以 2 就是点击坐标。
"""
import ctypes
import io
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "core"))
import quick

CF_DIB = 8
GMEM_MOVEABLE = 0x0002


def _dib(png):
    """PNG 字节 -> 剪贴板认的 CF_DIB（BITMAPINFOHEADER + 24 位自下而上 BGR）。"""
    import numpy as np
    from PIL import Image

    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    a = np.asarray(im)[:, :, ::-1]              # RGB -> BGR
    a = np.ascontiguousarray(a[::-1])           # 自上而下 -> 自下而上（DIB 要求）
    stride = w * 3
    pad = (-stride) % 4                         # 每行 4 字节对齐
    if pad:
        b = np.zeros((h, stride + pad), np.uint8)
        b[:, :stride] = a.reshape(h, stride)
        a = b
    body = a.tobytes()
    # biSize, 宽, 高, 平面, 位深, 压缩, 图像大小, 横/纵 DPI, 调色板, 重要色
    head = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0,
                       len(body), 2835, 2835, 0, 0)
    return head + body, w, h


def _to_clipboard(buf):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32.GlobalAlloc.argtypes = (ctypes.c_uint, ctypes.c_size_t)
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = (ctypes.c_void_p,)
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
    k32.GlobalFree.argtypes = (ctypes.c_void_p,)
    k32.GlobalFree.restype = ctypes.c_void_p
    u32.OpenClipboard.argtypes = (ctypes.c_void_p,)
    u32.EmptyClipboard.argtypes = ()
    u32.SetClipboardData.argtypes = (ctypes.c_uint, ctypes.c_void_p)
    u32.SetClipboardData.restype = ctypes.c_void_p
    u32.CloseClipboard.argtypes = ()

    hm = k32.GlobalAlloc(GMEM_MOVEABLE, len(buf))
    if not hm:
        raise OSError("GlobalAlloc 失败（内存不足？）")
    p = k32.GlobalLock(hm)
    if not p:
        k32.GlobalFree(hm)
        raise OSError("GlobalLock 失败")
    ctypes.memmove(p, buf, len(buf))
    k32.GlobalUnlock(hm)

    # 剪贴板可能被别的程序短暂占着，重试几次再判失败
    ok = False
    for _ in range(6):
        if u32.OpenClipboard(None):
            ok = True
            break
        time.sleep(0.1)
    if not ok:
        k32.GlobalFree(hm)
        raise OSError("剪贴板被其他程序占用，稍后再试")
    try:
        u32.EmptyClipboard()
        if not u32.SetClipboardData(CF_DIB, hm):
            raise OSError("SetClipboardData 失败")
        hm = None      # 所有权交给系统，不能再自己 Free
    finally:
        u32.CloseClipboard()
        if hm:
            k32.GlobalFree(hm)


def main():
    png, err = quick.shot_bytes()
    if not png:
        print("截图失败：", err)
        return 1
    buf, w, h = _dib(png)
    _to_clipboard(buf)
    print("已复制到剪贴板：%dx%d（PNG %d KB），未存文件，Ctrl+V 粘贴即可"
          % (w, h, len(png) // 1024))
    print("点击坐标 = 图上像素 ÷ 2")
    return 0


if __name__ == "__main__":
    sys.exit(main())
