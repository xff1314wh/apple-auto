# 留资表单判定与填写加固 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用「可见提交类按钮 + source 常见表单结构」两条证据链识别留资表单，替代现在单信号词表命中；进表后只对结构证据覆盖到的控件填写，消除落地页 / 商户列表 / 筛选条被误当表单乱点乱填，同时不漏封闭 WebView 真表单。

**Architecture:** 判定层 `ad_page.py` 拆出两个证据函数 `_submit_cta(items, nodes)`（可见提交按钮）与 `_form_structure(items, nodes)`（source/OCR 结构特征），`is_lead_form(items, nodes)` 做组合裁决；词表单一来源在 `ad_vocab.py`；主流程 `do_form` 新帧复核通过才进 `handle_lead`；填写模块 `ad_lead.py` 入口先过闸门，收紧选项资格与空转停止条件。consult 分支顺序不变，仍先于 form。

**Tech Stack:** Python 3.9，标准库 `unittest`（本机无 pytest，禁止安装）；WDA 真机仅用于最后验收，离线测试不连设备。

## 真机 source 实测事实（方案依据，来自 `%TEMP%/form_source.xml` 美团种植牙表单）

- 节点类型分布：StaticText 37、Other 35、Image 8、Button 4、WebView 3、TextField 1、NavigationBar 1。
- source 带 `visible="true|false"` 属性，存在整层 `visible="false"` 隐藏副本；**隐藏节点必须过滤**，否则结构统计被污染。
- 真表单 TextField：`value/placeholderValue="请输入您的手机号"`，矩形 371×54，y=738。
- 选项卡片：Other 119×44，成行排列（y=378 三列、y=535 三列…），靠几何形状分组。
- 提交按钮在该表单里**不是命名 Button**（Button 只有返回 / 关闭），由 WebView/Other 渲染 → 提交按钮识别以 OCR 文案为主，source Button 为辅。
- source XML 无 `selected` 属性 → 选中态不能靠 source 读回；选项去重按文案 label，不做二次选中态校验。

## Global Constraints

- 项目根 `E:\苹果手机自动化`；脚本目录 `tasks/录制任务/广告自动化/`；测试 `tests/`。
- 读文件 UTF-8；源文件 LF；改 `.py` 用临时 `.py` 精确替换（`io.open(..., encoding="utf-8")` + `assert s.count(old)==n` + `newline="\n"`），不用 Edit 工具直改这几个已知易报错的文件。
- 判定层 `ad_page.py` 只做判定：不 import `quick / ocr / screen / guard / handoff`，外部数据只走 `configure()` 注入，未注入降级为空不抛错。
- 词表只在 `ad_vocab.py` 定义一份，主模块与判定层从这里 import，不允许双份定义。
- 现有 34 条基线测试必须保持全绿；夹具 `tests/fixtures/pages.json` 里 `landing / meituan_lead / groupon / chat / location` 的 `expect_type` 与 `expect_caps` 不得变。
- 真机 8100：iPhone 11，414×896；测试命令 `cd E:\苹果手机自动化; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`。
- 不回退到「咨询判定收窄」：本计划只收紧表单误报，不改 consult 识别口径。
- 临时探针脚本 / 截图放 `%TEMP%`，用完即删，不进项目目录。

## Review Focus

1. **封闭 WebView 提交按钮抓不到节点**：提交按钮主要靠 OCR 文案识别；source 为空时结构证据走 OCR 占位词 / 协议行 / 成行卡片组，不能因为 `nodes=[]` 就漏判真表单。对应测试：Task 2 路径 B 用例。
2. **落地页咨询裸入口不能翻成表单**：只有「免费预约 / 立即预约 / 免费咨询 / 咨询 / 了解详情」这类 CTA，没有提交按钮、也没有结构证据时 `form=False`。对应测试：Task 2 consult-only 用例；夹具 landing/meituan_lead 回归。
3. **隐藏层 / 屏外节点不许参与结构统计**：`visible="false"` 节点、越界坐标节点一律过滤；商户列表底部隐藏电话框不能强行触发表单。对应测试：Task 1 visible 过滤 + Task 2 aggregate 用例。
4. **进表闸门必须在任何点击之前生效**：误判页不允许点到第一个选项 / 字段；闸门失败直接 `return False`。对应测试：Task 4 no-tap 用例。
5. **历史脱敏电话不许留资**：残留值先清空再逐字符输入；11 位读回校验；拿不到句柄宁可跳过不拼脏号（现有行为保留并钉住）。
6. **二次复核不能重复提交**：`do_form` 新帧复核一次；同一广告 `ad["form"] < MAX_FORM` 的既有上限不变。

---

