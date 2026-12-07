# 广告任务脚本分层重构（判定层拆分）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `tasks/录制任务/广告咨询.py` 的页面判定层拆成独立模块，使判定逻辑不依赖 WDA/OCR 基础设施，并把词表收敛成单一来源。

**Architecture:** 三层。`ad_vocab.py` 只放词表常量（零依赖）；`ad_page.py` 放判定纯逻辑（`classify` / `identify` / 谓词），所有外部副作用通过 `configure()` 注入 provider（拉 source、裁顶部条 OCR）——模块本身不 import `quick` / `ocr` / `screen`；主文件保留抓帧、动作、流程编排，通过显式 `import` 和一次 `configure()` 接线。

**Tech Stack:** Python 3.9（`D:\python\python.exe`）、pytest（新增，仅用于回归）、现有 `core/ocr.py` 与 `core/quick.py`。

**Spec:** 本计划基于对当前代码的 AST 实测（判定闭包 30 个函数、6 处内部 I/O、25 个词表常量），无独立设计文档；实测数据见本文件 Global Constraints 与各任务 Files 段。

## Global Constraints

- **解释器**：`D:\python\python.exe`（3.9）。禁止 `match`、`X | Y` 类型注解、`dict | dict` 等 3.10+ 语法。
- **缩进 4 空格，行宽 ≤ 100 字符。**
- **每个模块顶部必须有中文 docstring**，第一句写职责，第二段写边界（依赖什么、不依赖什么）。
- **公开函数必须有中文 docstring**，写清参数、返回、副作用；私有函数/常量前缀 `_`；常量全大写。
- **解耦红线**：
  - `ad_vocab.py` 只能 import 标准库（当前不需要任何 import）。
  - `ad_page.py` 只能 import 标准库、`re`、`ad_vocab`。**禁止** import `quick` / `ocr` / `screen` / `guard` / `handoff`。
  - `ad_page.py` 内禁止 `time.sleep`、文件读写、`quick.*` 调用。
- **单一数据源**：一个词表只在 `ad_vocab.py` 定义一次；主文件不得再出现同名常量赋值。
- **禁止按行号做代码手术**：文件是 LF/CRLF 混行，行号会漂移。所有增删一律按函数名 / 唯一代码片段 + AST 定位（已有 3 次因行号/混行失败的经历）。
- **每个任务结束时**：`D:\python\python.exe -m py_compile <改动的文件>` 通过，且 `D:\python\python.exe -m pytest tests -q` 全绿。
- **提交信息格式**：`refactor(ad): <做了什么>`，中文正文，一次任务一次提交。

## Review Focus

以下 5 类是最容易在拆分中出错、且现有测试未必覆盖的情况，每条都要有对应断言：

1. **不传 nodes 时的 source 兜底**：`classify(items)` 现在会自动拉一次 source（10 秒）。拆分后若 provider 未注入就静默当成 `[]`，H5 页识别会退化且不报错。→ Task 3 必须有 `configure()` 缺 provider 时显式降级日志的断言。
2. **顶部条 OCR 的缺失路径**：`identify` 依赖 `_capsule_zone_text()` 判断胶囊被视频大字压住的情况。provider 为 None 时若抛异常，整轮崩在识别阶段。→ Task 3 断言 provider 为 None 时 `identify` 正常返回。
3. **词表双份**：搬走后再在主文件残留同名常量，两份不同步。→ Task 2 断言主文件顶层 `Assign` 里不再有这些名字。
4. **`_is_pay` / `_is_goods` 的默认参数**：现在 `items=None` 会自己截图；去掉默认后若有调用方漏传，运行时 TypeError。→ Task 3 断言 `inspect.signature` 里无默认值，且全项目调用点都传参。
5. **循环 import**：`ad_page` 被主文件顶层 import，若 `ad_page` 反向 import 主文件会启动即挂。→ Task 3 断言 `ad_page` 的 `sys.modules` 依赖里不含主模块。

