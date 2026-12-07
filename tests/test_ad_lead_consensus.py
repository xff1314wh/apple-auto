# -*- coding: utf-8 -*-
"""表单判定共识加固：提交按钮 + source 结构证据两条链的回归测试。"""
import os
import sys
import unittest
from unittest import mock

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


class LeadVerdictTest(unittest.TestCase):
    """提交按钮 + 结构证据共识裁决。"""

    @classmethod
    def setUpClass(cls):
        import ad_page
        cls.ad = ad_page
        cls.ad.configure(nodes_fn=None, zone_fn=None)

    def _tf(self, name, center, visible=True):
        return {"type": "XCUIElementTypeTextField", "name": name, "value": "",
                "placeholder": "请输入您的手机号", "visible": visible,
                "center": center, "x": center[0]-60, "y": center[1]-14, "w": 120, "h": 28}

    def test_submit_plus_editable_is_form(self):
        nodes = [self._tf("手机号", (207, 500))]
        items = [H.Item("获取1v1定制方案", (207, 760))]
        self.assertTrue(self.ad.is_lead_form(items, nodes))

    def test_consult_only_cta_is_not_form(self):
        items = [H.Item("免费预约", (207, 760)), H.Item("咨询", (350, 761))]
        self.assertFalse(self.ad.is_lead_form(items, []))

    def test_closed_webview_path(self):
        items = [H.Item("我已阅读并同意", (120, 700)),
                 H.Item("获取1v1定制方案", (207, 760)),
                 H.Item("请输入您的手机号", (207, 500))]
        self.assertTrue(self.ad.is_lead_form(items, []))

    def test_aggregate_list_is_not_form(self):
        nodes = [self._tf("搜索", (200, 922), visible=False)]
        items = [H.Item("查看详情", (100, 500)), H.Item("查看详情", (300, 500)),
                 H.Item("全部分类", (100, 200))]
        self.assertFalse(self.ad.is_lead_form(items, nodes))

    def test_two_editable_fields_alone_is_form(self):
        nodes = [self._tf("手机号", (207, 400)), self._tf("姓名", (207, 500))]
        self.assertTrue(self.ad.is_lead_form([], nodes))

    def test_required_labels_with_option_rows_is_form(self):
        """近视矫正页上半屏：三个 *必填标签 + 成行档位，没有输入框也没提交按钮。"""
        items = [H.Item("*意向城市", (49, 617)), H.Item("杭州市", (350, 617)),
                 H.Item("*您目前近视度数", (100, 661)),
                 H.Item("300度以内", (92, 716)), H.Item("301-600度", (208, 716)),
                 H.Item("601-1200度", (323, 716)),
                 H.Item("*您的年龄", (86, 812)),
                 H.Item("18-25岁", (75, 864)), H.Item("26-35岁", (207, 864)),
                 H.Item("36-50岁", (323, 864))]
        self.assertTrue(self.ad.is_lead_form(items, []))

    def test_merchant_noise_rows_not_form(self):
        """商户卡片的 ★4.4 / 11.7km / ￥1 也成行，但没星号必填标签，不算表单。"""
        items = [H.Item("★4.4", (60, 500)), H.Item("11.7km", (200, 500)),
                 H.Item("￥1", (330, 500)), H.Item("龙格亲子游泳", (150, 300))]
        self.assertFalse(self.ad.is_lead_form(items, []))

    def test_ocr_point_box_does_not_crash(self):
        """真机 box 是四个点 [[x,y],...]：判宽不能拿两点相减。"""
        box = [[27.0, 745.0], [387.0, 745.0], [387.0, 775.0], [27.0, 775.0]]
        items = [H.Item("获取1v1定制方案", (207, 760), box=box)]
        nodes = [self._tf("手机号", (207, 500))]
        self.assertTrue(self.ad.is_lead_form(items, nodes))
        self.assertEqual(self.ad._box_width(box), 360.0)


class DoFormTest(unittest.TestCase):
    """do_form 不再二次复核：判定一次为准，进表就直接填。"""

    def test_calls_handle_lead_without_recheck(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        called = []
        ad.handle_lead = lambda: called.append(1) or True
        ad.shot_items = lambda settle=True: []
        ad._xml_nodes = lambda: []
        self.assertTrue(ad.do_form(None))
        self.assertEqual(called, [1], "进表后直接填，不再抓帧重判")


class LeadFillGuardTest(unittest.TestCase):
    """填写模块入口安全闸门：不是表单页就零点击退出，并返回结构化原因。"""

    def test_guard_bails_without_any_tap(self):
        import ad_flow.actions as actions
        import ad_flow.collect as collect
        import ad_flow.pops as pops

        ad = H.load_main()
        al = ad._ad_lead
        items = [H.Item("全部分类", (100, 200)), H.Item("综合", (200, 200)),
                 H.Item("免费预约", (207, 760))]
        taps, gate_calls = [], []

        patchers = [
            mock.patch.object(collect, "shot_items", lambda *a, **k: list(items)),
            mock.patch.object(collect, "nodes", lambda *a, **k: []),
            mock.patch.object(pops, "dismiss", lambda *a, **k: False),
            mock.patch.object(actions, "tap", lambda *a, **k: taps.append(a)),
            mock.patch.object(al, "is_lead_form",
                              lambda its, nds: gate_calls.append(1) or False),
        ]
        for p in patchers:
            p.start()
        try:
            r = al.handle_lead()
        finally:
            for p in reversed(patchers):
                p.stop()

        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "no_form")
        self.assertEqual(taps, [], "误判页一次都不许点")
        self.assertEqual(len(gate_calls), 1, "入口必须先过表单判定闸门")


