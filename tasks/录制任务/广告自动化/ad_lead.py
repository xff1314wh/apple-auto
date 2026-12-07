# -*- coding: utf-8 -*-
"""留资表单处理：从 广告咨询.py 拆出的 handle_lead（原样搬运，逻辑未改）。

handle_lead 依赖拍帧 / OCR / 点击 / 词表 / GUARD 等 32 个名字，全都定义在主模块里。
为了「搬代码不改代码」，这里不在顶部 import，而是由主模块在加载末尾调用
bind(主模块)，把这些名字注入本模块 globals —— 函数体与拆分前逐字相同。
"""
import time  # noqa: F401  handle_lead 内部直接用 time.sleep

# AST 分析得到的外部依赖（内置函数除外，漏一个就会 NameError）
_NEED = (
    "AGREEMENT_WORDS",
    "GUARD",
    "LEAD_SCROLL_WAIT",
    "OPTION_PREFER",
    "TAP_GAP",
    "_agree_dot",
    "_already_filled",
    "_classify_field",
    "_dot_checked",
    "_field_blocks",
    "_field_eid",
    "_field_hint",
    "_fill_field",
    "_find_code_btn",
    "_find_submit_node",
    "_force_phone",
    "_geom_option_rows",
    "_hide_keyboard",
    "_hit_submit",
    "_masked_phone",
    "_ocr_option_rows",
    "_select_row",
    "_under_form_title",
    "_write_textfield",
    "_xml_nodes",
    "gen_name",
    "gen_phone",
    "hit",
    "is_lead_form",
    "LIST_FILTER_WORDS",
    "log",
    "pick_select_first",
    "quick",
    "shot_items",

)


def bind(main):
    """由主模块调用：把它命名空间里的依赖注入本模块。缺依赖直接报错，不静默降级。

    main 可以传模块，也可以传 globals()：后者在「没注册进 sys.modules」的加载方式下更稳。
    """
    if isinstance(main, dict):
        missing = [k for k in _NEED if k not in main]
        get = main.__getitem__
    else:
        missing = [k for k in _NEED if not hasattr(main, k)]
        get = lambda k: getattr(main, k)
    if missing:
        raise AttributeError("ad_lead 依赖缺失: %s" % ", ".join(missing))
    g = globals()
    for k in _NEED:
        g[k] = get(k)


def _ocr_center_of(label, items):
    """按文字在当前 OCR 帧里找按钮中心；找不到返回 None。"""
    key = (label or "").strip()
    if not key:
        return None
    for it in items or []:
        if (it.text or "").strip() == key:
            return it.center
    for it in items or []:
        if key in (it.text or ""):
            return it.center
    return None


def _on_screen(center):
    """只认真实落在屏幕可视区的点：source 会带出滚动区外的节点，点上去是空的。"""
    x, y = center
    return 8 <= x <= 406 and 100 <= y <= 850


def _is_filter_label(label):
    """商户列表 / 筛选条噪音文案（全部分类 / 综合 / 排序…），不作为表单选项点。"""
    t = label or ""
    return any(w in t for w in LIST_FILTER_WORDS)


