# -*- coding: utf-8 -*-
"""表单判定共识加固：提交按钮 + source 结构证据两条链的回归测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H
import ad_vocab as V


class VocabSplitTest(unittest.TestCase):
    """提交词族与咨询裸入口必须分开，避免落地页 CTA 被当成表单提交。"""

    def test_submit_excludes_consult_cta(self):
        for w in ("免费预约", "立即预约", "免费咨询", "咨询", "了解详情"):
            self.assertNotIn(w, V.FORM_SUBMIT_WORDS)

    def test_field_labels_and_filter_words(self):
        self.assertIn("手机号", V.FORM_FIELD_LABELS)
        self.assertIn("全部分类", V.LIST_FILTER_WORDS)

    def test_agreement_words_migrated(self):
        self.assertIn("隐私协议", V.AGREEMENT_WORDS)
        self.assertIn("已阅读并同意", V.AGREEMENT_WORDS)


class NodeVisibleTest(unittest.TestCase):
    """source 隐藏层（visible=false）节点不得进入结构统计。"""

    def test_invisible_node_dropped(self):
        ad = H.load_main()
        xml = ('<XCUIElementTypeTextField type="XCUIElementTypeTextField" '
               'name="搜索" visible="false" x="0" y="0" width="100" height="30"/>')
        self.assertEqual(ad._parse_nodes(xml), [], "隐藏层节点必须被过滤")

    def test_visible_node_kept(self):
        ad = H.load_main()
        xml = ('<XCUIElementTypeTextField type="XCUIElementTypeTextField" '
               'name="手机号" visible="true" x="22" y="500" width="371" height="54"/>')
        nodes = ad._parse_nodes(xml)
        self.assertEqual(len(nodes), 1)
        self.assertTrue(nodes[0]["visible"])


if __name__ == "__main__":
    unittest.main()
