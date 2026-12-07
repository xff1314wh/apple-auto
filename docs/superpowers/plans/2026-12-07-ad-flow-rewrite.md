# 快手广告咨询：页面插件化重写 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `tasks/录制任务/广告自动化/广告咨询.py`（3221 行）拆成「采集 / 弹窗 / 页面插件 / 执行 / 回链」五层：每种页面一个文件（`ad_flow/pages/*.py`），新增页面只加文件 + 注册表加一行，主文件降到 300 行以内。

**Architecture:** 主循环只做四件事：抓一帧 → 有弹窗点掉 → 按 `registry.ORDER` 找到第一个 `match()` 命中的页面模块 → 调它的 `act()` 做一件事。页面模块自己判断自己处置，互不调用；跨页面复用的只有 `common.py` 里的「进咨询」「填表」两段。回链只有 `recover.recover(target)` 一份实现。

**Tech Stack:** Python 3.9（`D:\python\python.exe`）、WDA（`core/quick.py`）、现有 OCR（`core/ocr.py`）、unittest（不装 pytest）。

**Spec:** 本文件 §1（现状，逐条带行号）与 §2（目标结构、页面契约、优先级）；无独立设计文档，§1 的实测数据即设计依据。

## Global Constraints

- **解释器** `D:\python\python.exe`（3.9）：禁止 `match`、`X | Y` 类型注解、`dict | dict`。
- **CLI/GUI 契约不变**：`python 广告咨询.py [rounds] [--minutes N] [--app kuaishou|nebula] [--clean-start on|off] [--ocr-device cpu|gpu]`，`main()` 仍可直接跑；`gui.py` 通过 `subprocess` 调脚本路径，不得改命令行形状。
- **预算数值不变**：`AD_BUDGET=240.0`、`CONSULT_BUDGET=30.0`、`FORM_BUDGET=70.0`、`RESERVE_BUDGET=30.0`、`VIDEO_WAIT_MAX=22.0`、`MAX_STEPS=12`。
- **依赖方向单向**：`pages/* → common / actions / recover / coords / ad_page`；页面模块**禁止互相 import**；`collect / coords` 不得 import 任何业务流程。
- **纯读层禁副作用**：`collect.py` / `ad_page.py` / `coords.py` 中不得出现 `quick.tap2`、`quick.keys`、`quick.swipe`、`time.sleep`、`open(`。
- **页面模块契约**：必须有 `NAME: str`（等于文件名）、`match(page, ad) -> bool`、`act(page, ad) -> str`，返回值为 `next / done / advanced / fail` 之一。
- **测试命令** `cd E:\苹果手机自动化; D:\python\python.exe -m unittest discover -s tests -q`；每次任务结束要求：现有 64 条全绿 + 新增用例全绿 + `-m py_compile` 通过。
- **真机验证只读**：只截帧、读 source、读日志；需要点击的验证写进人工确认清单，不自动执行。
- **提交**：`refactor(ad): <做了什么>`，一任务一提交；`tasks/录制任务/` 在 `.gitignore`，改动必须 `git add -f`。

## 1. 现状：问题与证据

### 1.1 结构问题（全部有行号）

| # | 问题 | 位置 | 后果 |
|---|---|---|---|
| P1 | 观察有副作用：`shot_items()` 内部调 `_settle_frame()`，后者会 `tap2` 并重抓帧 | `广告咨询.py:352-366`、`667-694` | `observe()` 声称“只抓”，实际会点击；主循环无法离线测 |
| P2 | 弹窗/异常 **7 套入口并存**：GUARD、POPUP_RULES+handle_popup、_settle_frame、open_popup_main、close_popup、grant_system_alert、_dismiss_leave_dialog/_confirm_quit_by_nodes | `313-314`、`592-606`、`613-622`、`667-694`、`759-784`、`1669-1685`、`1736-1752`、`2217-2244` | 同一步可能处理 2~3 次（`2869-2874`）；新增一种弹窗改 3 处 |
| P3 | 页面判定全挤在一个 if 链里：`classify()` 23 个互斥 if 靠先后顺序表达优先级，`identify()` 又一套 | `ad_page.py:565-650` | 加一种页面要动一个 200 行函数，改顺序会打翻别的页面 |
| P4 | 回链三份实现 + 一处内嵌 | `1890-2038`、`2776-2791`、`2794-2813`、`2421-2433` | 三份判据不同，出现“退回来了又被判没退回”的来回 |
| P5 | 死代码与重复：`grant_system_alert` 零引用；`_geom_option_rows` 在 bind 名单但零调用；单选识别 OCR/source 两套 | `592`、`1249`、`1137-1293` | 读代码无法判断哪条路径在跑 |
| P6 | 状态记账错误：`ad["form"] += 1` 在 `do_form()` 之前，失败也算做过；`ad["consult"]` 成功才 +1 | `2983-2987` vs `2960-2966` | 表单失败一次后，这条永久跳过填表 |
| P7 | 硬编码坐标 30+ 处，散在判定与动作之间 | `258-290`、`292-312`、`852-871` | 换机型/改版即整片失效 |
| P8 | IO 成本失控：55 处 `shot_items()`、22 处 `_xml_nodes()`（一次约 10s）、81 处 `time.sleep` | 全文件 | 单步最坏 20s+，预算被重试吃掉 |

