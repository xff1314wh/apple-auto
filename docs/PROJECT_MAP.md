# 项目地图 · apple-auto（苹果手机自动化）

> 用途：给接手这个仓库的 AI / 人一份"读完就能动手改"的说明书。
> 生成时间：2026-12-10。代码基线：`main` 分支 `8f6dd66`，**工作区有 7 个文件未提交**（见 §9.1）。
> 本文所有结论都对照当前磁盘代码核对过；离线测试 75 个全部通过（见 §8）。

---

## 1. 一句话定位

Windows 上通过 **WebDriverAgent（WDA）HTTP 接口** 直接控制一台或多台 iPhone：GUI 点一下、任务脚本跑一遍，动作真实落在手机上。核心业务是 **快手系 App 的养号 / 看广告领金币 / 留资**，附带录屏打标、动作录制、大麦抢票等通用能力。

- 语言/解释器：Python **3.9.0**，项目自带 `.venv`（`启动.vbs` 优先用 `.venv\Scripts\pythonw.exe`，回退 `D:\python\pythonw.exe`）。
- 无任何云依赖：所有控制走 `http://127.0.0.1:8100`（及 8101…），OCR 本地推理或本地共享服务。
- 代码规模：**73 个 `.py`、共 18,990 行**（含 GUI 工具、setup、测试；纯业务流程约 1 万行）；仓库磁盘占用 1.65 GB（大头是 `.venv`）。
  > 本文行数均为文件总行数（含空行与注释），个别文件因末尾空行统计口径会 ±1，不影响判断。

---

## 2. 怎么跑

```powershell
# GUI（唯一入口，双击 启动.bat / 启动.vbs 等价）
E:\苹果手机自动化\.venv\Scripts\python.exe E:\苹果手机自动化\gui.py

# 单个任务脚本（GUI 本质就是拼这条命令行，用 subprocess 拉起）
python tasks\录制任务\广告自动化\广告咨询.py 10 --app nebula --clean-start on

# 采集类检查（跑任何任务前先做）
python tasks\通用\wda_up.py            # 设备/转发/runner 自愈
python tasks\通用\shot.py              # 截图到 data/shots/now.png（828×1792，像素÷2=点击坐标）

# 离线测试（不连真机，37 秒，必须绿）
python -m unittest discover -s tests
```

**GUI 与脚本的关系**：`gui.py` 只负责参数表单、多设备槽位、日志转发、MJPEG 预览，**不含任何业务坐标**。点「开始执行」时按 `op["cmd"](vals)` 拼出 `[python, 脚本路径, 参数...]`，注入环境变量后 `subprocess` 起子进程（`gui.py:1766 _start`）。

---

## 3. 目录树（带职责与体量）

