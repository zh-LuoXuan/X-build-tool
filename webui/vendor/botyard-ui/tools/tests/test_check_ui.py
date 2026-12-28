#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_ui.py 自测/回归测试（Python 3 标准库 unittest）。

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

import check_ui  # noqa: E402


def _write_fixture(root: Path, files: dict) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def _clean_fixture() -> dict:
    return {
        "index.html": (
            "<!DOCTYPE html><html><head><link rel=\"stylesheet\" href=\"style.css\"></head><body>"
            "<button id=\"ui-demo-btn\" type=\"button\" data-action=\"demo.run\" data-i18n=\"demo.run\"></button>"
            "<script src=\"actions.js\"></script></body></html>"
        ),
        "style.css": ".demo { color: var(--color-text); }\n",
        "actions.js": "window.BotyardUI.registerActions({ 'demo.run': function () {} });\n",
        "labels.zh-CN.json": json.dumps({"demo.run": "运行"}, ensure_ascii=False),
        "ui.config.json": json.dumps({"tables": {}}, ensure_ascii=False),
    }


class CheckUiSelfTest(unittest.TestCase):
    def test_builtin_self_test_all_pass(self) -> None:
        buf = io.StringIO()
        ok = check_ui.run_self_test(buf)
        self.assertTrue(ok, "内置自测失败:\n" + buf.getvalue())
        self.assertIn("自测结果: 18/18 通过", buf.getvalue())

    def _run_cli(self, root: Path, *extra: str) -> subprocess.CompletedProcess:
        cmd = [sys.executable, str(TOOLS_DIR / "check_ui.py"), "--ui-dir", str(root), *extra]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_clean_fixture_cli_exit_zero_and_auto_discovery(self) -> None:
        with tempfile.TemporaryDirectory(prefix="check_ui_test_") as tmp:
            root = Path(tmp)
            _write_fixture(root, _clean_fixture())
            proc = self._run_cli(root)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("结果: 通过", proc.stdout)
            self.assertIn("已注册动作: 1", proc.stdout)

    def test_violations_exit_non_zero(self) -> None:
        cases = [
            (
                "内联 onclick",
                "inline-event",
                lambda files: files.__setitem__(
                    "index.html",
                    files["index.html"].replace("<button", "<button onclick=\"alert(1)\""),
                ),
            ),
            (
                "硬编码颜色",
                "hardcoded-color",
                lambda files: files.__setitem__("style.css", ".bad { color: #ffffff; }\n"),
            ),
            (
                "未知 data-action",
                "unknown-action",
                lambda files: files.__setitem__(
                    "index.html", files["index.html"].replace("demo.run", "demo.unknown")
                ),
            ),
            (
                "缺失 i18n 键",
                "missing-i18n",
                lambda files: files.__setitem__(
                    "index.html", files["index.html"].replace('data-i18n="demo.run"', 'data-i18n="demo.missing"')
                ),
            ),
        ]
        for name, rule, mutate in cases:
            with self.subTest(name=name):
                files = _clean_fixture()
                mutate(files)
                with tempfile.TemporaryDirectory(prefix="check_ui_test_") as tmp:
                    root = Path(tmp)
                    _write_fixture(root, files)
                    proc = self._run_cli(root)
                    self.assertNotEqual(proc.returncode, 0, f"{name} 应该检查失败")
                    self.assertIn(rule, proc.stdout, proc.stdout)
                    self.assertIn("结果: 失败", proc.stdout)

    def test_explicit_missing_inputs_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="check_ui_test_") as tmp:
            root = Path(tmp)
            _write_fixture(root, _clean_fixture())
            proc = self._run_cli(root, "--labels", str(root / "not-exist.json"))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("missing-labels", proc.stdout)

    def test_missing_ui_dir_exit_two(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "check_ui.py"), "--ui-dir", "Z:/definitely-not-exist-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