---

### Task 1: 测试基建与当前行为快照

**Files:**
- Create: `tests/conftest.py`
- Create: `tests/test_ad_recognize.py`
- Create: `tools/dump_fixtures.py`
- Create: `tests/fixtures/pages.json`（由脚本生成，提交入库）

**Interfaces:**
- Consumes: 当前版本 `广告咨询.py` 的 `classify(items, nodes=None)`、`identify(page)`、`_is_capsule_text`、`_capsule_pending`
- Produces: `tests/fixtures/pages.json` —— 结构 `[{name, image, zone, items: [{text, x, y}], nodes: [], expect: {caps 或 type}}]`，后续每个任务跑它做回归

- [ ] **Step 1: 安装 pytest**

Run: `D:\python\python.exe -m pip install pytest -q`
Expected: 无报错；`D:\python\python.exe -m pytest --version` 输出 `pytest 7.x` 或更高

- [ ] **Step 2: 写夹具导出脚本 `tools/dump_fixtures.py`**

职责：对 4 张历史截图跑一次真实 OCR，把 items 与当前 caps 快照写成 JSON。

截图清单（绝对路径，缺一张就报错退出，不允许静默跳过）：

| name | 路径 | 用途 |
|---|---|---|
| `groupon` | `C:\Users\熊非凡\AppData\Local\Doubao\User Data\ClipboardTemp\6c707fd5-1c26-4d48-a458-0b112ca3771a.png` | 团购列表页，期望 `blocked=goods` |
| `chat` | `...\ClipboardTemp\0a38de99-6367-4aff-81e2-1796db488399.png` | 百度系客服会话，期望 `consult=True` |
| `location` | `...\ClipboardTemp\3b10f4d9-fc00-4674-bfe5-ea0ba074915e.png` | 系统定位弹窗，期望 `handle_popup` 命中 location |
| `landing` | `...\ClipboardTemp\5e491d0f-5943-47d7-915d-c1f31b8119a6.png` | 月子中心落地页，期望 `consult=True` |

脚本要点：
- 用 `importlib.util.spec_from_file_location("ad", ...)` 加载主模块（不注册 sys.modules）
- 对每张图 `ocr_mod.recognize(data)` 取真实 items，序列化为 `{"text": it.text, "x": it.center[0], "y": it.center[1]}`
- 调 `identify({"items": its, "nodes": []})` 存 `expect.caps`；`classify(its, [])` 存 `expect.type`
- zone 字段写 `""`（真实运行时才有值；测试用 mock 注入）

- [ ] **Step 3: 写 `tests/conftest.py`**

提供两个 fixture：
- `load_pages()`：读 `fixtures/pages.json`，把 `{text,x,y}` 还原成轻量对象（`.text` / `.center` 元组属性）
- `ad_module()`：用 spec 方式加载主模块，**每个测试用独立模块实例**，避免测试间状态串味

- [ ] **Step 4: 写 `tests/test_ad_recognize.py`**

断言 6 条（对应 fixture 的 4 页 + 2 个纯函数）：

```python
def test_groupon_page_is_goods(load_pages, ad_module):
    p = load_pages["groupon"]
    assert ad_module.identify({"items": p.items, "nodes": []})["blocked"] == "goods"

def test_chat_page_is_consult(...):
    assert caps["consult"] is True

def test_landing_page_is_consult(...): ...

def test_capsule_pending_text():
    assert ad_module._capsule_pending("20s后可领取765金币 ×") is True
    assert ad_module._capsule_pending("已成功领取") is False
```

- [ ] **Step 5: 跑测试，确认全绿**

Run: `D:\python\python.exe -m pytest tests -q`
Expected: `4 passed`（或 6 passed，取决于拆分粒度）。**必须是绿的**——基线来自当前生产代码，红说明测试写错了。

- [ ] **Step 6: 提交**

