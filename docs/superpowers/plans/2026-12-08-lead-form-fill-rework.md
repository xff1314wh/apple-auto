# 留资表单填写加固 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修掉 H5 留资表"进得去、填不全、还误点选项当提交"的问题：选项按字段块归属（兼容折行）、必选字段不漏识别、提交按钮不再被选项文案误伤、提交前校验必填完成度，缺项如实认输而不是谎报成功。

**Architecture:** 填写主流程仍在 `ad_flow/forms.py` 的 `do_form`，识别结果由 `scan()` 产出；把现在"首屏一把扫 source 几何组"改为"字段块纵向模型：标题 + 下方到下一标题之间的选项/输入框"，折行卡片同属一块；提交钮识别加排除词、全等匹配和形状校验；`do_form` 增加分段滚动遍历和提交前必填校验。判定层 `ad_page.py` 不回填，表单闸门口径不变。

**Tech Stack:** Python 3.9，标准库 `unittest`（本机无 pytest，禁止安装）；WDA 真机仅最后验收，离线测试不连设备。

## 真机 source/OCR 实测事实（方案依据，美团种植牙表单，iPhone 11 414×896）

- 前台 `com.jiangjia.gif`；source 34KB、67 节点；选项全部是 `StaticText`（外包 Other 容器、name 为空），**无 TextField、无提交按钮节点**。
- 字段纵向布局（标题 y / 卡片 y）：
  - 城市 y321，值「杭州市 >」（下拉已选，不算选项组）
  - 年龄 y357：`40岁以内/40-50岁/50-60岁` y400，`60岁以上` y453（折行第 4 张）
  - 数量 y514：`1-3颗/4-6颗/6颗以上` y557，`不确定` y609（折行第 4 张）
  - 预算 y671：`5千以内/5千-1万/1-2万` y714，`2万以上` y766（折行第 4 张）
  - 时间 y827：`6个月内/1年以内/1年以上` y870
- 星号 `*` 是独立 `StaticText`（x26），标题文字在其右侧同一 y，两者分离成两个节点。
- 下滑一次（swipe 760→360）画面未滚动，下半屏手机号框/提交钮在 source 与 OCR 中都不可见；滚动有效性需真机复验。
- source 无 `selected/checked` 属性，选中态不能从节点读回。

## 已确诊的失效点（对照 `forms.py` 现行代码）

1. **折行选项被丢**：`_scan_groups`（781-815）按 `_ROW_DY=16` 聚行，折行卡片 y 差 ~53 被拆成单行，`len(row)<2` 丢弃 → 60岁以上 / 不确定 / 2万以上 全部漏掉。
2. **「数量」字段整组漏识别**：`_scan_fields`（731-764）+ `field_kind`/`_is_title_text` 的标题词表无「数量」；星号又是独立节点，标题文字不带 `*` → 「需要种植牙齿数量」字段被丢，其组没有 owner，整组不点。
3. **提交钮被「不确定」误命中**：`_hit_submit`（113-127）/ `_find_submit_node`（93-110）第三档宽词表用子串匹配，`SUBMIT_WORDS` 里的「确定」命中「不确定」；日志提交点 (81,610) 正是「不确定」(82,611)。无形状/位置校验。
4. **手机号框漏填**：`_scan_textfields`（856-875）只认 source TextField（本页没有）；`_scan_ocr_fields`（834-853）占位词轨覆盖不足，框在屏外时拿不到。
5. **谎报成功**：`do_form`（1086-1095）找到任意候选钮就点并 `return {"ok": True, "reason": "submitted"}`，不校验必选项是否都有值、手机号是否已填；点错按钮也报成功。
6. **屏外字段/钮漏**：`do_form`（1057）只下滑一次，无"滚到出现手机号框/提交钮为止"的遍历，swipe 没滚起来也不感知。

## Global Constraints

