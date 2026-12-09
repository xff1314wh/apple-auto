# -*- coding: utf-8 -*-
"""OCR 抽象层：后端可插拔，对外返回标准化识别结果。

解耦约定：
- 本层不认识业务关键词、不做异常判定、不调用 WDA；
- 新后端只要实现 ``recognize(image) -> raw`` 并注册进 ``_BACKENDS`` 即可；
- 对外只暴露 :class:`OcrItem`，坐标统一换算到手机逻辑坐标 414×896 points。

raw 结果约定（各后端自行适配成这个结构）：
    [ [四点框, 文字, 置信度], ... ]
"""
import io
import os
from typing import List, Optional, Tuple

from PIL import Image

# 检测模型的输入边长。rapidocr 默认 limit_type=min、limit=736，对 828×1792 的整屏图
# 完全不缩放：单张要 2.2~5.4s 墙钟、吃掉 13 秒 CPU，四台并发时互相争核会拖到 14s。
# 改成 max/640 后整屏缩到 640 宽再检测，实测单张 0.6s、2.4 秒 CPU，判型结果不变。
# 需要回到原精度时设环境变量 OCR_LIMIT_TYPE=min、OCR_LIMIT=736 即可。
OCR_LIMIT = int(os.environ.get("OCR_LIMIT", "640"))
OCR_LIMIT_TYPE = os.environ.get("OCR_LIMIT_TYPE", "max")

# 推理设备：cpu / gpu。gpu 需要 onnxruntime-gpu + 下面目录里的 CUDA 12.1 运行时。
OCR_DEVICE = os.environ.get("OCR_DEVICE", "cpu").strip().lower()
# cudnn9 / cublas / cudart 所在目录（整套运行时已在 E 盘，不在系统盘）
CUDA_BIN = os.environ.get(
    "OCR_CUDA_BIN", r"E:\CUDA\CUDAToolkit\CUDA\V12.1\bin"
)
# 模型归项目所有，不依赖 site-packages 里的包内副本
_MODEL_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models", "ocr"
)
_MODEL_FILES = {
    "det": "ch_PP-OCRv4_det_infer.onnx",
    "rec": "ch_PP-OCRv4_rec_infer.onnx",
    "cls": "ch_ppocr_mobile_v2.0_cls_infer.onnx",
}

PHONE_W, PHONE_H = 414, 896


class OcrItem:
    """一条识别结果。center/box 均为 points 坐标。"""

    def __init__(self, text: str, center: Tuple[float, float],
                 box: List[List[float]], score: float):
        self.text = text
        self.center = center
        self.box = box
        self.score = score

    def __repr__(self):
        return f"OcrItem({self.text!r}, center={self.center}, score={self.score:.2f})"


class OcrBackend:
    """后端接口基类，子类实现 recognize。"""

    name = "base"

    def recognize(self, image):
        raise NotImplementedError


class RapidOcrBackend(OcrBackend):
    """rapidocr-onnxruntime 后端。引擎懒加载、单例复用，设备可选 cpu / gpu。"""

    name = "rapid"

    def __init__(self, device: str = "cpu"):
        self._engine = None
        self.requested = (device or "cpu").strip().lower()
        self.actual = "cpu"  # 真实生效的设备，GPU 起不来会回落

    @staticmethod
    def _build_kwargs(use_gpu: bool):
        kwargs = {"det_limit_side_len": OCR_LIMIT, "det_limit_type": OCR_LIMIT_TYPE}
        for sub, fname in _MODEL_FILES.items():
            path = os.path.join(_MODEL_DIR, fname)
            if os.path.exists(path):
                kwargs[f"{sub}_model_path"] = path
        if use_gpu:
            # 三个子模型各自有开关，只开 det 会让 rec 仍跑 CPU，收益打折
            kwargs.update(det_use_cuda=True, rec_use_cuda=True, cls_use_cuda=True)
        return kwargs

    def _lazy(self):
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as e:
            raise RuntimeError(
                "未安装 OCR 后端 rapidocr-onnxruntime，"
                "请执行 pip install rapidocr-onnxruntime==1.3.9"
            ) from e

        if self.requested == "gpu":
            _add_cuda_dll_dir()
            _patch_cudnn_algo_search()
            if _gpu_available():
                try:
                    self._engine = RapidOCR(**self._build_kwargs(True))
                    self.actual = "gpu"
                    return self._engine
                except Exception as e:
                    print(f"[ocr] GPU 后端初始化失败，回落到 CPU：{e}")
            else:
                print("[ocr] 当前 onnxruntime 没有 CUDAExecutionProvider，回落到 CPU")

        self._engine = RapidOCR(**self._build_kwargs(False))
        self.actual = "cpu"
        return self._engine

    def recognize(self, image):
        result, _ = self._lazy()(image)
        return result or []


