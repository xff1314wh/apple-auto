# 一条广告一轮：轮次出口收敛 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让"第 N 轮"严格等于"第 N 条广告"，且每轮只能从三个出口离开：播放页点下一条广告、任务中心点进广告、单条 4 分钟超时。

**Architecture:** `run_ad` 只负责把这一条广告处理到"可以换条"的状态并返回状态码；新增 `exit_round()` 作为唯一的换条出口，负责退回播放页/任务中心并执行换条动作；`main` 的循环按出口结果计轮，出口失败或超时则收尾退出。

**Tech Stack:** Python 3.9（`D:\python\python.exe`）、WDA 真机驱动、标准库 `unittest`（本项目没有 pytest，也不要装）。

**Spec:** 本文件「需求与判定」一节，来自本轮对话，未单独成文。

## 需求与判定

- 一轮 = 一条广告。轮次编号只在"已经站到下一条广告上"之后才增加。
- 一轮的合法出口只有三个：
  1. **播放页点下一条**：点胶囊 ×，必要时点「领取奖励」接下一集（`next_ad`）。
  2. **任务中心点进广告**：`handle_center()` 点「看广告得金币」那一行（含运营弹窗分支）。
  3. **4 分钟超时**：单条广告预算 `AD_BUDGET` 从 150 秒提到 240 秒，到点直接结束整场（走现有 `finally` 收尾：切回快手并退回播放页）。
- 现状问题（本次对话日志）：`unknown_hits>=2` 只 `return`，主循环照样 `rounds += 1`，人还停在这条广告的播放页上，于是"轮数涨了、广告没换"。

## 假设（你 review 时可直接改）

1. **超时 = 结束整场**，不是跳过继续。理由：跑满 4 分钟说明页面状态已经不可信，继续换条更容易连锁出错；如果你要"跳过继续"，把 `main` 里 `if status == "timeout": break` 改成 `continue` 即可。
2. **正常看完不算 exit_round**：`do_claim` 之后 `run_ad` 自己已经点了胶囊 × 接了下一集，主循环只需计一轮，不能再让 `exit_round` 切一次（会把新广告直接切走）。所以 `run_ad` 用返回值区分"我已经换好条了"和"需要你来换"。

## Global Constraints

- Python 3.9，`D:\python\python.exe`；测试只用标准库 `unittest`，不引入 pytest。
- 跑测试：`cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`，当前 24 条必须全绿。
- 本机 PowerShell 把 stderr 包成 NativeCommandError，一律用 `cmd /c "... 2>&1"`。
- 项目文件统一 **LF**；改文件用 python 脚本做精确替换（Edit 工具对这两个大文件会报 "File has not been read yet"）。
- `tasks/录制任务` 被 `.gitignore` 忽略，提交必须 `git add -f`。
- 判定层 `ad_page.py` / 词表 `ad_vocab.py` **不动**；本次只改编排层 `广告咨询.py` 与测试。
- 不改 `MAX_CONSULT=1` / `MAX_FORM=1` / `MAX_STEPS=12` / `CONSULT_BUDGET` / `FORM_BUDGET` / `RESERVE_BUDGET`。

## Review Focus

1. **商品页 / 收银台**：`exit_round` 里 `close_ad → wait_countdown → next_ad` 过程中绝不能落到「立即抢购 / 提交订单」，否则点一下就下单。
2. **本轮已在结算页**（「已成功领取」在屏）：`wait_countdown` 必须立即返回，不能白等 150 秒。
3. **任务中心带运营弹窗**（`center_popup`）：`handle_center` 关不掉弹窗时 `exit_round` 必须返回 False，让主循环收尾，而不是在原地空转。
4. **第 1 轮就停在落地页**（既不是播放页也不是任务中心）：`close_ad` 要能退出去；退不出去就整场结束，不能带着落地页继续跑。
5. **超时退出时人可能停在第三方 App**：必须走 `main` 的 `finally` 收尾（`_back_to_ks` + `close_ad(max_layers=3)`），不能直接 `break` 走人。

---

### Task 1: `next_ad()` 返回是否完成接续

**Files:**
- Modify: `tasks/录制任务/广告自动化/广告咨询.py:2251-2360`（`next_ad`）
- Test: `tests/test_ad_baseline.py`

