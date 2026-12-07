# -*- coding: utf-8 -*-
"""生成判定层回归夹具 tests/fixtures/pages.json。

做法：对每张历史截图跑一次真实 OCR，得到 items；在**当前生产代码**上算出
classify / identify 的结果作为期望值，一起落盘。之后任何重构都必须让这份
快照原样通过 —— 快照是拆分前的行为，绿即行为未变。

为了确定性，脚本会把两处"会自己抓设备"的函数替换成固定空值：
  _xml_nodes        -> []
  _capsule_zone_text -> ""
这样夹具只覆盖 OCR 轨（source 轨另行用合成节点做单测），不受真机连不连影响。

用法：D:\\python\\python.exe tools\\dump_fixtures.py
"""
import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "core")
TASK = os.path.join(ROOT, "tasks", "录制任务", "广告自动化")
for p in (CORE, TASK):
    if p not in sys.path:
        sys.path.insert(0, p)

MAIN = os.path.join(TASK, "广告咨询.py")
OUT = os.path.join(ROOT, "tests", "fixtures", "pages.json")

CLIP = r"C:\Users\熊非凡\AppData\Local\Doubao\User Data\ClipboardTemp"
PAGES = [
    ("groupon", os.path.join(CLIP, "6c707fd5-1c26-4d48-a458-0b112ca3771a.png"),
     "美团团购列表页：期望 blocked=goods"),
    ("chat", os.path.join(CLIP, "0a38de99-6367-4aff-81e2-1796db488399.png"),
     "百度系客服会话页：期望 consult=True"),
    ("location", os.path.join(CLIP, "3b10f4d9-fc00-4674-bfe5-ea0ba074915e.png"),
     "H5 落地页 + 系统定位弹窗：期望命中定位弹窗文案"),
    ("landing", os.path.join(CLIP, "5e491d0f-5943-47d7-915d-c1f31b8119a6.png"),
     "月子中心落地页：期望 consult=True"),
]


def load_main():
    spec = importlib.util.spec_from_file_location("ad_main", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # 去掉设备依赖，保证夹具确定性
    mod._xml_nodes = lambda *a, **k: []
    mod._capsule_zone_text = lambda *a, **k: ""
    return mod


def to_json_items(items):
    out = []
    for it in items:
        out.append({"text": it.text,
                    "x": int(it.center[0]),
                    "y": int(it.center[1])})
    return out


def main():
    import ocr as ocr_mod
    ad = load_main()
    pages = []
    for name, path, note in PAGES:
        if not os.path.exists(path):
            raise SystemExit("缺少截图：%s" % path)
        items = ocr_mod.recognize(open(path, "rb").read())
        jitems = to_json_items(items)
        caps = ad.identify({"items": items, "nodes": []})
        kind = ad.classify(items, [])
        pages.append({"name": name, "note": note, "file": os.path.basename(path),
                      "items": jitems,
                      "expect_type": kind,
                      "expect_caps": caps})
        print("%-9s items=%2d  type=%-10s caps=%s" % (name, len(items), kind, caps))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"version": 1, "pages": pages}, f, ensure_ascii=False, indent=1)
    print("written", OUT)


if __name__ == "__main__":
    main()
