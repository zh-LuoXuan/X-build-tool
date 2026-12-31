"""选项字节模块单元测试（纯逻辑，不连接硬件/OpenOCD）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))

from buildgui import option_bytes  # noqa: E402


class OptionBytesTests(unittest.TestCase):
    def test_family_detection(self) -> None:
        self.assertEqual(option_bytes.family_for_target("target/stm32g0x.cfg")["key"],
                         "stm32g0")
        self.assertEqual(option_bytes.family_for_target("target/stm32g4x.cfg")["key"],
                         "stm32g4")
        self.assertEqual(option_bytes.family_for_target("target/stm32h7x.cfg")["key"],
                         "stm32h7")
        self.assertIsNone(option_bytes.family_for_target("target/stm32f4x.cfg"))

    def test_g4_read_argv_and_parse(self) -> None:
        family = option_bytes.FAMILIES["stm32g4"]
        argv = option_bytes.read_argv("openocd.exe", "board.cfg", family)
        self.assertEqual(argv[0], "openocd.exe")
        self.assertIn("init", argv)
        self.assertIn("shutdown", argv)
        read_commands = [item for item in argv if "option_read" in item]
        self.assertEqual(len(read_commands), len(family["registers"]))
        self.assertIn("stm32l4x option_read 0 0x20", read_commands)
        # 模拟 OpenOCD 输出：按地址映射，不依赖输出顺序
        lines = ["Info : CMSIS-DAP: Interface ready"]
        values = {
            "OPTR": 0xFFFFF8AA,
            "WRP1AR": 0x00FF0000,
            "SEC2R": 0x00000000,
        }
        for register in family["registers"]:
            value = values.get(register["key"], 0xFFFFFFFF)
            address = family["flash_base"] + register["read_offset"]
            lines.append(f"Option Register: <0x{address:x}> = 0x{value:x}")
        lines.reverse()  # 验证按地址匹配而非按输出顺序
        parsed = option_bytes.parse_read_output("\n".join(lines), family)
        self.assertEqual(parsed["OPTR"], 0xFFFFF8AA)
        self.assertEqual(parsed["WRP1AR"], 0x00FF0000)
        self.assertEqual(len(parsed), len(family["registers"]))

    def test_parse_reports_missing_register(self) -> None:
        family = option_bytes.FAMILIES["stm32g0"]
        with self.assertRaises(ValueError) as ctx:
            option_bytes.parse_read_output("", family)
        self.assertIn("OPTR", str(ctx.exception))

    def test_decode_fields_and_rdp_risk(self) -> None:
        family = option_bytes.FAMILIES["stm32g4"]
        registers = option_bytes.decode_registers(family, {
            reg["key"]: (0xFFFFF8AA if reg["key"] == "OPTR" else 0)
            for reg in family["registers"]
        })
        optr = next(item for item in registers if item["key"] == "OPTR")
        rdp = next(field for field in optr["fields"] if field["key"] == "RDP")
        self.assertEqual(rdp["value"], 0xAA)
        self.assertEqual(rdp["risk"], "rdp")
        self.assertEqual(len(rdp["options"]), 3)
        self.assertNotIn("reserved", [field["key"] for field in optr["fields"]])

    def test_h7_write_masks_readonly_bits_and_uses_prg_offsets(self) -> None:
        family = option_bytes.FAMILIES["stm32h7"]
        optsr = option_bytes.register_by_key(family, "OPTSR")
        # 只读位 OPT_BUSY(bit0)/OPTCHANGEERR(bit30) 不在 write_mask 内
        self.assertEqual(optsr["write_mask"] & 0x1, 0)
        self.assertEqual(optsr["write_mask"] & (1 << 30), 0)
        self.assertTrue(optsr["write_mask"] & (1 << 29))  # IO_HSLV 可写
        argv = option_bytes.write_argv(
            "openocd.exe", "board.cfg", family,
            {"OPTSR": 0xFFFFF8AA, "WPSN": 0xFFFFFFFF}, apply=True)
        joined = " | ".join(argv)
        self.assertIn("stm32h7x option_write 0 0x20", joined)
        self.assertIn("stm32h7x option_write 0 0x3c", joined)
        self.assertIn("reset run", argv)
        # WPSN 只写 8 位，读到的 0xFFFFFFFF 被掩码成 0xFF
        self.assertIn("stm32h7x option_write 0 0x3c 0xff 0xff", argv)
        self.assertIn(
            f"stm32h7x option_write 0 0x20 "
            f"0x{0xFFFFF8AA & optsr['write_mask']:x} "
            f"0x{optsr['write_mask']:x}", argv)

    def test_g4_write_argv_loads_options(self) -> None:
        family = option_bytes.FAMILIES["stm32g4"]
        argv = option_bytes.write_argv(
            "openocd.exe", "board.cfg", family, {"OPTR": 0xFFFFF8AA}, apply=True)
        self.assertIn("stm32l4x option_write 0 0x20", " ".join(argv))
        self.assertIn("stm32l4x option_load 0", argv)
        no_apply = option_bytes.write_argv(
            "openocd.exe", "board.cfg", family, {"OPTR": 0xFFFFF8AA}, apply=False)
        self.assertNotIn("stm32l4x option_load 0", no_apply)

    def test_h7_rdp_level1_value_and_field_helpers(self) -> None:
        family = option_bytes.FAMILIES["stm32h7"]
        field = option_bytes.rdp_field(family)
        self.assertIsNotNone(field)
        assert field is not None
        self.assertEqual(option_bytes.field_value(field, 0x5500), 0x55)
        self.assertEqual(
            option_bytes.set_field_value(field, 0xFFFFF8AA, 0x55),
            0xFFFF55AA)
        values = [item["value"] for item in field["options"]]
        self.assertEqual(values, [0xAA, 0x55, 0xCC])

    def test_parse_xpack_plain_hex_output_and_device_info(self) -> None:
        # 实测 xPack OpenOCD 0.12.0-7 的 stm32l4x option_read 每行只打印裸值；
        # 同时 G431 这类单 Bank 型号要按 flash mode 隐藏不存在的 Bank2 寄存器。
        output = "\n".join([
            "Info : CMSIS-DAP: Interface ready",
            "Info : device idcode = 0x20036468 (STM32G43/G44xx - Rev 'unknown' : 0x2003)",
            "Info : RDP level 0 (0xAA)",
            "Info : flash size = 128 KiB",
            "Info : flash mode : single-bank",
            "0xffeff8aa",
            "0xffffffff",
            "0x7fffc000",
            "0xffc0ffff",
            "0xffc0ffff",
            "0xffffffff",
            "0xffffffff",
            "0xffc0ffff",
            "0xffc0ffff",
            "0xfffeff80",
            "0xffffffc0",
            "shutdown command invoked",
        ])
        family = option_bytes.FAMILIES["stm32g4"]
        values = option_bytes.parse_read_output(output, family)
        self.assertEqual(values["OPTR"], 0xFFEFF8AA)
        self.assertEqual(values["PCROP1ER"], 0x7FFFC000)
        self.assertEqual(values["SEC2R"], 0xFFFFFFC0)
        info = option_bytes.parse_device_info(output)
        self.assertEqual(info["idcode"], 0x20036468)
        self.assertIn("STM32G43/G44xx", info["chip"])
        self.assertEqual(info["rdp_level"], 0)
        self.assertEqual(info["rdp_value"], 0xAA)
        self.assertEqual(info["flash_size_kib"], 128)
        self.assertEqual(info["flash_mode"], "single-bank")
        registers = option_bytes.decode_registers(family, values, info)
        by_key = {item["key"]: item for item in registers}
        self.assertTrue(by_key["OPTR"]["applicable"])
        for key in ("PCROP2SR", "PCROP2ER", "WRP2AR", "WRP2BR", "SEC2R"):
            self.assertFalse(by_key[key]["applicable"], key)
        self.assertTrue(by_key["SEC1R"]["applicable"])

    def test_error_hint_takes_last_error_line(self) -> None:
        output = "\n".join([
            "Info : CMSIS-DAP: Interface ready",
            "Error: Error connecting DP: cannot read IDR",
            "Error: stm32l4x_option_read failed",
            "shutdown command invoked",
        ])
        self.assertEqual(option_bytes.error_hint(output),
                         "Error: stm32l4x_option_read failed")


if __name__ == "__main__":
    unittest.main()