### 1.2 覆盖缺口

| # | 场景 | 现状 | 改后 |
|---|---|---|---|
| G1 | 登录/验证墙 | `handle_block` → `close_ad()` 直接退 | `pages/login.py` 明确“只退不填” |
| G2 | 第三方 App | `press_home` + `app_activate`，进度全丢 | 进度记在 `ad` 对象，跨 App 存活 |
| G3 | 直播间 | 点 3 次 ×，不行就重开 App（`2533-2541`） | `pages/live.py` 三步：关新人券 → 点 × → 领浮层 |
| G4 | 商品/收银台 | 直接 `done`（`2933-2946`） | `pages/goods.py` 只滑不点，滑完立刻回链 |
| G5 | 未知页 | `humanize_unknown` → 回链，连续 2 次收工 | `pages/unknown.py` 固定动作，不靠计数放弃 |
| G6 | 表单失败原因 | `handle_lead()` 只返回 bool | 返回 `{"ok","reason","filled"}` |

## 2. 目标结构

### 2.1 目录（新增 `ad_flow/` 包，页面各占一个文件）

```
tasks/录制任务/广告自动化/
  广告咨询.py                编排 + CLI + main 循环                ≤300
  ad_flow/
    __init__.py
    coords.py                坐标单一来源（名字 → x,y）              ≤90
    collect.py               一帧采集：截图 + 可选 source + 前台归属   ≤110
    pops.py                  弹窗规则表 + detect/dismiss              ≤200
    actions.py               动作原语：tap / keys / swipe / 切前台     ≤120
    common.py                跨页面复用：进咨询、填表                  ≤150
    recover.py               唯一回链：recover(target)                ≤200
    registry.py              注册表：ORDER + 自动发现 + 契约校验       ≤80
    engine.py                run_ad：抓帧 → 弹窗 → 匹配 → 执行 → 记账  ≤140
    pages/
      promo.py               「再看1个」浮层
      center.py              任务中心（可读 / 被弹窗压暗）
      appstore.py            App Store 产品页 / 图库
      goods.py               商品 / 团购 / 收银台
      live.py                直播间
      rules.py               规则说明层
      login.py               登录 / 验证墙
      chat.py                咨询会话页
      form.py                留资表单
      landing.py             落地页（转化入口）
      list.py                商户 / 商品列表
      player.py              播放页（等时长 / 领取 / 换条）
      unknown.py             兜底
  ad_lead.py                 表单字段填写库（去掉 bind）
  ad_page.py                 纯谓词 + 词表助手（删 classify/identify）
  ad_vocab.py                词表
```

### 2.2 页面契约（每个 `pages/*.py` 必须一模一样）

```python
NAME = "player"                            # 等于文件名，注册表校验
def match(page, ad, left=AD_BUDGET) -> bool: ...   # 这一帧是不是我，纯读、不点击
def act(page, ad) -> str: ...              # 做一件事，返回下面四选一
```

| 返回值 | 含义 | engine 后续 |
|---|---|---|
| `"next"` | 动作做了，页面已变 | 立即重抓一帧 |
| `"fail"` | 认出来了但没做成 | `ad["tries"][你这类] += 1`，重抓；连续 2 次该页面放弃 |
| `"done"` | 这条广告处理完，需要换条 | 交给 `recover("player")` + 换条路径 |
| `"advanced"` | 已站到下一条广告上 | 本轮结束，计 advanced |

