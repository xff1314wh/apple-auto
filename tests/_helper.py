# -*- coding: utf-8 -*-
"""测试辅助：夹具加载 + 判定层注入。

夹具是"拆分前生产代码"的 OCR 快照（5 张真机截图），判定层重构后必须原样通过。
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


class Item(object):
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


def load_page():
    """判定层（ad_page）：节点与顶部条都注入空值，判定不连 WDA。"""
    import ad_page
    ad_page.configure(nodes_fn=lambda *a, **k: [], zone_fn=lambda *a, **k: "")
    return ad_page


def load_main():
    """加载入口模块。只验证它能导入、能解析命令行——流程本体不在这里。"""
    spec = importlib.util.spec_from_file_location("ad_main", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
