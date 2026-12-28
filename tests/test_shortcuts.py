"""快捷键规范化与校验测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))

from buildgui import shortcuts  # noqa: E402


def event(keysym: str, state: int = 0):
    return SimpleNamespace(keysym=keysym, state=state)


class SequenceTests(unittest.TestCase):
    def test_plain_function_keys(self) -> None:
        self.assertEqual(shortcuts.sequence_from_event(event("F5")), "F5")
        self.assertEqual(shortcuts.sequence_from_event(event("F12")), "F12")

    def test_modifiers(self) -> None:
        self.assertEqual(shortcuts.sequence_from_event(event("F8", 0x4)), "<Control-F8>")
        self.assertEqual(shortcuts.sequence_from_event(event("F8", 0x1)), "<Shift-F8>")
        self.assertEqual(shortcuts.sequence_from_event(event("k", 0x4)), "<Control-K>")
        self.assertEqual(shortcuts.sequence_from_event(event("k", 0x0)), "K")

    def test_modifier_only(self) -> None:
        self.assertEqual(shortcuts.sequence_from_event(event("Control_L", 0x4)), "")

    @unittest.skipUnless(sys.platform == "win32", "Windows 才用 GetAsyncKeyState 复核 Alt")
    def test_alt_state_without_real_alt_is_ignored(self) -> None:
        # 没真的按 Alt 时，state 里误带的 0x20000 不应把 F7 变成 Alt+F7
        self.assertEqual(shortcuts.sequence_from_event(event("F7", 0x20000)), "F7")

    def test_allowed(self) -> None:
        self.assertIsNone(shortcuts.allowed("F5"))
        self.assertIsNone(shortcuts.allowed("<Control-F8>"))
        self.assertIsNone(shortcuts.allowed("<Alt-1>"))
        self.assertIsNotNone(shortcuts.allowed("F2"))
        self.assertIsNotNone(shortcuts.allowed("<Control-s>"))
        self.assertIsNotNone(shortcuts.allowed("a"))
        self.assertIsNotNone(shortcuts.allowed(""))

    def test_display(self) -> None:
        self.assertEqual(shortcuts.display("F5"), "F5")
        self.assertEqual(shortcuts.display("<Control-F8>"), "Ctrl + F8")
        self.assertEqual(shortcuts.display(None), "未设置")


if __name__ == "__main__":
    unittest.main()