def handle_lead():
    """通用留资表单：source 优先定位输入框 / 提交按钮，OCR 占位词兜底。

    字段不固定，按输入框占位 / 标签语义分类：手机电话框填随机手机号，姓名框填随机
    中文名，其余文字框填短文本；协议勾选左侧圆点；提交点到即退，不等结果。
    source 抓不到输入框时（封闭 WebView），退回 OCR 占位词定位。
    """
    gate_items = shot_items()
    gate_nodes = _xml_nodes()
    if not is_lead_form(gate_items, gate_nodes):
        log("  非表单页，跳过填表")
        return False

    used_opts = set()
    used_opt_names = set()   # 已点过的单选选项文字，二次点会取消选中
    tapped_pts = []          # 已点过的选项中心，label 对不上时按坐标兜底去重
    filled_fields = set()    # 已填输入框坐标（同屏兜底去重）
    filled_keys = set()      # 已填输入框语义 key（跨滚动去重）
    filled_kinds = set()     # 已填字段类别：phone / name / text
    agreed = False           # 隐私协议本轮只勾一次
    idle_screens = 0         # 连续零进展屏数：两屏无增长就停止，不再空滑
    for screen in range(4):
        items = shot_items()
        GUARD.check_and_handle(items)
        taps_before = len(tapped_pts)
        fields_before = len(filled_fields)

        # 折叠分组（「预算范围  展开」那种）：选项压根不在屏上，先点开再重抓一帧。
        # 真机上这一组默认是收起的，不展开就永远只有标题没有档位。
        exp = hit(items, ["展开"])
        if exp is not None:
            quick.tap2(int(exp.center[0]), int(exp.center[1]))
            log("  点「展开」放出折叠分组")
            time.sleep(0.7)
            items = shot_items()

        nodes = _xml_nodes()

        if nodes:
            # —— source 轨：按字段块归属匹配，标题下的输入框 / 选项各归各字段 ——
            textfields = [x for x in nodes if x["type"] == "XCUIElementTypeTextField"]
            eids = quick.find_elements("//XCUIElementTypeTextField")
            tf_idx = {id(f): i for i, f in enumerate(textfields)}
            blocks = _field_blocks(nodes)

            for b in blocks:
                kind = _classify_field(b["title"])
                if kind == "skip":
                    continue  # 城市 / 地区 / 验证码选择器，不填不点
                for f in b["fields"]:
                    if not _on_screen(f["center"]):
                        continue      # 屏外字段留到下一屏，不在看不见的地方点
                    hint = _field_hint(f, nodes)
                    fkind = _classify_field(hint)
                    fkind = kind if fkind == "text" else fkind
                    if fkind == "skip":
                        continue
                    fkey = (fkind, b["title"], hint)
                    if f["center"] in filled_fields or fkey in filled_keys:
                        continue
                    eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                    if _already_filled(f):
                        filled_fields.add(f["center"])
                        filled_kinds.add(fkind)   # 页面本来就有合法值，同样算"填好了"
                        continue
                    _write_textfield(f, fkind, eid, filled_fields, filled_kinds)
                    filled_keys.add(fkey)
                # 块内单选选项（度数 / 年龄 / 性别等）：点第一个，已点过不再点（二次点会取消选中）
                if b["options"]:
                    opts = sorted(b["options"], key=lambda n: (n["center"][1], n["center"][0]))
                    # OPTION_PREFER 命中就先点它，比如填表想统一选"孩子"；没配就点第一个
                    pref = next((o for o in opts
                                 if any(w in (o.get("label") or "") for w in OPTION_PREFER)), None)
                    opt = pref or opts[0]
                    # 卡片容器自身 name 常为空，去重键退化成 label / 坐标，避免空名互相顶掉
                    oname = (opt.get("label") or opt.get("name") or "").strip() or \
                        f"@{int(opt['center'][0])},{int(opt['center'][1])}"
                    if _is_filter_label(oname) or oname in used_opt_names:
                        continue
                    pt = _ocr_center_of(oname, items) or opt["center"]
                    quick.tap2(*[int(v) for v in pt])
                    used_opt_names.add(oname)
                    tapped_pts.append((int(pt[0]), int(pt[1])))
                    log(f"  source 点选选项 {oname}（{b['title']}）")

            # 未归属到标题的输入框：兜底按占位词分类填
            for f in textfields:
                if not _on_screen(f["center"]):
                    continue
                hint = _field_hint(f, nodes)
                kind = _classify_field(hint)
                if kind == "skip" or kind in filled_kinds:
                    continue
                if f["center"] in filled_fields:
                    continue
                eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                if _already_filled(f):
                    filled_fields.add(f["center"])
                    filled_kinds.add(kind)        # 已有真值计入，避免安全阀误杀
                    continue
                _write_textfield(f, kind, eid, filled_fields, filled_kinds)
                filled_keys.add((kind, "", hint))
                log(f"  source 兜底填入（{kind}）于 {f['center']}")

            # 收键盘，避免遮挡协议行 / 下拉
            _hide_keyboard()

            # 选项坐标一律现取：source 节点坐标会随键盘开合 / 页面滚动失效
            # （实测按旧坐标连点 8 下，一个都没选中）。每点一次现截一帧，
            # 用此刻 OCR 的文字中心去点，点完再看下一帧还有没有漏的组。
            for _round in range(10):
                if quick.keyboard_shown():
                    # 键盘弹着时整页上移，这一帧的坐标按下就偏了；先收键盘再取坐标
                    _hide_keyboard()
                    time.sleep(0.4)
                    continue
                fresh = shot_items()
                if not fresh:
                    break
                todo = [r for r in _ocr_option_rows(fresh)
                        if _on_screen(r[0]["center"])
                        and _under_form_title(r[0]["center"][1], fresh)
                        and not any(_is_filter_label(o["label"])
                                    or o["label"] in used_opt_names for o in r)]
                if not todo:
                    break
                o = todo[0][0]
                x, y = int(o["center"][0]), int(o["center"][1])
                quick.tap2(x, y)
                used_opt_names.add(o["label"])
                tapped_pts.append((x, y))
                log(f"  点选选项 {o['label']}（OCR 实时 {x},{y}）")
                time.sleep(0.3)

            # 必选下拉（请选择门店 / 城市 / 车型）：点开逐级选第一项。
            # 必须放在收键盘之后：键盘弹出时整页上移 200pt，按坐标点会点到别的地方
            if _select_row(nodes) is not None:
                pick_select_first()
                nodes = _xml_nodes()

            # 勾选隐私协议：优先取协议文字左侧的小尺寸圆点节点，否则按文字左缘偏移
            if not agreed:
                agree = next((n for n in nodes if any(k in n["name"] for k in AGREEMENT_WORDS)), None)
                if agree is not None:
                    box = _agree_dot(nodes, agree)
                    if box is not None and _dot_checked(box):
                        # 表单常在上面的选项选完后自动勾上协议（8100 实测），
                        # 这时再点一下等于取消勾选，提交会被打回。
                        agreed = True
                        log("  隐私协议默认已勾选，跳过")
                    else:
                        cx, cy = box["center"] if box else (max(24, int(agree["x"] - 12)), agree["center"][1])
                        quick.tap2(cx, cy)
                        agreed = True
                        log("  已勾选隐私协议")
                        # 点完复核：变回未勾选说明刚才点反了（原本就是勾上的），补点回来
                        after = _xml_nodes()
                        box2 = _agree_dot(after, agree)
                        if box2 is not None and not _dot_checked(box2):
                            quick.tap2(*[int(v) for v in box2["center"]])
                            log("  勾选状态点反了，已补点回选中")

            # 本屏还点到新选项 = 表单没走完（下面还有组），先下去把剩下的点掉。
            # 提交按钮一直吸在屏底，不拦这一下，第一屏就提交了，下面两组永远轮不到。
            progress = (len(tapped_pts) > taps_before
                        or len(filled_fields) > fields_before)
            idle_screens = 0 if progress else idle_screens + 1
            if idle_screens >= 2:
                log("  连续两屏零进展，停止填表")
                return False
            if progress and screen < 3 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏做完（勾选 {len(tapped_pts) - taps_before} / 填字段 {len(filled_fields) - fields_before}），下滑一点继续")
                quick.swipe2(207, 660, 207, 520, 220)
                time.sleep(LEAD_SCROLL_WAIT)
                continue

            # 提交按钮：source 定位优先；封闭 WebView 按钮 source 抓不到，退回 OCR 文字定位
            # 电话必须是完整号：脱敏的历史号一律不用
            if _masked_phone(nodes):
                if not _force_phone(textfields):
                    log("  电话改不成完整号，放弃提交（不用历史脱敏号留资）")
                    return False
                nodes = _xml_nodes()

            if not filled_kinds and not tapped_pts:
                # 字段没填、选项也没勾，才是空表；只勾了选项的表照样能提交
                log("  没填到任何字段也没勾选项，放弃提交，直接返回")
                return False
            # 必选项还是「请选择xxx」= 下拉没选上（比如该城市没有可选的店），
            # 这种点了也会被前端校验驳回，不如放过，交给 close_ad 退出
            if _select_row(nodes) is not None:
                log("  必选项仍是「请选择」状态，放弃提交")
                return False
            # 所有填表 / 勾选 / 下滑动作结束后，先静止一拍等页面动画落定，
            # 再截帧 OCR 定位：滚动末帧、键盘收起落帧坐标都偏，旧帧会点空；
            # 只认屏内坐标，屏外节点 / 文字不碰。
            time.sleep(0.6)
            fresh = shot_items()
            fresh_nodes = _xml_nodes() or []
            btn = _hit_submit(fresh)
            if btn is not None and _on_screen(btn.center):
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 实时定位），立即返回")
                time.sleep(TAP_GAP)
                return
            sub = _find_submit_node(fresh_nodes)
            if sub is not None and _on_screen(sub["center"]):
                quick.tap2(*[int(v) for v in sub["center"]])
                log("  已点提交（source 定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(fresh, fresh_nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return
        else:
            # —— OCR 兜底轨：按占位词分类填写 ——
            for it in items:
                kind = _classify_field(it.text or "")
                if kind in ("skip", "text") or kind in filled_kinds:
                    continue
                if kind == "phone":
                    # 必须先清空再输入。这里原来是「点一下直接 keys」，框里如果已经
                    # 有东西（常见是运营商前缀留下的一个 "1"，或上次填残的号），
                    # 输入就是往后拼接 —— 拼出 "1138…" 这种 11 开头、12 位的号。
                    # 拿不到元素句柄就没法清，宁可跳过这个字段，也不拼脏号。
                    eid = _field_eid(it.text or "")
                    if eid is None:
                        log("  手机号框拿不到句柄，跳过（避免残留拼接成错误号码）")
                        continue
                    _fill_field({"placeholder": it.text or "", "value": "",
                                 "center": it.center}, gen_phone(), eid)
                    filled_kinds.add("phone")
                    log("  OCR 填入随机手机号（已先清空）")
                elif kind == "name":
                    quick.tap2(*[int(v) for v in it.center])
                    quick.keys(gen_name())
                    filled_kinds.add("name")
                    log("  OCR 填入随机姓名")
            if not agreed:
                agree = hit(items, AGREEMENT_WORDS)
                if agree:
                    quick.tap2(max(24, int(agree.box[0][0] - 24)), int(agree.center[1]))
                    agreed = True
                    log("  OCR 勾选隐私协议")

            # 按行分组点：一行里每个未点过的组各点第一个。
            # 只点第一个（旧 _first_option）的话，年龄之后的组永远轮不到。
            for row in _ocr_option_rows(items):
                for o in row:
                    if _is_filter_label(o["label"]) or o["label"] in used_opt_names:
                        continue
                    if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                           for x, y in tapped_pts):
                        continue
                    quick.tap2(*o["center"])
                    used_opt_names.add(o["label"])
                    tapped_pts.append(o["center"])
                    log(f"  点选选项 {o['label']}（OCR 组 y={o['center'][1]}）")
                    break

            if not filled_kinds and not tapped_pts:
                log("  没填到任何字段也没勾选项，放弃提交，直接返回")
                return False
            progress = (len(tapped_pts) > taps_before
                        or len(filled_fields) > fields_before)
            idle_screens = 0 if progress else idle_screens + 1
            if idle_screens >= 2:
                log("  连续两屏零进展，停止填表")
                return False
            if progress and screen < 3 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏做完（勾选 {len(tapped_pts) - taps_before} / 填字段 {len(filled_fields) - fields_before}），下滑一点继续")
                quick.swipe2(207, 660, 207, 520, 220)
                time.sleep(LEAD_SCROLL_WAIT)
                continue
            time.sleep(0.6)
            fresh = shot_items()
            fresh_nodes = _xml_nodes() or []
            btn = _hit_submit(fresh)
            if btn:
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 兜底定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(fresh, fresh_nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return

        # 本屏未到底，上滑看下一屏字段与按钮
        quick.swipe2(207, 660, 207, 520, 220)
        time.sleep(LEAD_SCROLL_WAIT)
    # 三屏走完还没有提交：长表单早被滑过去了，提交按钮在屏外。
    # 先往上拉回表单顶部再找，否则填得再好也交不出去。
    for _ in range(3):
        quick.swipe2(207, 380, 207, 720, 240)
        time.sleep(0.3)
    items = shot_items()
    nodes2 = _xml_nodes()
    sub2 = _find_submit_node(nodes2) if nodes2 else None
    if sub2 is not None:
        quick.tap2(*sub2["center"])
        log("  已点提交（回顶后 source 定位）")
        time.sleep(TAP_GAP)
        return
    btn2 = _hit_submit(items)
    if btn2 is not None:
        quick.tap2(*[int(v) for v in btn2.center])
        log("  已点提交（回顶后 OCR 定位）")
        time.sleep(TAP_GAP)
        return
    log("  表单未找到提交按钮，按兜底返回")