页面自己改自己的状态位（`player.act` 写 `ad["waited"]/["claimed"]`，`form.act` 成功才写 `ad["form_done"]`）。engine 只负责 `tries / errors / 预算`。

### 2.3 优先级：`registry.ORDER`（顺序即优先级，命中即停）

```python
ORDER = ("promo", "center", "appstore", "goods", "live", "rules", "login",
         "chat", "form", "landing", "list", "player", "unknown")
```

- 新增页面 = 新建 `pages/xxx.py` + 在 `ORDER` 里插一个名字，契约测试自动覆盖。
- 顺序必须被测试锁死：`test_order_covers_every_page`（每个文件都在 ORDER 里、ORDER 里没有多余名字）。
- 关键冲突（都有对应用例）：`promo` 压 `center`（浮层盖在任务中心上）、`goods` 压 `landing`（商品页也有「查看详情」）、`chat` 压 `landing`（会话页顶部残留落地页文字）、`player` 最后（`match` 只认胶囊/视频证据，避免把残留落地页当播放页）。

### 2.4 单条广告状态

```python
ad = {"round": int, "entered": bool, "consult_done": bool, "form_done": bool,
      "waited": bool, "claimed": bool,
      "tries": {}, "errors": [], "src_budget": 2}
```

预算不足时页面 `match()` 返回 `False`（跳过，交给下一优先级的页面），engine 记一条 `errors`（`{"page": 名, "why": "budget"}`），绝不半截执行。

## Task 1: 冻结 8 类页面的判定基线

**Files:**
- Create: `tests/fixtures/facts.json`
- Create: `tests/test_ad_flow.py`
- Modify: `tests/_helper.py`（加 `load_facts()`）

**Interfaces:**
- Produces: `H.load_facts() -> dict[str, dict]`，键固定 `groupon / chat / location / landing / login / live / goods / thirdparty`；每项 `{"items": [Item], "nodes": [], "expect_type": str, "expect_caps": dict}`。
- Consumes: 现有 `H.Item`、`ad_main.classify`、`ad_main.identify`（本任务不改生产代码）。

- [ ] **Step 1: 写覆盖性测试**

```python
class FixtureCoverageTest(unittest.TestCase):
    def test_covers_eight_kinds(self):
        self.assertEqual(set(H.load_facts()),
                         {"groupon", "chat", "location", "landing",
                          "login", "live", "goods", "thirdparty"})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow -v`
Expected: FAIL，`AttributeError: module '_helper' has no attribute 'load_facts'`

- [ ] **Step 3: 加 `H.load_facts()`**

照 `load_pages()` 的写法读 `tests/fixtures/facts.json`，`expect_*` 原样返回。

- [ ] **Step 4: 写 8 类夹具**

`groupon / chat / location / landing` 从 `pages.json` 原样搬；`login / live / goods / thirdparty` 按真机日志里的页面文字手写（`text/x/y`），`nodes` 一律 `[]`，`expect_*` 用当前生产代码跑一次后填真值。

- [ ] **Step 5: 跑全量测试**

Run: `D:\python\python.exe -m unittest discover -s tests -q`
Expected: `OK`，用例数比改动前（64）多 8 条

- [ ] **Step 6: 提交**

```bash
git add tests/fixtures/facts.json tests/test_ad_flow.py tests/_helper.py
git commit -m "test(ad): 冻结 8 类页面判定基线（新增 login/live/goods/thirdparty）"
```

---

## Task 2: 底层三件（坐标 / 采集 / 弹窗），删掉 7 套弹窗入口