```
E:\苹果手机自动化\
├── gui.py                      2006 行  GUI 主文件（唯一入口）：任务列表/参数/日志/预览/多设备/组合
├── 启动.vbs / 启动.bat                  无窗口启动 gui.py
├── requirements.txt                     运行依赖（pymobiledevice3 11.16.3 / rapidocr 1.3.9 / onnxruntime-gpu 1.19.2 …）
├── bench_ocr_cost.py           181 行   OCR/source 单次成本测算（优化评估用，不进主流程）
├── tools_check_fmt.py          格式自检小工具（未纳入 git 历史的老脚本）
│
├── core\                                ★ 底层能力，所有任务共用，与业务无关
│   ├── quick.py                905 行   WDA HTTP 控制台：session 自愈、tap/tap2/swipe/keys/source/shot、
│   │                                    App 启停、清后台、锁屏解锁
│   ├── screen.py               143 行   逻辑分辨率探测 + 414×896 基准坐标等比换算（tap/swipe 出口统一换算）
│   ├── devices.py              182 行   多设备槽位注册表：slot→UDID→WDA 端口/MJPEG 端口/sid 文件/环境变量
│   ├── apps.py                  52 行   已装 App 列举（pymobiledevice3，不依赖 WDA）
│   ├── ocr.py                  345 行   OCR 抽象层：后端可插拔（本地 rapidocr / 共享服务），输出标准化 OcrItem
│   ├── ocr_service.py          147 行   OCR 共享服务（127.0.0.1:8200，见 §5.5），多任务共用一个推理引擎
│   ├── issue_checker.py         48 行   异常分支纯判定：关键词 + region（不碰 IO）
│   ├── guard.py                109 行   异常兜底编排：截图→识别→判定→处置→复核，单分支轮次上限
│   ├── branch_tap.py            72 行   候选按钮条件点击（多形态弹窗同一节点）
│   ├── flow_template.py        184 行   数据→可运行 py 的文本渲染（录制产物骨架）
│   ├── py_loader.py            189 行   反向解析：渲染出的 py → 编辑态数据（AST，不 import 产物）
│   ├── task_registry.py         71 行   data/tasks.json 读写/去重（GUI 动态任务来源）
│   ├── combo.py                303 行   组合编排：串行跑多任务、步间清后台、按分钟/一次性退出
│   ├── handoff.py              122 行   人在环交接客户端（撞未知页 → 落待办 → 挂起等标注 → 回放）
│   ├── handoff_server.py       188 行   人在环信号服务（标准库 HTTP，127.0.0.1:8210）
│   ├── rotlog.py                35 行   追加式日志 + 大小截断
│   └── __init__.py（无，core 是目录不是包，靠 sys.path 直接 import）
│
├── tasks\
│   ├── 录制任务\                         ★ 业务脚本（在 .gitignore 里但历史已被跟踪，见 §9.6）
│   │   ├── 广告自动化\                    ← 核心业务，分层最讲究，详见 §5.6–§5.10
│   │   │   ├── 广告咨询.py       350 行  入口层：CLI→连 WDA→解锁→归位→按轮调 engine→超时清后台
│   │   │   ├── ad_flow\                  一条广告的全部逻辑（包）
│   │   │   │   ├── engine.py    371 行   主循环：查前台→采帧→清弹窗→认页面→记账→何时回退/换条
│   │   │   │   ├── registry.py   89 行   页面注册表：ORDER 优先级、LABEL 中文名、match 分派
│   │   │   │   ├── pages\                14 个页面插件，一页一文件（NAME/match/act）
│   │   │   │   ├── pops.py      369 行   弹窗/浮层唯一入口：17 条规则的顺序表 + dismiss()
│   │   │   │   ├── recover.py   253 行   唯一回链实现：H5 × → 左上箭头 → 右缘右滑 → 胶囊 × → source 找按钮
│   │   │   │   ├── next_flow.py 199 行   唯一换条实现：两个出口 + "新胶囊"唯一判据
│   │   │   │   ├── actions.py   214 行   写屏幕动作原语，出门前校验前台 bundle
│   │   │   │   ├── collect.py   187 行   一帧采集：shot+OCR+可选 source+前台归属，并注入 ad_page
│   │   │   │   ├── forms.py    1259 行   表单字段填写库（手机号/输入框/单选/下拉/协议/提交/滚动）
│   │   │   │   ├── common.py    280 行   跨页复用：进咨询会话发话术、跑留资表单、关 App Store
│   │   │   │   ├── coords.py     96 行   坐标单一来源，按 414×896 写，按名字取
│   │   │   │   └── log.py       109 行   统一日志格式（轮/步/剩余秒 + 人话代号）
│   │   │   ├── ad_page.py       886 行   判定层：OCR+source → "这页是什么/能做什么"（不抓图不点击）
│   │   │   ├── ad_vocab.py      157 行   词表单一来源（只放词）
│   │   │   └── ad_lead.py       352 行   多屏留资表单填写流程（调 forms + pops，返回结构化结果）
│   │   ├── 养号任务.py          857 行   定向垂直养号：搜行业词→联想词→看视频→概率点赞/评论
│   │   ├── 首页浏览.py          390 行   首页信息流自动下滑浏览（最轻的日常活跃）
│   │   └── 切换账号.py          233 行   快手切号：录制 7 步按比例回放
│   ├── 通用\
│   │   ├── wda_up.py           390 行   设备/转发/DDI/runner 自愈（多开安全：只清本 UDID 的转发）
│   │   ├── mirror.py          1191 行   动作录制（镜像点选）：注入 + 记动作 + 标异常页 + 生成 py 任务
│   │   ├── material.py        1252 行   素材打标：录屏抽帧→逐步打标→生成 <名>.py / <名>.md
│   │   ├── fasttap.py          376 行   高频连点/脚本串回放（常驻进程 + 长连接）
│   │   ├── 遥控.py             470 行   直接遥控手机（不录制、不生成脚本）
│   │   ├── shot.py              19 行   截图
│   │   ├── clip.py             107 行   截图直送 Windows 剪贴板（不落盘）
│   │   ├── clear_bg.py          45 行   清后台用户 App（DVT）
│   │   ├── unlock_phone.py      40 行   用 UNLOCK_PIN 解锁
│   │   └── multi_run.py        169 行   多开启动器（一台一进程，端口/sid 隔离）
│   ├── 快手宝箱\chest_flow.py   150 行   金币宝箱线性回放 + OCR 异常兜底（教学样板）
│   └── 大麦抢票\dm_ticket.py    195 行   一键抢票（预约→详情→提交，停在支付页）
│
├── data\                                ★ 运行时产物与本地配置（多数在 .gitignore）
│   ├── devices.json                     槽位↔UDID 绑定（本机 2 台：iPhone12,1 与 iPhone15,2）
│   ├── tasks.json                        动态任务注册表（GUI 合并展示，4 条：广告咨询/养号/切号/首页浏览）
│   ├── combos.json                       组合定义（2 条：养号→广告咨询、新组合）
│   ├── task_params.json                  GUI 上次填过的参数，按任务名@slot 分家
│   ├── unlock.json                       锁屏密码（按 UDID / slotN / 默认 pin）
│   ├── wda_sid.txt / wda_sid_8101.txt    各端口 WDA sessionId（+ .bundle 记录绑定 App）
│   ├── materials\                        素材库：<hash>.json + frames\<stem>\*.png（49 MB）
│   ├── shobs\                            handoff 待办截图（100 张 / 84 MB，**没人清理**）
│   ├── handoff\{pending,cases.json}      人在环待办与台账
│   └── *.log / _*.log                    临时探测日志（20+ 个，多为一次性调试残留）
│
├── models\ocr\                           rapidocr 内置 onnx 模型（det/rec/cls 三个）
├── assets\                               WebDriverAgent.ipa / Runner-App.zip / bin\ios.exe(17 MB) 重装用
├── setup\                                安装包与脚本（iosctl.py 316 行 / prepare_wda.py / wda_up.ps1）
├── tests\                                75 个离线回归（unittest，见 §8）
├── tools\dump_fixtures.py               生成 tests/fixtures/pages.json 夹具
└── docs\                                 换条流程设计.md（产品级约束）+ superpowers/plans/（5 份重构方案）
```

---

## 4. 五层架构（依赖只允许向下）

```
┌──────────────────────────────────────────────────────────────┐
│ L5 入口层   gui.py  ·  启动.vbs                               │  只做参数/进程/日志/预览
├──────────────────────────────────────────────────────────────┤
│ L4 任务层   tasks\录制任务\*.py · tasks\快手宝箱 · tasks\大麦抢票 │  一个任务 = 一个可独立跑的进程
│              广告自动化\广告咨询.py（进程级）→ ad_flow\（业务）  │
│              养号/首页浏览/切号（进程级 + 裸流程）              │
├──────────────────────────────────────────────────────────────┤
│ L3 判定层   ad_page.py（页面是什么）· ad_vocab.py（词）          │  纯函数：不抓图/不点击/不 sleep
│              core\issue_checker.py（异常分支纯判定）             │
├──────────────────────────────────────────────────────────────┤
│ L2 编排层   ad_flow\engine·registry·pages·pops·recover·next_flow │  决定"下一步干什么"
│              core\guard.py · core\combo.py                       │
├──────────────────────────────────────────────────────────────┤
│ L1 执行层   ad_flow\actions · collect · forms · coords            │  读屏幕 / 写屏幕
│              core\quick.py · core\screen.py · core\ocr.py         │
├──────────────────────────────────────────────────────────────┤
│ L0 环境层   WDA(8100/8101) · MJPEG(9100/9101) · OCR 服务 · USB    │  外部进程/端口
└──────────────────────────────────────────────────────────────┘
```

