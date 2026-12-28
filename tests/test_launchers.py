"""启动脚本回归：cmd 批处理必须 CRLF + 纯 ASCII，否则会吃掉行首字符。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import commands  # noqa: E402


def _no_lone_lf(text: str) -> bool:
    return "\n" not in text.replace("\r\n", "") and "\r" not in text.replace("\r\n", "")


class LauncherTests(unittest.TestCase):
    def test_run_bat_is_crlf_and_ascii(self) -> None:
        data = (TOOL_DIR / "run.bat").read_bytes()
        text = data.decode("ascii")          # 必须是纯 ASCII
        self.assertIn("main.py", text)
        self.assertTrue(_no_lone_lf(text), "run.bat 里有非 CRLF 换行")

    def test_gdb_bat_is_crlf_and_ascii(self) -> None:
        text = commands.gdb_bat("t", Path("E:/p"), Path("E:/g/gdb.exe"),
                                Path("E:/p/x.elf"), Path("E:/c/x.gdb"))
        text.encode("ascii")                  # 不能有中文
        self.assertIn('cd /d "E:/p"', text)
        self.assertTrue(_no_lone_lf(text), "gdb bat 里有非 CRLF 换行")

    def test_written_bat_is_not_double_translated(self) -> None:
        temp = tempdirs.temp_dir("bat")
        try:
            _, bat = commands.write_gdb_files(
                temp, "attach", Path("E:/p/x.elf"), Path("E:/g/gdb.exe"), "t", Path("E:/p"))
            data = bat.read_bytes()
            self.assertIn(b"\r\n", data)
            self.assertNotIn(b"\r\r\n", data)
            data.decode("ascii")
        finally:
            tempdirs.cleanup(temp)


if __name__ == "__main__":
    unittest.main()
