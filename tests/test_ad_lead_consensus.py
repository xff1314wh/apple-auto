# -*- coding: utf-8 -*-
"""表单判定共识 + 弹窗规则 + 填表闸门。

这三块是"误判一次就白跑一条广告"的地方，所以单独钉住：
    1. 提交词族和咨询裸入口必须分开（落地页 CTA 不能被当提交）
    2. 弹窗按规则表处置：挽留层点「继续观看」，绝不点 × 把广告关掉
    3. 不是表单页时，handle_lead 一次都不许点
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H                                   # noqa: E402


class VocabSplitTest(unittest.TestCase):
    """提交词族与咨询裸入口必须分开，避免落地页 CTA 被当成表单提交。"""

    def test_submit_excludes_consult_cta(self):
        import ad_vocab as V
        for w in ("免费预约", "立即预约", "免费咨询", "咨询", "了解详情"):
            self.assertNotIn(w, V.FORM_SUBMIT_WORDS)

    def test_field_labels_and_filter_words(self):
        import ad_vocab as V
        self.assertIn("手机号", V.FORM_FIELD_LABELS)
        self.assertIn("全部分类", V.LIST_FILTER_WORDS)

    def test_agreement_words_present(self):
        import ad_vocab as V
        self.assertIn("隐私协议", V.AGREEMENT_WORDS)
        self.assertIn("已阅读并同意", V.AGREEMENT_WORDS)


class NodeParseTest(unittest.TestCase):
    """source 隐藏层（visible=false）节点不得进入结构统计。"""

    def test_invisible_node_dropped(self):
        from ad_flow import collect
        xml = ('<XCUIElementTypeTextField type="XCUIElementTypeTextField" '
               'name="搜索" visible="false" x="0" y="0" width="100" height="30"/>')
        self.assertEqual(collect.parse_nodes(xml), [], "隐藏层节点必须被过滤")

    def test_visible_node_kept(self):
        from ad_flow import collect
        xml = ('<XCUIElementTypeTextField type="XCUIElementTypeTextField" '
               'name="手机号" visible="true" x="22" y="500" width="371" height="54"/>')
        nodes = collect.parse_nodes(xml)
        self.assertEqual(len(nodes), 1)
        self.assertTrue(nodes[0]["visible"])


class LeadVerdictTest(unittest.TestCase):
    """表单判定：真表单要认出来，商户卡片/列表页不能误判。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_page()

    def test_two_textfields_is_form(self):
        items = [H.Item("请填写您的手机号", (200, 500))]
        nodes = [{"type": "XCUIElementTypeTextField", "name": "手机号", "value": "",
                  "placeholder": "手机号", "visible": True, "center": (207, 500),
                  "x": 57.0, "y": 480.0, "w": 300.0, "h": 40.0},
                 {"type": "XCUIElementTypeTextField", "name": "姓名", "value": "",
                  "placeholder": "姓名", "visible": True, "center": (207, 560),
                  "x": 57.0, "y": 540.0, "w": 300.0, "h": 40.0}]
        self.assertTrue(self.ad.is_lead_form(items, nodes))

    def test_merchant_noise_rows_not_form(self):
        items = [H.Item("★4.4", (60, 500)), H.Item("11.7km", (200, 500)),
                 H.Item("￥1", (330, 500)), H.Item("龙格亲子游泳", (150, 300))]
        self.assertFalse(self.ad.is_lead_form(items, []))

    def test_cta_alone_is_not_form(self):
        """只有「获取1v1定制方案」一个按钮，没有输入框，不算表单页。"""
        box = [[27.0, 745.0], [387.0, 745.0], [387.0, 775.0], [27.0, 775.0]]
        items = [H.Item("获取1v1定制方案", (207, 760), box=box)]
        self.assertFalse(self.ad.is_lead_form(items, []))


class LeadFillGateTest(unittest.TestCase):
    """闸门：不是表单页就零点击退出，并返回结构化原因。"""

    def test_guard_bails_without_any_tap(self):
        import ad_flow.actions as actions
        import ad_flow.collect as collect
        import ad_flow.pops as pops
        import ad_lead

        items = [H.Item("全部分类", (100, 200)), H.Item("综合", (200, 200)),
                 H.Item("免费预约", (207, 760))]
        taps, gate_calls = [], []

        patchers = [
            mock.patch.object(collect, "shot_items", lambda *a, **k: list(items)),
            mock.patch.object(collect, "nodes", lambda *a, **k: []),
            mock.patch.object(pops, "dismiss", lambda *a, **k: None),
            mock.patch.object(actions, "tap", lambda *a, **k: taps.append(a)),
            mock.patch.object(ad_lead, "is_lead_form",
                              lambda its, nds: gate_calls.append(1) or False),
        ]
        for p in patchers:
            p.start()
        try:
            r = ad_lead.handle_lead()
        finally:
            for p in reversed(patchers):
                p.stop()

        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "no_form")
        self.assertEqual(taps, [], "误判页一次都不许点")
        self.assertEqual(len(gate_calls), 1, "入口必须先过表单判定闸门")