```bash
git add tests tools
git commit -m "test(ad): 加判定层回归基线（4 张真实截图 OCR 夹具 + caps 快照）"
```

---

### Task 2: 抽出 `ad_vocab.py`（词表单一来源）

**Files:**
- Create: `tasks/录制任务/ad_vocab.py`
- Modify: `tasks/录制任务/广告咨询.py`（删除词表定义，改为 import）

**Interfaces:**
- Produces: 25 个常量，名字与值完全不变
  ```
  CONSULT_ONLY, FIELD_NAME, FIELD_PHONE, GOODS_WORDS, LIVE_OCR_STRONG, LIVE_OCR_WEAK,
  LIVE_SOURCE_WORDS, LOGIN_WORDS, PAY_WORDS, RESUME_WORDS, ROW_TOL, SUBMIT_WORDS,
  WATCH_PROMO_WORDS, _APPSTORE_WORDS, _APP_CTA_WORDS, _CAPSULE_COUNT_RE, _CHAT_WORDS,
  _DETAIL_ENDS, _EMPTY_WORDS, _KS_WEB_WORDS, _LEAD_WORDS, _PHONE_WORDS, _RULES_WORDS,
  _TITLE_MARKS, _WELFARE_BTNS
  ```

- [ ] **Step 1: 写失败测试**

在 `tests/test_ad_recognize.py` 追加：

```python
def test_vocab_module_is_single_source():
    import ad_vocab
    assert ad_vocab.GOODS_WORDS == [...]      # 与现主文件逐项相等
    assert "立即抢购" in ad_vocab.GOODS_WORDS
```

Run: `D:\python\python.exe -m pytest tests/test_ad_recognize.py::test_vocab_module_is_single_source -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'ad_vocab'`

- [ ] **Step 2: 生成 `ad_vocab.py`**

用脚本按 AST 把这 25 个 `Assign` 节点原样复制（保持多行格式与注释），顶部写：

```python
# -*- coding: utf-8 -*-
"""页面判定用词表。

全部是纯数据：不含逻辑、不做 I/O、不 import 任何本项目模块。
改词表只改这里；主文件与 ad_page.py 都从这里 import，避免两份不同步。
"""
```

- [ ] **Step 3: 主文件改为 import**

在 `广告咨询.py` 顶部（`import ad_lead` 之前）加显式导入，一次列全 25 个名字，每行 3~4 个；删除原有定义块。

- [ ] **Step 4: 断言主文件不再定义这些常量**

在测试里加：

```python
def test_main_has_no_duplicate_vocab():
    src = open(MAIN_PATH, encoding="utf-8").read()
    tree = ast.parse(src)
    defined = {t.id for n in tree.body if isinstance(n, ast.Assign)
               for t in n.targets if isinstance(t, ast.Name)}
    assert not (defined & set(ad_vocab.__dict__)), "词表出现双份定义"
```

Run: `D:\python\python.exe -m pytest tests -q`
Expected: 全绿

- [ ] **Step 5: 提交**

```bash
git add tasks/录制任务/ad_vocab.py tasks/录制任务/广告咨询.py tests
git commit -m "refactor(ad): 词表收敛到 ad_vocab.py（25 个常量，值不变）"
```

---

### Task 3: 抽出 `ad_page.py`（判定层，provider 注入）

**Files:**
- Create: `tasks/录制任务/ad_page.py`
- Modify: `tasks/录制任务/广告咨询.py`（搬走 28 个判定函数，末尾 `configure()` 接线）

**Interfaces:**
- Produces:
  ```python
  def configure(*, nodes_fn=None, zone_fn=None): ...
      """注入判定层需要的外部数据源。
      nodes_fn: () -> list[dict]   WDA source 节点（10 秒级，仅在调用方未提供 nodes 时用）
      zone_fn:  () -> str          顶部状态条 OCR 文本（约 0.4 秒）
      两者为 None 时对应能力降级：nodes 当空列表、zone 当空串。
      """

  def classify(items, nodes=None): ...        # 签名不变，返回值语义不变
  def identify(page): ...                     # page: {"items": [...], "nodes": [...]}
  def _capsule_from_nodes(nodes=None): ...
  def _is_pay(items): ...                     # 去掉默认值，必须传参
  def _is_goods(items): ...
  ```
