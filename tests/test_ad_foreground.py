# -*- coding: utf-8 -*-
"""前台校验：所有写屏幕的动作必须发生在目标 App 内。

用例不依赖真机，bundle / activate / quick.tap2 / quick.keys 全部替换成假的。
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(ROOT, "core"),
           os.path.join(ROOT, "tasks", "录制任务", "广告自动化")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from ad_flow import actions          # noqa: E402

KS = "com.kuaishou.nebula"


class _Device(object):
    """假设备：记前台 bundle，可选「能不能切回来」。"""

    def __init__(self, bundle, switchable=True):
        self.bundle = bundle
        self.switchable = switchable
        self.activate_calls = 0
        self.tap_calls = 0
        self.key_calls = 0

    def patches(self):
        def fake_bundle():
            return self.bundle

        def fake_activate(bid):
            self.activate_calls += 1
            if self.switchable:
                self.bundle = bid

        def fake_tap2(x, y):
            self.tap_calls += 1

        def fake_keys(text):
            self.key_calls += 1

        return [
            mock.patch.object(actions, "bundle", fake_bundle),
            mock.patch.object(actions, "activate", fake_activate),
            mock.patch.object(actions.quick, "tap2", fake_tap2),
            mock.patch.object(actions.quick, "keys", fake_keys),
            mock.patch.object(actions, "_gap", lambda: None),
        ]


class ForegroundGuardTest(unittest.TestCase):

    def setUp(self):
        actions.set_target(KS)
        actions._cache[0] = 0.0
        actions._cache[1] = True

    def tearDown(self):
        actions.set_target(None)
        actions._cache[0] = 0.0
        actions._cache[1] = True

    def _run(self, dev, fn):
        patches = dev.patches()
        for p in patches:
            p.start()
        try:
            return fn()
        finally:
            for p in reversed(patches):
                p.stop()

    def test_切回前台后才点(self):
        dev = _Device("com.apple.mobilesafari")
        ok = self._run(dev, lambda: actions.tap(10, 20))
        self.assertTrue(ok)
        self.assertEqual(dev.activate_calls, 1)
        self.assertEqual(dev.tap_calls, 1)
        self.assertEqual(dev.bundle, KS)

    def test_切不回来就一下都不点(self):
        dev = _Device("com.apple.mobilesafari", switchable=False)
        ok = self._run(dev, lambda: actions.tap(10, 20))
        self.assertFalse(ok)
        self.assertEqual(dev.tap_calls, 0)
        self.assertEqual(dev.activate_calls, 2)

    def test_打字同样受校验(self):
        dev = _Device("com.tencent.xin", switchable=False)
        ok = self._run(dev, lambda: actions.keys("13800000000"))
        self.assertFalse(ok)
        self.assertEqual(dev.key_calls, 0)

    def test_未设目标时不做校验(self):
        actions.set_target(None)
        dev = _Device("com.apple.mobilesafari")
        ok = self._run(dev, lambda: actions.tap(1, 2))
        self.assertTrue(ok)
        self.assertEqual(dev.activate_calls, 0)
        self.assertEqual(dev.tap_calls, 1)


if __name__ == "__main__":
    unittest.main()
