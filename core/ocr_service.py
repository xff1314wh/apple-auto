# -*- coding: utf-8 -*-
"""OCR 共享服务：GUI 打开时伴生拉起，多个任务进程共用一个推理引擎。

进程内那 ~660MB 的 CUDA 映射只付一份，任务进程端零成本。

协议（本机回环 HTTP）：
    GET  /ping  -> {"ok": true, "device": "gpu"}
    POST /ocr   body = PNG 字节
                -> {"w": 828, "h": 1792,
                    "items": [{"text": "提交", "box": [[x, y], ...], "score": 0.98}]}

box 是原图**像素**坐标，归一化留给调用方，避免两处各算一遍。
"""
import io
import json
import os
import sys
import threading

HOST = "127.0.0.1"
PORT = int(os.environ.get("OCR_SERVICE_PORT", "8200"))


def url_of(port=None):
    return "http://%s:%d" % (HOST, int(port or PORT))


def available(timeout=0.8, port=None):
    """服务是否已在跑。别的 GUI 实例起的服务也算，直接复用。"""
    import http.client
    try:
        c = http.client.HTTPConnection(HOST, int(port or PORT), timeout=timeout)
        try:
            c.request("GET", "/ping")
            r = c.getresponse()
            r.read()
            return r.status == 200
        finally:
            c.close()
    except Exception:
        return False


def device_of(timeout=0.8, port=None):
    """服务实际生效的推理设备，读不到返回 None。"""
    import http.client
    try:
        c = http.client.HTTPConnection(HOST, int(port or PORT), timeout=timeout)
        try:
            c.request("GET", "/ping")
            r = c.getresponse()
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8")).get("device")
        finally:
            c.close()
    except Exception:
        return None


def request_ocr(png_bytes, timeout=20.0, port=None):
    """发一帧 PNG 给服务，返回 {"w","h","items"}。连不上就抛异常。"""
    import http.client
    c = http.client.HTTPConnection(HOST, int(port or PORT), timeout=timeout)
    try:
        c.request("POST", "/ocr", body=png_bytes,
                  headers={"Content-Type": "image/png"})
        r = c.getresponse()
        body = r.read()
        if r.status != 200:
            raise RuntimeError("OCR 服务返回 %d：%s" % (r.status, body[:200]))
        return json.loads(body.decode("utf-8"))
    finally:
        c.close()


def run(port=None):
    """服务主体，阻塞运行。"""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import numpy as np
    from PIL import Image
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import ocr

    engine = ocr.RapidOcrBackend(os.environ.get("OCR_SERVICE_DEVICE", "gpu"))
    engine._lazy()
    # rapidocr 的 __call__ 内部复用 self.text_score，无法并发；连接可以并发，推理串行
    _lock = threading.Lock()
    print("[ocr-service] ready device=%s port=%d"
          % (engine.actual, int(port or PORT)), flush=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code, payload):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] == "/ping":
                self._send(200, {"ok": True, "device": engine.actual})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            if self.path.split("?")[0] != "/ocr":
                self._send(404, {"ok": False, "error": "not found"})
                return
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n)
                pil = Image.open(io.BytesIO(body)).convert("RGB")
                arr = np.array(pil)
                with _lock:
                    raw = engine.recognize(arr) or []
                items = []
                for entry in raw:
                    if not entry or len(entry) < 2:
                        continue
                    box = [[float(p[0]), float(p[1])] for p in entry[0]]
                    items.append({
                        "text": str(entry[1]).strip(),
                        "box": box,
                        "score": float(entry[2]) if len(entry) > 2 else 1.0,
                    })
                self._send(200, {"w": pil.size[0], "h": pil.size[1], "items": items})
            except Exception as exc:
                self._send(500, {"ok": False, "error": "%s: %s"
                                 % (type(exc).__name__, exc)})

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer((HOST, int(port or PORT)), Handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    run()