- 项目根 `E:\苹果手机自动化`；脚本目录 `tasks/录制任务/广告自动化/`；测试 `tests/`。
- 读文件 UTF-8；源文件 LF；改 `.py` 用临时 `.tmp_patch.py` 精确替换（`io.open(..., encoding="utf-8")` + `assert s.count(old)==n` + `newline=""`），Edit 工具对这批中文路径已知会报未读。
- 词表只在 `ad_vocab.py` 定义一份，`forms.py`/`ad_page.py` 从这里 import，不双份定义；只补真机实测出现过的词，不脑补通用词表。
- 判定层 `ad_page.py` 不 import `quick/ocr/screen/guard`；本计划不改表单闸门 `is_lead_form` 口径。
- 现有 46 条基线测试必须保持全绿；离线测试用 `tests/_helper.py` 的 `Item` 构造 nodes/items，不连真机。
- 既有口径保留：点到**合格**提交钮后不等成功文案直接返回；表单不做兜底重试/退格重打；填手机号只走 click→keys（已砍 set_value/clear）。
- 临时探针脚本/帧放项目根 `.tmp_*`，用完即删，不进 git。
- 真机验收：iPhone 11，414×896，WDA 8100；测试命令 `cd E:\苹果手机自动化; D:\python\python.exe -B -m unittest discover -s tests -q`（末尾看 OK，PowerShell exit 1 是 stderr 被当错误）。

## Review Focus

1. **折行第 4 张必须归到上一个字段块**：3+1 布局里折行卡片不能因单行被丢；同块内可任选一个未选项。对应测试：Task 2 折行归属用例。
2. **「不确定」类选项永远不能当提交钮**：含「确定/确认」的选项文案必须排除；短提交词走全等而非子串。对应测试：Task 3 排除用例。
3. **提交钮必须是底部宽钮**：屏中选项卡（窄、y<560）即使文案沾边也不算提交钮。对应测试：Task 3 形状用例。
4. **必填没填全不许报 submitted**：缺必选项或手机号时返回 incomplete/no_submit，不点错钮、不谎报。对应测试：Task 5 校验用例。
5. **封闭 WebView 无 TextField 时 OCR 占位轨仍能找到手机号框**；source 为空不能整页放弃填写。对应测试：Task 4 OCR 兜底用例。
6. **滚动遍历不能死滑**：最多 3 屏、连续两屏无新字段/新钮即停；滚不动如实记录，不空转。对应测试：Task 4 停止条件用例。

---

### Task 1: 标题识别加固（合并星号节点 + 补字段词）

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_vocab.py`（字段标签词补实测词）
- Modify: `tasks/录制任务/广告自动化/ad_flow/forms.py`（`_scan_fields` 合并同行 `*` 节点；`field_kind`/`FIELD_TITLE_WORDS` 识别「数量」）
- Test: `tests/test_ad_form_fill.py`（新建）

**Interfaces:**
- Consumes: `collect.parse_nodes` 返回节点 dict（type/name/value/placeholder/center/x/y/w/h）。
- Produces: `_scan_fields(nodes)` 输出字段 dict 含 `title/y/x/value/kind/required/center`；`required=True` 仅当该字段块标题前有同行 `*` 节点。
- `field_kind(title)` 新增识别：标题含「数量」归 `text`（不塞进 phone/name/city），但要被认成字段标题。

- [ ] **Step 1: 写失败测试**
  - 构造 nodes：独立 `StaticText` `*`(26,514) + `StaticText` `需要种植牙齿数量`(97,514)，断言 `_scan_fields` 产出一条 title=`需要种植牙齿数量`、`required=True` 的字段。
  - 断言含「数量/预算/时间」的标题不会被归成 `text` 以外的错类。

- [ ] **Step 2: 跑测试确认失败**
  - `D:\python\python.exe -B -m unittest tests.test_ad_form_fill -q`，预期 FAIL：数量字段缺失 / required=False。

- [ ] **Step 3: 实现**
  - `_scan_fields`：扫到标题文字节点时，在同 y（±12）左侧找独立 `*` 节点，合并为 `required`；星号节点本身不再单独成字段。
  - 标题词表补实测词「数量」；`field_kind` 保持 phone/name/city/degree/age/skip/text 归类，「数量/预算/时间」归 `text` 但 `_is_title_text` 必须认。

- [ ] **Step 4: 跑测试通过 + 全量基线绿**
  - 新用例 PASS；`discover -s tests -q` 末尾 OK。

### Task 2: 字段块模型 + 折行选项归属

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_flow/forms.py`（`_scan_groups`/`_bind` 改为按字段块纵向归属）
- Test: `tests/test_ad_form_fill.py`