class PopupRuleTest(unittest.TestCase):
    """弹窗规则：挽留层点「继续观看」接回播放，绝不点 × 关掉广告。"""

    def _dismiss(self, items, nodes=None):
        import ad_flow.actions as actions
        import ad_flow.pops as pops
        taps = []
        with mock.patch.object(actions, "tap", lambda *a, **k: taps.append(a)), \
                mock.patch.object(actions, "sleep", lambda *a, **k: None):
            kind = pops.dismiss(items, nodes or [])
        return kind, taps

    def test_resume_popup_clicks_continue(self):
        items = [H.Item("再看11秒可得1490金币", (207, 430)),
                 H.Item("继续观看", (207, 478)),
                 H.Item("换一个广告 >", (207, 540))]
        kind, taps = self._dismiss(items)
        self.assertEqual(kind, "resume")
        self.assertTrue(taps, "必须点一下把播放接回来")
        x, y = taps[0]
        self.assertAlmostEqual(x, 207, delta=40)
        self.assertAlmostEqual(y, 478, delta=30, msg="应点「继续观看」而不是 × / 换一个广告")

    def test_watch_promo_not_stolen_by_resume(self):
        """「再看1个视频得更多金币」不是挽留层：它归 next_ad，点主按钮。

        点右侧 × 会直接掉回任务中心，广告链就断在这里（旧实现踩过）。
        """
        import ad_flow.pops as pops
        items = [H.Item("再看1个视频得更多金币", (207, 430)),
                 H.Item("领取奖励", (207, 520))]
        got = pops.detect(items, [])
        self.assertIsNotNone(got, "下一条广告浮层必须被认出来并点掉")
        self.assertEqual(got["kind"], "next_ad")
        self.assertEqual(got["label"], "领取奖励", "必须点主按钮，不是 ×")
        self.assertEqual((got["x"], got["y"]), (207, 520))

    def test_live_coupon_popup_closes_by_x(self):
        """直播间「主播新人券」红包层：认成 live_promo，点浮层底部的 ×。

        这层写着「领取后自动关注」+ 一颗「领」+ 一行「领取奖励」。
        它既不能当 next_ad（点了会开到主播资料卡 / 直接关注），
        也不能不管（模态层压着整条直播，不关点不动任何东西）。
        × 在浮层最后一行「领取后自动关注」(y=563) 正下方 40pt。
        """
        import ad_flow.pops as pops
        items = [H.Item("主播新人券", (155, 291)),
                 H.Item("14", (140, 366)),
                 H.Item("领取后自动关注", (209, 563)),
                 H.Item("领取奖励", (207, 513)),
                 H.Item("进店", (350, 644))]
        got = pops.detect(items, [])
        self.assertIsNotNone(got, "红包浮层必须被认出来并关掉")
        self.assertEqual(got["kind"], "live_promo")
        self.assertEqual((got["x"], got["y"]), (209, 603), "× 在锚点下方，不是点「领取奖励」")
        self.assertNotEqual(got["y"], 513, "绝不能点「领取奖励」")

    def test_bare_reward_without_coupon_layer_is_nothing(self):
        """只有「领取奖励」一个词、没有红包层证据时，什么都不该做。"""
        import ad_flow.pops as pops
        items = [H.Item("领取奖励", (207, 513))]
        self.assertIsNone(pops.detect(items, []))

    def test_empty_landing_refresh(self):
        """落地页空状态：整页只有一颗「刷新」，认成 refresh 点它。

        刷新后刷出内容就不该再命中；刷不出来由引擎侧拉黑，只点一次。
        """
        import ad_flow.pops as pops
        items = [H.Item("抱歉，未能匹配到合适的课程", (207, 529)),
                 H.Item("您可以点击刷新重试，或浏览其他热门好课", (208, 551)),
                 H.Item("刷新", (207, 603))]
        got = pops.detect(items, [])
        self.assertIsNotNone(got)
        self.assertEqual(got["kind"], "refresh")
        self.assertEqual((got["x"], got["y"]), (207, 603))
        self.assertIsNone(pops.detect(items, [], skip=("refresh",)))

    def test_activity_task_row_is_not_popup(self):
        """任务中心的日常任务名「投币瓜分百亿金币」不算活动浮层。

        它在列表底部 y≈760，而活动浮层是居中弹的、标题在上半屏。只按文字判，
        任务中心每帧都被当成浮层去点 (374,185)，真机上连点 4 次、起点重判
        全被它吃掉。
        """
        import ad_flow.pops as pops
        items = [H.Item("我的金币(0点自动兑)", (80, 113)),
                 H.Item("看广告得金币最高4500000", (177, 472)),
                 H.Item("投币瓜分百亿金币", (129, 759)),
                 H.Item("去瓜分", (362, 770))]
        self.assertIsNone(pops.detect(items, []))

    def test_activity_popup_in_upper_half_detected(self):
        """同一个词出现在上半屏就是真浮层，照旧点右上角那颗 ×。"""
        import ad_flow.pops as pops
        items = [H.Item("瓜分百亿金币", (207, 300)),
                 H.Item("立即参与", (207, 470))]
        got = pops.detect(items, [])
        self.assertIsNotNone(got)
        self.assertEqual(got["kind"], "activity")
        self.assertEqual((got["x"], got["y"]), (374, 185))

    def test_recover_skips_next_ad(self):
        """退页面时不许接新广告，否则一路越退越深。"""
        import ad_flow.pops as pops
        items = [H.Item("再看1个视频得更多金币", (207, 430)),
                 H.Item("领取奖励", (207, 520))]
        self.assertIsNotNone(pops.detect(items, []))
        self.assertIsNone(pops.detect(items, [], skip=("next_ad",)))

    def test_location_popup_picks_allow(self):
        """系统定位弹窗必须点「允许」；「不允许」里也含「允许」，不能被误选。"""
        items = [H.Item("想使用你当前的位置？", (207, 380)),
                 H.Item("不允许", (110, 508)),
                 H.Item("允许", (300, 508))]
        kind, taps = self._dismiss(items)
        # sys_alert（按双按钮结构认）排在 location（按文案认）前面，两条都是点「允许」，
        # 认哪条都算对。文案那条被 OCR 拆行搞死过，结构那条才是现在的主路径
        self.assertIn(kind, ("location", "sys_alert"))
        self.assertGreaterEqual(taps[0][0], 200, "要选最右的「允许」")


if __name__ == "__main__":
    unittest.main()