### Task 1: 词表拆分 + 节点 visible 过滤

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_vocab.py`
- Modify: `tasks/录制任务/广告自动化/广告咨询.py`（`_xml_nodes` 解析 `visible`）
- Test: `tests/test_ad_lead_consensus.py`（新建）

**Interfaces:**
- Produces（`ad_vocab.py`）:
  - `FORM_SUBMIT_WORDS: list[str]` — 表单提交动作文案：提交 / 立即提交 / 确认提交 / 确定 / 下一步 / 提交需求 / 获取方案 / 定制报价 / 获取报价 / 获取底价 / 获取购车 / 获取名额 / 预约报名 / 获取1v1 / 落地方案 / 同意并获取 / 一键提交 / 一键报名 / 获取资料 / 预约到店。
  - `FORM_FIELD_LABELS: list[str]` — 字段标签词：姓名 / 手机 / 电话 / 联系方式 / 称呼 / 预算 / 城市 / 车系 / 户型 / 风格 / 婚期 / 人数 / 面积 / 部位 / 症状 / 品牌 / 门店 / 收入 / 职业 / 学历 / 意向。
  - `LIST_FILTER_WORDS: list[str]` — 列表 / 筛选噪音词：全部分类 / 全部 / 筛选 / 综合 / 综合排序 / 排序 / 品牌 / 价格 / 距离 / 好评 / 距离最近 / 最多收藏 / 区域 / 车型。
  - `AGREEMENT_WORDS: list[str]` — 从主模块迁到词表：已阅读并同意 / 阅读并同意 / 阅读并接受 / 隐私协议 / 用户协议 / 隐私保护协议 / 保护协议。
  - 扩充 `FIELD_SKIP`：城市 / 地区 / 区县 / 门店 / 车型 / 日期 / 时间 / 品牌 / 选择门店 / 预约时间。
- Produces（`_xml_nodes`）: 节点 dict 增加 `visible: bool`；`visible="false"` 的节点不进返回列表；坐标越界（x 8–406、y 100–850）的可编辑控件另行标记，结构统计时不计入屏内证据。
- Consumes: 无。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_ad_lead_consensus.py
import unittest, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _helper as H
import ad_vocab as V

class VocabSplitTest(unittest.TestCase):
    def test_submit_excludes_consult_cta(self):
        for w in ("免费预约", "立即预约", "免费咨询", "咨询", "了解详情"):
            self.assertNotIn(w, V.FORM_SUBMIT_WORDS)

    def test_field_labels_and_filter_words(self):
        self.assertIn("手机号", V.FORM_FIELD_LABELS)
        self.assertIn("全部分类", V.LIST_FILTER_WORDS)

class NodeVisibleTest(unittest.TestCase):
    def test_invisible_node_dropped(self):
        ad = H.load_main()
        ad._source_xml = lambda: (
            '<XCUIElementTypeTextField type="XCUIElementTypeTextField" '
            'name="搜索" visible="false" x="0" y="0" width="100" height="30"/>')
        nodes = ad._xml_nodes()
        self.assertEqual(nodes, [], "隐藏层节点必须被过滤")
```

- [ ] **Step 2: 跑测试确认失败**（词表未定义 / 隐藏节点仍进列表）。
- [ ] **Step 3: 落地词表；`_xml_nodes` 解析并过滤 `visible`，dict 补 `visible` 字段。**
- [ ] **Step 4: 跑测试确认通过。**

Run: `cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: 原 34 条 + 新增全绿。

- [ ] **Step 5: 提交**

```bash
git add -f tasks/录制任务/广告自动化/ad_vocab.py tasks/录制任务/广告自动化/广告咨询.py tests/test_ad_lead_consensus.py
git commit -m "refactor(ad): 拆分提交/字段标签/筛选词表，source 过滤隐藏层节点"
```

---

### Task 2: 两条证据链与共识裁决（ad_page.py）

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_page.py`
- Modify: `tests/test_ad_lead_consensus.py`

**Interfaces:**
- Consumes: Task 1 词表；既有 `hit / _source_hit / _DETAIL_ENDS`。
- Produces:
  - `_submit_cta(items, nodes) -> Optional[OcrItem|node]`：屏内可见、文案命中 `FORM_SUBMIT_WORDS` 的提交主按钮；排除验证码 / 返回 / 关闭 / 咨询球 / 下载 / 抢购 / 支付 / 领福利。形状口径：OCR 短文案或 source Button/Other；主按钮宽 ≥240 或 y ≥560。
  - `_form_structure(items, nodes) -> dict`，键：`editable`（屏内可编辑控件 ≥1）、`label_pair`（字段标签 + 下方 60pt 内控件）、`agreement`（协议行 + 同行左侧 ≤40 勾选控件）、`option_row`（同行 ≥2 等宽卡片）、`ocr_hint`（source 空时 OCR 占位 / 协议 / 卡片组兜底）。
  - `is_lead_form(items, nodes) -> bool`：裁决规则见下。
  - `_is_lead_form(nodes, items)` 保留为 `is_lead_form(items, nodes)` 的兼容包装，既有调用点不动。