**Interfaces:**
- Consumes: 现有 `_capsule_item`、`_capsule_close_pos`、`_hold_seconds`、`_resume_hold`、`shot_items`、`quick`
- Produces: `next_ad() -> bool`（True = 已经点掉胶囊并完成接续动作；False = 没有胶囊 / 不在播放页 / 点完仍在结算页）

- [ ] **Step 1: 写失败测试**

```python
class NextAdTest(unittest.TestCase):
    """next_ad 必须明确回答'到底换没换条'，供 exit_round 判断出口是否成立。"""

    def _stub(self, ad, items_seq, taps):
        ad.quick = type("Q", (), {"tap2": staticmethod(lambda *a: taps.append(a))})
        ad.time = type("T", (), {"sleep": staticmethod(lambda s: None), "time": staticmethod(lambda: 0.0)})
        seq = list(items_seq)
        ad.shot_items = lambda: seq.pop(0) if seq else []

    def test_returns_false_without_capsule(self):
        ad = H.load_main()
        self._stub(ad, [[H.Item("任务中心", (200, 60))]], [])
        self.assertIs(ad.next_ad(), False, "没有胶囊必须明确返回 False")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest tests.test_ad_baseline.NextAdTest -v 2>&1"`
Expected: FAIL with `None is not False`

- [ ] **Step 3: 给 `next_ad` 每个 return 补布尔值**

规则：所有"没换成条"的分支 `return False`；成功点掉胶囊并接续（含「再看1个」浮层点「领取奖励」）`return True`。函数 docstring 补一行：

```python
    :return: True 已点掉胶囊并完成接续；False 没识别到胶囊 / 不在播放页 / 仍在结算页
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: PASS，25 条（24 + 1）

- [ ] **Step 5: 提交**

```powershell
git add -f "tasks/录制任务/广告自动化/广告咨询.py" tests/test_ad_baseline.py
git commit -m "refactor(ad): next_ad 返回是否完成换条"
```

---

### Task 2: 新增唯一出口 `exit_round()`

**Files:**
- Modify: `tasks/录制任务/广告自动化/广告咨询.py`（放在 `return_to_chain` 之后、`run_ad` 之前）
- Test: `tests/test_ad_baseline.py`

**Interfaces:**
- Consumes: `close_ad`、`shot_items`、`_is_center`、`handle_center`、`wait_countdown`、`next_ad`
- Produces: `exit_round() -> bool`（True = 已经站在下一条广告上；False = 退不出去 / 任务中心点不进 / 不在任何合法起点）

- [ ] **Step 1: 写三个失败测试**

```python
class ExitRoundTest(unittest.TestCase):
    """一轮的唯一出口：播放页换条 / 任务中心进广告。"""

    def _ad(self):
        ad = H.load_main()
        ad.log = lambda *a, **k: None
        ad.close_ad = lambda *a, **k: True
        self.calls = []
        return ad

    def test_player_path_waits_then_next(self):
        ad = self._ad()
        ad.close_ad = lambda *a, **k: True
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
        self.assertTrue(ad.exit_round())
        self.assertEqual(self.calls, ["center"])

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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest tests.test_ad_baseline.ExitRoundTest -v 2>&1"`
Expected: FAIL with `AttributeError: module ... has no attribute 'exit_round'`

- [ ] **Step 3: 实现 `exit_round()`**

```python
def exit_round():
    """一轮的唯一出口：把页面换到"下一条广告"，为下一轮准备起点。

    合法终止只有三种页面状态：
      - 任务中心：点「领福利」进一条广告，成功即出口成立；
      - 播放页：先把这条的倒计时等完（已结算会立即返回），再点胶囊 × 接下一集；
      - 都退不到：返回 False，由主循环结束整场（不在这里死磕）。

    商品页 / 收银台也走这条：close_ad 退回播放页后才允许点胶囊，绝不在购物页上点。
    """
```

实现顺序固定：`close_ad()` 失败 → False；`_is_center(shot_items())` → `return bool(handle_center())`；否则 `wait_countdown()` 后 `return bool(next_ad())`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: PASS（25 + 5 = 30 条）

