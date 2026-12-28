"""合并逻辑：地址解析、boot/app 定位、拼接与读回比较。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import merge  # noqa: E402


class SizeTests(unittest.TestCase):
    def test_parse_size(self) -> None:
        self.assertEqual(merge.parse_size("640K"), 640 * 1024)
        self.assertEqual(merge.parse_size("0xC000"), 0xC000)
        self.assertEqual(merge.parse_size("1M"), 1024 * 1024)
        self.assertEqual(merge.parse_size("512"), 512)
        with self.assertRaises(ValueError):
            merge.parse_size("abc")

    def test_parse_flash_region(self) -> None:
        self.temp = tempdirs.temp_dir("merge")
        ld = self.temp / "app.ld"
        ld.write_text("MEMORY\n{\n  FLASH (rx)  : ORIGIN = 0x08003000, LENGTH = 0xC000\n"
                      "  RAM   (xrw) : ORIGIN = 0x20000000, LENGTH = 8K\n}\n",
                      encoding="utf-8")
        self.assertEqual(merge.parse_flash_region(ld), (0x08003000, 0xC000))
        tempdirs.cleanup(self.temp)


class PairTests(unittest.TestCase):
    def test_boot_preset_for(self) -> None:
        presets = ["ctrl-s1-core_h7", "ctrl-s2-core_h7", "daq-s2-finger"]
        self.assertEqual(merge.boot_preset_for("daq-s2-finger", presets), "daq-s2-finger")
        self.assertEqual(merge.boot_preset_for("core", presets), "ctrl-s2-core_h7")
        self.assertIsNone(merge.boot_preset_for("nope", presets))

    def test_find_boot_product_new_and_legacy(self) -> None:
        legacy = SimpleNamespace(id="botyard-hand3-bootloader",
                                 entries=[SimpleNamespace(preset="ctrl-s2-core_h7")])
        new = SimpleNamespace(id="botyard-hand-boot",
                              entries=[SimpleNamespace(preset="daq-s2-finger")])
        self.assertTrue(merge.is_boot_product(new))
        self.assertFalse(merge.is_boot_product(SimpleNamespace(id="botyard-hand-daq-finger")))
        self.assertIs(merge.find_boot_product([legacy, new], "daq-s2-finger"), new)
        self.assertIs(merge.find_boot_product([legacy, new], "ctrl-s2-core_h7"), legacy)
        self.assertIsNone(merge.find_boot_product([new], app_product_id="botyard-hand-boot"))
        self.assertIsNone(merge.find_boot_product([SimpleNamespace(id="other", entries=[])]))
        renamed = SimpleNamespace(id="renamed-board", display_name="New BootLoader", entries=[])
        self.assertIs(merge.find_boot_product([renamed], "daq-s2-finger"), renamed)

    def test_merge_images(self) -> None:
        boot = b"\x01\x02"
        app = b"\xAA\xBB"
        data = merge.merge_images(boot, app, 0x08000010)
        self.assertEqual(len(data), 0x10 + 2)
        self.assertEqual(data[:2], boot)
        self.assertEqual(data[0x10:], app)
        self.assertTrue(all(byte == 0xFF for byte in data[2:0x10]))
        with self.assertRaises(ValueError):
            merge.merge_images(b"\x00" * 0x20, app, 0x08000010)

    def test_validate(self) -> None:
        errors = merge.validate(b"\x00" * 0x10, b"\x00" * 0x10, 0x08000022, 0x08001000)
        self.assertTrue(any("对齐" in item for item in errors))
        errors = merge.validate(b"\x00" * 0x10, b"\x00" * 0x2000, 0x08000020, 0x08001000)
        self.assertTrue(any("超出 Flash" in item for item in errors))

    def test_compare_images(self) -> None:
        self.assertEqual(merge.compare_images(b"\x01\x02", b"\x01\x02"), (True, 0, None))
        ok, count, first = merge.compare_images(b"\x01\x02\x03", b"\x01\x09\x03")
        self.assertFalse(ok)
        self.assertEqual((count, first), (1, 1))
        ok, count, first = merge.compare_images(b"\x01", b"\x01\x02")
        self.assertFalse(ok)
        self.assertEqual(first, 1)


class LocateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("merge-locate")
        self.root = self.temp / "product"
        (self.root / "cmake").mkdir(parents=True)
        (self.root / "cmake" / "app.ld").write_text(
            "MEMORY { FLASH (rx) : ORIGIN = 0x08020000, LENGTH = 640K }",
            encoding="utf-8")
        self.product = SimpleNamespace(id="botyard-hand4-core", root=self.root)

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_app_region_from_linker(self) -> None:
        base, length, source = merge.app_region(self.product)
        self.assertEqual((base, length), (0x08020000, 640 * 1024))
        self.assertIsNotNone(source)

    def test_app_region_fallback(self) -> None:
        (self.root / "cmake" / "app.ld").unlink()
        product = SimpleNamespace(id="botyard-hand-d22-finger-v4", root=self.root)
        base, _length, source = merge.app_region(product)
        self.assertEqual(base, 0x08003000)
        self.assertIsNone(source)

    def test_find_bins(self) -> None:
        bin_dir = self.root / "build" / "Windows" / "preset" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "ctrl-s1-core_h7.bin").write_bytes(b"app")
        (bin_dir / "ctrl-s1-core_h7.metadata.bin").write_bytes(b"meta")
        (bin_dir / "merged-old.bin").write_bytes(b"old")
        entry = SimpleNamespace(binary_dir=bin_dir.parent,
                                variant="ctrl-s1-core_h7")
        self.assertEqual(merge.app_bin_for(entry).name, "ctrl-s1-core_h7.bin")

        boot_root = self.temp / "boot"
        boot_bin = boot_root / "build" / "ctrl-s1-core_h7" / "bin"
        boot_bin.mkdir(parents=True)
        (boot_bin / "boot-ctrl-s1-core_h7-v1.4.bin").write_bytes(b"boot")
        (boot_bin / "boot-ctrl-s1-core_h7-v1.4.metadata.bin").write_bytes(b"m")
        path, version = merge.boot_bin_for(SimpleNamespace(root=boot_root),
                                           "ctrl-s1-core_h7")
        self.assertEqual(version, "1.4")
        self.assertTrue(path.name.startswith("boot-ctrl-s1-core_h7"))

    def test_merged_path(self) -> None:
        binary_dir = self.root / "build" / "Windows" / "preset"
        entry = SimpleNamespace(binary_dir=binary_dir)
        path = merge.merged_path(entry, "ctrl-s1-core_h7", "1.4")
        self.assertEqual(path.name, "merged-ctrl-s1-core_h7-bl1.4.bin")
        self.assertEqual(path.parent, binary_dir / "bin")


if __name__ == "__main__":
    unittest.main()