**关键依赖事实（改代码前必须知道）**

| 事实 | 位置 | 影响 |
|---|---|---|
| `core/screen.py` 与 `core/quick.py` 互相 import | quick.py:14-17 | `screen` 探测尺寸后回写 `quick.BASE`，硬耦合 |
| `ad_flow/collect.py` 在 import 时给 `ad_page` 注入 provider | collect.py:185-187 | 判定层拿 source/胶囊的唯一入口；测试里必须手动 `configure()` 空注入 |
| `ad_flow/common.py` import `ad_lead`（上层） | common.py | 与"页面之间不 import"不冲突（ad_lead 不是页面），但打破了纯向下 |
| `ad_flow/pages/*` 只允许 import `ad_page` / `ad_vocab` | pages/__init__.py 铁律 1 | 跨页逻辑只能进 common.py |
| `forms.py` import `pops` | forms.py | 填表途中自己清弹窗，是唯一"下层调上层"的例外 |

---

## 5. 关键机制（按"想改它就要先懂它"排序）

### 5.1 多设备身份：全部从 slot 派生

`core/devices.py` 定义唯一规则，其它模块不许自己拼端口：

```
slot 0 → WDA :8100 · MJPEG :9100 · data/wda_sid.txt
slot 1 → WDA :8101 · MJPEG :9101 · data/wda_sid_8101.txt
slot N → WDA :810N · MJPEG :910N
```

- 绑定持久化在 `data/devices.json`，拔插不换槽（防止端口漂移、日志错台）。
- GUI 起任务时 `devices.env_for(slot)` 注入 `WDA_SLOT / WDA_BASE / WDA_UDID / WDA_MJPEG_PORT / WDA_MJPEG_FPS / WDA_MJPEG_QUALITY`（`gui.py:1794-1798`）。
- `core/quick.py:26-40` 读这些环境变量，缺失则落回默认（单机行为与旧版完全一致）。
- **同机两台不能共用 sid 文件**：`SID_FILE` 按端口分家（quick.py:39-40），否则第二个建 session 会顶掉第一个，两边无限重建。

### 5.2 坐标基准：全项目只认 414×896

- 所有业务坐标写在 **iPhone 11 逻辑 414×896**；`core/screen.py` 在 `tap/swipe` 出口按 `(W/414, H/896)` 等比换算到当前设备。
- `screen.inv(pt)` 用于把 source 节点（设备自身 points）反算回基准再走 `tap2`。
- OCR 结果同样归一化到 414×896（`core/ocr.py`）。
- 例外：贴底一排（输入框/领取按钮）等比缩会偏，`coords.py` 里专门有 `BOTTOM_ANCHORED` 标记。
- **已知坑**：8101（iPhone15,2，393×852）上等比缩放点右侧竖排按钮会点空 → 养号/首页浏览改为读 `source` 节点真实坐标 + `_tap_pt` 反算（`首页浏览.py` 的 `_tap_pt`）。

### 5.3 WDA 交互与自愈（core/quick.py）

| 能力 | 实现 | 备注 |
|---|---|---|
| 请求 | `_req()`：JSON POST/GET，8s 超时（`ACT_TIMEOUT`），失败返回 `{"error":...}` 不抛异常 | 全局绕开系统代理（`ProxyHandler({})`） |
| session 失效 | `_session_dead()` 命中 `invalid session id` → 自动 `start()` 重建并重放一次 | quick.py:45-79 |
| App 被杀/转后台 | `_repair()`：`app gone` → 重建 session；仅切后台 → `_recover_app()` 拉回前台 | tap2/keys 内联调用 |
| 点击 | `tap()` 走 `/wda/tap/0`；**`tap2()` 走 `/actions` 指针序列** | 8101 上 `/wda/tap/0` 返回 404，**所有脚本统一用 tap2** |
| 输入 | `keys()` 整串；`type_chars()` 逐字重点输入框（0.65s/字，防吞字） | 自绘输入框读不到 value，只能数星号 |
| 截图 | `shot(path)` / `shot_bytes()` | 828×1792 像素，÷2 得 points |
| 页面结构 | `source(path)` 拉 XML；`find_by_xpath` / `set_value` / `click` | source 一次约 10 秒，是预算里最贵的操作 |
| App 管理 | `open_app(bundle, clean)` / `activate_app` / `terminate_app` / `clear_background` | `clean=True` 走"清后台→重开"，多花 3~5 秒 |

### 5.4 "一帧"是什么（ad_flow 的通用输入）

`ad_flow/collect.frame(need_nodes, target_bundle)` 返回固定 6 字段：

```python
{"items": [OcrItem...],   # 整帧 OCR，坐标已归一化到 414×896
 "nodes": [dict...],      # source 解析出的可见节点（name/value/type/rect），need_nodes=False 时为空
 "ocr":   "全部 OCR 文本拼串",
 "src":   "全部节点 name 拼串",
 "bundle": "当前前台 bundleId",
 "platform": "ks" | "ks_other" | "third"}   # 前台归属
```

- `OcrItem`：`text / center(x,y) / box(四点) / score`。**box 是四点坐标，不是 x1y1x2y2**——判宽度必须 `_box_width()`（`ad_page.py`、`forms.py` 各有一份）。
- 单帧成本（真机实测，见 `bench_ocr_cost.py`）：截图 0.2s，整帧 OCR 0.7s，顶部条 OCR 0.4s，**source ≈10s**。
- 因此全项目有统一预算：`src_budget = 2`（每条广告最多拉 2 次 source，只花在固定手段全失效的页面）。

