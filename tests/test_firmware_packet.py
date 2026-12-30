"""编译后自动投递 firmware_packet 的规则测试（不执行任何编译）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import firmware_packet, model  # noqa: E402


def make_entry(binary_dir: Path, profile: str = "Release",
               preset: str = "ctrl-s2-core_h7", is_all: bool = False):
    return model.Entry(
        preset=preset, variant=preset, profile=profile, description="",
        binary_dir=Path(binary_dir), is_all=is_all)


def write_bin(folder: Path, name: str, data: bytes, mtime_ns: int | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    if mtime_ns is not None:
        os.utime(path, ns=(mtime_ns, mtime_ns))
    return path


class ReleaseRuleTests(unittest.TestCase):
    def test_release_profiles(self) -> None:
        temp = tempdirs.temp_dir("packet-release")
        try:
            cases = [
                ("Release", "ctrl-s2-core_h7", False, True),
                ("Debug", "ctrl-s2-core_h7-debug", False, False),
                ("全部", "all", True, True),
                ("唯一档", "ctrl-s2-core_h7", False, True),
                ("其他", "ctrl-s2-core_h7-release-O2", False, True),
                ("其他", "ctrl-s2-core_h7-debug-O2", False, False),
                ("其他", "host-tests", False, False),
            ]
            for profile, preset, is_all, expected in cases:
                entry = make_entry(temp, profile=profile, preset=preset, is_all=is_all)
                self.assertEqual(firmware_packet.is_release_entry(entry), expected,
                                 f"{profile}/{preset}")
        finally:
            tempdirs.cleanup(temp)

    def test_rename_alias_only_pushrod(self) -> None:
        self.assertEqual(
            firmware_packet.rename_artifact("app-drive-pushrod-v0.4.0.bin"),
            "app-drive-common-pushrod-v0.4.0.bin")
        self.assertEqual(
            firmware_packet.rename_artifact("app-drive-common-pushrod-v0.4.0.bin"),
            "app-drive-common-pushrod-v0.4.0.bin")
        self.assertEqual(
            firmware_packet.rename_artifact("boot-drive-common-pushrod-v1.4.bin"),
            "boot-drive-common-pushrod-v1.4.bin")
        self.assertEqual(
            firmware_packet.rename_artifact("app-ctrl-s2-core_h7-v2.0.2.bin"),
            "app-ctrl-s2-core_h7-v2.0.2.bin")

    def test_map_directories(self) -> None:
        self.assertEqual(
            firmware_packet.map_directories("app-ctrl-s1-core_h7-v2.0.1.bin"), ["S1"])
        self.assertEqual(
            firmware_packet.map_directories("app-ctrl-s2-core_h7-v2.0.1.bin"), ["S2"])
        self.assertEqual(
            firmware_packet.map_directories("boot-daq-s1-finger-v1.4.bin"), ["S1"])
        self.assertEqual(
            firmware_packet.map_directories("app-drive-common-rope-v0.4.0.bin"),
            ["S1", "S2"])
        self.assertEqual(
            firmware_packet.map_directories("app-drive-common-pushrod-v0.4.0.bin"),
            ["S1", "S2"])
        self.assertEqual(
            firmware_packet.map_directories("app-drive-common-rope_dual-v0.4.0.bin"),
            ["S1"])
        self.assertEqual(
            firmware_packet.map_directories("boot-drive-common-rope_dual-v1.4.bin"),
            ["S1"])
        self.assertEqual(
            firmware_packet.map_directories("botyard-hand-d22-core-H7-app.bin"), [])


class SelectLatestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("packet-latest")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_latest_per_family_ignores_non_artifacts(self) -> None:
        bin_dir = self.temp / "bin"
        write_bin(bin_dir, "app-ctrl-s2-core_h7-v2.0.1.bin", b"old", 1_000_000_000)
        write_bin(bin_dir, "app-ctrl-s2-core_h7-v2.0.2.bin", b"new", 2_000_000_000)
        write_bin(bin_dir, "app-ctrl-s2-core_h7-v2.0.2.metadata.bin", b"m", 3_000_000_000)
        write_bin(bin_dir, "app-ctrl-s2-core_h7-v2.0.2.hex", b"h", 3_000_000_000)
        write_bin(bin_dir, "merged-ctrl-s2-core_h7-bl1.4.bin", b"merged", 4_000_000_000)
        write_bin(bin_dir, "botyard-hand-d22-core-H7-app.bin", b"d22", 5_000_000_000)
        write_bin(bin_dir, "boot-daq-s1-finger-v1.4.bin", b"boot", 2_000_000_000)
        names = sorted(path.name for path in firmware_packet.select_latest(bin_dir))
        self.assertEqual(names, ["app-ctrl-s2-core_h7-v2.0.2.bin",
                                 "boot-daq-s1-finger-v1.4.bin"])


class SyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("packet-sync")
        self.build = self.temp / "build" / "Windows" / "preset"
        self.bin = self.build / "bin"
        self.root = self.temp / "firmware_packet"

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_release_sync_maps_and_renames(self) -> None:
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.1.bin", b"old", 1_000_000_000)
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"new", 2_000_000_000)
        write_bin(self.bin, "app-drive-pushrod-v0.4.0.bin", b"pushrod", 2_000_000_000)
        write_bin(self.bin, "boot-daq-s1-finger-v1.4.bin", b"s1boot", 2_000_000_000)
        write_bin(self.bin, "boot-drive-common-rope-v1.4.bin", b"commonboot",
                  2_000_000_000)
        write_bin(self.bin, "app-drive-common-rope_dual-v0.4.0.bin", b"dual",
                  2_000_000_000)
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.metadata.bin", b"meta",
                  3_000_000_000)
        lines: list[tuple[str, str]] = []
        result = firmware_packet.sync_after_build(
            make_entry(self.build), lambda text, tag="info": lines.append((text, tag)),
            root=self.root)
        self.assertEqual(result.errors, [])
        self.assertEqual((self.root / "S1" / "app-ctrl-s2-core_h7-v2.0.2.bin").exists(), False)
        self.assertEqual((self.root / "S2" / "app-ctrl-s2-core_h7-v2.0.2.bin").read_bytes(),
                         b"new")
        self.assertEqual((self.root / "S1" / "app-ctrl-s2-core_h7-v2.0.1.bin").exists(), False)
        for section in ("S1", "S2"):
            self.assertEqual(
                (self.root / section / "app-drive-common-pushrod-v0.4.0.bin").read_bytes(),
                b"pushrod")
            self.assertEqual(
                (self.root / section / "boot-drive-common-rope-v1.4.bin").read_bytes(),
                b"commonboot")
            self.assertEqual(
                (self.root / section / "app-drive-pushrod-v0.4.0.bin").exists(), False)
        self.assertEqual(
            (self.root / "S1" / "app-drive-common-rope_dual-v0.4.0.bin").read_bytes(),
            b"dual")
        self.assertFalse(
            (self.root / "S2" / "app-drive-common-rope_dual-v0.4.0.bin").exists())
        self.assertEqual(
            (self.root / "S1" / "boot-daq-s1-finger-v1.4.bin").read_bytes(), b"s1boot")
        self.assertFalse((self.root / "S2" / "boot-daq-s1-finger-v1.4.bin").exists())
        self.assertFalse(any(p.suffix == ".metadata" for p in self.root.rglob("*")))
        self.assertTrue(any("app-drive-pushrod-v0.4.0.bin" in text for text, _ in lines))

    def test_d22_unmatched_is_skipped_and_logged(self) -> None:
        write_bin(self.bin, "botyard-hand-d22-core-H7-app.bin", b"d22", 1)
        lines: list[tuple[str, str]] = []
        result = firmware_packet.sync_after_build(
            make_entry(self.build), lambda text, tag="info": lines.append((text, tag)),
            root=self.root)
        self.assertEqual(result.copied, [])
        self.assertEqual(result.skipped, ["botyard-hand-d22-core-H7-app.bin"])
        self.assertTrue(any("d22" in text and "未匹配" in text for text, _ in lines))
        self.assertFalse(self.root.exists())

    def test_same_content_skipped_then_changed_overwritten(self) -> None:
        source = write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"same", 1)
        entry = make_entry(self.build)
        first = firmware_packet.sync_after_build(entry, root=self.root)
        self.assertEqual(len(first.copied), 1)
        target = self.root / "S2" / source.name
        second = firmware_packet.sync_after_build(entry, root=self.root)
        self.assertEqual(second.copied, [])
        self.assertEqual(second.up_to_date, [target])
        source.write_bytes(b"changed")
        third = firmware_packet.sync_after_build(entry, root=self.root)
        self.assertEqual(third.copied, [target])
        self.assertEqual(target.read_bytes(), b"changed")

    def test_debug_and_disabled_do_nothing(self) -> None:
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"x", 1)
        debug = firmware_packet.sync_after_build(
            make_entry(self.build, profile="Debug", preset="ctrl-s2-core_h7-debug"),
            root=self.root)
        self.assertEqual(debug.copied, [])
        self.assertFalse(self.root.exists())
        off = firmware_packet.sync_after_build(make_entry(self.build), root=self.root,
                                               enabled=False)
        self.assertEqual(off.copied, [])
        self.assertFalse(self.root.exists())

    def test_bad_root_reports_error_without_raising(self) -> None:
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"x", 1)
        self.root.write_text("not a directory", encoding="utf-8")
        result = firmware_packet.sync_after_build(make_entry(self.build), root=self.root)
        self.assertTrue(result.errors)
        self.assertEqual(result.copied, [])

    def test_missing_bin_dir_reports_error_without_raising(self) -> None:
        result = firmware_packet.sync_after_build(make_entry(self.temp / "nope"),
                                                  root=self.root)
        self.assertTrue(result.errors)

    def test_newer_version_removes_older_same_family_only(self) -> None:
        s2 = self.root / "S2"
        s1 = self.root / "S1"
        # 目标里预置：同家族旧版本、同家族更高版本、其它家族、推杆旧名、boot 旧版本
        write_bin(s2, "app-ctrl-s2-core_h7-v2.0.1.bin", b"old", 1)
        write_bin(s2, "app-ctrl-s2-core_h7-v2.0.3.bin", b"newer", 1)
        write_bin(s2, "app-ctrl-s2-other-v1.0.0.bin", b"other", 1)
        write_bin(s1, "app-drive-common-pushrod-v0.3.0.bin", b"old-pushrod", 1)
        write_bin(s1, "boot-daq-s1-finger-v1.3.bin", b"old-boot", 1)
        write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"cur", 1)
        write_bin(self.bin, "app-drive-pushrod-v0.4.0.bin", b"pushrod", 1)
        write_bin(self.bin, "boot-daq-s1-finger-v1.4.bin", b"boot", 1)
        result = firmware_packet.sync_after_build(make_entry(self.build), root=self.root)
        self.assertEqual(result.errors, [])
        self.assertEqual((s2 / "app-ctrl-s2-core_h7-v2.0.2.bin").read_bytes(), b"cur")
        self.assertFalse((s2 / "app-ctrl-s2-core_h7-v2.0.1.bin").exists())
        self.assertTrue((s2 / "app-ctrl-s2-core_h7-v2.0.3.bin").exists())
        self.assertTrue((s2 / "app-ctrl-s2-other-v1.0.0.bin").exists())
        # 推杆按改后的目标名比家族（common-pushrod），旧版本应删
        self.assertFalse((s1 / "app-drive-common-pushrod-v0.3.0.bin").exists())
        self.assertTrue((s1 / "app-drive-common-pushrod-v0.4.0.bin").exists())
        self.assertFalse((s1 / "boot-daq-s1-finger-v1.3.bin").exists())
        self.assertTrue((s1 / "boot-daq-s1-finger-v1.4.bin").exists())
        self.assertEqual(sorted(path.name for path in result.removed),
                         ["app-ctrl-s2-core_h7-v2.0.1.bin",
                          "app-drive-common-pushrod-v0.3.0.bin",
                          "boot-daq-s1-finger-v1.3.bin"])

    def test_up_to_date_still_removes_older_version(self) -> None:
        source = write_bin(self.bin, "app-ctrl-s2-core_h7-v2.0.2.bin", b"same", 1)
        s2 = self.root / "S2"
        write_bin(s2, "app-ctrl-s2-core_h7-v2.0.2.bin", b"same", 1)
        write_bin(s2, "app-ctrl-s2-core_h7-v2.0.1.bin", b"old", 1)
        result = firmware_packet.sync_after_build(make_entry(self.build), root=self.root)
        self.assertEqual(result.copied, [])
        self.assertEqual(result.up_to_date, [s2 / source.name])
        self.assertFalse((s2 / "app-ctrl-s2-core_h7-v2.0.1.bin").exists())
        self.assertTrue((s2 / "app-ctrl-s2-core_h7-v2.0.2.bin").exists())


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("packet-config")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_defaults_are_relative_to_tool_dir(self) -> None:
        tool_dir = self.temp / "botyard-build-gui"
        tool_dir.mkdir()
        expected = (self.temp / "firmware_packet").resolve()
        self.assertEqual(firmware_packet.root_text_from_state({}),
                         str(firmware_packet.DEFAULT_RELATIVE))
        self.assertEqual(firmware_packet.resolve_root(None, base=tool_dir), expected)
        enabled, root = firmware_packet.config_from_state({}, base=tool_dir)
        self.assertTrue(enabled)
        self.assertEqual(root, expected)
        enabled, root = firmware_packet.config_from_state(
            {"firmware_packet": {"enabled": False, "root": ""}}, base=tool_dir)
        self.assertFalse(enabled)
        self.assertEqual(root, expected)

    def test_custom_relative_root(self) -> None:
        tool_dir = self.temp / "botyard-build-gui"
        tool_dir.mkdir()
        enabled, root = firmware_packet.config_from_state(
            {"firmware_packet": {"enabled": True, "root": r"..\packet_out"}},
            base=tool_dir)
        self.assertTrue(enabled)
        self.assertEqual(root, (self.temp / "packet_out").resolve())

    def test_custom_absolute_root(self) -> None:
        target = (self.temp / "abs_packet").resolve()
        self.assertEqual(firmware_packet.resolve_root(str(target)), target)

    def test_sync_resolves_relative_root_against_tool_dir(self) -> None:
        from unittest import mock
        tool_dir = self.temp / "botyard-build-gui"
        build = tool_dir / "build" / "preset"
        write_bin(build / "bin", "app-ctrl-s2-core_h7-v2.0.2.bin", b"x", 1)
        with mock.patch("buildgui.firmware_packet.app_dir", return_value=tool_dir):
            result = firmware_packet.sync_after_build(
                make_entry(build), root=r"..\firmware_packet")
        self.assertEqual(result.errors, [])
        self.assertEqual(
            (self.temp / "firmware_packet" / "S2" / "app-ctrl-s2-core_h7-v2.0.2.bin").read_bytes(),
            b"x")

    def test_frozen_release_dir_resolves_against_repo_root(self) -> None:
        # 打包后的 exe 在 <仓库>/release/<product>-<version>-win-x64/：
        # 向上识别仓库根，默认 ..\firmware_packet 应指到仓库上一级，而不是 release/ 下。
        from unittest import mock
        repo = self.temp / "X-build-tool"
        exe_dir = repo / "release" / "X-build-tool-1.0.0-win-x64"
        exe_dir.mkdir(parents=True)
        (repo / "build_exe_web.ps1").write_text("", encoding="utf-8")
        (repo / "web_main.py").write_text("", encoding="utf-8")
        expected = (self.temp / "firmware_packet").resolve()
        with mock.patch("buildgui.firmware_packet.app_dir", return_value=exe_dir), \
             mock.patch("buildgui.firmware_packet.frozen", return_value=True):
            self.assertEqual(firmware_packet.resolve_root(None), expected)
            enabled, root = firmware_packet.config_from_state({})
        self.assertTrue(enabled)
        self.assertEqual(root, expected)
        self.assertNotEqual(root, (repo / "release" / "firmware_packet").resolve())

    def test_frozen_install_dir_falls_back_to_exe_dir(self) -> None:
        # 安装版没有仓库标记文件：相对路径仍相对 exe 所在目录（可被 UI 里的绝对路径覆盖）。
        from unittest import mock
        exe_dir = self.temp / "Programs" / "X-build-tool"
        exe_dir.mkdir(parents=True)
        expected = (self.temp / "Programs" / "firmware_packet").resolve()
        with mock.patch("buildgui.firmware_packet.app_dir", return_value=exe_dir), \
             mock.patch("buildgui.firmware_packet.frozen", return_value=True):
            self.assertEqual(firmware_packet.resolve_root(None), expected)


if __name__ == "__main__":
    unittest.main()