def _patch_cudnn_algo_search():
    """把 CUDA 的卷积算法搜索从 EXHAUSTIVE 改成 HEURISTIC。

    rapidocr 把 cudnn_conv_algo_search 写死成 EXHAUSTIVE：它对每个新输入形状
    穷举上百种卷积算法。OCR 的文本行数每帧都在变，rec 模型的 batch/宽度也跟着变，
    于是几乎每帧都在做一次全量搜索 —— 实测单帧能炸到 31 秒，反而比 CPU 慢 10 倍。
    改成 HEURISTIC 后稳定在 0.1~0.3 秒，预热也从 10 秒降到 1.5 秒。

    只改 provider 选项，不动 site-packages 里的包文件。
    """
    try:
        import rapidocr_onnxruntime.utils as _u
    except ImportError:
        return
    if getattr(_u.InferenceSession, "_orc_patched", False):
        return
    _orig = _u.InferenceSession

    def _patched(model, sess_options=None, providers=None, **kw):
        if providers:
            fixed = []
            for p in providers:
                if isinstance(p, tuple) and p[0] == "CUDAExecutionProvider":
                    opts = dict(p[1] or {})
                    opts["cudnn_conv_algo_search"] = "HEURISTIC"
                    fixed.append((p[0], opts))
                else:
                    fixed.append(p)
            providers = fixed
        return _orig(model, sess_options=sess_options, providers=providers, **kw)

    _patched._orc_patched = True
    _u.InferenceSession = _patched


def _add_cuda_dll_dir():
    """把 E 盘的 CUDA 运行目录挂进 DLL 搜索路径（进程内只需一次）。

    onnxruntime 加载 onnxruntime_providers_cuda.dll 用的是
    LoadLibraryEx + LOAD_WITH_ALTERED_SEARCH_PATH，不认 AddDllDirectory，
    只有进程 PATH 有效，所以两条都做。
    """
    if not os.path.isdir(CUDA_BIN):
        print(f"[ocr] CUDA 目录不存在，GPU 不可用：{CUDA_BIN}")
        return
    try:
        os.add_dll_directory(CUDA_BIN)
    except (OSError, AttributeError) as e:
        print(f"[ocr] 添加 CUDA DLL 目录失败：{e}")

    try:
        import ctypes
        cur = os.environ.get("PATH", "")
        if CUDA_BIN.lower() not in cur.lower():
            new = CUDA_BIN + ";" + cur
            os.environ["PATH"] = new
            # os.environ 改的是 Python 侧副本，这里显式写进 Win32 环境块
            ctypes.windll.kernel32.SetEnvironmentVariableW("PATH", new)
    except Exception as e:
        print(f"[ocr] 设置 CUDA PATH 失败：{e}")


def _gpu_available() -> bool:
    try:
        import onnxruntime as ort
        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


class ServiceBackend(OcrBackend):
    """走本机常驻 OCR 服务（core/ocr_service.py），多进程共用一份引擎。

    真正的请求转发在 recognize() 里由 _service_recognize 完成；这个类存在
    只是为了让 device="service" 能通过后端白名单校验。
    """

    name = "service"

    def __init__(self, device="service"):
        self.requested = "service"
        self.actual = "service"

    def recognize(self, image):
        raise RuntimeError("ServiceBackend 由 recognize() 转发，不该直接调用")


_BACKENDS = {"rapid": RapidOcrBackend, "service": ServiceBackend}
_backend_cache = {}


def set_device(device: str) -> str:
    """切换推理设备，已加载的引擎会被丢弃，下次识别按新设备重建。"""
    global OCR_DEVICE
    d = (device or "cpu").strip().lower()
    if d not in ("cpu", "gpu", "service"):
        raise ValueError(f"OCR 设备只能是 cpu/gpu/service，收到 {device!r}")
    if d != OCR_DEVICE:
        OCR_DEVICE = d
        _backend_cache.clear()
    return OCR_DEVICE