**Files:**
- Create: `ad_flow/__init__.py`、`ad_flow/coords.py`、`ad_flow/collect.py`、`ad_flow/pops.py`
- Modify: `广告咨询.py`（删 `292-314`、`592-606`、`613-622`、`667-694`、`1669-1685`、`1736-1752`、`2217-2244`；`shot_items/_source_xml/_parse_nodes/_xml_nodes` 搬进 `collect.py`；所有 `C_*` 与裸坐标改走 `coords`）
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces:
  ```python
  # coords
  COORDS: dict[str, tuple[int, int]]      # 名字唯一，值域 0..414 × 0..896
  def get(name: str) -> tuple[int, int]
  # collect
  def shot_items() -> list                # 纯截图 + OCR，不清弹窗
  def nodes() -> list                     # source 解析
  def frame(need_nodes=False) -> dict     # {"items","nodes","bundle","platform"}
  # pops
  RULES: tuple                            # {"kind","any","all","buttons","act","fallback","via"}
  def detect(items, nodes=None) -> dict | None
  def dismiss(items, nodes=None) -> str | None
  ```
- Consumes: `quick`、`ad_page._is_allow`、`ad_page.hit`。

- [ ] **Step 1: 写三组守卫测试**

```python
class BottomLayerTest(unittest.TestCase):
    def test_collect_never_taps(self):
        calls = []
        quick.tap2 = lambda *a, **k: calls.append(a)
        collect.shot_items()
        self.assertEqual(calls, [])

    def test_popup_resume_beats_location(self):
        items = [H.Item("继续观看", (207, 500)),
                 H.Item("想使用你当前的位置", (207, 400)),
                 H.Item("允许", (274, 508))]
        self.assertEqual(pops.detect(items)["kind"], "resume")

    def test_no_bare_coordinates_left(self):
        tree = ast.parse(open(MAIN, encoding="utf-8").read())
        for n in tree.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Tuple):
                vals = [e.value for e in n.value.elts if isinstance(e, ast.Constant)]
                self.assertFalse(len(vals) == 2 and all(isinstance(v, int) for v in vals),
                                 "裸坐标：%s" % n.targets[0].id)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.BottomLayerTest -v`
Expected: 三条都 FAIL（模块不存在 / 采集会点 / 裸坐标还在）

- [ ] **Step 3: 建 `coords.py` 并替换**

`C_*`、`ISSUES` 里的点、直播弹窗点全部搬入，命名「页面_控件」（`player_capsule_x`、`center_popup_close`、`live_promo_close`）；`tools/check_coords.py` 校验名字存在、值在屏幕内、无重名。

- [ ] **Step 4: 建 `collect.py`**

搬 `shot_items`（去掉 `_settle_frame`）、`_source_xml`、`_parse_nodes`、`_xml_nodes`，加 `frame()`（含 `bundle/platform` 判定，逻辑照 `observe()` `2585-2604`）。

- [ ] **Step 5: 建 `pops.py`**

`RULES` = 现有 `POPUP_RULES` 10 条 + `ISSUES` 5 条 + 退出流程 2 条（`quit`/`leave` 的 source 版），顺序 `resume → location → notify → paste → quit → leave → privacy → welfare → coin → rate → (source 版)`。`dismiss()` 只做「detect → tap → 返回 kind」，不验证、不重抓。

- [ ] **Step 6: 删旧入口并接线**

删 GUARD/ISSUES/_settle_frame/grant_system_alert/open_popup_main/close_popup/_dismiss_leave_dialog/_confirm_quit_by_nodes；主循环三行调用换成一行 `if pops.dismiss(...): continue`。

- [ ] **Step 7: 跑全量测试 + 编译，提交**

Run: `D:\python\python.exe -m unittest discover -s tests -q`；`-m py_compile` 四个改动文件
Expected: 全绿、编译无输出

```bash
git add tests/test_ad_flow.py tools/check_coords.py
git add -f tasks/录制任务/广告自动化/ad_flow tasks/录制任务/广告自动化/广告咨询.py
git commit -m "refactor(ad): 拆出 coords/collect/pops，弹窗收敛为一张表"
```

---

## Task 3: 插件骨架 + 6 个「障碍类」页面

**Files:**
- Create: `ad_flow/registry.py`、`ad_flow/pages/__init__.py`、`actions.py`、`pages/promo.py`、`pages/center.py`、`pages/appstore.py`、`pages/goods.py`、`pages/live.py`、`pages/rules.py`
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces:
  ```python
  # registry
  ORDER: tuple
  def pages() -> list            # 按 ORDER 返回模块，缺文件直接抛错
  def match(page, ad) -> module | None
  # actions
  def tap(x, y) -> None
  def tap_item(it) -> None
  def keys(text) -> None
  def swipe(x1, y1, x2, y2, dur=0.3) -> None
  def back_to_target_app() -> bool
  ```