### 5.5 OCR：三种后端 + 共享服务

| 后端 | 触发 | 说明 |
|---|---|---|
| `rapidocr` 本地 | 默认；`OCR_DEVICE=cpu/gpu` | 进程内加载，GPU 会占 ~660MB CUDA 映射 |
| `service` 共享 | `OCR_DEVICE=service`（GUI 默认，`data/task_params.json` 的 `_global.ocr_device`） | GUI 打开时拉起常驻服务，多任务进程共用一份引擎；协议 `GET /ping`、`POST /ocr`（body=PNG） |
| 不可用 | `ocr.available()` 为假 | 上层一律按"这一帧没读到"处理，绝不抛错中断主流程 |

- GUI 启动任务前若服务未起会先拉起并轮询就绪（`gui.py:1790-1793`），注入 `OCR_SERVICE_PORT` + `OCR_SERVICE_FALLBACK=gpu`。
- `ocr.set_device()` 切换设备会丢弃已加载引擎，下次识别重建。

### 5.6 广告自动化：页面插件体系（本项目最值得学的部分）

**一条广告的生命周期**

```
main()  (广告咨询.py)
 └ run_ad(round) → ensure_unlocked → set_target(bundle) → guard → engine.run_ad()
     └ engine.run_ad() 步循环（≤ MAX_STEPS=12，≤ AD_BUDGET=240s）
         ① actions.guard(force=True)      前台不是目标 App → 切回（≤3 次，超了判 background）
         ② collect.frame()                采一帧（可能带 nodes）
         ③ pops.dismiss(items, nodes)     先清弹窗，清完重采（不拿被遮挡的坐标去点）
         ④ registry.match(frame, ad)      按 ORDER 找接管页面
         ⑤ page.act(frame, ad)            页面干活，只返回 next/advanced/done/fail
         ⑥ 记账 + 分支（done 且 countdown_zero → next_flow.to_next()）
```

**页面插件契约**（`pages/__init__.py`，新增页面只改 3 处：新文件 + `registry.ORDER` + `registry._MODULES`）

```python
NAME = "goods"                      # 必须等于文件名
def match(frame, ad) -> bool        # 这一帧是不是我
def act(frame, ad) -> "next"|"advanced"|"done"|"fail"
```

铁律（违反会立刻让真机跑偏）：
1. 页面之间不许互相 import，公共逻辑放 `common.py`。
2. 页面不许调 `recover`、不许自己记账，搞不定 `return "fail"`。
3. 页面不许假设"点完会到哪"，点完一律 `return "advanced"`。
4. 只有动作真的成功才置里程碑（`consult_done` / `form_done`）。

**registry.ORDER 的优先级不是随手排的**（`registry.py:22-40`，注释写了每条原因）：

```
consult → promo → center → appstore → live → goods → rules → login
        → chat → form → landing → list → player → unknown(必须最后)
```

- `live` 必须压 `goods`：直播间也挂商品卡，让 goods 先接就会在直播间随机点商品退不出去。
- `player` 必须靠后：只认顶部倒计时胶囊证据，否则会把落地页认成播放页。
- `consult` 排最前，但 `match` 自己排除"顶部有胶囊"（播放页底部「立即咨询」是广告挂件，点了白烧 20 秒）。

**ad_page.py 的判定不是单一规则，是"证据 + 裁决"**

- `identify(page)` 返回**多标签能力集**（一帧可以同时是"落地页+有表单+有咨询"）；`classify(page)` 只返回单一类型（点开后的二次判定用）。
- 留资表单判定 `is_lead_form()` 是共识裁决：**提交按钮证据 × 任一结构证据**（source 可见输入框 ≥2 / OCR 同行 ≥2 短文本 / 常见字段标题），大表兜底"屏内可编辑 ≥2"。
- 顶部胶囊文本有 4 种写法（`「17s后可领取1875金币」/「16s后领取观看福利」…`），统一由 `_is_capsule_text()` + `_capsule_pending()` 归一。
- **金币数不能当秒数**：「已成功领取260金币」里的 260 会被误读成 260 秒（白等 4 分钟），已有单测钉住（`test_coin_amount_is_not_seconds`）。

### 5.7 换条：全流程唯一实现（`next_flow.py`）

用户拍板的产品级约束（写在 `docs/换条流程设计.md`，代码必须服从）：

| 约束 | 内容 |
|---|---|
| R1 | 进下一条只有两个出口：①播放页点胶囊 × → 「再看1个」浮层点「领取奖励」；②任务中心点「去领取/领福利」 |
| R2 | 换条成功唯一判据：**看到一条新的、还在倒计时的胶囊**（`_new_capsule`） |
| R3 | 一次判准，不做二次复核（每轮只采一帧） |
| R4 | 所有弹窗走 `pops.RULES` 一张表 |
| R5 | 单条超时不清场结束，清后台重拉继续（连续 5 条异常才收场） |

**engine 的 4 个接入点都必须走 `to_next()`**：起点浮层、`done + countdown_zero`、步数用尽+浮层、步数用尽+播放页归零。只有看到新胶囊才允许返回 `finished`；换条失败一律 `no_next` → `main` 清后台。

**main 的收尾映射**（`广告咨询.py:218-224`）：`finished→done`、`no_next→no_next(清后台)`、`budget/steps/no_player/background→timeout(清后台)`、`offline→整场结束`。

### 5.8 弹窗表：17 条规则、一个入口（`pops.py`）

`RULES` 顺序即优先级，从上往下第一个"命中且能找到按钮"的规则接管：

```
resume → next_ad → extra_reward → open_app → sys_alert → location → notify
→ paste → quit → stay → leave → privacy → live_promo → welfare → coin
→ refresh → activity → rate → city_switch → detail_leave
```

