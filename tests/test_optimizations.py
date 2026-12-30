# -*- coding: utf-8 -*-
"""针对资源安全、source 预算、ROI 坐标还原、多开解析与坐标契约的回归测试。"""
import http.client
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H  # noqa: E402

KS_TASK_DIR = os.path.join(H.ROOT, "tasks", "录制任务")
if KS_TASK_DIR not in sys.path:
    sys.path.insert(0, KS_TASK_DIR)

import ocr as ocr_mod  # noqa: E402
import quick  # noqa: E402
from ad_flow import collect, coords, engine  # noqa: E402
from ad_flow.pages import player  # noqa: E402
import ks_common  # noqa: E402


class ContractCheckTest(unittest.TestCase):
    def test_coords_check_clean(self):
        self.assertEqual(coords.check(), [])


class QuickHttpKeepAliveTest(unittest.TestCase):
    def tearDown(self):
        quick._drop_conn()

    def test_reuses_http_connection_and_retries_stale_socket(self):
        calls = []

        class FakeResp:
            def __init__(self, body):
                self.status = 200
                self._body = body

            def read(self):
                return self._body

        class FakeConn:
            def __init__(self, host, port, timeout=10):
                self.sock = None
                self.timeout = timeout
                self.closed = False
                self.idx = len(calls) + 1
                calls.append(self.idx)

            def request(self, method, path, body=None, headers=None):
                # 第一次新建连接正常成功；第二次复用同一连接时模拟对端关闭 keep-alive
                if self.idx == 1 and getattr(self, "_used", False):
                    raise http.client.RemoteDisconnected("stale")
                self._used = True

            def getresponse(self):
                return FakeResp(b'{"value": {"ok": true}}')

            def close(self):
                self.closed = True

        with mock.patch.object(http.client, "HTTPConnection", FakeConn):
            r1 = quick._send_once("GET", "/status", None, 5)
            r2 = quick._send_once("POST", "/session/1/actions", {"actions": []}, 5)

        self.assertEqual(r1, {"value": {"ok": True}})
        self.assertEqual(r2, {"value": {"ok": True}})
        self.assertEqual(len(calls), 2, "第一次建连复用，断连后重连一次成功")


class SourceBudgetAndRoiTest(unittest.TestCase):
    def test_src_budget_enforced_and_nodes_reused_between_match_and_act(self):
        ad = engine.new_ad(1)
        cap_node = [{
            "type": "XCUIElementTypeStaticText",
            "name": "12s后可领取500金币",
            "value": "",
            "placeholder": "",
            "visible": True,
            "center": (120, 78),
            "x": 20.0, "y": 64.0, "w": 200.0, "h": 28.0,
        }]
        node_calls = []

        def fake_nodes():
            node_calls.append(1)
            return list(cap_node)

        frame = {"items": [], "nodes": []}
        with mock.patch.object(collect, "nodes", fake_nodes), \
                mock.patch.object(player.time, "sleep", lambda *a: None), \
                mock.patch.object(player, "_wait_countdown", return_value="next"):
            self.assertTrue(player.match(frame, ad))
            self.assertEqual(len(node_calls), 1)
            self.assertEqual(ad["src_budget"], 1)
            res = player.act(frame, ad)
            self.assertEqual(res, "next")
            self.assertEqual(len(node_calls), 1, "act 应复用 match 已拉取的节点，不重复拉 source")

        # 消耗完剩余 1 次预算后，再调用受预算保护的拉取应直接返回空
        with mock.patch.object(collect, "nodes", fake_nodes):
            self.assertEqual(collect.nodes_with_budget(ad), cap_node)
            self.assertEqual(ad["src_budget"], 0)
            self.assertEqual(collect.nodes_with_budget(ad), [])
            self.assertEqual(len(node_calls), 2, "预算归零后不能再调用底层 nodes()")

    def test_roi_shot_items_rescales_y_to_full_frame(self):
        img = Image.new("RGB", (414, 896), (0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png = buf.getvalue()

        # 裁剪 y_range=(0.10, 0.60)，假设识别出裁剪图纵向正中 y=448 (对应全屏 0.35*896 = 313.6)
        fake_crop_item = ocr_mod.OcrItem("继续观看", (207.0, 448.0),
                                         [[150.0, 430.0], [260.0, 430.0],
                                          [260.0, 466.0], [150.0, 466.0]], 0.99)
        with mock.patch.object(collect.quick, "shot_bytes", return_value=(png, None)), \
                mock.patch.object(collect.ocr_mod, "recognize", return_value=[fake_crop_item]):
            items = collect.shot_items(y_range=(0.10, 0.60))

        self.assertEqual(len(items), 1)
        self.assertAlmostEqual(items[0].center[0], 207.0, places=2)
        self.assertAlmostEqual(items[0].center[1], 0.35 * 896.0, places=2)
        self.assertAlmostEqual(items[0].box[0][1], 0.10 * 896.0 + 430.0 * 0.5, places=2)


class KsCommonAndYanghaoTest(unittest.TestCase):
    def test_parse_src_nodes_filters_invisible_and_computes_center(self):
        xml = (
            '<App>'
            '<XCUIElementTypeButton name="LIKE" label="未点赞" x="350" y="400" width="40" height="40" visible="true"/>'
            '<XCUIElementTypeButton name="LIKE_HIDDEN" label="未点赞" x="350" y="1200" width="40" height="40" visible="false"/>'
            '<XCUIElementTypeStaticText name="ZERO" x="10" y="10" width="0" height="20" visible="true"/>'
            '</App>'
        )
        nodes = ks_common.parse_src_nodes(xml)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["name"], "LIKE")
        self.assertEqual(nodes[0]["pt"], (370.0, 420.0))

    def test_yanghao_comment_finders_prefer_ocr_over_fallback(self):
        p = os.path.join(KS_TASK_DIR, "养号任务.py")
        spec = importlib.util.spec_from_file_location("ks_yanghao_test", p)
        yh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(yh)

        items = [
            H.Item("发条有爱评论吧", (180, 795)),
            H.Item("发送", (352, 510)),
            H.Item("×", (375, 295)),
        ]
        self.assertEqual(yh._find_comment_input(items), (180, 795))
        self.assertEqual(yh._find_comment_send(items), (352, 510))
        self.assertEqual(yh._find_comment_close(items), (375, 295))
        self.assertEqual(yh._find_comment_send([]), yh.C_COMMENT_SEND)


class AdStatsLoggingTest(unittest.TestCase):
    def test_record_ad_stats_writes_jsonl(self):
        main = H.load_main()
        res = {
            "ok": True,
            "reason": "finished",
            "ad": {
                "route": ["center", "player"],
                "consult_done": False,
                "form_done": False,
                "countdown_zero": True,
                "background": 0,
                "src_budget": 1,
                "errors": [],
            },
        }
        with tempfile.TemporaryDirectory() as td:
            log_path = os.path.join(td, "ads.jsonl")
            main._record_ad_stats(3, "com.kuaishou.nebula", res, 25.432, log_path=log_path)
            with open(log_path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["round"], 3)
        self.assertTrue(row["ok"])
        self.assertEqual(row["src_used"], 1)
        self.assertEqual(row["route"], ["center", "player"])


if __name__ == "__main__":
    unittest.main()