- Consumes: `collect.frame`、`pops.dismiss`、`coords.get`、`ad_page` 谓词。

- [ ] **Step 1: 写契约与优先级测试**

```python
class RegistryTest(unittest.TestCase):
    def test_contract_and_order(self):
        mods = registry.pages()
        names = [m.NAME for m in mods]
        self.assertTrue(set(names) <= set(registry.ORDER))      # 本任务只建了 6 个
        self.assertEqual(names, [n for n in registry.ORDER if n in names])
        for m in mods:
            self.assertTrue(callable(m.match) and callable(m.act))
            self.assertEqual(m.__name__.rsplit(".", 1)[-1], m.NAME)

    def test_promo_before_center(self):
        page = {"items": [H.Item("任务中心", (207, 100)),
                          H.Item("再看1个 最高领3000金币", (207, 480)),
                          H.Item("领取奖励", (208, 515))], "nodes": []}
        self.assertEqual(registry.match(page, BASE_AD).NAME, "promo")

    def test_goods_before_landing(self):
        page = {"items": [H.Item("立即抢购", (207, 700)),
                          H.Item("查看详情", (207, 760))], "nodes": []}
        self.assertEqual(registry.match(page, BASE_AD).NAME, "goods")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.RegistryTest -v`
Expected: FAIL，`No module named 'ad_flow.registry'`

- [ ] **Step 3: 实现 `registry.py`**

`ORDER` 按 §2.3；`pages()` 用 `pkgutil.iter_modules` 扫 `ad_flow/pages`，按 ORDER 排序，缺名字或有多余文件都 `raise`；`match()` 依次调 `m.match(page, ad)`，第一个 True 即返回；全不中返回 `unknown` 模块（缺 `unknown.py` 时抛错，Task 4 补齐前允许 `None`）。

- [ ] **Step 4: 实现 `actions.py`**

只放原语，不做判断：`tap/tap_item/keys/swipe/back_to_target_app`，全部薄封装 `quick.*`。

- [ ] **Step 5: 写 6 个页面模块**

| 文件 | `match` 判据 | `act` 做的一件事 |
|---|---|---|
| `promo.py` | 读到「再看1个」+「领取奖励/立即领取」 | 点「领取奖励」，清 `waited/claimed` 后返回 `next` |
| `center.py` | `center_state() != "none"` | 弹窗态先点主按钮；可读态点任务行；找不到返回 `fail` |
| `appstore.py` | `_looks_appstore` 或 source 有「完成」 | 点「完成」；点完还在返回 `fail` |
| `goods.py` | `_is_pay` / `_is_goods` | 只滑 2 次（5 秒上限），返回 `done` |
| `live.py` | `_ocr_live` / `LIVE_SOURCE_WORDS` | 按「新人券 → 右上 × → 领浮层」推进一步，返回 `next/fail/done` |
| `rules.py` | `_looks_rules` | 点「我知道了/关闭」，没有就左上返回 |

- [ ] **Step 6: 跑全量测试 + 编译，提交**

Run: `D:\python\python.exe -m unittest discover -s tests -q`
Expected: 全绿（新模块尚未接进主循环，旧路径仍在跑）

```bash
git add tests/test_ad_flow.py
git add -f tasks/录制任务/广告自动化/ad_flow
git commit -m "feat(ad): 页面插件骨架（registry/actions）+ 6 个障碍类页面"
```

---

## Task 4: 其余 7 个页面，删 `classify`/`identify`

**Files:**
- Create: `pages/login.py`、`chat.py`、`form.py`、`landing.py`、`list.py`、`player.py`、`unknown.py`；`ad_flow/common.py`
- Modify: `ad_page.py`（删 `classify` `565-650`、`identify`；保留谓词）
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces:
  ```python
  # common
  def open_consult(page, ad) -> bool     # 点入口 + 确认进会话 + 发一句话术
  def run_form(page, ad) -> dict         # {"ok","reason","filled"}
  # pages: 均符合 §2.2 契约
  ```
- Consumes: `ad_lead.handle_lead(deps)`（Task 6 前先用现有全局版）、`actions`、`coords`、`ad_page` 谓词。

