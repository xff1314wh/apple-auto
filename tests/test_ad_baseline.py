# -*- coding: utf-8 -*-
"""判定层回归基线：4 张真实截图的行为必须与拆分前完全一致。

快照来源：tools/dump_fixtures.py 在重构前的生产代码上生成。
这里断言的是"行为不变"，不是"行为正确"——正确性由真机与 patch 历史保证。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H


class BaselineTest(unittest.TestCase):
    """每页的 classify 类型与 identify 能力集都要与快照逐字段相等。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_main()
        cls.pages = H.load_pages()

    def _check(self, name):
        p = self.pages[name]
        self.assertEqual(self.ad.classify(p["items"], []), p["expect_type"],
                         "%s: classify 结果变了" % name)
        self.assertEqual(self.ad.identify({"items": p["items"], "nodes": []}),
                         p["expect_caps"], "%s: identify 能力集变了" % name)

    def test_main_reexports_ad_page_functions(self):
        """主流程的 classify/identify 必须是判定层同一个函数对象（接线没接歪）。"""
        import ad_page
        self.assertIs(self.ad.classify, ad_page.classify)
        self.assertIs(self.ad.identify, ad_page.identify)

    def test_groupon_is_goods(self):
        self._check("groupon")

    def test_chat_is_consult(self):
        self._check("chat")

    def test_location_popup_page(self):
        self._check("location")

    def test_landing_is_lead(self):
        self._check("landing")

    def test_player_with_service_copy_keeps_video(self):
        """播放页底部挂「客服在线为您服务」不能把 video 掐成 False。

        真机第 5/6 步日志是 video=0 consult=1 却停在播放页，导致每步空回链，
        3 次判定「同一页面连续没变化」收工。
        """
        items = [H.Item("5s后可领取327金币", (110, 100)),
                 H.Item("奶茶外卖", (250, 120)),
                 H.Item("客服在线为您服务", (207, 620))]
        caps = self.ad.identify({"items": items, "nodes": []})
        self.assertTrue(caps["video"], "有倒计时胶囊就是播放页")
        # 这行文案是广告组件的说明文字，不是按钮：判成 consult 会去点它白耗一步
        self.assertFalse(caps["consult"])
        # 播放页底部的「免费预约」是快手广告组件自带的预约挂件，点了只会把 H5
        # 拉起来再退回去。用户口径：播放页只等倒计时，换条只有两个出口，
        # 所以播放页（video 成立）上一律不判咨询，留给真 H5 落地页。
        items2 = items + [H.Item("免费预约", (330, 800))]
        self.assertFalse(self.ad.identify({"items": items2, "nodes": []})["consult"])
        # 明确的客服按钮在播放页上仍算咨询入口
        items3 = items + [H.Item("在线咨询", (330, 800))]
        self.assertTrue(self.ad.identify({"items": items3, "nodes": []})["consult"])

    def test_meituan_lead_has_consult(self):
        """表单和咨询同页时，咨询能力必须成立（否则整条广告只能填表）。"""
        p = self.pages["meituan_lead"]
        self.assertTrue(self.ad.identify({"items": p["items"], "nodes": []})["consult"])