def device_info(backend: str = "rapid") -> str:
    """返回实际生效的设备（引擎未加载时返回请求值）。"""
    for key, obj in _backend_cache.items():
        if key[0] == backend:
            return getattr(obj, "actual", key[1])
    return OCR_DEVICE


def _load_pil(image) -> Image.Image:
    if isinstance(image, str):
        return Image.open(image)
    if isinstance(image, Image.Image):
        return image
    if isinstance(image, (bytes, bytearray)):
        return Image.open(io.BytesIO(bytes(image)))
    # numpy ndarray：交给 PIL 兜底
    return Image.fromarray(image)


def _image_size(image) -> Tuple[int, int]:
    pil = _load_pil(image)
    return pil.size  # (w, h)


def _to_ndarray(image):
    import numpy as np
    return np.array(_load_pil(image))


def _png_bytes(image) -> bytes:
    """拿原图 PNG 字节：本来就是 PNG 的直接用，别为了发服务解一遍再压一遍。"""
    if isinstance(image, (bytes, bytearray)):
        head = bytes(image[:8])
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return bytes(image)
    buf = io.BytesIO()
    _load_pil(image).save(buf, "PNG")
    return buf.getvalue()


def _service_recognize(image) -> List["OcrItem"]:
    """把一帧发给常驻 OCR 服务，按返回的原始尺寸归一化到 points 坐标。"""
    import ocr_service
    payload = ocr_service.request_ocr(
        _png_bytes(image), port=int(os.environ.get("OCR_SERVICE_PORT", "8200")))
    img_w = float(payload.get("w") or 0)
    img_h = float(payload.get("h") or 0)
    if not img_w or not img_h:
        return []

    items: List[OcrItem] = []
    for it in payload.get("items") or []:
        box = it.get("box") or []
        if not box:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx = sum(xs) / len(xs) / img_w * PHONE_W
        cy = sum(ys) / len(ys) / img_h * PHONE_H
        pt_box = [[x / img_w * PHONE_W, y / img_h * PHONE_H] for x, y in box]
        items.append(OcrItem(str(it.get("text") or "").strip(),
                             (cx, cy), pt_box, float(it.get("score") or 1.0)))
    return items


def recognize(image, backend: str = "rapid", device: Optional[str] = None) -> List[OcrItem]:
    """识别图片，返回标准化 OcrItem 列表。

    :param image: 截图字节 / PIL.Image / ndarray
    :param backend: 后端名，默认 "rapid"
    :param device: cpu / gpu，不传则用模块级 OCR_DEVICE
    """
    if backend not in _BACKENDS:
        raise ValueError(f"未知 OCR 后端: {backend}，可选 {list(_BACKENDS)}")

    use_device = (device or OCR_DEVICE).strip().lower()

    if use_device == "service":
        # 共享服务优先；连不上就按 OCR_SERVICE_FALLBACK 回落本地推理，不中断流程
        try:
            return _service_recognize(image)
        except Exception as e:
            fb = os.environ.get("OCR_SERVICE_FALLBACK", "gpu").strip().lower()
            if fb not in ("cpu", "gpu"):
                fb = "cpu"
            print(f"[ocr] 共享服务不可用（{e}），回退 {fb}")
            return recognize(image, backend=backend, device=fb)

    key = (backend, use_device)
    if key not in _backend_cache:
        _backend_cache[key] = _BACKENDS[backend](device=use_device)
    raw = _backend_cache[key].recognize(_to_ndarray(image))

    img_w, img_h = _image_size(image)
    if img_w == 0 or img_h == 0:
        return []

    items: List[OcrItem] = []
    for entry in raw:
        if not entry or len(entry) < 2:
            continue
        box, text, score = entry[0], entry[1], entry[2] if len(entry) > 2 else 1.0
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx = sum(xs) / len(xs) / img_w * PHONE_W
        cy = sum(ys) / len(ys) / img_h * PHONE_H
        pt_box = [[x / img_w * PHONE_W, y / img_h * PHONE_H] for x, y in box]
        items.append(OcrItem(str(text).strip(), (cx, cy), pt_box, float(score)))
    return items


def available(backend: str = "rapid") -> bool:
    """后端是否可用（不触发引擎加载，仅探测依赖是否安装）。"""
    if backend == "rapid":
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except ImportError:
            return False
    return False