- [ ] **Step 1: 写页面级行为测试（无真机）**

```python
class PageActTest(unittest.TestCase):
    def test_order_is_complete(self):
        self.assertEqual([m.NAME for m in registry.pages()], list(registry.ORDER))

    def test_chat_beats_landing_on_session_page(self):
        page = {"items": [H.Item("在线咨询", (207, 800)),
                          H.Item("发送", (390, 826)),
                          H.Item("请输入问题", (107, 826))], "nodes": []}
        self.assertEqual(registry.match(page, BASE_AD).NAME, "chat")

    def test_player_needs_capsule_evidence(self):
        page = {"items": [H.Item("已成功领取189金币", (100, 78)),
                          H.Item("免费预约", (340, 780))], "nodes": []}
        self.assertNotEqual(registry.match(page, BASE_AD).NAME, "player")

    def test_form_skipped_when_budget_short(self):
        ad = dict(BASE_AD, form_done=False)
        page = {"items": [H.Item("请输入手机号", (207, 500)),
                          H.Item("*您的年龄", (207, 380))], "nodes": []}
        self.assertFalse(form.match(page, ad, left=80.0))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.PageActTest -v`
Expected: FAIL（模块不存在 / 缺 `left` 参数）

- [ ] **Step 3: 页面 `match` 统一签名加预算**

`match(page, ad, left=AD_BUDGET)`：`form` 要求 `left >= FORM_BUDGET+RESERVE` 且未做过，`landing` 的咨询入口要求 `left >= CONSULT_BUDGET+RESERVE`。registry 透传 `left`。

- [ ] **Step 4: 写 7 个页面模块**

| 文件 | `match` 判据 | `act` 做的一件事 |
|---|---|---|
| `login.py` | 登录/验证码墙且无表单字段 | 点关闭/左上返回，返回 `next` |
| `chat.py` | `_in_chat()` | 发一句话术并读回确认，成功写 `consult_done` |
| `form.py` | `is_lead_form()` | 调 `common.run_form()`，成功写 `form_done` |
| `landing.py` | `consult_cta()` 或 `LEAD_CTA` 或 `is_lead_landing` | 点转化入口；进表单/会话后返回 `next`，否则 `fail` |
| `list.py` | 屏幕上 ≥3 个详情入口且非直播卡 | 点最上面的详情按钮，返回 `next` |
| `player.py` | 有倒计时胶囊 / `_countdown_done` / `_promo_open` 之外的播放页证据 | 未等完 → 等；等完 → 点胶囊 × + 领奖励，换条成功返回 `advanced` |
| `unknown.py` | 永远 True | 滑一下不点击，然后 `recover("player")`，返回 `next` |

- [ ] **Step 5: 删 `classify`/`identify` 并改测试**

`tests/test_ad_baseline.py` 里三条依赖它们的用例改成 `registry.match` 断言；grep 确认无残留引用。

- [ ] **Step 6: 跑全量测试 + 编译，提交**

Run: `D:\python\python.exe -m unittest discover -s tests -q`；`-m py_compile` 全部新模块
Expected: 全绿

```bash
git add tests/test_ad_flow.py tests/test_ad_baseline.py
git add -f tasks/录制任务/广告自动化/ad_flow tasks/录制任务/广告自动化/ad_page.py
git commit -m "feat(ad): 落地页/咨询/表单/列表/播放页插件化，删 classify/identify"
```

---

## Task 5: `engine.run_ad` 接管主循环

**Files:**
- Create: `ad_flow/engine.py`
- Modify: `广告咨询.py`（`run_ad` `2816-3058` 替换为 10 行调用；删 `observe/do_*`）
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces:
  ```python
  def new_ad(round_no) -> dict
  def run(page_fn, ad, left_fn) -> str    # "advanced" | "done" | "timeout"
  ```
- Consumes: `collect.frame`、`pops.dismiss`、`registry.match`、`recover.recover`（Task 6 前先调现有 `return_to_chain`）。

- [ ] **Step 1: 写状态机测试（假页面模块）**

