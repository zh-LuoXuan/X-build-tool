"""入口逻辑测试：products.json 查找、完整性级别读取。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
import main as entry  # noqa: E402


class RegistryLookupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("reg")
        self.tool = self.temp / "tool"
        (self.tool / "dist").mkdir(parents=True)

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_found_next_to_exe(self) -> None:
        (self.tool / "products.json").write_text("{}", encoding="utf-8")
        original = entry.app_dir
        entry.app_dir = lambda: self.tool
        try:
            self.assertEqual(entry.resolve_registry(None), self.tool / "products.json")
        finally:
            entry.app_dir = original

    def test_found_one_level_up_from_dist(self) -> None:
        (self.tool / "products.json").write_text("{}", encoding="utf-8")
        original = entry.app_dir
        entry.app_dir = lambda: self.tool / "dist"
        try:
            self.assertEqual(entry.resolve_registry(None), self.tool / "products.json")
        finally:
            entry.app_dir = original

    def test_missing_falls_back_to_exe_dir(self) -> None:
        original = entry.app_dir
        entry.app_dir = lambda: self.tool / "dist"
        try:
            self.assertEqual(entry.resolve_registry(None), self.tool / "dist" / "products.json")
        finally:
            entry.app_dir = original

    def test_explicit_path_wins(self) -> None:
        target = self.temp / "other.json"
        target.write_text("{}", encoding="utf-8")
        self.assertEqual(entry.resolve_registry(str(target)), target.resolve())


class IntegrityTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_reads_integrity_level(self) -> None:
        level = entry.integrity_level()
        self.assertIsNotNone(level)
        # 0x1000 Low / 0x2000 Medium / 0x3000 High
        self.assertIn(level, (0x0000, 0x1000, 0x2000, 0x3000, 0x4000))

    def test_integrity_names(self) -> None:
        self.assertEqual(entry.integrity_name(0x1000), "Low")
        self.assertEqual(entry.integrity_name(0x2000), "Medium")
        self.assertEqual(entry.integrity_name(None), "未知")
        self.assertEqual(entry.integrity_name(0x9000), "0x9000")


if __name__ == "__main__":
    unittest.main()
