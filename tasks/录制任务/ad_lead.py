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


def handle_lead():
    """通用留资表单：source 优先定位输入框 / 提交按钮，OCR 占位词兜底。

    字段不固定，按输入框占位 / 标签语义分类：手机电话框填随机手机号，姓名框填随机
    中文名，其余文字框填短文本；协议勾选左侧圆点；提交点到即退，不等结果。
    source 抓不到输入框时（封闭 WebView），退回 OCR 占位词定位。
    """
    used_opts = set()
    used_opt_names = set()   # 已点过的单选选项文字，二次点会取消选中
    tapped_pts = []          # 已点过的选项中心，label 对不上时按坐标兜底去重
    filled_fields = set()    # 已填输入框坐标（同屏兜底去重）
    filled_keys = set()      # 已填输入框语义 key（跨滚动去重）
    filled_kinds = set()     # 已填字段类别：phone / name / text
    agreed = False           # 隐私协议本轮只勾一次
    for screen in range(3):
        items = shot_items()
        GUARD.check_and_handle(items)
        taps_before = len(tapped_pts)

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
                    if oname in used_opt_names:
                        continue
                    quick.tap2(*opt["center"])
                    used_opt_names.add(oname)
                    tapped_pts.append((int(opt["center"][0]), int(opt["center"][1])))
                    log(f"  source 点选选项 {oname}（{b['title']}）")

            # 未归属到标题的输入框：兜底按占位词分类填
            for f in textfields:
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

            # 几何兜底：按「一行几个等大卡片」认单选组，补齐词表 / 归属窗口漏掉的组。
            # 必须放在收键盘之后 —— 键盘弹着时整页上移 200pt，卡片坐标是偏的。
            for row in _geom_option_rows(nodes):
                if not _under_form_title(row[0]["center"][1], items):
                    continue      # 商户卡片 / 页头 tab，不是表单档位
                pref = next((o for o in row
                             if any(w in o["label"] for w in OPTION_PREFER)), None)
                o = pref or row[0]
                if o["label"] in used_opt_names:
                    continue
                if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                       for x, y in tapped_pts):
                    continue
                quick.tap2(*o["center"])
                used_opt_names.add(o["label"])
                tapped_pts.append(o["center"])
                log(f"  点选选项 {o['label']}（几何组 y={o['center'][1]}）")

            # OCR 轨补漏：source 里没归属到标题的组会整组落下（真机实测
            # 「需要种植牙齿数量」不在标题词表，它的档位一个都点不到）。
            # 这里按行再补一遍，靠 label / 坐标去重，已点过的不会点第二次。
            for row in _ocr_option_rows(items):
                labels = [o["label"] for o in row]
                if not _under_form_title(row[0]["center"][1], items):
                    continue      # 页头 tab / 商户卡片，不是表单档位
                if any(l in used_opt_names for l in labels):
                    continue      # 这一组已经点过，整行跳过 —— 点第二个会把选择改掉
                o = row[0]
                if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                       for x, y in tapped_pts):
                    continue
                quick.tap2(*o["center"])
                used_opt_names.add(o["label"])
                tapped_pts.append(o["center"])
                log(f"  点选选项 {o['label']}（OCR 补漏 y={o['center'][1]}）")
                time.sleep(0.25)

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
            if len(tapped_pts) > taps_before and screen < 2 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏新增 {len(tapped_pts) - taps_before} 个选择，下滑继续找剩余分组")
                quick.swipe2(207, 700, 207, 350, 260)
                time.sleep(LEAD_SCROLL_WAIT)
                continue

            # 提交按钮：source 定位优先；封闭 WebView 按钮 source 抓不到，退回 OCR 文字定位
            # 电话必须是完整号：脱敏的历史号一律不用
            if _masked_phone(nodes):
                if not _force_phone(textfields):
                    log("  电话改不成完整号，放弃提交（不用历史脱敏号留资）")
                    return False
                nodes = _xml_nodes()

            if not filled_kinds:
                # 一个字段都没填上还点提交，只会跳到别处或提交空表，直接退
                log("  没填到任何字段，放弃提交，直接返回")
                return False
            # 必选项还是「请选择xxx」= 下拉没选上（比如该城市没有可选的店），
            # 这种点了也会被前端校验驳回，不如放过，交给 close_ad 退出
            if _select_row(nodes) is not None:
                log("  必选项仍是「请选择」状态，放弃提交")
                return False
            sub = _find_submit_node(nodes)
            if sub is not None:
                quick.tap2(*sub["center"])
                log("  已点提交（source 定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return
            btn = _hit_submit(items)
            if btn:
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 兜底定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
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
                    if o["label"] in used_opt_names:
                        continue
                    if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                           for x, y in tapped_pts):
                        continue
                    quick.tap2(*o["center"])
                    used_opt_names.add(o["label"])
                    tapped_pts.append(o["center"])
                    log(f"  点选选项 {o['label']}（OCR 组 y={o['center'][1]}）")
                    break

            if not filled_kinds:
                log("  没填到任何字段，放弃提交，直接返回")
                return False
            if len(tapped_pts) > taps_before and screen < 2 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log(f"  本屏新增 {len(tapped_pts) - taps_before} 个选择，下滑继续找剩余分组")
                quick.swipe2(207, 700, 207, 350, 260)
                time.sleep(LEAD_SCROLL_WAIT)
                continue
            btn = _hit_submit(items)
            if btn:
                quick.tap2(*[int(v) for v in btn.center])
                log("  已点提交（OCR 兜底定位），立即返回")
                time.sleep(TAP_GAP)
                return
            code_pos = _find_code_btn(items, nodes)
            if code_pos is not None:
                quick.tap2(int(code_pos[0]), int(code_pos[1]))
                log("  已点「获取验证码」（拆行/变体兜底），立即返回")
                time.sleep(TAP_GAP)
                return

        # 本屏未到底，上滑看下一屏字段与按钮
        quick.swipe2(207, 700, 207, 350, 260)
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