```python
class EngineTest(unittest.TestCase):
    def test_sequence_and_state(self):
        seq = []
        fake = [FakePage("form", lambda p, a: seq.append("form") or "next"),
                FakePage("player", lambda p, a: seq.append("player") or "advanced")]
        status = engine.run(lambda need=False: {"items": [], "nodes": []},
                            engine.new_ad(1), lambda: 200.0, pages=fake)
        self.assertEqual((seq, status), (["form", "player"], "advanced"))

    def test_fail_twice_drops_page(self):
        ad = engine.new_ad(1)
        fake = [FakePage("form", lambda p, a: "fail"), FakePage("unknown", lambda p, a: "done")]
        engine.run(lambda need=False: {"items": [], "nodes": []}, ad, lambda: 200.0, pages=fake)
        self.assertEqual(ad["tries"]["form"], 2)
        self.assertTrue(ad["errors"])
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.EngineTest -v`
Expected: FAIL，`No module named 'ad_flow.engine'`

- [ ] **Step 3: 实现 `engine.run`**

骨架：`for step in range(MAX_STEPS)` → 预算检查 → `collect.frame(need_nodes=src_budget>0 and ...)` → `dismiss` → `registry.match(page, ad, left)` → `act` → 按返回值更新 `tries/errors` 或直接返回。source 预算：`src_budget` 从 2 递减，只在 `match` 命中 `landing/form/unknown` 且首帧无 `nodes` 时消耗。

- [ ] **Step 4: 主文件改成薄壳**

`run_ad(round_no)` = `engine.run(collect.frame, engine.new_ad(round_no), left_fn)`；删 `observe/do_promo/do_consult/do_form/do_browse/do_wait/do_claim/handle_block`。

- [ ] **Step 5: 跑全量测试 + 编译，提交**

Run: `D:\python\python.exe -m unittest discover -s tests -q`
Expected: 全绿

```bash
git add tests/test_ad_flow.py
git add -f tasks/录制任务/广告自动化/ad_flow/engine.py tasks/录制任务/广告自动化/广告咨询.py
git commit -m "refactor(ad): engine 接管主循环，页面插件按 ORDER 匹配"
```

---

## Task 6: 回链统一为 `recover(target)`

**Files:**
- Create: `ad_flow/recover.py`
- Modify: `广告咨询.py`（删 `close_ad` `1890-2038`、`return_to_chain` `2776-2791`、`exit_round` `2794-2813`、`next_ad` 内嵌回退 `2421-2433`）
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces: `TARGETS = ("player", "center")`；`def recover(target="player", max_layers=8) -> bool`
- Consumes: `collect.frame`、`pops.dismiss`、`coords`、`actions.back_to_target_app`、`ad_page` 谓词。

- [ ] **Step 1: 写安全与幂等测试**

```python
class RecoverTest(unittest.TestCase):
    def test_already_on_player_costs_one_frame(self):
        taps = []
        quick.tap2 = lambda *a, **k: taps.append(a)
        with patch_collect([{"items": [H.Item("20s后可领取765金币", (100, 78))]}]):
            self.assertTrue(recover.recover("player"))
        self.assertEqual(taps, [])

    def test_pay_page_never_taps_content(self):
        taps = []
        quick.tap2 = lambda x, y, **k: taps.append((x, y))
        with patch_collect([{"items": [H.Item("立即支付", (207, 700))]}] * 3):
            recover.recover("player", max_layers=2)
        for x, y in taps:
            self.assertFalse(200 <= x <= 400 and 400 <= y <= 800, "点进了内容区")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.RecoverTest -v`
Expected: FAIL，`No module named 'ad_flow.recover'`

- [ ] **Step 3: 实现 `recover`**

手段表 `LAYERS = (("h5x", coords), ("corner", coords), ("gesture", None), ("capsule", coords), ("source", None))`，每种每轮只用一次；每层开头先判目标是否已达成（`player` → 有倒计时/结算胶囊且非会话、非残留落地；`center` → `center_state != "none"`）；第三方 App 先 `back_to_target_app()`；source 每条广告最多 2 次。

- [ ] **Step 4: 替换四处调用并删除旧实现**

`engine` 的 `done` 分支、`main` 收尾、换条路径统一调 `recover`；删完后 `py_compile`。

- [ ] **Step 5: 跑全量测试，提交**

Run: `D:\python\python.exe -m unittest discover -s tests -q`
Expected: 全绿

