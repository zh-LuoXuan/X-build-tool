"""Web 端点测试：STM32 选项字节读取 / 写入（模拟 OpenOCD，不碰硬件）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, use_fake_toolchain, wait_until  # noqa: E402
from buildgui import option_bytes  # noqa: E402


class OptionRunner:
    """按 OpenOCD 输出格式模拟 option_read / option_write。

    - option_read：按 argv 里的寄存器偏移输出 `Option Register: <addr> = 0xvalue`；
    - option_write：按 mask 更新内存里的寄存器值，供读写往返/备份断言；
    - 其它命令（如 init/shutdown）返回 0。
    """

    def __init__(self, family_key: str, values: dict[str, int], *,
                 read_rc: int = 0, write_rc: int = 0, emit_error: str = "",
                 plain_output: bool = False):
        self.family = option_bytes.FAMILIES[family_key]
        self.values = dict(values)
        self.read_rc = read_rc
        self.write_rc = write_rc
        self.emit_error = emit_error
        self.plain_output = plain_output
        self.calls: list[list[str]] = []
        self.read_calls: list[list[str]] = []
        self.write_calls: list[list[str]] = []

    def reset_cancel(self) -> None:
        return None

    def cancel(self) -> bool:
        return False

    def _register_for_read_offset(self, offset: int):
        for register in self.family["registers"]:
            if register["read_offset"] == offset:
                return register
        return None

    def _register_for_write_offset(self, offset: int):
        for register in self.family["registers"]:
            if register["write_offset"] == offset:
                return register
        return None

    def run_blocking(self, argv, cwd, env, on_line, on_command=None):
        self.calls.append([str(part) for part in argv])
        commands = []
        for index, item in enumerate(argv):
            if str(item) == "-c" and index + 1 < len(argv):
                commands.append(str(argv[index + 1]))
        commands_text = " ".join(commands)
        if "option_read" in commands_text:
            self.read_calls.append(self.calls[-1])
            if self.emit_error:
                on_line(self.emit_error)
            if self.read_rc != 0:
                return self.read_rc
            on_line("Info : CMSIS-DAP: Interface ready")
            if self.plain_output:
                on_line("Info : device idcode = 0x20036468 "
                        "(STM32G43/G44xx - Rev 'unknown' : 0x2003)")
                on_line("Info : RDP level 0 (0xAA)")
                on_line("Info : flash size = 128 KiB")
                on_line("Info : flash mode : single-bank")
            for command in commands:
                if "option_read" not in command:
                    continue
                offset = int(command.rsplit("0x", 1)[1], 16)
                register = self._register_for_read_offset(offset)
                if register is None:
                    continue
                value = int(self.values.get(register["key"], 0xFFFFFFFF))
                if self.plain_output:
                    # 模拟 xPack OpenOCD 0.12.0-7：只打印裸值
                    on_line(f"0x{value:08x}")
                else:
                    address = self.family["flash_base"] + register["read_offset"]
                    on_line(f"Option Register: <0x{address:x}> = 0x{value:x}")
            return 0
        if "option_write" in commands_text:
            self.write_calls.append(self.calls[-1])
            if self.emit_error:
                on_line(self.emit_error)
            if self.write_rc != 0:
                return self.write_rc
            for command in commands:
                if "option_write" not in command:
                    continue
                parts = command.split()
                offset = int(parts[3], 16)
                value = int(parts[4], 16)
                mask = int(parts[5], 16)
                register = self._register_for_write_offset(offset)
                if register is None:
                    continue
                old = int(self.values.get(register["key"], 0))
                self.values[register["key"]] = (old & ~mask & 0xFFFFFFFF) | (value & mask)
            return 0
        return 0


class OptionBytesApiTests(WebTestCase):
    def _setup(self, family_key: str = "stm32g0", values: dict[str, int] | None = None,
               **runner_kwargs):
        family = option_bytes.FAMILIES[family_key]
        if values is None:
            values = {reg["key"]: 0xFFFFFFFF for reg in family["registers"]}
            values["OPTR"] = 0xFFFFF8AA
        runner = OptionRunner(family_key, values, **runner_kwargs)
        session = self.new_session(runner_obj=runner)
        use_fake_toolchain(session)
        target = f"target/{family_key}x.cfg"
        session.state.setdefault("debug", {})["alpha:palm-debug"]["target"] = target
        return session, runner, family

    def test_read_returns_family_fields_and_registers(self) -> None:
        session, runner, family = self._setup("stm32g4")
        handle = self.start_server(session)
        response = handle.get("/api/options/read?product=alpha&preset=palm-debug")
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["family"], "stm32g4")
        self.assertEqual(data["family_label"], "STM32G4")
        self.assertEqual(data["product"], "alpha")
        self.assertEqual(data["preset"], "palm-debug")
        self.assertEqual(len(data["registers"]), len(family["registers"]))
        optr = next(item for item in data["registers"] if item["key"] == "OPTR")
        self.assertEqual(optr["value"], 0xFFFFF8AA)
        self.assertEqual(optr["write_mask"],
                         option_bytes.register_by_key(family, "OPTR")["write_mask"])
        rdp = next(field for field in optr["fields"] if field["key"] == "RDP")
        self.assertEqual(rdp["value"], 0xAA)
        self.assertEqual(rdp["risk"], "rdp")
        self.assertEqual(len(runner.read_calls), 1)
        argv = runner.read_calls[0]
        self.assertIn("stm32l4x option_read 0 0x20", argv)
        self.assertIn("init", argv)
        self.assertIn("shutdown", argv)

    def test_write_backs_up_and_applies_option_load(self) -> None:
        session, runner, _family = self._setup("stm32g0")
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        body = {
            "product": "alpha",
            "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF9AA},
            "expected": current,
            "confirm": True,
        }
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        session_family = option_bytes.FAMILIES["stm32g0"]
        optr_mask = option_bytes.register_by_key(session_family, "OPTR")["write_mask"]
        self.assertEqual(data["changes"]["OPTR"], 0xFFFFF9AA & optr_mask)
        self.assertTrue(data["applied"])
        backup_path = Path(data["backup_path"])
        self.assertTrue(backup_path.is_file())
        backup = json.loads(backup_path.read_text(encoding="utf-8"))
        self.assertEqual(backup["registers"]["OPTR"], 0xFFFFF8AA)
        self.assertEqual(backup["changes"]["OPTR"], 0xFFFFF9AA & optr_mask)
        self.assertEqual(backup["product"], "alpha")
        self.assertEqual(backup["preset"], "palm-debug")
        self.assertFalse(session.busy)
        write_argv = runner.write_calls[0]
        joined = " | ".join(write_argv)
        self.assertIn("stm32l4x option_write 0 0x20", joined)
        self.assertIn("stm32l4x option_load 0", write_argv)
        # 读 -> 写前复核读 -> 写（共 2 次读取）
        self.assertEqual(len(runner.read_calls), 2)

    def test_rdp_level2_requires_explicit_confirmation(self) -> None:
        session, runner, _family = self._setup("stm32g4")
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        body = {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": (0xFFFFF8AA & ~0xFF) | 0xCC},
            "expected": current, "confirm": True,
        }
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 409, response.text())
        self.assertEqual(response.json()["error"]["code"], "confirm_level2_required")
        self.assertEqual(len(runner.write_calls), 0)
        body["confirm_level2"] = True
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 200, response.text())
        self.assertEqual(len(runner.write_calls), 1)

    def test_rdp_level1_to_level0_requires_erase_confirmation(self) -> None:
        family = option_bytes.FAMILIES["stm32g4"]
        values = {reg["key"]: 0xFFFFFFFF for reg in family["registers"]}
        values["OPTR"] = (0xFFFFF8AA & ~0xFF) | 0xBB
        session, runner, _family = self._setup("stm32g4", values)
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        body = {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF8AA},
            "expected": current, "confirm": True,
        }
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 409, response.text())
        self.assertEqual(response.json()["error"]["code"], "confirm_erase_required")
        body["confirm_erase"] = True
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 200, response.text())
        self.assertEqual(len(runner.write_calls), 1)

    def test_expected_mismatch_and_no_change_and_busy(self) -> None:
        session, runner, _family = self._setup("stm32g0")
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        stale = dict(current)
        stale["OPTR"] ^= 1
        body = {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF9AA},
            "expected": stale, "confirm": True,
        }
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 409, response.text())
        self.assertEqual(response.json()["error"]["code"], "option_changed")
        self.assertEqual(len(runner.write_calls), 0)

        body["expected"] = current
        body["registers"] = {"OPTR": current["OPTR"]}
        response = handle.post("/api/options/write", body)
        self.assertEqual(response.status, 409, response.text())
        self.assertEqual(response.json()["error"]["code"], "nothing_to_change")

        session.busy = True
        try:
            response = handle.get("/api/options/read")
            self.assertEqual(response.status, 409, response.text())
            self.assertEqual(response.json()["error"]["code"], "busy")
        finally:
            session.busy = False

    def test_read_accepts_xpack_plain_output_and_hides_single_bank_registers(self) -> None:
        session, runner, _family = self._setup("stm32g4", plain_output=True)
        handle = self.start_server(session)
        response = handle.get("/api/options/read?product=alpha&preset=palm-debug")
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertEqual(data["family"], "stm32g4")
        self.assertEqual(data["device"]["flash_mode"], "single-bank")
        self.assertEqual(data["device"]["flash_size_kib"], 128)
        by_key = {item["key"]: item for item in data["registers"]}
        self.assertEqual(by_key["OPTR"]["value"], 0xFFFFF8AA)
        self.assertTrue(by_key["OPTR"]["applicable"])
        self.assertFalse(by_key["SEC2R"]["applicable"])
        self.assertFalse(by_key["WRP2AR"]["applicable"])
        self.assertEqual(len(runner.read_calls), 1)

    def test_write_requires_confirm_and_validates_expected_keys(self) -> None:
        session, _runner, family = self._setup("stm32g0")
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        response = handle.post("/api/options/write", {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF9AA}, "expected": current,
        })
        self.assertEqual(response.status, 409, response.text())
        self.assertEqual(response.json()["error"]["code"], "confirm_required")
        partial = {"OPTR": current["OPTR"]}
        response = handle.post("/api/options/write", {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF9AA}, "expected": partial,
            "confirm": True,
        })
        self.assertEqual(response.status, 400, response.text())
        self.assertEqual(response.json()["error"]["code"], "invalid_field")
        self.assertGreater(len(family["registers"]), 1)

    def test_read_failure_and_unsupported_target(self) -> None:
        session, _runner, _family = self._setup(
            "stm32g0", read_rc=1,
            emit_error="Error: Error connecting DP: cannot read IDR")
        handle = self.start_server(session)
        response = handle.get("/api/options/read")
        self.assertEqual(response.status, 502, response.text())
        error = response.json()["error"]
        self.assertEqual(error["code"], "option_read_failed")
        self.assertIn("cannot read IDR", error["message"])
        session.state["debug"]["alpha:palm-debug"]["target"] = "target/stm32f4x.cfg"
        response = handle.get("/api/options/read")
        self.assertEqual(response.status, 400, response.text())
        self.assertEqual(response.json()["error"]["code"], "unsupported_target")

    def test_write_failure_keeps_backup_path_in_error_details(self) -> None:
        session, runner, _family = self._setup(
            "stm32g0", write_rc=1, emit_error="Error: failed to program option")
        handle = self.start_server(session)
        read = handle.get("/api/options/read").json()
        current = {item["key"]: item["value"] for item in read["registers"]}
        response = handle.post("/api/options/write", {
            "product": "alpha", "preset": "palm-debug",
            "registers": {"OPTR": 0xFFFFF9AA}, "expected": current,
            "confirm": True,
        })
        self.assertEqual(response.status, 502, response.text())
        error = response.json()["error"]
        self.assertEqual(error["code"], "option_write_failed")
        self.assertIn("failed to program option", error["message"])
        self.assertTrue(Path(error["details"]["backup_path"]).is_file())
        self.assertFalse(session.busy)
        self.assertTrue(wait_until(lambda: not session.busy, timeout=1.0))
        self.assertTrue(runner.write_calls)


if __name__ == "__main__":
    unittest.main()
