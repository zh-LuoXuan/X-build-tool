#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""snapshot_ui.py 自测/回归测试（Python 3 标准库 unittest）。

运行方式（在共享包根目录）：
    python -m unittest discover -s tools/tests -v
"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import snapshot_ui  # noqa: E402


class SnapshotUiTest(unittest.TestCase):
    def test_builtin_self_test_all_pass(self) -> None:
        buf = io.StringIO()
        ok = snapshot_ui.run_self_test(buf)
        self.assertTrue(ok, "内置自测失败:\n" + buf.getvalue())
        self.assertIn("自测结果: 4/4 通过", buf.getvalue())

    def test_cli_snapshot_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot_ui_test_") as tmp:
            root = Path(tmp)
            ui = root / "webui"
            (ui / "styles").mkdir(parents=True)
            (ui / "index.html").write_text("<html>ok</html>\n", encoding="utf-8")
            (ui / "styles" / "theme.css").write_text(":root { --x: 1; }\n", encoding="utf-8")
            backup_root = root / "my-backups"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "snapshot_ui.py"),
                    "--ui-dir",
                    str(ui),
                    "--backup-root",
                    str(backup_root),
                    "--reason",
                    "单元测试",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("结果: 成功", proc.stdout)
            dirs = [p for p in backup_root.iterdir() if p.is_dir()]
            self.assertEqual(len(dirs), 1)
            backup = dirs[0]
            self.assertTrue(backup.name.startswith("webui-"))
            self.assertTrue((backup / "index.html").exists())
            self.assertTrue((backup / "styles" / "theme.css").exists())
            manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["fileCount"], 2)
            self.assertEqual(manifest["reason"], "单元测试")
            self.assertEqual(len(manifest["files"]), 2)

    def test_cli_missing_ui_dir_arg(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "snapshot_ui.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 2)

    def test_cli_nonexistent_ui_dir(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(TOOLS_DIR / "snapshot_ui.py"),
                "--ui-dir",
                "Z:/definitely-not-exist-dir",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 1)


if __name__ == "__main__":
    unittest.main()