- Consumes: `ad_vocab` 的 25 个常量

- [ ] **Step 1: 写失败测试**

```python
def test_ad_page_has_no_infra_imports():
    import ast, pathlib
    src = pathlib.Path(AD_PAGE).read_text(encoding="utf-8")
    tree = ast.parse(src)
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not (mods & {"quick", "ocr", "screen", "guard", "handoff"})

def test_ad_page_works_without_providers(load_pages):
    ad_page.configure(nodes_fn=None, zone_fn=None)
    caps = ad_page.identify({"items": load_pages["groupon"].items, "nodes": []})
    assert caps["blocked"] == "goods"
```

Run: 两条都 FAIL（模块不存在）

- [ ] **Step 2: 生成 `ad_page.py`**

按 AST 复制 28 个判定函数（`classify`、`identify` 及其闭包，排除仍属 I/O 的 `shot_items` / `_xml_nodes` / `_source_xml` / `_capsule_zone_text`），文件头：

```python
# -*- coding: utf-8 -*-
"""页面判定层：给定一帧 OCR 结果 + source 节点，回答「这页能做什么」。

纯粹做判定，不抓图、不点击、不 sleep。需要外部数据时只通过 configure()
注入的 provider 取，provider 未注入就降级（nodes=[]、zone="" ），绝不崩。
"""
```

三处改造点（必须按此改，其余逐字搬运）：

1. `classify` 内 `if nodes is None: nodes = _xml_nodes()` →
   `if nodes is None: nodes = _nodes_provider() if _nodes_provider else []`
2. `_capsule_from_nodes` 内 `nodes = nodes if nodes is not None else _xml_nodes()` → 同上
3. `identify` 内 `if _is_capsule_text(_capsule_zone_text())` →
   ```python
   _zone = _zone_provider() if _zone_provider else ""
   if _zone and _is_capsule_text(_zone):
   ```

- [ ] **Step 3: 主文件接线**

在 `广告咨询.py` 末尾（`_ad_lead.bind(globals())` 旁边）加：

```python
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ad_page as _ad_page
_ad_page.configure(nodes_fn=_xml_nodes, zone_fn=_capsule_zone_text)
classify = _ad_page.classify
identify = _ad_page.identify
```

并把主文件里被搬走的判定函数删除（保留 `shot_items` / `_xml_nodes` / `_source_xml` / `_capsule_zone_text`）。

- [ ] **Step 4: 跑回归 + 等价性检查**

Run: `D:\python\python.exe -m pytest tests -q`
Expected: 全绿（快照来自拆分前，green 即行为未变）

再跑一次 AST 等价检查：对 `classify` / `identify` / `_capsule_from_nodes` 三个函数，比对 `ast.dump(include_attributes=False)`；唯一允许的差异是 Step 2 列出的三处，其余必须一致。

- [ ] **Step 5: 提交**

```bash
git add tasks/录制任务/ad_page.py tasks/录制任务/广告咨询.py tests
git commit -m "refactor(ad): 判定层拆到 ad_page.py，I/O 改 provider 注入"
```

---

### Task 4: 主文件清理与全量验证

**Files:**
- Modify: `tasks/录制任务/广告咨询.py`

- [ ] **Step 1: 静态检查三连**

```bash
D:\python\python.exe -m py_compile "tasks\录制任务\广告咨询.py" "tasks\录制任务\ad_page.py" "tasks\录制任务\ad_vocab.py"
D:\python\python.exe %TEMP%\check_kwargs.py
D:\python\python.exe -m pytest tests -q
```