**裁决规则（锁死）:**
1. `listish` 为真（≥2 个 `_DETAIL_ENDS` 入口 / ≥2 条评价评分 / 成行命中 `LIST_FILTER_WORDS`）→ 直接 `False`。
2. **主路径**：`_submit_cta` 命中，且 `_form_structure` 任一项为真 → `True`。
3. **大表兜底**：source 屏内可编辑控件 ≥2（多字段大表，提交按钮被 WebView 盖住没读到）→ `True`。
4. 其余一律 `False`：裸咨询 CTA、单个专属词、隐藏框、列表筛选条都不构成表单。
5. `identify()` 的 `caps["form"]` 改用 `is_lead_form`；`classify()` 的 lead 分支保留落地页入口识别（夹具 `landing/meituan_lead` 仍返回 `lead`，真正填不填表由 Task 3 复核闸门兜底）；`listish` 页优先归 aggregate，不进 lead。

- [ ] **Step 1: 写失败测试**

```python
class LeadVerdictTest(unittest.TestCase):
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
        # source 为空：提交按钮 OCR + 协议行 + 占位提示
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
```

- [ ] **Step 2: 跑测试确认失败**（旧宽松规则放行 / 新函数未定义）。
- [ ] **Step 3: 实现 `_submit_cta / _form_structure / is_lead_form`，接线 `identify` 与 `classify`。**
- [ ] **Step 4: 跑全量基线，5 张夹具期望不变。**