三条硬规则：
1. `next_ad` 不许被抢：`y_range=(300,820)` + `act=main`，触发词只认「再看1个/再看一个/再领一次/再看一段」，**不认单独的「领取奖励」**（直播间红包层、金币条到处都有这四个字）。
2. **退页面时必须 `skip=("next_ad",)`**，否则一边往外退一边接新广告，越退越深。
3. 模态浮层的 × 用**锚点算**：直播间「主播新人券」用最后一行「领取后自动关注」+40pt 定位 ×（死坐标文案行数一变就点空）。

`dismiss()` 不验证、不重抓帧——"有没有关掉"的唯一证据是主循环下一帧。同一弹窗连点 2 次还在原地 → 该 kind 进 `pop_skip` 拉黑（`engine.py:199-206`）。

### 5.9 表单填写：结构驱动，不是坐标回放（`forms.py` + `ad_lead.py`）

- `scan(nodes, items)` → 字段清单 / 卡片 / 滚动容器；后面所有动作只认这份清单。
- 折行卡片（3+1 排布）按**纵向块**归属标题，不按同行聚组（否则第 4 张被丢掉）。
- 下拉逐级选 `pick_select_first(max_levels, prefer)`：字段匹配优先 → 配不上取最上最左第一项 → 每级 `sleep(0.5)` 再 OCR 下一级。
- 必填拦截、脱敏历史值（`192****4229`）、协议勾选（黄点=已勾，点第二次等于取消）都有专门函数。
- `do_form(ad)` 分段滚动遍历；`ad_lead.handle_lead()` 只做多屏循环（≤4 屏），返回 `{"ok","reason","filled"}`，reason 是固定枚举（`no_form/no_progress/masked_phone/nothing_filled/required_blocked/submitted/submit_missing`）。

### 5.10 回退：唯一实现（`recover.py`）

手段按代价排序，每种每轮只用一次：`H5 容器 × → 左上箭头 → 右缘右滑 → 胶囊 × →（最后）source 找按钮`。

- 每层先判"是不是已经到了"再动手（source 10s，不能每层都拉）。
- 目标只有 `"player"` / `"center"`。
- `unknown` 页有额外硬约束：**只点 `<` 或右滑，绝不点 ×**（未知页的 × 往往关掉整条广告链）。`engine` 拿到 `unknown` 的 `fail` 后也不再拿全套手段退一遍，直接判 `unknown_stuck` 交 `main` 清后台。
- 商品页 `done` 回退也只给 `corner`：拿全套会点到 H5 ×(78,71)，把广告连金币一起关掉。

### 5.11 组合编排（`core/combo.py`）

- 配置在 `data/combos.json`，步骤按 `tasks.json` 的 name 引用，不写死脚本路径。
- 一步结构：`{"task","minutes","app","params":{...}}`；`minutes` 留空 = 跑一遍即退，正数 = 按时间循环。
- 串行执行，步间清后台，**下一棒自己 `prepare()` 拉 App 并归位**（combo 不碰任何业务坐标）。
- GUI 里"组合"是动态 op（`kind="combo"`，`cmd=[PY, core/combo.py, 组合名]`），主界面可直接改每步参数并回写 json。

### 5.12 录制 → 素材 → 可运行代码

两条链路都用同一套脚本串语法（`x,y,间隔ms,次数; wait:ms; hold:x,y,ms; swipe:...; text:...; back:...; home:`）：

| 链路 | 入口 | 产物 |
|---|---|---|
| 动作录制 | `tasks/通用/mirror.py`（左屏镜像点选，单击/长按(>700ms)/拖动(>20px) 自动判别） | `data/record_script.txt`（连点流水线可直接载入）；或经 `flow_template.render_py` 存 `tasks/录制任务/<名>.py` 并写 `data/tasks.json` |
| 素材打标 | `tasks/通用/material.py`（录屏抽帧 / 连 WDA 抓帧 → 逐步打标坐标+参数+备注） | `data/materials/<名>.json`、`frames/<stem>/*.png`、`<名>.py`（可跑）、`<名>.md`（帧图对照，给 AI 参考） |

- `flow_template.py`（数据→py）与 `py_loader.py`（py→数据，AST）是一对反向工具，改渲染格式必须两边同步。
- 生成的 py 骨架固定为 `quick 触摸 / ocr 识别 / issue_checker 判定 / guard 兜底`，异常分支**内联进产物**（单文件拷走可跑）。

### 5.13 人在环（handoff）

- 撞到 `unknown` 页 → `handoff.post_pending()` 落 `data/handoff/pending/<id>.json`（含 OCR、截图路径、轮次、深度）→ `poll_done()` 挂起等标注。
- 服务 `core/handoff_server.py` 只依赖标准库，默认 `127.0.0.1:8210`；台账 `data/handoff/cases.json` 按**页面指纹**（OCR 文本排序去重后 md5 前 12 位）命中，命中就直接回放不再叫人。
- GUI 右上「打开 AI 兜底」拉起服务（`gui.py:1829`）。
- **但当前没有任何任务脚本在调用它**：`data/handoff/pending/` 里 100 条待办全是历史遗留 —— 这是个「写好但没接线」的半成品能力，见 §9.9。

---

## 6. 模块清单（逐文件：改它之前要知道什么）

### 6.1 core/（底层，与业务无关）