Expected: 编译无输出、`没有参数不匹配的调用`、测试全绿

- [ ] **Step 2: 死代码扫描（注意新模块入口）**

跑可达性分析时，根集合必须包含 `ad_page` 暴露的公开名字与 `ad_lead._NEED`，否则会把被新模块使用的函数误判成死代码。

Expected: 无「活代码引用」告警；确实为零可达的才删。

- [ ] **Step 3: 真机冒烟**

```bash
$env:WDA_BASE='http://127.0.0.1:8100'; $env:WDA_UDID='00008030-001E44DE02D0802E'
D:\python\python.exe -c "...加载主模块; print(identify({'items': shot_items(), 'nodes': []}))"
```

Expected: 打印出 caps；不抛 `AttributeError`（provider 未注入的迹象）；耗时与拆分前同量级（一帧 3~5 秒）

- [ ] **Step 4: 记录瘦身结果**

Run: `wc -l` 等价命令统计 3 个文件行数
Expected: `广告咨询.py` < 2700 行；`ad_page.py` 600~750 行；`ad_vocab.py` 120~180 行

- [ ] **Step 5: 提交**

```bash
git add -f "tasks/录制任务/广告咨询.py"
git commit -m "chore(ad): 主文件清理，判定层拆分后全量验证通过"
```

---

### Task 5: 推送与使用说明

**Files:**
- Modify: `tasks/录制任务/广告咨询.py`（顶部 docstring 增加模块结构说明）

- [ ] **Step 1: 更新主文件 docstring 的「结构分四层」段落**

改为五层：`ad_vocab`（词表）→ `ad_page`（判定）→ `observe/identify`（抓帧）→ `do_*`（动作）→ `run_ad`（编排）。

- [ ] **Step 2: 提交并推送**

```bash
git add -f "tasks/录制任务/广告咨询.py"
git commit -m "docs(ad): 更新模块分层说明"
git push origin HEAD
```

- [ ] **Step 3: 验收清单**

- `pytest tests -q` 全绿
- 真机跑一轮任务，日志里出现 `--- 第 N 轮开始 ---` 且能正常走到 `goods 页：…先退回播放页`
- `广告咨询.py` 行数 < 2700

---

## 执行顺序与回滚

任务必须按 1→2→3→4→5 顺序执行（每个任务都依赖前一个的产物）。

任一步测试转红，`git checkout -- tasks/录制任务/广告咨询.py` 回滚该任务的全部改动，不要带着红灯往前走。

`tasks/录制任务/` 在 `.gitignore` 里，所有提交必须带 `-f`。

---

## 执行记录（2026-12-07，已落地）

与计划的偏离：
- 测试框架用**标准库 unittest**，不装 pytest（保持环境不动）。
- Task 4 / Task 5 合并为一次验证 + 一次文档提交。

提交序列：
| commit | 内容 |
|---|---|
| ab961ea | 回归基线：4 张真实截图夹具 + 10 条断言 + tools/dump_fixtures.py |
| 08ce2a1 | 词表收敛到 ad_vocab.py（25 常量） |
| 7f8bef9 | 判定层拆到 ad_page.py（26 函数，6 处 I/O 改 provider） |
| 8532844 | 结构说明改为五层 |

验证结果：
- unittest 14 条全绿，0.15s，不依赖真机。
- ad_page 模块级 import 只有 `re` 和 `ad_vocab`；无 sleep / 截图 / open。
- 新旧代码在 18 组输入（4 张截图 × 3 种胶囊文案 + 2 组合成 source 轨）上输出逐字段相等。
- 真机只读冒烟：items=9 / nodes=99 / zone 读得到，classify 与 identify 正常返回。
- 可达性：主文件 98 个函数全可达，无死函数、无死常量。
- 行数：广告咨询.py 3434 → 2916；ad_page.py 545；ad_vocab.py 116。
