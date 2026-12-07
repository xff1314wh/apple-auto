# -*- coding: utf-8 -*-
"""测试辅助：加载夹具与被测模块。

夹具是"拆分前生产代码"的行为快照，任何重构都必须让它原样通过。
两处设备相关函数统一替换成空值，保证测试不依赖真机。
"""
import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "core")
TASK = os.path.join(ROOT, "tasks", "录制任务", "广告自动化")
for _p in (CORE, TASK):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MAIN = os.path.join(TASK, "广告咨询.py")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "pages.json")


class Item:
    """替代 core.ocr.OcrItem 的轻量对象，只保留判定层用到的字段。"""

    __slots__ = ("text", "center", "box", "score")

    def __init__(self, text, center, box=None, score=1.0):
        self.text = text
        self.center = center
        self.box = box or []
        self.score = score

    def __repr__(self):
        return "Item(%r, %r)" % (self.text, self.center)


def load_pages():
    with open(FIXTURE, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for p in data["pages"]:
        out[p["name"]] = {
            "items": [Item(it["text"], (it["x"], it["y"])) for it in p["items"]],
            "expect_type": p["expect_type"],
            "expect_caps": p["expect_caps"],
            "note": p["note"],
        }
    return out


def load_main():
    """加载主模块，并把两处设备 I/O 替换成确定值。

    configure 是在模块导入时用真实函数绑定的，所以这里必须重新注入一次，
    否则测试仍会去连 WDA 读顶部条，结果随设备状态漂移。
    """
    spec = importlib.util.spec_from_file_location("ad_main", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._xml_nodes = lambda *a, **k: []
    mod._capsule_zone_text = lambda *a, **k: ""
    mod.configure(nodes_fn=mod._xml_nodes, zone_fn=mod._capsule_zone_text)
    return mod