class PureFuncTest(unittest.TestCase):
    """不依赖截图的纯函数，固定几条边界。"""

    @classmethod
    def setUpClass(cls):
        import ad_page
        cls.ad = ad_page
        cls.ad.configure(nodes_fn=None, zone_fn=None)

    def test_capsule_pending(self):
        self.assertTrue(self.ad._capsule_pending("20s后可领取765金币"))
        self.assertTrue(self.ad._capsule_pending("16s后领取观看福利"))
        self.assertFalse(self.ad._capsule_pending("已成功领取1073金币"))
        # 空串不含「成功领取」，按"还在倒计时"处理（调用方另有 _is_capsule_text 先筛）
        self.assertTrue(self.ad._capsule_pending(""))

    def test_is_capsule_text(self):
        self.assertTrue(self.ad._is_capsule_text("17s后可领取1875金币"))
        self.assertTrue(self.ad._is_capsule_text("5s后可领取福利"))
        self.assertTrue(self.ad._is_capsule_text("已成功领取福利"))
        self.assertFalse(self.ad._is_capsule_text("视频 12s"))
        self.assertFalse(self.ad._is_capsule_text(""))

    def test_hit_skip_titles(self):
        items = [H.Item("立即预约-免费咨询", (200, 200)),
                 H.Item("咨询", (380, 800))]
        self.assertIs(self.ad.hit(items, ["立即预约"]), items[0])
        self.assertIs(self.ad.hit(items, ["立即预约", "咨询"], skip_titles=True), items[1])

    def test_source_hit(self):
        nodes = [{"type": "XCUIElementTypeButton", "name": "立即抢购",
                  "value": "", "placeholder": ""}]
        self.assertIsNotNone(self.ad._source_hit(nodes, ["立即抢购"]))
        self.assertIsNone(self.ad._source_hit([], ["立即抢购"]))
        self.assertIsNone(self.ad._source_hit(nodes, ["立即支付"]))

    def test_lead_form_needs_textfield(self):
        nodes = [{"type": "XCUIElementTypeStaticText", "name": "请输入手机号",
                  "value": "", "placeholder": ""}]
        self.assertFalse(self.ad._is_lead_form(nodes, []))
        nodes.append({"type": "XCUIElementTypeTextField", "name": "手机号",
                      "value": "", "placeholder": "请输入手机号"})
        self.assertTrue(self.ad._is_lead_form(nodes, []))

    def test_locate_welfare(self):
        items = [H.Item("看广告得金币", (120, 300)),
                 H.Item("领福利", (360, 302)),
                 H.Item("去观看", (360, 500))]
        self.assertEqual(self.ad.locate_welfare(items), (360, 302))
        self.assertIsNone(self.ad.locate_welfare([H.Item("任务中心", (200, 60))]))


