"""产物扫描、文件操作、hex 预览测试。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import artifacts  # noqa: E402


class ScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("artifacts")
        self.build = self.temp / "proj" / "build" / "Windows" / "preset" / "bin"
        self.build.mkdir(parents=True)
        (self.build / "app.bin").write_bytes(b"\x01\x02")
        (self.build / "app.hex").write_text(":00000001FF\n", encoding="utf-8")
        (self.build / "app.metadata.bin").write_bytes(b"\x00")
        other = self.temp / "proj" / "build" / "Windows" / "preset" / "out"
        other.mkdir()
        (other / "extra.bin").write_bytes(b"\x03")
        skipped = self.temp / "proj" / "build" / "CMakeFiles" / "bin"
        skipped.mkdir(parents=True)
        (skipped / "noise.bin").write_bytes(b"\x04")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def names(self, items) -> set[str]:
        return {item.name for item in items}

    def test_default_only_bin_dirs(self) -> None:
        found = artifacts.scan_artifacts([self.temp], max_depth=8)
        self.assertEqual(self.names(found), {"app.bin", "app.hex"})

    def test_include_metadata(self) -> None:
        found = artifacts.scan_artifacts([self.temp], max_depth=8, include_metadata=True)
        self.assertIn("app.metadata.bin", self.names(found))

    def test_all_dirs_includes_non_bin(self) -> None:
        found = artifacts.scan_artifacts([self.temp], max_depth=8, all_dirs=True)
        self.assertIn("extra.bin", self.names(found))
        self.assertNotIn("noise.bin", self.names(found))

    def test_filter_kind(self) -> None:
        found = artifacts.scan_artifacts([self.temp], max_depth=8)
        bins = artifacts.filter_kind(found, "bin")
        hexes = artifacts.filter_kind(found, "hex")
        everything = artifacts.filter_kind(found, "全部")
        self.assertEqual(self.names(bins), {"app.bin"})
        self.assertEqual(self.names(hexes), {"app.hex"})
        self.assertEqual(len(everything), len(found))


class FileOpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("artifacts-ops")
        self.src = self.temp / "src"
        self.src.mkdir()
        self.dest = self.temp / "dest"
        self.dest.mkdir()
        self.file = self.src / "app.bin"
        self.file.write_bytes(b"data")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_copy_and_move(self) -> None:
        done, errors = artifacts.copy_items([self.file], self.dest)
        self.assertEqual(errors, [])
        self.assertTrue((self.dest / "app.bin").is_file())
        self.assertTrue(self.file.is_file())
        done, errors = artifacts.copy_items([self.file], self.dest, move=True,
                                            overwrite=True)
        self.assertEqual(len(done), 1)
        self.assertFalse(self.file.exists())

    def test_conflict_needs_overwrite_or_rename(self) -> None:
        (self.dest / "app.bin").write_bytes(b"old")
        done, errors = artifacts.copy_items([self.file], self.dest)
        self.assertEqual(done, [])
        self.assertTrue(any("已存在" in item for item in errors))
        done, errors = artifacts.copy_items([self.file], self.dest, rename=True)
        self.assertEqual(done[0].name, "app (1).bin")

    def test_unique_path(self) -> None:
        target = artifacts.unique_path(self.dest, "merged-app-bl1.4.bin")
        self.assertEqual(target.name, "merged-app-bl1.4.bin")
        target.write_bytes(b"x")
        self.assertEqual(artifacts.unique_path(self.dest, "merged-app-bl1.4.bin").name,
                         "merged-app-bl1.4 (1).bin")


class PreviewTests(unittest.TestCase):
    def test_hexdump(self) -> None:
        text = artifacts.hexdump(b"AB\x00")
        self.assertIn("00000000", text)
        self.assertIn("41 42 00", text)
        self.assertIn("|AB.|", text)

    def test_human_size(self) -> None:
        self.assertEqual(artifacts.human_size(512), "512 B")
        self.assertEqual(artifacts.human_size(2048), "2.0 KB")

    def test_hex_preview_truncates(self) -> None:
        temp = tempdirs.temp_dir("artifacts-preview")
        path = temp / "a.hex"
        path.write_text("\n".join(f":{index}" for index in range(10)), encoding="utf-8")
        text = artifacts.preview_text(path, max_lines=3)
        self.assertIn("已截断", text)
        self.assertEqual(len(text.splitlines()), 4)
        tempdirs.cleanup(temp)


if __name__ == "__main__":
    unittest.main()
