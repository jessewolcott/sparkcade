"""Operator key tests: holding the configured key opens the ops menu.

Run from the repository root:  python3 -m unittest discover -s tests -v
No input hardware needed: evdev and its events are faked.
"""
import os
import sys
import time
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))

import server  # noqa: E402

FAKE_EVDEV = types.SimpleNamespace(ecodes=types.SimpleNamespace(
    EV_KEY=1, EV_REL=2, EV_ABS=3, ecodes={"KEY_F9": 67, "KEY_F12": 88}))


class FakeCfg:
    def __init__(self, key="KEY_F9", hold_ms=0):
        self.data = {"operator": {"key": key, "hold_ms": hold_ms, "pin": ""}}

    def get(self):
        return self.data


class FakeOps:
    def __init__(self):
        self.toggles = 0

    def toggle(self):
        self.toggles += 1


class FakeActivity:
    def __init__(self):
        self.touches = 0

    def touch(self):
        self.touches += 1


def key(code, value):
    return types.SimpleNamespace(type=1, code=code, value=value)


class OperatorKeyTest(unittest.TestCase):
    def make(self, **cfg):
        self.ops, self.activity = FakeOps(), FakeActivity()
        return server.InputWatcher(FakeCfg(**cfg), self.ops, self.activity)

    def test_event_handler_is_not_hidden_by_thread_internals(self):
        # Python 3.13's threading.Thread sets self._handle in __init__; a method of that
        # name was hidden by it and the watcher died on the first key press.
        w = self.make()
        handler = getattr(w, "_on_event")
        self.assertTrue(callable(handler))
        handler(FAKE_EVDEV, key(30, 1))  # any other key: activity only

    def test_pressing_the_key_opens_the_menu(self):
        w = self.make()
        w._on_event(FAKE_EVDEV, key(67, 1))
        self.assertEqual(self.ops.toggles, 1)
        self.assertEqual(self.activity.touches, 1)

    def test_other_keys_do_not_open_the_menu(self):
        w = self.make()
        w._on_event(FAKE_EVDEV, key(88, 1))  # F12 is no longer the operator key
        self.assertEqual(self.ops.toggles, 0)

    def test_key_must_be_held(self):
        w = self.make(hold_ms=200)
        w._on_event(FAKE_EVDEV, key(67, 1))
        self.assertEqual(self.ops.toggles, 0)
        time.sleep(0.25)
        w._check_hold()
        self.assertEqual(self.ops.toggles, 1)
        w._check_hold()  # holding longer does not toggle again
        self.assertEqual(self.ops.toggles, 1)

    def test_releasing_early_does_not_open_the_menu(self):
        w = self.make(hold_ms=200)
        w._on_event(FAKE_EVDEV, key(67, 1))
        w._on_event(FAKE_EVDEV, key(67, 0))
        time.sleep(0.25)
        w._check_hold()
        self.assertEqual(self.ops.toggles, 0)


if __name__ == "__main__":
    unittest.main()