| 文件 | 行 | 对外主要接口 | 改它要注意 |
|---|---|---|---|
| quick.py | 905 | `session/start/ensure_session`、`tap/tap2/swipe/swipe2/long_press`、`keys/type_chars/find_input_point`、`shot/shot_bytes/source`、`open_app/activate_app/clear_background`、`is_locked/wake/unlock` | 一切动作的最终出口；改超时/重试会影响所有任务；`tap` 在 8101 不可用 |
| screen.py | 143 | `size/reset/scaled/inv/sx/sy` | 探测失败回退基准；切换设备后必须 `reset()` |
| devices.py | 182 | `load_registry/sync/env_for/port_of/mjpeg_of/wda_alive` | 端口规则唯一来源，别在别处拼 8100 |
| apps.py | 52 | `list_installed_apps(udid, app_type, refresh)` | 走 USB，不走 WDA，WDA 挂了也能列 |
| ocr.py | 345 | `recognize(image, backend, device)`、`set_device`、`device_info`、`available` | 新增后端 = 实现 `recognize()->raw` + 注册 `_BACKENDS` |
| ocr_service.py | 147 | `available/device_of/request_ocr/run` | 协议改字段要同时改 `ocr._service_recognize` |
| issue_checker.py | 48 | `match_first(issues, items)` | 纯函数；keyword 含匹配 + region 中心点判定 |
| guard.py | 109 | `IssueGuard(...).check_and_handle(items)` | 依赖注入；识别异常按"无异常"处理 |
| branch_tap.py | 72 | `tap_candidates(quick, ocr_mod, candidates, fallback)` | 多形态弹窗同一节点用 |
| flow_template.py | 184 | `render_py(name, steps, issues, default_rounds, desc)` | 与 py_loader 对称，改格式两边一起改 |
| py_loader.py | 189 | `parse_py_source(text)` | AST 解析，不 import 产物 |
| task_registry.py | 71 | `load/save/upsert/remove(root)` | 只读写 tasks.json，root 由调用方传 |
| combo.py | 303 | `run_combo/run_step/build_cmd/validate/main` | 只调度，不碰业务；步间清后台 |
| handoff.py | 122 | `available/fingerprint/match_case/post_pending/poll_done/replay` | 服务不可达必须降级，不许抛错中断 |
| handoff_server.py | 188 | HTTP 端点 `/health /pending /queue /cases` | 标准库 only，别引入依赖 |
| rotlog.py | 35 | `append_line(path, line, max_bytes, keep_bytes)` | 写失败静默跳过 |

### 6.2 广告自动化（核心业务，分层最严）