**Interfaces:**
- Consumes: Task 1 的 fields（带 y/title/required）；选项卡片节点（Other 容器或 StaticText）。
- Produces: 每个 field 的 `group` = 归属该块的全部选项卡（含折行），卡 dict 含 `label/center/w/h`；块区间为标题 y 到下一标题 y。
- 选项候选不再要求"同一行 ≥2 等宽卡"；折行卡片只要落在块纵向区间内即归属。

- [ ] **Step 1: 写失败测试**
  - 按实测坐标构造：年龄标题 y357，卡 y400 三张 + `60岁以上` y453；数量标题 y514，卡 y557 三张 + `不确定` y609。断言两块 group 各含 4 张，折行卡不丢。
  - 断言相邻块卡片不串组（年龄组不拿到数量组的卡）。

- [ ] **Step 2: 跑测试确认失败** —— 预期 FAIL：折行卡缺失。

- [ ] **Step 3: 实现**
  - 先按标题 y 排序切纵向块；块内收集所有符合选项形状的卡（宽/高沿用 `_CARD_W/_CARD_H`，StaticText 与 Other 都收）；块间按 y 边界归属，不按同行聚排。
  - 保留 `_label_in` 从卡片内取最短文案；选项噪音词（价格/距离/评分）继续排除。

- [ ] **Step 4: 跑测试通过 + 全量基线绿。**

### Task 3: 提交按钮识别加固（排除选项文案 + 全等 + 形状）

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_flow/forms.py`（`_find_submit_node`/`_hit_submit`）
- Modify: `tasks/录制任务/广告自动化/ad_vocab.py`（提交排除词）
- Test: `tests/test_ad_form_fill.py`

**Interfaces:**
- Produces: `_hit_submit(items)` / `_find_submit_node(nodes)` 只返回合格提交钮；候选判据顺序：严格全等词 → 「获取××方案」组合 → 宽词表，但都过排除词与形状校验。
- 形状口径：宽 ≥240 或 中心 y ≥560（与 `ad_page._submit_cta` 一致）；窄卡、y<560 的屏中选项直接排除。
- 排除词新增实测项「不确定」；「确定/确认/下一步」这类短词在严格组改为整条全等（strip 后 `==`），不做子串包含。

- [ ] **Step 1: 写失败测试**
  - `不确定`(82,611) 窄卡 → 两个提交查找函数都返回 None。
  - 底部宽钮 `提交`(207,760) w≥240 → 返回该项。
  - 屏中窄卡文案 `确定`(207,400) → 不命中（全等/形状排除）。

- [ ] **Step 2: 跑测试确认失败** —— 预期 FAIL：不确定被命中。

- [ ] **Step 3: 实现**
  - 候选先过排除词（不确定/验证码/下载/安装/抢购/支付…）；严格组短词全等匹配；组合判据 `_is_lead_cta` 不变；命中后再验形状，不合格换下一个候选。
  - source 轨与 OCR 轨同一套排除与形状口径。

- [ ] **Step 4: 跑测试通过 + 全量基线绿。**

### Task 4: 分段滚动遍历 + 手机号框补齐

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_flow/forms.py`（`do_form` 主循环；`_scan_ocr_fields` 占位词）
- Test: `tests/test_ad_form_fill.py`

