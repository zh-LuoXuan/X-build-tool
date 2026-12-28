"""多选目录对话框的小工具测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import dir_chooser  # noqa: E402


class DirChooserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("dirchooser")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_subdirectories_sorted_and_filters(self) -> None:
        for name in ("Zeta", "alpha", "Middle", ".hidden"):
            (self.temp / name).mkdir()
        (self.temp / "file.txt").write_text("x", encoding="utf-8")
        names = [item.name for item in dir_chooser.subdirectories(self.temp)]
        self.assertEqual(names, ["alpha", "Middle", "Zeta"])

    def test_exclude_and_broken_worktree_are_hidden(self) -> None:
        for name in ("keep", "added", "broken"):
            (self.temp / name).mkdir()
        (self.temp / "broken" / ".git").write_text(
            "gitdir: E:/no/such/repo/.git/worktrees/x\n", encoding="utf-8")
        names = [item.name for item in dir_chooser.subdirectories(
            self.temp, {(self.temp / "added").resolve()})]
        self.assertEqual(names, ["keep"])

    def test_drives_nonempty(self) -> None:
        items = dir_chooser.drives()
        self.assertTrue(all(item.endswith(":\\") for item in items))


if __name__ == "__main__":
    unittest.main()