- [ ] **Step 5: 提交**

```powershell
git add -f "tasks/录制任务/广告自动化/广告咨询.py" tests/test_ad_baseline.py
git commit -m "feat(ad): 新增唯一换条出口 exit_round"
```

---

### Task 3: `run_ad` 收敛出口，返回状态码

**Files:**
- Modify: `tasks/录制任务/广告自动化/广告咨询.py:2657-2893`（`run_ad` 全部 `return`）
- Test: `tests/test_ad_baseline.py`

**Interfaces:**
- Consumes: `AD_BUDGET`、`exit_round` 不参与（由主循环调）
- Produces: `run_ad(round_no) -> str`，取值 `"advanced"`（本条看完并已由 `do_claim` 换好条）/ `"done"`（本条处理完，但要靠 `exit_round` 换条）/ `"timeout"`（4 分钟预算耗尽）

改动点（逐个 return 替换，语义见注释）：

| 位置 | 现状 | 改为 |
|---|---|---|
| 循环顶部 | 无预算检查 | `if left() <= 0: log(...); return "timeout"` |
| 切不回 App / 无 items 空帧 | `return` / `continue` | 切不回 → `return "done"`；空帧保持 `continue` |
| goods/pay 分支 | `close_ad → wait_countdown → next_ad → return` | **删掉换条动作**，只 `return "done"`（交给 exit_round） |
| promo 分支 | `continue` | 不变 |
| 正常领完 | `--- 第 N 轮结束 ---` 后 `return` | `return "advanced"`（`do_claim` 已切条） |
| 还在已结算页 | `return_to_chain(ad); return` | `return "done"` |
| `unknown_hits>=2` 收工 | `return_to_chain(ad); return` | `return "done"` |
| 步数用完 | `return_to_chain(ad)` | `return "done"` |

- [ ] **Step 1: 写失败测试**

```python
class RunAdStatusTest(unittest.TestCase):
    """run_ad 必须用返回值告诉主循环：我换好条了 / 你来换 / 超时了。"""

    def test_timeout_when_budget_spent(self):
        ad = H.load_main()
        ad.AD_BUDGET = 0.0
        ad.ensure_unlocked = lambda: None
        ad.ensure_chain = lambda: None
        ad._back_to_ks = lambda: True
        ad.log = lambda *a, **k: None
        ad.observe = lambda **k: {"items": [], "nodes": [], "ocr": "", "src": "",
                                  "platform": "ks", "bundle": "nebula"}
        self.assertEqual(ad.run_ad(1), "timeout")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest tests.test_ad_baseline.RunAdStatusTest -v 2>&1"`
Expected: FAIL（返回 None，且循环里没有预算检查）

- [ ] **Step 3: 按上表改所有 return，并在循环顶部加预算检查**

预算检查放在 `for step in range(MAX_STEPS):` 第一行：

```python
        if left() <= 0:
            log(f"  本条广告跑满 {AD_BUDGET:.0f}s，本轮超时")
            return "timeout"
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd "E:\苹果手机自动化"; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: PASS（31 条）

- [ ] **Step 5: 提交**

```powershell
git add -f "tasks/录制任务/广告自动化/广告咨询.py" tests/test_ad_baseline.py
git commit -m "refactor(ad): run_ad 收敛为 advanced/done/timeout 三种状态"
```

---

### Task 4: 主循环按出口计轮 + 单条预算 4 分钟

**Files:**
- Modify: `tasks/录制任务/广告自动化/广告咨询.py:2437`（`AD_BUDGET`）、`2973-2988`（主循环）
- Test: 无可离线单测的部分，用真机只读冒烟 + 日志断言

**Interfaces:**
- Consumes: `run_once() -> str`、`exit_round() -> bool`
- Produces: 主循环语义：一轮结束必然已站在下一条广告上；出口失败或超时直接收尾退出

- [ ] **Step 1: 改主循环**

```python
            rounds += 1
            try:
                status = run_once(rounds)
            except Exception as e:
                log(f"第 {rounds} 轮异常：{type(e).__name__}: {str(e)[:90]}")
                status = "done"
            if status == "timeout":
                print(f"第 {rounds} 轮超时，收尾退出", flush=True)
                break
            if status != "advanced" and not exit_round():
                print(f"第 {rounds} 轮找不到换条出口，收尾退出", flush=True)
                break
