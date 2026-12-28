"""工具链自动安装与 VS Code settings 同步测试（不联网）。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import toolchain_install, vscode_settings  # noqa: E402
from buildgui.toolchain import Tool, Toolchain  # noqa: E402

WHERE = Path(r"C:\Windows\System32\where.exe")


def make_zip(path: Path, inner: str, payload: bytes) -> str:
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr(inner, payload)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("install")
        self.root = self.temp / "toolchains"
        self.offline = self.temp / "offline"
        self.offline.mkdir()
        self.product = self.temp / "product"
        (self.product / "tools" / "setup").mkdir(parents=True)

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def _lock(self, sha: str, url: str = "https://example.invalid/cmake.zip",
              expect: str = "") -> dict:
        return {
            "installDir": {"windows": "%USERPROFILE%\\.botyard\\toolchains"},
            "components": {
                "cmake": {
                    "version": "4.4.4",
                    "verify": {"relativeExe": "bin/cmake", "expectContains": expect},
                    "artifacts": {"windows": url},
                    "sha256": {"windows": sha},
                }
            },
        }

    def test_install_from_offline_archive(self) -> None:
        if not WHERE.is_file():
            self.skipTest("没有 where.exe")
        archive = self.offline / "cmake.zip"
        sha = make_zip(archive, "cmake-4.4.4-windows-x86_64/bin/cmake.exe", WHERE.read_bytes())
        (self.product / "tools" / "setup" / "toolchain.lock.json").write_text(
            json.dumps(self._lock(sha)), encoding="utf-8")
        logs: list[str] = []
        progress: list[tuple[int | None, str]] = []
        rc = toolchain_install.install(root=self.root, product_root=self.product,
                                       emit=lambda text, tag="out": logs.append(text),
                                       offline_dir=self.offline,
                                       progress=lambda percent, text="": progress.append((percent, text)))
        self.assertEqual(rc, 0, "\n".join(logs))
        self.assertTrue((self.root / "cmake" / "4.4.4" / "bin" / "cmake.exe").is_file())
        self.assertEqual(progress[-1][0], 100)
        self.assertTrue(any("下载" in text or "离线" in text or "完成" in text for _p, text in progress))

    def test_sha_mismatch_fails(self) -> None:
        if not WHERE.is_file():
            self.skipTest("没有 where.exe")
        archive = self.offline / "cmake.zip"
        make_zip(archive, "cmake/bin/cmake.exe", WHERE.read_bytes())
        wrong = hashlib.sha256(b"nope").hexdigest()
        (self.product / "tools" / "setup" / "toolchain.lock.json").write_text(
            json.dumps(self._lock(wrong)), encoding="utf-8")
        logs: list[str] = []
        rc = toolchain_install.install(root=self.root, product_root=self.product,
                                       emit=lambda text, tag="out": logs.append(text),
                                       offline_dir=self.offline)
        self.assertEqual(rc, 1)
        self.assertTrue(any("SHA256" in line for line in logs))

    def test_download_helpers(self) -> None:
        self.assertEqual(toolchain_install._fmt_speed(512), "512 B/s")
        self.assertEqual(toolchain_install._fmt_speed(2048), "2 KB/s")
        self.assertEqual(toolchain_install._fmt_speed(3 * 1048576), "3.0 MB/s")
        old = os.environ.get("BOTYARD_TOOLCHAIN_MIRROR")
        try:
            os.environ["BOTYARD_TOOLCHAIN_MIRROR"] = "https://mirror.example/{url}"
            self.assertEqual(toolchain_install._mirror_url("https://x/a.zip"),
                             "https://mirror.example/https%3A%2F%2Fx%2Fa.zip")
            os.environ["BOTYARD_TOOLCHAIN_MIRROR"] = "https://mirror.example"
            self.assertEqual(toolchain_install._mirror_url("https://x/a.zip"),
                             "https://mirror.example/https://x/a.zip")
            os.environ.pop("BOTYARD_TOOLCHAIN_MIRROR", None)
            self.assertEqual(toolchain_install._mirror_url("https://x/a.zip"), "https://x/a.zip")
        finally:
            if old is None:
                os.environ.pop("BOTYARD_TOOLCHAIN_MIRROR", None)
            else:
                os.environ["BOTYARD_TOOLCHAIN_MIRROR"] = old

    def test_extract_strips_single_top_dir(self) -> None:
        archive = self.temp / "x.zip"
        make_zip(archive, "top/bin/tool.exe", b"data")
        target = self.temp / "out" / "component"
        toolchain_install._extract_zip(archive, target, lambda *_: None)
        self.assertTrue((target / "bin" / "tool.exe").is_file())

    def test_lock_falls_back_to_bundled(self) -> None:
        lock, path = toolchain_install.lock_for(self.product)
        self.assertIn("components", lock)
        self.assertIn("cmake", lock["components"])


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("settings")
        self.product = self.temp / "product"
        (self.product / ".vscode").mkdir(parents=True)
        tool = Tool(key="cmake", expected="4.4.4", path=Path("C:/tc/cmake/4.4.4/bin/cmake.exe"), ok=True)
        self.tc = Toolchain(root=Path("C:/tc"), lock_path=Path("lock"), cmake=tool,
                            ninja=tool, gcc=tool, gdb=tool, openocd=tool)
        self.product_obj = SimpleNamespace(id="fake", root=self.product)
        self.backups = self.temp / "backups"

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_creates_missing_settings(self) -> None:
        changed = vscode_settings.ensure(self.product_obj, self.tc, self.backups)
        self.assertGreater(changed, 0)
        data = json.loads((self.product / ".vscode" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(data["cmake.cmakePath"], str(self.tc.cmake.path))
        self.assertEqual(data["cortex-debug.gdbPath"], str(self.tc.gdb.path))

    def test_merges_and_preserves_existing(self) -> None:
        path = self.product / ".vscode" / "settings.json"
        path.write_text(json.dumps({"editor.fontSize": 14, "cmake.cmakePath": "old"}),
                        encoding="utf-8")
        vscode_settings.ensure(self.product_obj, self.tc, self.backups)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["editor.fontSize"], 14)
        self.assertEqual(data["cmake.cmakePath"], str(self.tc.cmake.path))
        self.assertTrue(any(self.backups.glob("settings.json.*.bak")))

    def test_idempotent(self) -> None:
        vscode_settings.ensure(self.product_obj, self.tc, self.backups)
        again = vscode_settings.ensure(self.product_obj, self.tc, self.backups)
        self.assertEqual(again, 0)

    def test_comments_are_skipped(self) -> None:
        path = self.product / ".vscode" / "settings.json"
        path.write_text('{ "a": 1 } // comment', encoding="utf-8")
        changed = vscode_settings.ensure(self.product_obj, self.tc, self.backups)
        self.assertEqual(changed, 0)
        self.assertIn("comment", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
