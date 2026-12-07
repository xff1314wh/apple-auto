# -*- coding: utf-8 -*-
"""留资表单：多屏填写流程。

依赖全部显式 import（不再用 bind(globals()) 注入）：
    ad_flow.forms    字段工具（手机号、输入框、单选、下拉、提交）
    ad_flow.collect  截帧 / source
    ad_flow.pops     弹窗（填表途中冒出来的定位授权、挽留层）
    ad_flow.log      日志

返回结构化结果，调用方据此决定重试还是放弃：
    {"ok": bool, "reason": str, "filled": [str]}
reason 取值：no_form / no_progress / masked_phone / nothing_filled /
            required_blocked / submitted / submit_missing
"""
import time

from ad_flow import actions, collect, forms, log, pops
from ad_page import hit, is_lead_form
from ad_vocab import AGREEMENT_WORDS, LIST_FILTER_WORDS

PAGE = "form"


def _ocr_center_of(label, items):
    """按文字在当前帧里找按钮中心。"""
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
    """只认屏内有效区的点：source 会带出滚动区外的节点。"""
    x, y = center
    return 8 <= x <= 406 and 100 <= y <= 850


def _is_filter_label(label):
    return any(w in (label or "") for w in LIST_FILTER_WORDS)


def _result(ok, reason, filled):
    return {"ok": ok, "reason": reason, "filled": list(filled)}