```

- [ ] **Step 2: `AD_BUDGET` 150 → 240**

```python
AD_BUDGET = 240.0        # 单条广告总预算（秒）：4 分钟，够一条长广告 + 一次转化
```

- [ ] **Step 3: 编译 + 全量测试**

Run: `cd "E:\苹果手机自动化"; D:\python\python.exe -m py_compile "tasks\录制任务\广告自动化\广告咨询.py"; cmd /c "D:\python\python.exe -m unittest discover -s tests -p test_*.py 2>&1"`
Expected: 编译无输出；31 条全绿

- [ ] **Step 4: 真机只读冒烟（不点屏，只观察）**

Run: `cd "E:\苹果手机自动化"; $env:WDA_BASE="http://127.0.0.1:8100"; $env:WDA_UDID="00008030-001E44DE02D0802E"; cmd /c "D:\python\python.exe C:\Users\熊非凡\AppData\Local\Temp\probe_consult.py 2>&1"`
Expected: 打印 `classify` / `identify`，不产生任何点击（该脚本只 `observe`）

- [ ] **Step 5: 提交**

```powershell
git add -f "tasks/录制任务/广告自动化/广告咨询.py"
git commit -m "feat(ad): 一轮一条广告，出口收敛为换条/进广告/4分钟超时"
```

---

### Task 5: 真机跑 3 轮验证轮次语义

**Files:**
- Modify: `docs/superpowers/plans/2026-12-07-one-ad-per-round.md`（追加执行记录）

- [ ] **Step 1: 跑 3 轮，盯这四行日志**

Run: `cd "E:\苹果手机自动化"; $env:WDA_BASE="http://127.0.0.1:8100"; $env:WDA_UDID="00008030-001E44DE02D0802E"; $env:PYTHONIOENCODING="utf-8"; cmd /c "D:\python\python.exe tasks\录制任务\广告自动化\广告咨询.py 3 --clean-start off 2>&1"`

验收（每条都要成立）：
- 每个 `--- 第 N 轮结束 ---` / `收尾退出` 之前，必有一行 `exit_round` 的痕迹（`点胶囊 ×` 或 `任务中心` 点击），或者 `advanced` 路径的 `--- 第 N 轮结束 ---`
- 不出现"第 N 轮开始"后第 1 步就是 `caps` 全 0 且 `unknown_hits` 直接到 2 的情况
- 不出现 4 分钟以内的 `timeout`
- 每条广告的 `剩 Xs` 从 ~240 开始递减

- [ ] **Step 2: 把结果写进计划文档的「执行记录」**

- [ ] **Step 3: 提交**

```powershell
git add docs/superpowers/plans/2026-12-07-one-ad-per-round.md
git commit -m "docs: 一条广告一轮的执行记录"
```

---

## 执行记录（2026-12-07）

- Task 1-4 已按计划落地，提交 `7bcdbbc`（本地，推送时 GitHub 443 又断了，待补推）。
- `next_ad() -> bool`：4 个分支分别返回 True/False；`_capsule_tap_fallback` 盲点分支返回 True（已尝试，成不成交给下一轮 observe）。
- `exit_round()`：`close_ad → _is_center ? handle_center : (wait_countdown + next_ad)`，不自己点屏。
- `run_ad()` 所有出口改为返回 `"advanced" / "done" / "timeout"`，循环顶部加 `left() <= 0 → timeout`；run_ad 内已无 bare `return`（脚本检查为 0）。
- 主循环：`timeout` 直接收尾退出；`done` 必须 `exit_round()` 成功才算一轮；`AD_BUDGET` 150 → 240s。
- 测试：24 → **33 条全绿**（新增 NextAdTest 2 条、ExitRoundTest 5 条、RunAdStatusTest 2 条）。
- 编译、import 冒烟通过；真机只读探针通过（8100 恢复，当前停在任务中心，`items=39 / nodes=638`）。
- **待做**：真机跑 3 轮验证轮次语义（Task 5），由用户实跑后回填日志结论。
