# -*- coding: utf-8 -*-
"""判定层与页面插件回归：图片夹具 + 每个页面的行为边界。全部不依赖真机。

对应关系（重构后）：
    页面判定   ad_page.classify / identify
    表单判定   ad_page.is_lead_form
    咨询话术   ad_flow.common.CONSULT_TEXTS / pick_text
    页面行为   ad_flow.pages.*（goods / center / player）
    页面优先级 ad_flow.registry.ORDER
    入口映射   广告咨询.run_ad（engine 结果 → done/timeout）
"""
import ast
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H                                   # noqa: E402
import ad_page                                        # noqa: E402
from ad_flow import registry                          # noqa: E402


class PageFixtureTest(unittest.TestCase):
    """5 张真机截图的 OCR 结果，判成的页面类型必须和夹具一致。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_page()
        cls.pages = H.load_pages()

    def test_classify_matches_fixture(self):
        for name, p in self.pages.items():
            self.assertEqual(self.ad.classify(p["items"], []), p["expect_type"], name)

    def test_identify_matches_fixture(self):
        for name, p in self.pages.items():
            caps = self.ad.identify({"items": p["items"], "nodes": []})
            self.assertEqual(caps, p["expect_caps"], name)


def _tf(name, center):
    """source 里的输入框节点（parse_nodes 的产物形状）。"""
    x, y = center
    return {"type": "XCUIElementTypeTextField", "name": name, "value": "",
            "placeholder": name, "visible": True, "center": center,
            "x": float(x - 150), "y": float(y - 20), "w": 300.0, "h": 40.0}


def _card(text, x, y):
    """商品卡：OCR 条目带四点 box，宽 100，行聚类才认得出它。"""
    return H.Item(text, (x, y), box=[[x - 50, y - 16], [x + 50, y - 16],
                                     [x + 50, y + 16], [x - 50, y + 16]])


class FormJudgeTest(unittest.TestCase):
    """表单判定：两个可编辑输入框就成立；商户卡片的评分/距离/价格不算。"""

    @classmethod
    def setUpClass(cls):
        cls.ad = H.load_page()

    def test_two_textfields_is_form(self):
        items = [H.Item("请填写您的手机号", (200, 500))]
        nodes = [_tf("手机号", (207, 500)), _tf("姓名", (207, 560))]
        self.assertTrue(self.ad.is_lead_form(items, nodes))

    def test_merchant_card_is_not_form(self):
        items = [H.Item("★4.4", (60, 500)), H.Item("11.7km", (200, 500)),
                 H.Item("￥1", (330, 500)), H.Item("龙格亲子游泳", (150, 300))]
        self.assertFalse(self.ad.is_lead_form(items, []))

    def test_box_width_takes_points(self):
        """真机 box 是四个点：判宽不能拿两点相减。"""
        box = [[27.0, 745.0], [387.0, 745.0], [387.0, 775.0], [27.0, 775.0]]
        self.assertEqual(self.ad._box_width(box), 360.0)


class WelfareTest(unittest.TestCase):
    def test_locate_welfare_picks_row_button(self):
        ad = H.load_page()
        items = [H.Item("看广告得金币", (120, 300)),
                 H.Item("领福利", (360, 302)),
                 H.Item("去观看", (360, 500))]
        self.assertEqual(ad.locate_welfare(items), (360, 302))
        self.assertIsNone(ad.locate_welfare([H.Item("任务中心", (200, 60))]))


class VocabSingleSourceTest(unittest.TestCase):
    """词表只能有一份：主文件里不许再出现任何词表常量。"""

    def test_main_defines_no_vocab(self):
        import ad_vocab
        with open(H.MAIN, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        defined = {t.id for n in tree.body if isinstance(n, ast.Assign)
                   for t in n.targets if isinstance(t, ast.Name)}
        vocab_names = {k for k in ad_vocab.__dict__ if k.isupper() or k.startswith("_")}
        overlap = defined & vocab_names
        self.assertFalse(overlap, "主文件里还留着词表：%s" % sorted(overlap))

    def test_vocab_values(self):
        import ad_vocab as V
        self.assertIn("立即抢购", V.GOODS_WORDS)
        self.assertIn("客服在线为您服务", V._CHAT_WORDS)
        self.assertIn("咨询", V.CONSULT_ONLY)
        self.assertTrue(V._CAPSULE_COUNT_RE.search("17s后可领取765金币"))


class ConsultPoolTest(unittest.TestCase):
    """咨询话术池：够多、不重、不连着发同一句、不带行业词。"""

    @classmethod
    def setUpClass(cls):
        from ad_flow import common
        cls.common = common

    def test_pool_size_and_uniqueness(self):
        pool = self.common.CONSULT_TEXTS
        self.assertGreaterEqual(len(pool), 30)
        self.assertEqual(len(pool), len(set(pool)), "话术不能有重复")
        for t in pool:
            self.assertTrue(5 <= len(t) <= 18, t)

    def test_pick_never_repeats_consecutively(self):
        picks = [self.common.pick_text() for _ in range(90)]
        for a, b in zip(picks, picks[1:]):
            self.assertNotEqual(a, b, "不能连着发同一句")
        self.assertGreater(len(set(picks)), 25, "30 句池子应该都能轮到")

    def test_pool_has_no_industry_words(self):
        bad = ("课程", "老师", "楼盘", "车系", "学区", "一节课")
        for t in self.common.CONSULT_TEXTS:
            self.assertFalse(any(w in t for w in bad), t)


class GoodsPageTest(unittest.TestCase):
    """商品页：滑一屏 + 看一个，不重复点同一栏，到上限就停。"""

    @classmethod
    def setUpClass(cls):
        import ad_flow.actions as actions
        import ad_flow.pages.goods as goods
        cls.actions = actions
        cls.goods = goods

    def _items(self):
        return [_card("纯棉短袖 39.9", 110, 300), _card("冰丝内裤 29.9", 300, 300),
                _card("帆布鞋 89", 110, 520), _card("渔夫帽 45", 300, 520),
                _card("运动袜 19", 110, 700), _card("腰带 59", 300, 700),
                ]

    def test_random_tap_returns_advanced(self):
        ad = {"goods_seen": set(), "goods_taps": 0}
        taps = []
        with mock.patch.object(self.actions, "tap", lambda *a, **k: taps.append(a)), \
                mock.patch.object(self.goods.time, "sleep", lambda *a: None):
            res = self.goods.act({"items": self._items(), "nodes": []}, ad)
        self.assertEqual(res, "advanced")
        self.assertEqual(ad["goods_taps"], 1)
        self.assertEqual(len(taps), 1, "一次只点一栏")

    def test_only_one_item_viewed(self):
        ad = {"goods_seen": set(), "goods_taps": 0}
        for _ in range(3):
            with mock.patch.object(self.actions, "tap", lambda *a, **k: True), \
                    mock.patch.object(self.goods.time, "sleep", lambda *a: None):
                self.goods.act({"items": self._items(), "nodes": []}, ad)
        self.assertEqual(ad["goods_taps"], 1, "只查看一个商品")
        self.assertEqual(len(ad["goods_seen"]), 1, "不重复点同一栏")

    def test_stops_at_max_taps(self):
        ad = {"goods_seen": set(), "goods_taps": self.goods.GOODS_TAPS_MAX}
        res = self.goods.act({"items": self._items(), "nodes": []}, ad)
        self.assertEqual(res, "next")


class CenterPageTest(unittest.TestCase):
    """任务中心：没任务必须置 no_task 让整轮收尾，而不是在这里空转。

    另外 locate_welfare 返回 (x, y) 坐标、hit 返回 OCR 条目，两种返回值不能混用——
    真机上混用第一轮就 AttributeError: 'tuple' object has no attribute 'center'。
    """

    def test_no_task_marks_round(self):
        import ad_flow.pages.center as center
        ad = {}
        items = [H.Item("任务中心", (200, 60)), H.Item("今日已领完", (200, 400))]
        with mock.patch.object(center.actions, "tap", lambda *a, **k: True):
            res = center.act({"items": items, "nodes": []}, ad)
        self.assertEqual(res, "done")
        self.assertTrue(ad["no_task"])

    def test_welfare_row_button_is_tapped_by_point(self):
        import ad_flow.pages.center as center
        ad = {}
        taps = []
        items = [H.Item("看广告得金币", (120, 300)), H.Item("领福利", (360, 302))]
        with mock.patch.object(center.actions, "tap",
                               lambda x, y: taps.append((x, y)) or True), \
                mock.patch.object(center.time, "sleep", lambda *a: None):
            res = center.act({"items": items, "nodes": []}, ad)
        self.assertEqual(res, "advanced")
        self.assertEqual(taps, [(360, 302)])

    def test_pick_word_taps_item_center(self):
        import ad_flow.pages.center as center
        ad = {}
        taps = []
        with mock.patch.object(center.actions, "tap",
                               lambda x, y: taps.append((x, y)) or True), \
                mock.patch.object(center.time, "sleep", lambda *a: None):
            res = center.act({"items": [H.Item("立即领取", (355, 610))], "nodes": []}, ad)
        self.assertEqual(res, "advanced")
        self.assertEqual(taps, [(355, 610)])


class PlayerPageTest(unittest.TestCase):
    """播放页：秒数只从胶囊读，读到就清 left_dirty，读不到按没走完处理。"""

    def test_clock_read_from_capsule(self):
        import ad_flow.pages.player as player
        ad = {"left": None, "left_dirty": True}
        items = [H.Item("18s后可领取758金币", (116, 79))]
        with mock.patch.object(player.time, "sleep", lambda *a: None), \
                mock.patch.object(player.collect, "nodes", lambda: []):
            res = player.act({"items": items, "nodes": []}, ad)
        self.assertEqual(res, "next")
        self.assertEqual(ad["left"], 18)
        self.assertFalse(ad["left_dirty"])

    def test_unreadable_clock_waits(self):
        import ad_flow.pages.player as player
        ad = {"left": None, "left_dirty": True}
        with mock.patch.object(player.time, "sleep", lambda *a: None), \
                mock.patch.object(player.collect, "nodes", lambda: []):
            res = player.act({"items": [H.Item("说点什么", (170, 640))], "nodes": []}, ad)
        self.assertEqual(res, "next")
        self.assertIsNone(ad["left"], "读不到秒数就等，不伪造 1 秒（伪造会提前点胶囊 ×）")
        self.assertTrue(ad["left_dirty"], "没读到就保持待重读，别把脏标记清掉")

    def test_fallback_waits_short_when_dirty(self):
        """刚回退/跳转回来 dirty=True：点过详情也先短等重判，不干等 15s。"""
        import ad_flow.pages.player as player
        ad = {"detail_clicked": True, "left": None, "left_dirty": True}
        slept = []
        with mock.patch.object(player.time, "sleep", lambda s: slept.append(s)), \
                mock.patch.object(player.collect, "nodes", lambda: []):
            res = player.act({"items": [H.Item("说点什么", (170, 640))], "nodes": []}, ad)
        self.assertEqual(res, "next")
        self.assertEqual(slept, [player.WAIT], "dirty=True 只短等，不走 15s 兜底")

    def test_fallback_after_clean_clock(self):
        """已在播放页读过一轮 dirty=False：点过详情后读不出秒数才 15s 兜底。"""
        import ad_flow.pages.player as player
        ad = {"detail_clicked": True, "left": None, "left_dirty": False}
        slept = []
        with mock.patch.object(player.time, "sleep", lambda s: slept.append(s)), \
                mock.patch.object(player.collect, "nodes", lambda: []):
            res = player.act({"items": [H.Item("说点什么", (170, 640))], "nodes": []}, ad)
        self.assertEqual(res, "next")
        self.assertEqual(slept, [player.SEC_FALLBACK], "dirty=False 才走 15s 兜底")
        self.assertTrue(ad["left_dirty"])

    def test_coin_amount_is_not_seconds(self):
        """「已成功领取260金币」里的 260 是金币数，当秒数会白等 4 分钟。"""
        import ad_flow.pages.player as player
        self.assertIsNone(player._seconds([H.Item("已成功领取260金币×", (115, 79))]))
        self.assertEqual(player._seconds([H.Item("21s后可领取260金币×", (109, 79))]), 21)
        self.assertEqual(player._seconds([H.Item("12秒后可领取福利", (110, 80))]), 12)


class RecoverSignatureTest(unittest.TestCase):
    """recover 的层数和 bundle 必须是关键字参数。

    曾经 engine 按位置传 bundle，range("com.kuaishou.nebula") 把每一轮都打断，
    而测试当时把 recover 整个打桩了，一行日志都没留下。
    """

    def test_layers_and_bundle_are_keyword_only(self):
        import inspect
        import ad_flow.recover as recover
        sig = inspect.signature(recover.recover)
        self.assertIs(sig.parameters["max_layers"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(sig.parameters["bundle"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertEqual(sig.parameters["target"].default, "player")


class RegistryTest(unittest.TestCase):
    """注册表契约与优先级。"""

    def test_contract_complete(self):
        import ad_flow.registry as registry
        self.assertEqual(registry.check(), [])

    def test_priority_properties(self):
        import ad_flow.registry as registry
        order = registry.ORDER
        self.assertLess(order.index("promo"), order.index("center"), "开屏要压住中心")
        self.assertLess(order.index("goods"), order.index("landing"), "商品页比落地页证据硬")
        self.assertLess(order.index("live"), order.index("goods"),
                        "直播间挂了商品卡，goods 先接就会在直播间里乱点")
        self.assertLess(order.index("chat"), order.index("form"), "会话页不能落到表单页")
        self.assertEqual(order[-1], "unknown", "兜底必须排最后")


class MainEntryTest(unittest.TestCase):
    """入口只做映射：engine 的 reason → done / timeout。"""

    def _run(self, reason, ok=False):
        import ad_flow.actions as actions
        import ad_flow.engine as engine
        main = H.load_main()
        with mock.patch.object(actions, "guard", lambda *a, **k: True), \
                mock.patch.object(actions, "set_target", lambda *a, **k: None), \
                mock.patch.object(main, "ensure_unlocked", lambda: True), \
                mock.patch.object(engine, "run_ad",
                                  lambda *a, **k: {"ok": ok, "reason": reason, "ad": {}}):
            return main.run_ad(1)

    def test_budget_means_timeout(self):
        self.assertEqual(self._run("budget"), "timeout")

    def test_offline_means_stop(self):
        """WDA / 设备掉线不能当超时重拉——重拉只会再撞一次。"""
        self.assertEqual(self._run("offline"), "offline")

    def test_finished_means_done(self):
        self.assertEqual(self._run("finished", ok=True), "done")

    def test_no_next_means_recover(self):
        """倒计时走完但没换到下一条：必须走清后台，不能当正常轮次。"""
        self.assertEqual(self._run("no_next"), "no_next")


class PlayerCountdownTest(unittest.TestCase):
    """倒计时期间自己 2 秒一读，读数冻住就结算，不能原地转圈。

    真机日志：R10 S4~S8 每步都「胶囊还剩 19s，等它走完再点」，一圈 20 秒，
    从剩 201s 转到剩 113s，全是空转。根因是 act 拿 match 那一刻存的旧 source
    快照读秒（frame() 默认不拉 nodes，读到的永远是同一个数），而且一睡就是
    sec 秒，睡期间既不认挽留层也不认胶囊失效。
    """

    def test_frozen_seconds_settles_instead_of_looping(self):
        import ad_flow.pages.player as P
        from unittest import mock
        ad = {"capsule_taps": 0, "capsule_last": "", "countdown_zero": False}
        items = [H.Item("19s后可领取765金币", (150, 60))]
        with mock.patch.object(P.collect, "shot_items", return_value=items), \
                mock.patch.object(P, "_seconds", return_value=19), \
                mock.patch.object(P.actions, "tap"), \
                mock.patch.object(P.time, "sleep"):
            res = P._wait_countdown(ad, 19)
        self.assertIn(res, ("advanced", "done"), "读数不动就该去点 ×，不能继续等")
        self.assertTrue(ad["countdown_zero"], "按播完处置要把归零标记置上")


class SmallFormTest(unittest.TestCase):
    """按钮 OCR 框只有两个字的宽度，也要认成提交钮。

    真机 21:17 那张保险 H5「登录」页：OCR 框只有 70pt 宽（只框住"登录"两个字），
    y=530 也没过 560，_submit_cta 的两条经验阈值全落空，明明有输入框有提交钮却判
    is_lead_form=False，整页掉 unknown 连滑。
    """

    def test_login_button_small_box_is_form(self):
        items = [H.Item("手机号", (87, 407)),
                 H.Item("请输入手机号", (195, 406)),
                 H.Item("登录", (207, 530))]
        sub = ad_page._submit_cta(items, [])
        self.assertIsNotNone(sub, "按钮就在「请输入手机号」下面 124pt，不能判不出")
        self.assertEqual(sub.text, "登录")
        self.assertTrue(ad_page.is_lead_form(items, []),
                        "这种小表单要当成留资表单填，不能掉 unknown 空滑")


class PopsExitTest(unittest.TestCase):
    """出口按钮一律 OCR 认，不点死坐标。

    起因：detail_leave 那条规则只要看到「查看课程详情」就去点一个写死的坐标，
    而那五个字是普通入口文案（课程卡、商品页、广告底条到处都有）。同一串坐标
    换个页面就是别的按钮，所以 outlet 全部改成按文案挑。
    """

    def test_activity_popup_uses_fixed_coord(self):
        import ad_flow.pops as pops
        # 这个浮层的出口是图形 ×，不是字，OCR 读不出来 —— 只能点坐标。
        # 哪怕旁边真读到一颗 ×，也不切去点它（那种点法在真机上就是点空）。
        for items in ([H.Item("瓜分百亿金币", (207, 400))],
                      [H.Item("瓜分百亿金币", (207, 400)), H.Item("×", (352, 300))]):
            got = pops.detect(items, [])
            self.assertEqual(got["kind"], "activity")
            self.assertEqual(got["via"], "coord", "图形 × 的浮层只能点固定坐标")

    def test_city_switch_picks_cancel_not_switch(self):
        import ad_flow.pops as pops
        items = [H.Item("是否切换", (207, 380)), H.Item("取消", (110, 520)),
                 H.Item("切换", (300, 520))]
        got = pops.detect(items, [])
        self.assertEqual(got["kind"], "city_switch")
        self.assertEqual(got["label"], "取消", "出口是取消，不能点「切换」")

    def test_course_detail_text_is_not_a_popup(self):
        import ad_flow.pops as pops
        self.assertIsNone(pops.detect([H.Item("查看课程详情", (207, 700))], []),
                          "普通入口文案不能当挽留弹窗")

    def test_learning_offer_layer_exits_by_ocr(self):
        import ad_flow.pops as pops
        items = [H.Item("就这样放弃这个学习机会吗", (207, 380)),
                 H.Item("×", (352, 300))]
        got = pops.detect(items, [])
        self.assertEqual(got["kind"], "detail_leave")
        self.assertEqual(got["via"], "ocr")


class RecoverGiveUpTest(unittest.TestCase):
    """「确定放弃」是认输键，不是返回手段。

    真机 21:08 日志：未知页回退时先点了「确定放弃」，下一帧还在未知页，
    层数用尽 -> unknown_stuck，一条广告白丢。旧实现把它排在手段表之前，
    且不受 means / allow_close 约束，所以未知页「只点 <」的口径完全没生效。
    """

    ITEMS = ("确定放弃", (207, 480))

    def _run(self, allow_close):
        import ad_flow.actions as actions
        import ad_flow.collect as collect
        import ad_flow.recover as recover
        items = [H.Item(*self.ITEMS), H.Item("业务咨询", (60, 245))]
        tapped = []
        with mock.patch.object(collect, "shot", lambda *a, **k: (items, None)), \
                mock.patch.object(collect, "shot_items", lambda *a, **k: items), \
                mock.patch.object(collect, "zone_text", lambda *a, **k: ""), \
                mock.patch.object(actions, "tap",
                                  lambda *p: tapped.append(tuple(p)) or True), \
                mock.patch.object(actions, "back_gesture", lambda: True), \
                mock.patch.object(actions, "sleep", lambda *a: None):
            recover.recover("player", means=("corner", "gesture"),
                            allow_close=allow_close, max_layers=2)
        return tapped

    def test_unknown_recover_never_taps_giveup(self):
        tapped = self._run(allow_close=False)
        self.assertNotIn((207, 480), tapped, "只点 < 的口径下绝不能按「确定放弃」")
        self.assertIn((31, 70), tapped, "应该先试左上角 < 返回箭头")

    def test_recover_still_allows_leave_when_close_allowed(self):
        tapped = self._run(allow_close=True)
        self.assertIn((207, 480), tapped, "正常退出流程仍然要能点掉这个确认键")


class ConsultPageTest(unittest.TestCase):
    """咨询入口页：任何位置出现「像按钮」的咨询词都要认，且 ORDER 排最高。

    起因（真机 20:51 截图，大众点评商户 H5）：页面上明明有一颗「咨询」浮球，
    但 landing.match 只认表单结构和留资文案，这张页两样都没有（0 个输入框、
    底下那行「预约后商户将通过电话尽快联系你」是浅灰小字，OCR 漏读），
    于是 13 个页面全 match=False，落到 unknown 连滑三帧。
    """

    AD = {"consult_done": False, "consult_tried": [], "tries": {}, "scroll": 0,
          "sent": 0, "errors": [], "sent": 0}

    def _frame(self, *items):
        return {"items": [H.Item(t, c) for t, c in items], "nodes": []}

    def _ad(self):
        return dict(self.AD, consult_tried=[])

    def test_dianping_page_is_consult_not_unknown(self):
        frame = self._frame(
            ("大米和小米·", (141, 71)),
            ("大众点评·推荐商户", (220, 116)),
            ("【线上咨询】自闭", (190, 437)),
            ("激发孩子潜能", (126, 531)),
            ("培养综合能力", (294, 530)),
            ("蓝钻天城购物中心", (157, 711)),
            ("咨询", (351, 762)),          # 右下角浮球
            ("预约咨询", (336, 810)),       # 底部 CTA
            ("报名免费试学", (207, 867)),
        )
        ad = self._ad()
        self.assertEqual(registry.match(frame, ad).NAME, "consult")

        tapped = []
        import ad_flow.actions as actions
        import ad_flow.pages.consult as consult
        with mock.patch.object(actions, "tap", lambda *p: tapped.append(p) or True), \
                mock.patch.object(consult.time, "sleep", lambda *a: None):
            res = consult.act(frame, ad)
        self.assertEqual(res, "advanced", "点完一律交给下一帧重认")
        self.assertEqual(tapped, [(351, 762)], "挑裸「咨询」浮球，不挑底部「预约咨询」")
        self.assertEqual(ad["consult_tried"], [(351, 762)])

    def test_title_and_org_name_are_not_entries(self):
        frame = self._frame(
            ("【线上咨询】自闭", (190, 437)),
            ("症/孤独症筛查/评", (184, 478)),
            ("上海汉涛信息咨询有限公司", (208, 780)),
            ("预约后商户将通过电话尽快联系你", (207, 778)),
        )
        self.assertIsNone(ad_page.consult_entry(frame["items"]),
                          "标题、公司名、说明文字都不许当按钮点")
        self.assertNotEqual(registry.match(frame, self._ad()).NAME, "consult")

    def test_player_capsule_blocks_consult(self):
        frame = self._frame(
            ("咨询", (351, 762)),
            ("17s后可领取1875金币", (207, 40)),
        )
        self.assertNotEqual(registry.match(frame, self._ad()).NAME, "consult",
                            "还在播放页，底部咨询是广告挂件，点了拉起 H5 白烧 20 秒")
        self.assertIn(registry.match(frame, self._ad()).NAME, ("player", "promo"))

    def test_same_position_not_tapped_twice(self):
        frame = self._frame(("咨询", (351, 762)))
        ad = self._ad()
        tapped = []
        import ad_flow.actions as actions
        import ad_flow.pages.consult as consult
        with mock.patch.object(actions, "tap", lambda *p: tapped.append(p) or True), \
                mock.patch.object(consult.time, "sleep", lambda *a: None):
            self.assertEqual(consult.act(frame, ad), "advanced")
            self.assertEqual(consult.act(frame, ad), "fail", "同一位置点过还没跳走，认输")
        self.assertEqual(len(tapped), 1, "同一坐标只点一次")


class UnknownPageTest(unittest.TestCase):
    """兜底页：先拟人浏览，再只用 < 回上一级，绝不点 ×。"""

    def test_browse_then_return_without_close(self):
        import ad_flow.actions as actions
        import ad_flow.pages.unknown as unknown
        import ad_flow.recover as recover
        calls = []
        ad = {}

        def fake_recover(*a, **k):
            calls.append(k)
            return True

        with mock.patch.object(actions, "swipe", lambda *a, **k: True),                 mock.patch.object(unknown.time, "sleep", lambda *a: None),                 mock.patch.object(recover, "recover", fake_recover):
            unknown.act({"items": []}, ad)
            self.assertEqual(calls, [], "第 1 次只浏览，不急着退")
            res = unknown.act({"items": []}, ad)

        self.assertEqual(len(calls), 1, "第 2 次才开始回上一级")
        self.assertEqual(calls[0]["means"], ("corner", "gesture"), "只能用 < 和右滑")
        self.assertFalse(calls[0]["allow_close"], "禁用 X / 关闭按钮")
        self.assertEqual(res, "advanced")

    def test_returns_fail_after_retries(self):
        import ad_flow.actions as actions
        import ad_flow.pages.unknown as unknown
        import ad_flow.recover as recover
        ad = {}
        with mock.patch.object(actions, "swipe", lambda *a, **k: True),                 mock.patch.object(unknown.time, "sleep", lambda *a: None),                 mock.patch.object(recover, "recover", lambda *a, **k: False):
            self.assertEqual(unknown.act({"items": []}, ad), "advanced")   # 浏览
            self.assertEqual(unknown.act({"items": []}, ad), "advanced")   # 退第 1 次
            self.assertEqual(unknown.act({"items": []}, ad), "fail")       # 退第 2 次还是不行


class NextFlowTest(unittest.TestCase):
    """换条成功的唯一判据：新的、还在倒计时的胶囊。

    旧实现只要点了按钮 / 看到了浮层就当换条成功，于是"没换条也进下一轮"。
    """

    def test_new_capsule_requires_pending_and_different(self):
        import ad_flow.next_flow as nf
        settled = [H.Item("已成功领取219金币", (113, 79))]
        self.assertFalse(nf._new_capsule(settled, "已成功领取219金币"),
                         "「已成功领取」是旧那条的结算态，不是新广告")
        fresh = [H.Item("20s后可领取219金币", (113, 79))]
        self.assertTrue(nf._new_capsule(fresh, "已成功领取219金币"))
        self.assertTrue(nf._new_capsule(fresh, ""), "换条前没胶囊时只要在倒计时就算新")
        self.assertFalse(nf._new_capsule(fresh, "20s后可领取219金币"),
                         "文案一模一样 = 还是同一颗胶囊，没换")

    def test_new_capsule_rejects_empty_frame(self):
        import ad_flow.collect as collect
        import ad_flow.next_flow as nf
        # 空 items 时 _cap_text 会退回顶部条 OCR（collect.zone_text 直接连手机）。
        # 测试里必须把这个真机通道关掉：手机亮着就会读到真胶囊，这条用例变成
        # 看运气（20:51 截图那次手机亮屏，它就报了 True）。
        with mock.patch.object(collect, "zone_text", lambda *a, **k: ""):
            self.assertFalse(nf._new_capsule([], ""), "空帧不能当换条成功")


if __name__ == "__main__":
    unittest.main()


class GoodsBonusOverlayTest(unittest.TestCase):
    """半屏商品卡盖在播放页结算态上：必须判播放页，不能判商品页/未知页。

    真机日志（第7轮 S5~S9）：连续 5 步「未知页面」+ 兜底滑动 + 右滑，
    全烧在同一个页面上。根因是两条判定互相打架：
        「购买后确认收货」在 GOODS_WORDS 里 → _is_goods=True
        → _on_player 里 `_is_goods → return False` → 播放页被排除
        → goods 自己又因为本轮 goods_taps>=1 让位 → 没有一个页面认领 → unknown
    """

    ITEMS = [
        ("）已成功领取599金币×", (120, 96)),
        ("2006年西凤御藏（西凤..", (201, 576)),
        ("假一赔十破损包退", (207, 613)),
        ("爆款好物正在火热抢购中，性价", (208, 653)),
        ("比超高，快去看看吧！", (202, 676)),
        ("购买后确认收货再得199999金币", (207, 738)),
    ]

    def _items(self):
        return [H.Item(t, c) for t, c in self.ITEMS]

    def test_capsule_wins_over_weak_goods_word(self):
        items = self._items()
        self.assertTrue(ad_page._has_countdown_capsule(items))
        self.assertFalse(ad_page._is_goods(items), "有结算胶囊时不该判商品页")
        self.assertTrue(ad_page._on_player(items))

    def test_still_goods_without_capsule(self):
        items = [H.Item(t, c) for t, c in self.ITEMS[1:]]
        self.assertTrue(ad_page._is_goods(items), "没有胶囊时收货文案仍是商品页证据")

    def test_registry_picks_player(self):
        from ad_flow import collect, engine
        ad = engine.new_ad(7)
        ad["goods_taps"] = 1                      # 本轮已经看过一个商品
        frame = {"items": self._items(), "nodes": []}
        with mock.patch.object(collect, "nodes", return_value=[]):
            self.assertEqual(registry.match(frame, ad).NAME, "player")