def handle_lead():
    """通用留资表单：source 优先，OCR 兜底，最多 4 屏；提交到即返回。"""
    gate_items = collect.shot_items()
    gate_nodes = collect.nodes()
    if not is_lead_form(gate_items, gate_nodes):
        log.log("这一帧不是表单页，不填", page=PAGE, act="gate")
        return _result(False, "no_form", [])

    used_opt_names = set()
    tapped_pts = []
    filled_fields = set()
    filled_keys = set()
    filled_kinds = set()
    filled_names = []          # 供调用方统计「填了哪些字段」
    agreed = False
    idle_screens = 0

    for screen in range(4):
        items = collect.shot_items()
        pops.dismiss(items, collect.nodes())
        taps_before = len(tapped_pts)
        fields_before = len(filled_fields)

        # 折叠分组（「预算范围 展开」）先点开
        exp = hit(items, ["展开"])
        if exp is not None:
            actions.tap(*exp.center)
            log.log("点「展开」放出折叠分组", page=PAGE, act="expand")
            time.sleep(0.7)
            items = collect.shot_items()

        nodes = collect.nodes()

        if nodes:
            textfields = [x for x in nodes if x["type"] == "XCUIElementTypeTextField"]
            eids = actions.find_elements("//XCUIElementTypeTextField")
            tf_idx = {id(f): i for i, f in enumerate(textfields)}
            blocks = forms._field_blocks(nodes)

            for b in blocks:
                kind = forms._classify_field(b["title"])
                if kind == "skip":
                    continue
                for f in b["fields"]:
                    if not _on_screen(f["center"]):
                        continue
                    hint = forms._field_hint(f, nodes)
                    fkind = forms._classify_field(hint)
                    fkind = kind if fkind == "text" else fkind
                    if fkind == "skip":
                        continue
                    fkey = (fkind, b["title"], hint)
                    if f["center"] in filled_fields or fkey in filled_keys:
                        continue
                    eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                    if forms._already_filled(f):
                        filled_fields.add(f["center"])
                        filled_kinds.add(fkind)
                        continue
                    forms._write_textfield(f, fkind, eid, filled_fields, filled_kinds)
                    filled_keys.add(fkey)
                    filled_names.append(fkind)

                if b["options"]:
                    opts = sorted(b["options"], key=lambda n: (n["center"][1], n["center"][0]))
                    pref = next((o for o in opts
                                 if any(w in (o.get("label") or "") for w in forms.OPTION_PREFER)), None)
                    opt = pref or opts[0]
                    oname = (opt.get("label") or opt.get("name") or "").strip() or \
                        "@%d,%d" % (int(opt["center"][0]), int(opt["center"][1]))
                    if _is_filter_label(oname) or oname in used_opt_names:
                        continue
                    pt = _ocr_center_of(oname, items) or opt["center"]
                    actions.tap(*pt)
                    used_opt_names.add(oname)
                    tapped_pts.append((int(pt[0]), int(pt[1])))
                    filled_names.append("option:%s" % oname)
                    log.log("source 点选选项 %s（%s）" % (oname, b["title"]),
                            page=PAGE, act="pick")

            # 未归属到标题的输入框：按占位词兜底
            for f in textfields:
                if not _on_screen(f["center"]):
                    continue
                hint = forms._field_hint(f, nodes)
                kind = forms._classify_field(hint)
                if kind == "skip" or kind in filled_kinds:
                    continue
                if f["center"] in filled_fields:
                    continue
                eid = eids[tf_idx[id(f)]] if tf_idx[id(f)] < len(eids) else None
                if forms._already_filled(f):
                    filled_fields.add(f["center"])
                    filled_kinds.add(kind)
                    continue
                forms._write_textfield(f, kind, eid, filled_fields, filled_kinds)
                filled_keys.add((kind, "", hint))
                filled_names.append(kind)
                log.log("source 兜底填入（%s）于 %s" % (kind, f["center"]),
                        page=PAGE, act="fill")

            forms._hide_keyboard()

            # 选项坐标现取：键盘开合 / 滚动后旧坐标必然点空
            for _round in range(10):
                if actions.keyboard_shown():
                    forms._hide_keyboard()
                    time.sleep(0.4)
                    continue
                fresh = collect.shot_items()
                if not fresh:
                    break
                todo = [r for r in forms._ocr_option_rows(fresh)
                        if _on_screen(r[0]["center"])
                        and forms._under_form_title(r[0]["center"][1], fresh)
                        and not any(_is_filter_label(o["label"])
                                    or o["label"] in used_opt_names for o in r)]
                if not todo:
                    break
                o = todo[0][0]
                x, y = int(o["center"][0]), int(o["center"][1])
                actions.tap(x, y)
                used_opt_names.add(o["label"])
                tapped_pts.append((x, y))
                filled_names.append("option:%s" % o["label"])
                log.log("点选选项 %s（OCR 实时 %d,%d）" % (o["label"], x, y),
                        page=PAGE, act="pick")
                time.sleep(0.3)

            if forms._select_row(nodes) is not None:
                forms.pick_select_first()
                nodes = collect.nodes()

            if not agreed:
                agree = next((n for n in nodes if any(k in n["name"] for k in AGREEMENT_WORDS)), None)
                if agree is not None:
                    box = forms._agree_dot(nodes, agree)
                    if box is not None and forms._dot_checked(box):
                        agreed = True
                        log.log("隐私协议默认已勾选，跳过", page=PAGE, act="agree")
                    else:
                        cx, cy = box["center"] if box else (max(24, int(agree["x"] - 12)), agree["center"][1])
                        actions.tap(cx, cy)
                        agreed = True
                        log.log("已勾选隐私协议", page=PAGE, act="agree")
                        after = collect.nodes()
                        box2 = forms._agree_dot(after, agree)
                        if box2 is not None and not forms._dot_checked(box2):
                            actions.tap(*[int(v) for v in box2["center"]])
                            log.log("勾选状态点反了，已补点回选中", page=PAGE, act="agree")

            progress = (len(tapped_pts) > taps_before
                        or len(filled_fields) > fields_before)
            idle_screens = 0 if progress else idle_screens + 1
            if idle_screens >= 2:
                log.log("连续两屏零进展，停止填表", page=PAGE, act="fill")
                return _result(False, "no_progress", filled_names)
            if progress and screen < 3 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log.log("本屏做完（选项 +%d / 字段 +%d），下滑继续"
                        % (len(tapped_pts) - taps_before, len(filled_fields) - fields_before),
                        page=PAGE, act="scroll")
                actions.swipe(207, 660, 207, 520, 220)
                time.sleep(forms.LEAD_SCROLL_WAIT)
                continue

            if forms._masked_phone(nodes):
                if not forms._force_phone(textfields):
                    log.log("电话改不成完整号，放弃提交（不用脱敏历史号）",
                            page=PAGE, act="submit")
                    return _result(False, "masked_phone", filled_names)
                nodes = collect.nodes()

            if not filled_kinds and not tapped_pts:
                log.log("没填到字段也没勾选项，放弃提交", page=PAGE, act="submit")
                return _result(False, "nothing_filled", filled_names)
            if forms._select_row(nodes) is not None:
                log.log("必选项仍是「请选择」，提交会被打回，放弃", page=PAGE, act="submit")
                return _result(False, "required_blocked", filled_names)

            time.sleep(0.6)
            fresh = collect.shot_items()
            fresh_nodes = collect.nodes()
            btn = forms._hit_submit(fresh)
            if btn is not None and _on_screen(btn.center):
                actions.tap(*btn.center)
                log.log("已点提交（OCR 实时定位），立即返回", page=PAGE, act="submit")
                time.sleep(forms.TAP_GAP)
                return _result(True, "submitted", filled_names)
            sub = forms._find_submit_node(fresh_nodes)
            if sub is not None and _on_screen(sub["center"]):
                actions.tap(*sub["center"])
                log.log("已点提交（source 定位），立即返回", page=PAGE, act="submit")
                time.sleep(forms.TAP_GAP)
                return _result(True, "submitted", filled_names)
            code_pos = forms._find_code_btn(fresh, fresh_nodes)
            if code_pos is not None:
                actions.tap(code_pos[0], code_pos[1])
                log.log("已点「获取验证码」（拆行兜底），立即返回", page=PAGE, act="submit")
                time.sleep(forms.TAP_GAP)
                return _result(True, "submitted", filled_names)

        else:
            # OCR 轨：按占位词分类填
            for it in items:
                kind = forms._classify_field(it.text or "")
                if kind in ("skip", "text") or kind in filled_kinds:
                    continue
                if kind == "phone":
                    eid = forms._field_eid(it.text or "")
                    if eid is None:
                        log.log("手机号框拿不到句柄，跳过（避免残留拼接）", page=PAGE, act="fill")
                        continue
                    forms._fill_field({"placeholder": it.text or "", "value": "",
                                       "center": it.center}, forms.gen_phone(), eid)
                    filled_kinds.add("phone")
                    filled_names.append("phone")
                    log.log("OCR 填入随机手机号（已先清空）", page=PAGE, act="fill")
                elif kind == "name":
                    actions.tap(*it.center)
                    actions.keys(forms.gen_name())
                    filled_kinds.add("name")
                    filled_names.append("name")
                    log.log("OCR 填入随机姓名", page=PAGE, act="fill")

            if not agreed:
                agree = hit(items, AGREEMENT_WORDS)
                if agree:
                    actions.tap(max(24, int(agree.box[0][0] - 24)), int(agree.center[1]))
                    agreed = True
                    log.log("OCR 勾选隐私协议", page=PAGE, act="agree")

            for row in forms._ocr_option_rows(items):
                for o in row:
                    if _is_filter_label(o["label"]) or o["label"] in used_opt_names:
                        continue
                    if any(abs(o["center"][0] - x) < 18 and abs(o["center"][1] - y) < 18
                           for x, y in tapped_pts):
                        continue
                    actions.tap(*o["center"])
                    used_opt_names.add(o["label"])
                    tapped_pts.append(o["center"])
                    filled_names.append("option:%s" % o["label"])
                    log.log("点选选项 %s（OCR 组 y=%d）" % (o["label"], o["center"][1]),
                            page=PAGE, act="pick")
                    break

            if not filled_kinds and not tapped_pts:
                log.log("没填到字段也没勾选项，放弃提交", page=PAGE, act="submit")
                return _result(False, "nothing_filled", filled_names)
            progress = (len(tapped_pts) > taps_before
                        or len(filled_fields) > fields_before)
            idle_screens = 0 if progress else idle_screens + 1
            if idle_screens >= 2:
                log.log("连续两屏零进展，停止填表", page=PAGE, act="fill")
                return _result(False, "no_progress", filled_names)
            if progress and screen < 3 \
                    and hit(items, ["为您精选", "猜你喜欢", "划到底啦", "热门推荐"]) is None:
                log.log("本屏做完，下滑继续", page=PAGE, act="scroll")
                actions.swipe(207, 660, 207, 520, 220)
                time.sleep(forms.LEAD_SCROLL_WAIT)
                continue
            time.sleep(0.6)
            fresh = collect.shot_items()
            fresh_nodes = collect.nodes()
            btn = forms._hit_submit(fresh)
            if btn:
                actions.tap(*btn.center)
                log.log("已点提交（OCR 兜底定位），立即返回", page=PAGE, act="submit")
                time.sleep(forms.TAP_GAP)
                return _result(True, "submitted", filled_names)
            code_pos = forms._find_code_btn(fresh, fresh_nodes)
            if code_pos is not None:
                actions.tap(code_pos[0], code_pos[1])
                log.log("已点「获取验证码」（兜底），立即返回", page=PAGE, act="submit")
                time.sleep(forms.TAP_GAP)
                return _result(True, "submitted", filled_names)

        actions.swipe(207, 660, 207, 520, 220)
        time.sleep(forms.LEAD_SCROLL_WAIT)

    # 4 屏走完还没提交：拉回顶部再找一次
    for _ in range(3):
        actions.swipe(207, 380, 207, 720, 240)
        time.sleep(0.3)
    items = collect.shot_items()
    nodes2 = collect.nodes()
    sub2 = forms._find_submit_node(nodes2) if nodes2 else None
    if sub2 is not None:
        actions.tap(*sub2["center"])
        log.log("已点提交（回顶后 source 定位）", page=PAGE, act="submit")
        return _result(True, "submitted", filled_names)
    btn2 = forms._hit_submit(items)
    if btn2 is not None:
        actions.tap(*btn2.center)
        log.log("已点提交（回顶后 OCR 定位）", page=PAGE, act="submit")
        return _result(True, "submitted", filled_names)
    log.log("四屏走完没找到提交按钮", page=PAGE, act="submit")
    return _result(False, "submit_missing", filled_names)

# ---------------------------------------------------------------- 兼容期垫片
def bind(_namespace):
    """旧接口占位：老主文件末尾还调 ad_lead.bind(globals())。

    新代码一律显式 import（见文件头），不再往 globals 里塞函数。
    主文件瘦身那一步做完、把这行调用删掉之后，这个函数一起删。
    """
    return None