class ResumePopupTest(unittest.TestCase):
    """「再看N秒可得X金币」挽留弹窗：点继续观看接回播放，绝不能点 × 关掉广告。"""

    def _main(self, items):
        ad = H.load_main()
        taps = []
        ad.quick = type("Q", (), {"tap2": staticmethod(lambda *a: taps.append(a))})
        ad.shot_items = lambda: list(items)
        ad.log = lambda *a, **k: None

        class _T:
            @staticmethod
            def sleep(*a):
                return None

            @staticmethod
            def time():
                return 0.0
        ad.time = _T()
        return ad, taps

    def test_resume_popup_clicks_continue(self):
        items = [H.Item("再看11秒可得1490金币", (207, 430)),
                 H.Item("继续观看", (207, 478)),
                 H.Item("换一个广告 >", (207, 540))]
        ad, taps = self._main(items)
        kind = ad.handle_popup(items, kinds=("resume",), verify=False)
        self.assertEqual(kind, "resume")
        self.assertTrue(taps, "必须点一下把播放接回来")
        x, y = taps[0]
        self.assertAlmostEqual(x, 207, delta=40)
        self.assertAlmostEqual(y, 478, delta=30, msg="应点「继续观看」而不是 × / 换一个广告")

    def test_watch_promo_not_stolen_by_resume(self):
        """「再看1个」浮层没有继续观看，不能被 resume 规则抢走。"""
        items = [H.Item("再看1个视频得更多金币", (207, 430)),
                 H.Item("领取奖励", (207, 520))]
        ad, _ = self._main(items)
        self.assertIsNone(ad.handle_popup(items, kinds=("resume",), verify=False))


class SettleFrameTest(unittest.TestCase):
    """shot_items 出口的弹窗清理：命中点一次、重抓干净帧；点不动就停手。"""

    def _ad(self, frames):
        ad = H.load_main()
        taps = []
        ad.quick = type("Q", (), {"tap2": staticmethod(lambda *a: taps.append(a))})
        ad.shot_items = lambda settle=True: frames.pop(0) if frames else []
        ad.log = lambda *a, **k: None
        ad.time = type("T", (), {"sleep": staticmethod(lambda *a: None),
                                 "time": staticmethod(lambda: 0.0)})
        ad._POPUP_STUCK.update({"kind": None, "n": 0})
        return ad, taps

    def test_popup_clicked_then_refetch(self):
        popup = [H.Item("再看11秒可得1490金币", (207, 430)),
                 H.Item("继续观看", (207, 478))]
        clean = [H.Item("18s后可领取758金币", (116, 79))]
        ad, taps = self._ad([clean])
        out = ad._settle_frame(popup)
        self.assertEqual(len(taps), 1, "命中弹窗只点一次")
        self.assertAlmostEqual(taps[0][1], 478, delta=30)
        self.assertEqual(out, clean, "点完要换成重抓的干净帧")

    def test_stuck_popup_stops_clicking(self):
        popup = [H.Item("继续观看", (207, 478))]
        ad, taps = self._ad([list(popup) for _ in range(6)])
        for _ in range(5):
            ad._settle_frame(list(popup))
        self.assertLessEqual(len(taps), 3, "同一弹窗连点 3 次还在就停手")


if __name__ == "__main__":
    unittest.main()


class HardRecoverTest(unittest.TestCase):
    """超时终极大兜底：必须清后台重拉，且跑完还原 CLEAN_START。"""

    def test_forces_clean_start_and_restores(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        ad.CLEAN_START = False
        seen = {}

        def fake_prepare():
            seen["clean"] = ad.CLEAN_START
            return True

        ad.prepare = fake_prepare
        self.assertTrue(ad.hard_recover("单条广告跑满预算"))
        self.assertTrue(seen["clean"], "--clean-start off 也必须清后台")
        self.assertFalse(ad.CLEAN_START, "恢复后要还原调用方设置")

    def test_returns_false_when_launch_raises(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None

        def boom():
            raise RuntimeError("wda down")

        ad.prepare = boom
        self.assertFalse(ad.hard_recover("test"))