| 文件 | 行 | 职责 | 改动禁区 |
|---|---|---|---|
| 广告咨询.py | 350 | 进程级：CLI → 连 WDA → 解锁 → 归位 → 轮询 engine → 超时清后台 → 收尾 | 别再往这里加流程，加功能去 pages/ |
| ad_flow/engine.py | 371 | 步循环 + 记账 + 回退/换条决策，返回 `{"ok","reason","ad"}` | 改常量（240s/12 步/3 次）先想清楚会不会掩盖 bug |
| ad_flow/registry.py | 89 | ORDER/LABEL/_MODULES/match/check | 新页面 3 处同步改；顺序有依赖注释 |
| ad_flow/pages/*.py | 13~273 | 14 个页面，一页一文件 | 四条铁律；不许 import 别的页面 |
| ad_flow/pops.py | 369 | 弹窗表 + `dismiss()` | 新弹窗只加一行规则；`next_ad` 不能被抢 |
| ad_flow/recover.py | 253 | 唯一回链 | 手段顺序 = 代价顺序；`skip=("next_ad",)` 不可去 |
| ad_flow/next_flow.py | 199 | 唯一换条 | 判据只有"新胶囊"；失败必须 return False |
| ad_flow/actions.py | 214 | 写屏幕原语 + 前台校验 | 校验带 0.5s 缓存；只有 bundle/activate/open_app 不校验 |
| ad_flow/collect.py | 187 | 一帧采集 + 给 ad_page 注入 provider | `need_nodes` 默认 False（source 贵） |
| ad_flow/forms.py | 1259 | 表单库（生成/定位/单选/下拉/协议/提交/滚动） | 最大单文件，改一处先跑 `test_ad_form_fill` |
| ad_flow/common.py | 280 | 进咨询会话、跑表单、关 App Store | 跨页公共逻辑唯一去处 |
| ad_flow/coords.py | 96 | 坐标表（按名字取） | 名字不存在直接报错，避免悄悄点 (0,0) |
| ad_flow/log.py | 109 | 日志格式 + 代号转人话 | 日志不带模块名/函数名，只打结论 |
| ad_page.py | 886 | 判定层（classify/identify/is_lead_form…） | 不抓图/不点击/不 sleep；词表只从 ad_vocab 取 |
| ad_vocab.py | 157 | 词表单一来源 | 只放词，不放逻辑 |
| ad_lead.py | 352 | 多屏留资循环（≤4 屏） | 返回结构化结果，不要在这里做页面判定 |

### 6.3 其他任务脚本

| 文件 | 行 | 流程要点 | 参数 |
|---|---|---|---|
| 养号任务.py | 857 | 发现页 → 行业词搜索（覆盖式填词 + 随机采纳相关联想词）→ 结果页逐条进播放页 → 完播 → 概率点赞（0.6）/评论（0.25）→ 返回；误跳第三方有 `escape_to_kuaishou()` 多级退回 | `rounds` `--keywords` `--videos` `--like-prob` `--comment-prob` `--minutes` `--app` |
| 首页浏览.py | 390 | 停在推荐流，逐条上滑，随机停留（普通视频 30s / 广告读完时长），概率点赞；直播只看一眼就走 | `rounds`（条数）`--minutes` `--like-prob` `--fresh` `--app` |
| 切换账号.py | 233 | 录制 7 步按比例常量回放（底部「我」→ 右上入口 → 设置项 → 上滑两次 → 账号项 → 确认）；每步后 GUARD 兜底 | `--minutes` `--app` |
| chest_flow.py | 150 | 按素材 MD 线性回放 10 步，每步后 OCR 异常兜底（教学样板：坐标回放 + guard） | 位置参数 rounds |
| dm_ticket.py | 195 | 预约页(250,872) → 详情页(336,836) → 提交(336,836) → 支付(210,805)；一个请求排 N 组 down/up 周期，冷启动锚定指针 | `--at` `--lead` `--pay` `--jitter` `--hold` `--gap` |
| fasttap.py | 376 | 常驻进程 + 长连接；单点连击 / 脚本串回放（`parse_script` 支持 4 类段） | `x y --delay --rounds --at` 或 `--script` |

### 6.4 GUI（gui.py 2006 行，9 个类）

| 类 | 行 | 职责 |
|---|---|---|
| `Runner` | 178 | 起/停子进程 + 泵 stdout 到日志回调；`extra_env` 注入不进命令行 |
| `FrameHub` | 226 | 单例：每设备一条 MJPEG 抓帧线程，多窗口共享同一流（关窗不丢排队） |
| `InjectChannel` | 337 | 单例：预览点击/拖动/长按/输入的注入队列，每 5s 跟一次前台 App |
| `PhonePreview` | 423 | 只读预览 + 可遥控（点击/拖动/长按/输入条），动作后 16ms 贴图让反馈跟手，"放大"开 360 宽窗 |
| `Wheel` / `TimeWheel` | 654 / 728 | 滚轮式数字/时间选择器（抢票开售时间用） |
| `StepDialog` / `ComboDialog` | 764 / 856 | 组合单步编辑 / 组合管理（新建、增删步、上下移、保存） |
| `App` | 1046 | 主界面：设备条、任务列表、参数表单（Canvas+滚动）、日志分页（按 slot）、OCR 服务状态、组合内联编辑 |

GUI 的"任务"= `OPERATIONS`（6 项内置，`gui.py:86-175`）+ `tasks.json` 动态项（`_load_dynamic`，1482）+ `combos.json` 组合项（1509-1524）。**新增任务的三条路径**：写死进 OPERATIONS / 注册进 tasks.json / 建组合。

---

## 7. 数据与配置字典

| 文件 | 谁写 | 字段/语义 |
|---|---|---|
| `data/devices.json` | `devices.sync/save_registry` | `[{slot, udid, name, model, ios, online}]`；槽位绑定持久化 |
| `data/tasks.json` | GUI/`task_registry`/mirror | `{tasks:[{name,group,script,fields[],hint,source: record / program}]}`；fields 支持 `kind=choice/time`、`value_labels`、`optional` |
| `data/combos.json` | `combo`/GUI | `{combos:[{name,steps:[{task,minutes,app,params{}}]}]}` |
| `data/task_params.json` | GUI `_save_params` | `{"任务名@slotN": {字段:值}}` + `_global:{ocr_device}` |
| `data/unlock.json` | 人工 | `{pins:{UDID:pin, slot0:pin, ...}, pin:默认}`；优先级：env `UNLOCK_PIN` > `pins[UDID]` > `pins[slotN]` > `pin` |
| `data/wda_sid*.txt` | `quick.start()` | 纯文本 sessionId；`.bundle` 记录该 session 绑定的 App |
| `data/materials/<hash>.json` | material.py | 素材：`steps[]`（type/x/y/ms/text/note/frame）+ `issues[]`（keywords/region/points/max_rounds） |
| `data/handoff/cases.json` | handoff_server | 台账：页面指纹 → 标注动作序列 |
| `data/handoff/pending/*.json` | handoff.post_pending | 单条待办：round/depth/fingerprint/ocr/shot/note/status |

**环境变量一览**（任务子进程身份）

```
WDA_SLOT  WDA_BASE  WDA_UDID  WDA_MJPEG_PORT  WDA_MJPEG_FPS  WDA_MJPEG_QUALITY
OCR_DEVICE(service|cpu|gpu)  OCR_SERVICE_PORT  OCR_SERVICE_FALLBACK  UNLOCK_PIN
HTTP_PROXY/HTTPS_PROXY（必须清空，quick 内部也强制绕开代理）
```

---

## 8. 测试与验证

```powershell
cd E:\苹果手机自动化
D:\python\python.exe -m unittest discover -s tests      # 75 tests, OK, ≈37s
```

- **纯离线**：bundle/activate/quick.tap2/quick.keys 全被替换成假的，不连真机。
- 覆盖什么：`ad_page.classify/identify` 与 5 张历史截图夹具一致（`tests/fixtures/pages.json`）、表单判定共识、提交钮形状、折行卡片归属、弹窗 17 条规则的关键分支、页面插件优先级/契约、`unknown` 只退不关、换条判据、播放页秒数读取（含"金币数不能当秒数"）、入口 reason→main 状态映射。
- **没有覆盖**：`core/quick.py`、`core/guard.py`、`core/combo.py`、`combo` 调度、养号/首页浏览/切号、GUI、MJPEG 管线、handler 服务。改这些只能靠真机手验。
- 生成新夹具：`python tools\dump_fixtures.py`（会连真机跑真实 OCR，谨慎）。

---

## 9. 已知问题与改进清单（按性价比排序）

### 9.1 工作区有 7 个文件未提交，基线不干净

```
M core/quick.py  gui.py  requirements.txt
M tasks/录制任务/广告自动化/ad_flow/engine.py
M tasks/录制任务/广告自动化/ad_flow/pages/player.py
M tasks/通用/wda_up.py  启动.vbs
```

接手第一件事：`git diff` 看清这 7 处再动手，否则你会覆盖别人正在写的东西。

### 9.2 README 已严重滞后（**最容易误导读新人的点**）

- `README.md:8-28` 的目录树没有 `ad_flow/`、`tests/`、`docs/`、`models/`，也把 `tasks/快手宝箱` 当成主业务。
- `README.md:34-41` 只列 6 个任务，实际 GUI 有 6 内置 + 4 动态 + 2 组合。
- 卸载清单里的 `pymobiledevice3` 版本与 `requirements.txt`（11.16.3）不一致。
- 建议：README 只留"安装/启动/坐标怎么量/常见问题"，把结构说明指向本文档；或直接合并。

### 9.3 根目录与 data 的垃圾没人清

| 对象 | 体量 | 建议 |
|---|---|---|
| `data/shobs/`（handoff 截图） | 100 张 / 84 MB | 加保留策略（done 后删图，或按天数滚动） |
| `data/materials/` | 87 文件 / 49 MB | 只保留在用素材，`_prune_unused_frames` 已有能力但没自动跑 |
| `data/_*.log`、`_g2.txt` 等 | 20+ 个 | 一次性探测残留，删 |
| 根目录 `sideloadlydaemon.log`(140KB)、`cuda_path_backup.txt`、`启动.vbs.bak`、`tasks/通用/mirror.py.bak` | — | 移入 `docs/` 或删；`.bak` 进 .gitignore |
| `.venv/`、`.idea/`、`.superpowers/`、`sideloadlydaemon.log` | 仓库体积的最大头 | **`.gitignore` 没覆盖**，`git status` 一直脏 |

### 9.4 `gui.py` 与 `forms.py` 是两块巨石

- `gui.py` 2006 行、9 个类挤在一个文件，`App._build` 一段就 140 行（`gui.py:1255-1395`）。
- `forms.py` 1259 行（全项目最大），职责从"随机手机号"到"分段滚动提交"全包，而 docstring 说的是"只提供可复用的小函数"。
- 可行的拆分边界：gui → `gui/app.py` `gui/preview.py` `gui/dialogs.py`；forms → `forms/fields.py`（生成/定位/写入）+ `forms/options.py`（单选/下拉/卡片）+ `forms/submit.py`（提交/协议/滚动）。拆完必须让 75 个测试原样绿。

### 9.5 硬编码与隐式契约

- `core/quick.py:28` 默认 UDID 写死 `00008030-001E44DE02D0802E`（作者那台 iPhone 11）；换机器不改环境变量就会操作错设备。
- `collect.py:185-187` 在 **import 时**给 `ad_page` 注入 provider：任何新入口（新脚本、新测试、repl）只要忘了 import collect，判定层就静默拿到空 nodes/空胶囊（不会报错，只会一直判 unknown）。建议改成显式 `ad_page.configure()` 调用点，并 `assert` 已注入。
- `ad_flow/coords.py` 与 `ad_page.py`/`forms.py` 各有 `_box_width` 实现，`ad_vocab.py` 词表与 `pops.RULES` 触发词有重叠（改文案要两处一起看）。

### 9.6 `.gitignore` 与"已被跟踪"冲突

`tasks/录制任务/` 整目录在 `.gitignore:28`，但历史已 `git add -f` 了 34 个文件（广告自动化 27 个）。后果：**新增页面 `ad_flow/pages/*.py` 默认不会被 git 看到**，`git status` 干净但代码丢了。建议从 .gitignore 移除该行（或改成只忽略 `tasks/录制任务/*.py.bak`）。

### 9.7 缺观测与统计

目前只有屏幕日志，没有一条广告的落库结果（金币数、成功/失败原因分布、耗时）。`engine.run_ad` 已经返回 `{"ok","reason","ad"}`，`ad` 里有 route/tries/errors——只差在 `main` 里落一行 JSONL（`data/logs/ads.jsonl`），就能做成功率与瓶颈分析（`bench_ocr_cost.py` 的模型也就能对照实测）。

### 9.8 无自动化的"契约检查"

- `registry.check()`（ORDER/_MODULES/NAME/match/act 一致性）实现了但**没人调用**；`coords.check()` 同理。
- 建议加一条测试：`registry.check() == []`、`coords.check() == []`、`all pages import 后 NAME==文件名`，这样新增页面漏改 ORDER 会立刻红。

### 9.9 handoff（人在环）是半成品

- `core/handoff.py` + `core/handoff_server.py` 写得很完整（指纹台账、待办、挂起轮询、回放），但**没有任何任务脚本调用它**（全仓库只有 `gui.py:1829 _open_handoff` 拉起服务）。
- 现状证据：`data/handoff/pending/` 里 **100 条 status=open** 的待办（没人处理）、`data/shobs/` 84 MB 截图、`data/handoff/cases.json` 里 2 条台账的 `actions` **全是空数组**（命中后回放不了任何动作）。广告自动化目前靠自己 `pages/unknown.py` 的「只点 `<` 退一级」兜底，两套机制互不知道。
- 要么接线（unknown 页 `fail` 时 `post_pending` 并降级回放），要么整块删掉（含 `data/handoff`、`data/shobs`）。**不要**留着两套互不知道的 unknown 兜底，后面改一处会踩另一处。

---

## 10. 改动检查清单（给下一个 AI 的硬规则）

1. **先跑测试**：`python -m unittest discover -s tests` 必须 75 绿；改完再跑一次。
2. **改坐标前确认基准**：所有字面量按 414×896 写；设备差异交给 `screen.scaled`/`inv`，不要在脚本里写第二套换算。
3. **点击只走 `tap2`**（`/actions`）；`tap`（`/wda/tap/0`）在某些设备/系统上 404。
4. **任何写屏幕动作必须先确认前台是目标 App**：新代码用 `ad_flow/actions.py`，别直接 `quick.tap2`。
5. **页面插件只返回 4 个值**，点完一律 `advanced`，不要假设下一帧是什么页。
6. **新增弹窗 = 往 `pops.RULES` 加一行**（带注释说明为什么这么判、踩过什么坑）；不要在页面里写临时判定。
7. **换条只走 `next_flow.to_next()`**；不要用"点完胶囊 × 就当换完了"的旧逻辑。
8. **未知页/商品页回退只给 `corner`**（左上箭头），不给 ×：× 会关掉整条广告链。
9. **source 很贵（≈10s）**：只在固定手段全失效时拉，遵守 `src_budget=2`。
10. **日志写结论不写过程**：`log.log("…", tag="OK/WARN/ERR")`，格式 `[时:分:秒] [第N轮 第M步 还剩Ns] 正文`。
11. **新增任务**：脚本 + `data/tasks.json` 注册（或加进 OPERATIONS）+ 必要时给 `README` 补一行；不要在 gui.py 里写业务。
12. **提交前**：确认没有把 `data/`（sid/unlock/params/截图）和 `.venv` 加进 git；`tasks/录制任务` 新文件需要 `git add -f`（见 §9.6）。