```bash
git add tests/test_ad_flow.py
git add -f tasks/录制任务/广告自动化/ad_flow/recover.py tasks/录制任务/广告自动化/广告咨询.py
git commit -m "refactor(ad): 回链统一 recover(target)，删四份退出实现"
```

---

## Task 7: 表单库去 bind、页面清单、验收

**Files:**
- Modify: `ad_lead.py`（删 `bind()`，改 `handle_lead(deps) -> dict`）
- Create: `docs/页面清单.md`
- Test: `tests/test_ad_flow.py`

**Interfaces:**
- Produces: `def handle_lead(deps: dict) -> dict  # {"ok","reason","filled"}`；`reason ∈ {submitted, no_form, required_blocked, submit_dead, timeout}`
- Consumes: `deps` 里的 `shot_items/nodes/hit/pick_select_first/_field_blocks/_geom_option_rows/quick`。

- [ ] **Step 1: 写返回值与调用点测试**

```python
class LeadResultTest(unittest.TestCase):
    def test_result_has_reason(self):
        r = ad_lead.handle_lead({"shot_items": lambda: [], "nodes": lambda: [],
                                 "hit": lambda *a, **k: None})
        self.assertIn("reason", r)
        self.assertFalse(r["ok"])

    def test_no_globals_bind_left(self):
        self.assertNotIn("bind(", open(LEAD_PATH, encoding="utf-8").read())
```

- [ ] **Step 2: 跑测试确认失败**

Run: `D:\python\python.exe -m unittest tests.test_ad_flow.LeadResultTest -v`
Expected: 两条 FAIL

- [ ] **Step 3: 改造 `ad_lead.py`**

删 `bind()` 与模块级 `_NS`，函数内改用 `deps[...]`；每个失败出口写 `reason`；`filled` 记录已填字段名。

- [ ] **Step 4: 写 `docs/页面清单.md`**

一张表：页面 → 文件 → `match` 判据 → `act` 做什么 → 已知不覆盖的情况。新增页面时先改这张表。

- [ ] **Step 5: 真机只读冒烟（人工确认，不自动点击）**

1. `python 广告咨询.py 1 --minutes 0.2`：日志每步出现 `[页面名] -> [动作]`，与 ORDER 一致；
2. 停在落地页：`recover("player")` 第一帧判“已在播放页”时不产生点击；
3. 直播页：只确认识别为 `live`，退出动作人工点。

- [ ] **Step 6: 行数与结构验收**

Run: `D:\python\python.exe tools\check_coords.py`；统计行数
Expected: `广告咨询.py <= 300`；`ad_flow/pages/*` 每个文件 `<= 160`；全套 `.py` 合计 `<= 3200`（当前 4573）

- [ ] **Step 7: 提交并推送**

```bash
git add docs/页面清单.md tests/test_ad_flow.py
git add -f tasks/录制任务/广告自动化/*.py tasks/录制任务/广告自动化/ad_flow
git commit -m "refactor(ad): 表单库去 bind，补页面清单与验收"
git push origin HEAD
```

---

## Review Focus

1. **页面之间开始互相 import**：一旦 `landing.py` 去 import `form.py`，插件就不独立了。→ Task 3 契约测试 + 全局约束里的依赖方向。
2. **`ORDER` 顺序被改坏**：`promo` 必须在 `center` 前（浮层盖在任务中心上），`chat` 必须在 `landing` 前，`player` 必须最后（只认胶囊证据）。→ Task 3/4 的三条优先级用例。
3. **预测不到的新页面被判成 `player`**：`player.match` 太松会把落地页当播放页，导致干等 22 秒。→ Task 4 的 `test_player_needs_capsule_evidence`。
4. **预算不足时半截执行**：宁可整条跳过并记 `errors`，也不能填一半表单。→ Task 4 的 `test_form_skipped_when_budget_short`。
5. **在收银台/商品页乱点**：回链任何一步落到内容区都是下单风险。→ Task 6 的 `test_pay_page_never_taps_content`。

---

## 执行顺序与回滚

Task 1→7 顺序执行（后一个依赖前一个的接口）。任一任务测试转红：`git checkout -- tasks/录制任务/广告自动化/` 回滚该任务全部改动，不带红灯往前走。Task 2（删弹窗入口）、Task 6（删回链）改动面最大，各自单独提交，便于单独回滚。