**Interfaces:**
- Produces: `do_form` 内分段循环：扫当前屏字段 → 填未填的 option/phone/name → 下滑 → 重扫；直到出现合格提交钮，或连续两屏无新字段/新钮即停。滚动上限 3 屏。
- 手机号框识别：source TextField 优先；OCR 占位兜底（请输入/手机/电话/联系方式/称呼）；框在屏外靠滚动露出后再填。
- 填法沿用 `fill_text`（click→keys），不引入 set_value/clear/退格重打。

- [ ] **Step 1: 写失败测试**
  - mock `collect.nodes/shot_items`：首屏只有选项组，第二屏才出现 `请输入您的手机号` 占位项 + 提交钮；断言手机号在第二屏被识别并进入待填列表，不是首屏放弃。
  - 滚动停止：连续两屏 fields 与提交钮都无新增 → 不再 swipe；swipe 调用次数 ≤3。

- [ ] **Step 2: 跑测试确认失败** —— 预期 FAIL：手机号漏 / 滚动只一次。

- [ ] **Step 3: 实现**
  - `do_form` 改循环体，抽出"扫一屏 → 填本屏"为可重复调用段；每屏记录已填 title/label 去重；下滑后 `_rescan` 合并新旧字段，不重复点已填项。
  - OCR 占位词补足手机号/电话/联系方式；TextField 与 OCR 轨结果合并去重。

- [ ] **Step 4: 跑测试通过 + 全量基线绿。**

### Task 5: 提交前必填校验 + 成功口径

**Files:**
- Modify: `tasks/录制任务/广告自动化/ad_flow/forms.py`（`do_form` 提交段）
- Test: `tests/test_ad_form_fill.py`

**Interfaces:**
- Produces: 提交前校验：所有 `required=True` 的 option 块已有选中记录、phone 块已填；缺项则继续 Task 4 的滚动/补齐循环；补不齐返回 `{"ok": False, "reason": "incomplete", "filled": filled}`。
- 只有 Task 3 认定的合格提交钮存在且必填齐全，才点击并返回 `{"ok": True, "reason": "submitted", "filled": filled}`；点钮后不等成功文案（既有口径）。

- [ ] **Step 1: 写失败测试**
  - 构造：年龄/预算/时间块未选、无手机号，出现底部提交钮 → 不点、返回 `incomplete`，taps 不含提交坐标。
  - 构造：必选项都已记录选中、phone 已填、底部合格钮在 → 点钮并返回 `submitted`。

- [ ] **Step 2: 跑测试确认失败** —— 预期 FAIL：缺项也返回 submitted。

- [ ] **Step 3: 实现**
  - 提交段先过校验；缺项记入 filled 现状并回到滚动补齐；超过 Task 4 屏数上限仍缺，返回 incomplete。
  - 不新增页面回退/重试；协议勾选 `_agree` 维持现有行为。

- [ ] **Step 4: 跑测试通过 + 全量基线绿。**

### Task 6: 真机验收

**Files:** 无代码改动（验收）。

- [ ] **Step 1: 重插线 / `wda_up.py --force` 恢复 8100 连通，进美团种植牙同类留资表。**
- [ ] **Step 2: 逐屏核对**：四个选项块（年龄/数量/预算/时间）各点中一个未选项；折行卡（60岁以上/不确定/2万以上）可被选到；手机号框露出后填入；提交钮点在底部宽钮而非「不确定」。
- [ ] **Step 3: 记录**：滚动是否一次滚得动；若 WebView 容器 swipe 不生效，记录落点/时长调整项，不在本轮脑补改坐标。
- [ ] **Step 4: 回归**：跑全量单测绿；确认 `tests/fixtures/pages.json` 既有 expect 未被破坏。