Run: `cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: 全绿。

- [ ] **Step 5: 提交**

```bash
git add -f tasks/录制任务/广告自动化/ad_page.py tests/test_ad_lead_consensus.py
git commit -m "feat(ad): 表单判定=提交按钮+结构证据共识，列表筛选页排除"
```

---

### Task 3: 主流程二次复核闸门（广告咨询.py）

**Files:**
- Modify: `tasks/录制任务/广告自动化/广告咨询.py`
- Test: `tests/test_ad_lead_consensus.py`

**Interfaces:**
- Consumes: Task 2 `is_lead_form`；既有 `do_form / handle_lead / shot_items / _xml_nodes`。
- Produces:
  - `do_form(page)` 入口：`time.sleep(0.5)` 等页面落定，重新 `shot_items()` + `_xml_nodes()` 取新帧，`is_lead_form(new_items, new_nodes)` 不通过则记日志并返回 `False`，不调用 `handle_lead`。
  - `AGREEMENT_WORDS / FIELD_SKIP / FORM_FIELD_LABELS` 从词表再导出，主模块不自带双份（保留 `hasattr` 名，避免 `ad_lead` 注入断链）。

- [ ] **Step 1: 写失败测试**

```python
class DoFormGateTest(unittest.TestCase):
    def test_bails_on_non_lead_fresh_frame(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        ad.shot_items = lambda: [H.Item("免费预约", (207, 760))]
        ad._xml_nodes = lambda: []
        called = []
        ad.handle_lead = lambda: called.append(1) or True
        self.assertFalse(ad.do_form(None))
        self.assertEqual(called, [], "非表单页不允许进入填表")

    def test_enters_when_verdict_passes(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        ad.shot_items = lambda: [H.Item("请输入您的手机号", (207, 500)),
                                 H.Item("获取1v1定制方案", (207, 760))]
        ad._xml_nodes = lambda: []
        ad.handle_lead = lambda: True
        self.assertTrue(ad.do_form(None))
```

- [ ] **Step 2: 跑测试确认失败。**
- [ ] **Step 3: 实现二次复核；词表迁移再导出。**
- [ ] **Step 4: 跑全量测试全绿。**
- [ ] **Step 5: 提交**

```bash
git add -f tasks/录制任务/广告自动化/广告咨询.py tests/test_ad_lead_consensus.py
git commit -m "feat(ad): do_form 新帧二次复核，非表单页不进填写流程"
```

---

### Task 4: 填写模块安全闸门与选项收紧（ad_lead.py）

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_lead.py`
- Test: `tests/test_ad_lead_consensus.py`

**Interfaces:**
- Consumes: Task 2 `is_lead_form`（经主模块注入进 `ad_lead` 依赖表）；既有 `_ocr_option_rows / _under_form_title / used_opt_names / tapped_pts`。
- Produces:
  - 入口闸门：`handle_lead` 开头取当前帧 `items/nodes`，`is_lead_form` 不通过 → 记日志 `非表单页，跳过填表` 并 `return False`，**不产生任何点击**。
  - 选项行资格：`LIST_FILTER_WORDS` 命中的文案不作为选项；筛选项行必须仍满足「上方 22–115pt 有表单标题」；商户行噪音（评分 / 距离 / ¥ / 预约）继续排除。
  - 空转停止：连续两屏 `tapped_pts` 与 `filled_fields` 都零增长、且当前帧找不到提交 CTA → 提前 `return False`，不再继续下滑。
  - 依赖表 `_NEED` 补上 `is_lead_form`；`bind()` 缺依赖报错不变。

- [ ] **Step 1: 写失败测试**

```python
class LeadFillGuardTest(unittest.TestCase):
    def _ad_stub(self, items_seq):
        ad = H.load_main()
        taps = []
        ad.quick = type("Q", (), {"tap2": staticmethod(lambda *a: taps.append(a)),
                                  "keyboard_shown": staticmethod(lambda: False)})
        ad.shot_items = lambda: items_seq.pop(0) if items_seq else []
        ad._xml_nodes = lambda: []
        ad.log = lambda *a, **k: None
        ad.GUARD = type("G", (), {"check_and_handle": staticmethod(lambda *a: None)})
        return ad, taps

    def test_guard_bails_without_any_tap(self):
        ad, taps = self._ad_stub([[H.Item("全部分类", (100, 200)),
                                    H.Item("综合", (200, 200)),
                                    H.Item("免费预约", (207, 760))]])
        self.assertFalse(ad.handle_lead())
        self.assertEqual(taps, [], "误判页一次都不许点")
```

- [ ] **Step 2: 跑测试确认失败**（闸门不存在 / 会点选项）。
- [ ] **Step 3: 实现入口闸门、筛选词排除、两屏零增长停止条件；补 `_NEED` 注入。**
- [ ] **Step 4: 跑全量测试全绿。**
- [ ] **Step 5: 提交**

```bash
git add -f tasks/录制任务/广告自动化/ad_lead.py tests/test_ad_lead_consensus.py
git commit -m "fix(ad): 填表入口安全闸门 + 筛选条排除 + 连续空转停止"
```

---

### Task 5: 全量离线验证与真机验收清单

**Files:**
- 不改代码；验收记录补到 `docs/superpowers/plans/2026-12-07-one-ad-per-round.md` 末尾执行记录。

- [ ] **Step 1: 离线全量**

Run: `cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: 全绿，无报错、无 pytest 依赖。

- [ ] **Step 2: 真机 8100 验收（用户盯真机跑）**

  - 落地页只有「免费预约 / 咨询」裸 CTA：不进填表，consult/browse 路径正常。
  - 商户列表 / 筛选条页：不勾「全部分类 / 综合」类筛选项。
  - 真婚纱 / 口腔 / 汽车留资表单：字段照常填、选项照常勾、协议自动勾、提交按钮静止后 OCR 定位点中。
  - 历史脱敏电话被重填或跳过，不拼脏号。
  - 误判页闸门日志可见「非表单页，跳过填表」，且无后续点击日志。

- [ ] **Step 3: 清理 `%TEMP%` 探针脚本与截图，提交计划文档更新**

```bash
git add -f docs/superpowers/plans/2026-12-07-lead-form-consensus.md
git commit -m "docs(ad): 表单提交按钮+结构证据判定方案及真机验收记录"
```

## Self-Review 备注

- **Spec coverage:** 提交按钮证据（Task 2 `_submit_cta`）、source 结构证据（Task 2 `_form_structure`）覆盖判定加固；Task 3 复核闸门拦截误进入；Task 4 填写侧不误点；Task 1 词表与节点可见性是两者前提。
- **类型一致:** `is_lead_form(items, nodes)` 判定层定义，主模块 / `ad_lead` 经注入调用，签名统一；`_is_lead_form` 仅作兼容包装。
- **未覆盖风险:** 真机新行业表单的字段标签可能仍需补词表；按 Task 5 真机日志再增量加词，不提前堆砌。

## 执行记录（2026-12-07）

- Task 1 词表拆分 + source 隐藏层过滤：完成，提交 `7f53d1c`。
- Task 2 两条证据链 + 共识裁决：完成，提交 `c5d3e41`；落地页咨询裸入口 / 商户列表 / 筛选条不再翻成表单。
- Task 3 `do_form` 新帧二次复核闸门：完成，提交 `c969b4b`；非表单页不进 `handle_lead`。
- Task 4 填写入口安全闸门 + 筛选词排除 + 连续两屏零进展停止：完成，提交 `81de72a`。
- 离线全量：`unittest discover` 47/47 全绿（34 条基线 + 13 条新增共识用例），不连真机。
- 真机 8100 验收：待用户盯机跑，清单见 Task 5 Step 2；验收前不补行业词表。