class VocabSingleSourceTest(unittest.TestCase):
    """词表只能有一份定义，且主模块仍能按原名取到（动作层/注入依赖靠 globals）。"""

    @classmethod
    def setUpClass(cls):
        import ad_vocab
        cls.vocab = ad_vocab
        cls.ad = H.load_main()

    def test_main_has_no_duplicate_vocab(self):
        import ast
        with open(H.MAIN, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        defined = {t.id for n in tree.body if isinstance(n, ast.Assign)
                   for t in n.targets if isinstance(t, ast.Name)}
        overlap = defined & {k for k in self.vocab.__dict__ if k.isupper() or k.startswith("_")}
        self.assertFalse(overlap, "词表出现双份定义：%s" % sorted(overlap))

    def test_vocab_values(self):
        self.assertIn("立即抢购", self.vocab.GOODS_WORDS)
        self.assertIn("客服在线为您服务", self.vocab._CHAT_WORDS)
        self.assertIn("咨询", self.vocab.CONSULT_ONLY)
        self.assertTrue(self.vocab._CAPSULE_COUNT_RE.search("17s后可领取765金币"))

    def test_names_visible_in_main_globals(self):
        for name in ("GOODS_WORDS", "_CHAT_WORDS", "SUBMIT_WORDS", "PAY_WORDS",
                     "CONSULT_ONLY", "ROW_TOL", "_CAPSULE_COUNT_RE", "_WELFARE_BTNS"):
            self.assertTrue(hasattr(self.ad, name), "主模块取不到 %s" % name)



class ConversionPriorityTest(unittest.TestCase):
    """转化分支的顺序是策略，必须被测试钉住：consult 先于 form。"""

    def test_landing_tries_consult_before_scroll(self):
        import inspect
        import ad_flow.pages.landing as landing
        body = inspect.getsource(landing.act)
        self.assertIn("open_consult", body)
        self.assertLess(body.index("open_consult"), body.index("swipe"),
                        "落地页必须先试咨询，再下滑找表单")

    def test_chat_page_wins_over_form_in_registry(self):
        import ad_flow.registry as registry
        self.assertLess(registry.ORDER.index("chat"), registry.ORDER.index("form"),
                        "同一帧既是会话又是表单时，先做咨询")


class BrowseInPlaceTest(unittest.TestCase):
    """goods 页拟人浏览：只滑不点；整段动作有硬时间上限。"""

    def _fake(self, ad, per_swipe=0.28, fail_on_tap=True):
        calls = []
        clock = {"t": 0.0}

        class FakeQuick:
            @staticmethod
            def swipe2(x1, y1, x2, y2, dur):
                calls.append((x1, y1, x2, y2, dur))
                clock["t"] += per_swipe

            @staticmethod
            def tap2(*a, **k):
                if fail_on_tap:
                    raise AssertionError("拟人浏览不许点击")

        class FakeTime:
            @staticmethod
            def time():
                return clock["t"]

            @staticmethod
            def sleep(s):
                clock["t"] += s

        ad.quick = FakeQuick
        ad.time = FakeTime
        return calls, clock

    def test_swipes_alternate_without_taps(self):
        ad = H.load_main()
        calls, _ = self._fake(ad)
        ad.browse_in_place(swipes=2, quiet=True, pause=0)

        self.assertEqual(len(calls), 4, "2 轮 = 上滑 + 回滑各 2 次")
        self.assertGreater(calls[0][1], calls[0][3], "第一下必须是上滑")
        self.assertLess(calls[1][1], calls[1][3], "第二下要回滑一点")
        for c in calls:
            self.assertLessEqual(abs(c[0] - c[2]), 6, "竖直为主，只允许极小的横向抖动")

    def test_swipe_params_are_randomized(self):
        ad = H.load_main()
        calls, _ = self._fake(ad, per_swipe=0.0)
        for _ in range(6):
            ad.browse_in_place(swipes=1, quiet=True, pause=0)
        durs = {c[4] for c in calls}
        ys = {c[1] for c in calls}
        self.assertGreater(len(durs), 1, "滑动时长要随机")
        self.assertGreater(len(ys), 1, "起滑点要随机")

    def test_default_budget_is_5s(self):
        import inspect
        ad = H.load_main()
        sig = inspect.signature(ad.browse_in_place)
        self.assertEqual(sig.parameters["max_seconds"].default, 5.0)
        self.assertEqual(sig.parameters["pause"].default, 0.0,
                         "默认不等待，别拖慢填表路径")

    def test_budget_stops_actions(self):
        ad = H.load_main()
        calls, clock = self._fake(ad, per_swipe=0.28)
        ad.browse_in_place(swipes=5, quiet=True, pause=0.3, max_seconds=1.0)
        # 一次滑动可能越过上限，但最多再多做一下就会停
        self.assertLessEqual(len(calls), 2, "超预算后不许继续滑")
        self.assertLessEqual(clock["t"], 1.0 + 0.3 + 1e-6)

    def test_zero_budget_does_nothing(self):
        ad = H.load_main()
        calls, _ = self._fake(ad)
        ad.browse_in_place(swipes=2, quiet=True, pause=0.3, max_seconds=0.0)
        self.assertEqual(calls, [])


class ConsultPoolTest(unittest.TestCase):
    """咨询话术池：够多、不重、不连着发同一句、不带行业词。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_main()

    def test_pool_size_and_uniqueness(self):
        pool = self.ad.CONSULT_TEXTS
        self.assertGreaterEqual(len(pool), 30)
        self.assertEqual(len(pool), len(set(pool)), "话术不能有重复")
        for t in pool:
            self.assertTrue(5 <= len(t) <= 18, t)

    def test_pick_never_repeats_consecutively(self):
        picks = [self.ad.pick_consult_text() for _ in range(90)]
        for a, b in zip(picks, picks[1:]):
            self.assertNotEqual(a, b, "不能连着发同一句")
        self.assertGreater(len(set(picks)), 25, "30 句池子应该都能轮到")

    def test_pool_has_no_industry_words(self):
        bad = ("课程", "老师", "楼盘", "车系", "学区", "一节课")
        for t in self.ad.CONSULT_TEXTS:
            self.assertFalse(any(w in t for w in bad), t)


class NextAdTest(unittest.TestCase):
    """next_ad 必须明确回答"到底换没换条"，供 exit_round 判断出口是否成立。"""

    def _stub(self, ad, items_seq, taps):
        ad.quick = type("Q", (), {"tap2": staticmethod(lambda *a: taps.append(a))})
        ad.time = type("T", (), {"sleep": staticmethod(lambda s: None),
                                 "time": staticmethod(lambda: 0.0)})
        seq = list(items_seq)
        ad.shot_items = lambda: seq.pop(0) if seq else []
        ad.log = lambda *a, **k: None
        # 换条后的"到底有没有进下一条"单独测，这里默认放行
        ad._on_next_ad = lambda *a, **k: True

    def test_returns_false_without_capsule(self):
        ad = H.load_main()
        self._stub(ad, [[H.Item("任务中心", (200, 60))]], [])
        ad.close_ad = lambda *a, **k: False      # 退不回播放页也没有胶囊 → 换条失败
        self.assertIs(ad.next_ad(), False, "没有胶囊必须明确返回 False")

    def test_returns_true_after_capsule_tap(self):
        ad = H.load_main()
        self._stub(ad, [[H.Item("已成功领取1073金币", (151, 78))],
                        [H.Item("领取奖励", (208, 515))]], [])
        self.assertIs(ad.next_ad(), True)

    def test_false_when_next_ad_not_verified(self):
        """点了胶囊但没等到新倒计时胶囊 → 必须返回 False，不能假定换条成功。"""
        ad = H.load_main()
        self._stub(ad, [[H.Item("已成功领取1073金币", (151, 78))],
                        [H.Item("领取奖励", (208, 515))]], [])
        ad._on_next_ad = lambda *a, **k: False
        self.assertIs(ad.next_ad(), False)


class ExitRoundTest(unittest.TestCase):
    """一轮的唯一出口：播放页换条 / 任务中心进广告 / 都不成立就交回主循环。"""

    def _ad(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        ad.close_ad = lambda *a, **k: True
        self.calls = []
        return ad

    def test_player_path_waits_then_next(self):
        ad = self._ad()
        ad.shot_items = lambda: [H.Item("12s后可领取1780金币", (200, 78))]
        ad._is_center = lambda *a, **k: False
        ad.wait_countdown = lambda *a, **k: self.calls.append("wait") or True
        ad.next_ad = lambda *a, **k: self.calls.append("next") or True
        self.assertTrue(ad.exit_round())
        self.assertEqual(self.calls, ["wait", "next"])

    def test_center_path_enters_ad(self):
        ad = self._ad()
        ad.shot_items = lambda: [H.Item("任务中心", (200, 60))]
        ad._is_center = lambda *a, **k: True
        ad.handle_center = lambda *a, **k: self.calls.append("center") or True
        ad.wait_countdown = lambda *a, **k: self.calls.append("wait") or True
        ad.next_ad = lambda *a, **k: self.calls.append("next") or True
        ad._on_next_ad = lambda *a, **k: True     # 点完「观看广告」已进播放页
        self.assertTrue(ad.exit_round())
        self.assertEqual(self.calls, ["center"])

    def test_center_tapped_but_no_ad_shows_is_failure(self):
        """点了「观看广告」但没进播放页 → 换条不算成功，交回主循环兜底。"""
        ad = self._ad()
        ad.shot_items = lambda: [H.Item("任务中心", (200, 60))]
        ad._is_center = lambda *a, **k: True
        ad.handle_center = lambda *a, **k: True
        ad._on_next_ad = lambda *a, **k: False
        self.assertFalse(ad.exit_round())

    def test_center_failure_is_fatal(self):
        ad = self._ad()
        ad.shot_items = lambda: [H.Item("任务中心", (200, 60))]
        ad._is_center = lambda *a, **k: True
        ad.handle_center = lambda *a, **k: False
        self.assertFalse(ad.exit_round(), "弹窗关不掉时必须交回主循环收尾")

    def test_exit_round_never_taps_by_itself(self):
        """换条只能通过 next_ad / handle_center，出口本身不许直接点屏（购物页风险）。"""
        ad = self._ad()
        ad.quick = type("Q", (), {"tap2": staticmethod(
            lambda *a: (_ for _ in ()).throw(AssertionError("exit_round 不许直接点")))})
        ad.shot_items = lambda: [H.Item("12s后可领取1780金币", (200, 78))]
        ad._is_center = lambda *a, **k: False
        ad.wait_countdown = lambda *a, **k: True
        ad.next_ad = lambda *a, **k: True
        self.assertTrue(ad.exit_round())

    def test_close_failure_is_fatal(self):
        ad = self._ad()
        ad.close_ad = lambda *a, **k: False
        ad.next_ad = lambda *a, **k: self.calls.append("next") or True
        self.assertFalse(ad.exit_round())
        self.assertNotIn("next", self.calls)


class RunAdStatusTest(unittest.TestCase):
    """engine.run_ad 必须用返回值说清楚：看完 / 超预算 / 卡死。"""

    def _run(self, pages, budget=240):
        from unittest import mock
        import ad_flow.actions as actions
        import ad_flow.collect as collect
        import ad_flow.engine as engine
        import ad_flow.pops as pops
        import ad_flow.recover as recover
        import ad_flow.registry as registry

        seq = list(pages)

        def fake_match(frame, ad):
            return seq.pop(0) if len(seq) > 1 else seq[0]

        frame = {"items": [H.Item("测试占位", (200, 300))], "nodes": [], "ocr": "", "src": "",
                 "bundle": "com.kuaishou.nebula", "platform": "ks"}
        with mock.patch.object(registry, "match", fake_match), \
                mock.patch.object(collect, "frame", lambda *a, **k: dict(frame)), \
                mock.patch.object(recover, "recover", lambda *a, **k: True), \
                mock.patch.object(pops, "dismiss", lambda *a, **k: False), \
                mock.patch.object(actions, "guard", lambda *a, **k: True), \
                mock.patch.object(actions, "sleep", lambda *a, **k: None), \
                mock.patch.object(collect, "shot_items", lambda *a, **k: []):
            return engine.run_ad("com.kuaishou.nebula", 1, budget=budget)

    def test_timeout_when_budget_spent(self):
        r = self._run([_FakePage("player", "next")], budget=0)
        self.assertEqual(r["reason"], "budget")

    def test_player_done_finishes_round(self):
        r = self._run([_FakePage("player", "done")])
        self.assertTrue(r["ok"])
        self.assertEqual(r["reason"], "finished")

    def test_unknown_repeated_gives_up(self):
        r = self._run([_FakePage("unknown", "fail")])
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "unknown_stuck")


class _FakePage(object):
    def __init__(self, name, result):
        self.NAME = name
        self._result = result

    def match(self, frame, ad):
        return True

    def act(self, frame, ad):
        return self._result


if __name__ == "__main__":
    unittest.main()


class ChatPageTest(unittest.TestCase):
    """美团商家会话页（真机截图实测坐标）：顶部挂「已成功领取」残留胶囊。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_main()

    def _items(self):
        return [H.Item("已成功领取189金币", (113, 79)),
                H.Item("美团精选商家", (142, 164)),
                H.Item("点击链接查看详情", (213, 344)),
                H.Item("查看详情", (140, 786)),
                H.Item("联系方式", (218, 786)),
                H.Item("输入消息", (96, 834))]

    def test_chat_page_is_consult_not_list(self):
        caps = self.ad.identify({"items": self._items(), "nodes": []})
        self.assertTrue(caps["consult"], "有输入框就是会话页")
        self.assertFalse(caps["video"], "「已成功领取」是上一条残留，不能当播放页等倒计时")
        self.assertFalse(caps["list"], "底部「查看详情」是快捷回复，不能判列表页")

    def test_residual_free_booking_is_not_landing(self):
        """残留胶囊 + 「免费预约」：这是快手广告组件的预约挂件，就是播放页结算态。

        以前把它当 H5 证据，close_ad 会在播放页上一路后退（H5 关闭 → 左上箭头 →
        右滑 → 胶囊 ×），最后退到任务中心，白丢一条广告（真机实测 19:17）。
        """
        items = [H.Item("已成功领取189金币", (113, 79)),
                 H.Item("免费预约", (207, 862))]
        self.assertFalse(self.ad._residual_landing(items))

    def test_residual_goods_page_is_landing(self):
        """团购列表：残留胶囊 + 一排「预约」+ 价格 → 真 H5，必须退出去。"""
        items = [H.Item("已成功领取301金币", (114, 78)),
                 H.Item("美团商户倾情推荐", (208, 158)),
                 H.Item("￥69.9 ￥160", (211, 722)),
                 H.Item("预约", (344, 735)),
                 H.Item("￥8.9 ￥1580", (209, 836))]
        self.assertTrue(self.ad._residual_landing(items))

    def test_residual_strong_consult_is_landing(self):
        """残留胶囊 + 「在线咨询」：明确的客服按钮只在 H5 上，算落地页。"""
        items = [H.Item("已成功领取189金币", (113, 79)),
                 H.Item("在线咨询", (207, 760))]
        self.assertTrue(self.ad._residual_landing(items))

    def test_counting_capsule_is_player(self):
        items = [H.Item("19s后可领取177金币", (113, 79)),
                 H.Item("免费预约", (207, 760))]
        self.assertFalse(self.ad._residual_landing(items), "还在倒计时就是播放页")

    def test_settled_ad_page_without_cta_is_player(self):
        items = [H.Item("已成功领取189金币", (113, 79)),
                 H.Item("领取奖励", (208, 515))]
        self.assertFalse(self.ad._residual_landing(items), "没有转化按钮就是结算态广告页")
