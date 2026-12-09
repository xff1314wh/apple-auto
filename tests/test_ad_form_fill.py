# -*- coding: utf-8 -*-
"""结构驱动表单清单解析 + 提交钮识别的离线回归。

钉住三件事（真机上误一次就白跑一条广告）：
    1. 折行选项（3+1）第四张按纵向块归到同一字段，不被同行聚组丢掉
    2. 短提交词全等命中，「不确定」含「确定」不能被点成提交钮
    3. 提交钮要整条宽钮或贴底，屏中窄选项卡不算
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H  # noqa: E402

from ad_flow import forms  # noqa: E402


def _node(text, cx, cy, w=120, h=44, typ="XCUIElementTypeStaticText"):
    return {"type": typ, "name": text, "value": "", "placeholder": "",
            "visible": True, "center": (cx, cy),
            "x": cx - w / 2.0, "y": cy - h / 2.0, "w": float(w), "h": float(h)}


class ScanGroupFoldTest(unittest.TestCase):
    """折行选项归属：第二行那张也要进同一块。"""

    def test_fourth_folded_card_kept_in_same_block(self):
        nodes = [
            _node("*", 26, 357, w=20, h=20),
            _node("年龄", 70, 357, w=60, h=20),
            _node("40岁以内", 82, 400),
            _node("40-50岁", 206, 400),
            _node("50-60岁", 332, 400),
            _node("60岁以上", 81, 453),          # 折行第二张，y 差 53
        ]
        st = forms.scan(nodes, [])
        age = next((f for f in st["fields"] if f["title"] == "年龄"), None)
        self.assertIsNotNone(age, "标题「年龄」必须被认成字段")
        self.assertTrue(age["required"], "左侧独立 * 必须记为必填")
        labels = [c["label"] for c in age.get("group", [])]
        self.assertEqual(len(labels), 4, "折行四张卡都要归进年龄块")
        self.assertIn("60岁以上", labels)


class SubmitButtonTest(unittest.TestCase):
    """提交钮：文案全等 + 形状位置双保险。"""

    def test_short_word_exact_match(self):
        self.assertFalse(forms._commit_hit("不确定"), "不确定不是提交钮")
        self.assertTrue(forms._commit_hit("确定"))
        self.assertTrue(forms._commit_hit("提交"))

    def test_submit_shape(self):
        self.assertFalse(forms._submit_shape(120, 610), "屏中窄卡不算")
        self.assertTrue(forms._submit_shape(300, 610), "整条宽钮算")
        self.assertTrue(forms._submit_shape(120, 780), "贴底窄钮算")

    def test_find_node_excludes_mid_screen_narrow_card(self):
        nodes = [
            _node("不确定", 82, 609, w=120, h=44),
            _node("提交", 207, 760, w=360, h=50, typ="XCUIElementTypeButton"),
        ]
        sub = forms._find_submit_node(nodes)
        self.assertIsNotNone(sub)
        self.assertEqual(sub["center"], (207, 760))

    def test_hit_ocr_excludes_narrow_card(self):
        narrow = [[22, 587], [142, 587], [142, 631], [22, 631]]
        wide = [[27, 735], [387, 735], [387, 785], [27, 785]]
        items = [H.Item("不确定", (82, 609), box=narrow),
                 H.Item("提交", (207, 760), box=wide)]
        sub = forms._hit_submit(items)
        self.assertIsNotNone(sub)
        self.assertEqual(sub.center, (207, 760))


if __name__ == "__main__":
    unittest.main()
