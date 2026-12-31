"""命令拼装测试：cfg 生成、烧录命令、gdb 脚本。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import commands  # noqa: E402
from buildgui.model import DebugConfig  # noqa: E402


class CommandTests(unittest.TestCase):
    def test_configure_and_build_use_preset(self) -> None:
        self.assertEqual(commands.configure_argv(Path("cmake.exe"), "x-debug"),
                         ["cmake.exe", "--preset", "x-debug"])
        self.assertEqual(commands.build_argv(Path("cmake.exe"), "x-debug"),
                         ["cmake.exe", "--build", "--preset", "x-debug"])

    def test_cfg_text_matches_team_dev_template(self) -> None:
        debug = DebugConfig(interface="interface/stlink.cfg", transport="swd",
                            target="target/stm32g4x.cfg", speed_khz=1500)
        text = commands.openocd_cfg_text(debug)
        self.assertIn("source [find interface/stlink.cfg]", text)
        self.assertIn("transport select swd", text)
        self.assertIn("adapter speed 1500", text)
        self.assertIn("source [find target/stm32g4x.cfg]", text)
        # stlink 配置不应出现 cmsis-dap 专属的 HID 后端设置
        self.assertNotIn("cmsis-dap backend hid", text)

    def test_cfg_text_cmsis_dap_uses_hid_backend(self) -> None:
        debug = DebugConfig(interface="interface/cmsis-dap.cfg", transport="swd",
                            target="target/stm32g4x.cfg", speed_khz=1000)
        text = commands.openocd_cfg_text(debug)
        self.assertIn("source [find interface/cmsis-dap.cfg]", text)
        self.assertIn("cmsis-dap backend hid", text)
        self.assertIn("adapter speed 1000", text)

    def test_ensure_cfg_prefers_product_file(self) -> None:
        temp = tempdirs.temp_dir("cfg")
        try:
            cfg = temp / "own.cfg"
            cfg.write_text("own\n", encoding="utf-8")
            path, generated = commands.ensure_openocd_cfg(
                DebugConfig(cfg_path=cfg), temp / "cache", "p-e")
            self.assertEqual(path, cfg)
            self.assertFalse(generated)
        finally:
            tempdirs.cleanup(temp)

    def test_ensure_cfg_generates_outside_project(self) -> None:
        temp = tempdirs.temp_dir("cfg2")
        try:
            cache = temp / "cache"
            path, generated = commands.ensure_openocd_cfg(DebugConfig(cfg_path=None),
                                                          cache, "p-e")
            self.assertTrue(generated)
            self.assertTrue(path.is_file())
            self.assertTrue(str(path).startswith(str(cache)))
            self.assertIn("adapter speed 1000", path.read_text(encoding="utf-8"))
        finally:
            tempdirs.cleanup(temp)

    def test_flash_command_quotes_elf_in_braces(self) -> None:
        argv = commands.flash_argv(Path("openocd.exe"), Path("cfg.cfg"),
                                   Path("E:/a b/c.debug.elf"), verify=True)
        self.assertEqual(argv[0], "openocd.exe")
        self.assertIn("-f", argv)
        self.assertIn("program {E:/a b/c.debug.elf} verify reset exit", argv)
        no_verify = commands.flash_argv(Path("o"), Path("c"), Path("x.elf"), verify=False)
        self.assertIn("program {x.elf} reset exit", no_verify)

    def test_erase_and_server_commands(self) -> None:
        erase = commands.erase_argv(Path("o"), Path("c"))
        self.assertIn("flash erase_sector 0 0 last", erase)
        server = commands.server_argv(Path("o"), Path("c"), 3333)
        self.assertIn("gdb_port 3333", server)

    def test_gdb_scripts_differ_by_mode(self) -> None:
        attach = commands.gdb_script("attach")
        flash_debug = commands.gdb_script("flash-debug")
        self.assertIn("target extended-remote localhost:3333", attach)
        self.assertIn("monitor halt", attach)
        self.assertIn("tbreak main", flash_debug)
        self.assertIn("continue", flash_debug)
        self.assertNotIn("tbreak main", attach)

    def test_gdb_bat_has_cd_and_gdb_call(self) -> None:
        bat = commands.gdb_bat("t", Path("E:/p"), Path("E:/g/gdb.exe"),
                               Path("E:/p/x.elf"), Path("E:/c/x.gdb"))
        self.assertIn('cd /d "E:/p"', bat)
        self.assertIn('"E:/g/gdb.exe" -q "E:/p/x.elf" -x "E:/c/x.gdb"', bat)
        self.assertIn("pause", bat)

    def test_write_gdb_files_roundtrip(self) -> None:
        temp = tempdirs.temp_dir("gdb")
        try:
            script, bat = commands.write_gdb_files(
                temp, "attach", Path("E:/p/x.elf"), Path("E:/g/gdb.exe"),
                "t", Path("E:/p"))
            self.assertTrue(script.is_file())
            self.assertTrue(bat.is_file())
            self.assertIn("localhost:3333", script.read_text(encoding="utf-8"))
            self.assertIn("gdb.exe", bat.read_text(encoding="utf-8"))
        finally:
            tempdirs.cleanup(temp)

    def test_display_quotes_spaces(self) -> None:
        self.assertEqual(commands.display(["cmake", "--preset", "a b"]),
                         'cmake --preset "a b"')


if __name__ == "__main__":
    unittest.main()
