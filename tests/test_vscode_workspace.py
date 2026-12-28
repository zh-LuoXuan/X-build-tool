"""外层工作区 VS Code 配置镜像测试。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import vscode_workspace as vw  # noqa: E402


def dump(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class WorkspaceSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("vsw")
        self.ws = self.temp / "ws"
        self.prod = self.ws / "product"
        (self.ws / ".vscode").mkdir(parents=True)
        (self.prod / ".vscode").mkdir(parents=True)
        (self.ws / ".vscode" / "launch.json").write_text(
            '{\n // comment\n "version": "0.2.0",\n "configurations": [],\n}\n', encoding="utf-8")
        dump(self.ws / ".vscode" / "settings.json", {"cmake.sourceDirectory": "x"})
        dump(self.prod / ".vscode" / "tasks.json", {"version": "2.0.0", "tasks": [
            {"label": "configure P", "type": "process", "command": "cmake",
             "args": ["--preset", "P"], "options": {"cwd": "${workspaceFolder}"}},
            {"label": "build P", "type": "process", "command": "cmake",
             "args": ["--build", "--preset", "P"], "options": {"cwd": "${workspaceFolder}"},
             "dependsOn": "configure P"},
        ]})
        dump(self.prod / ".vscode" / "launch.json", {"version": "0.2.0", "configurations": [
            {"name": "P — 烧写并调试", "type": "cortex-debug", "cwd": "${workspaceFolder}",
             "executable": "${workspaceFolder}/build/P.elf", "preLaunchTask": "build P",
             "configFiles": ["${workspaceFolder}/tools/debug/x.cfg"]},
        ]})
        self.state = {"vscode": {"p": {"tasks": ["configure P", "build P"],
                                       "launches": ["P — 烧写并调试"]}}}
        self.product = SimpleNamespace(id="p", root=self.prod)

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def _read(self, name: str) -> dict:
        return json.loads((self.ws / ".vscode" / name).read_text(encoding="utf-8"))

    def test_sync_rewrites_prefixes_and_is_idempotent(self) -> None:
        self.assertTrue(vw.sync(self.product, self.state, lambda *a: None))
        launch = self._read("launch.json")["configurations"]
        tasks = self._read("tasks.json")["tasks"]
        self.assertEqual([c["name"] for c in launch], ["p · P — 烧写并调试"])
        self.assertEqual(launch[0]["executable"], "${workspaceFolder}/product/build/P.elf")
        self.assertEqual(launch[0]["preLaunchTask"], "p · build P")
        self.assertEqual(launch[0]["configFiles"], ["${workspaceFolder}/product/tools/debug/x.cfg"])
        self.assertEqual([t["label"] for t in tasks], ["p · configure P", "p · build P"])
        self.assertEqual(tasks[0]["options"]["cwd"], "${workspaceFolder}/product")
        self.assertEqual(tasks[1]["dependsOn"], "p · configure P")
        vw.sync(self.product, self.state, lambda *a: None)
        self.assertEqual(len(self._read("launch.json")["configurations"]), 1)
        self.assertEqual(len(self._read("tasks.json")["tasks"]), 2)

    def test_remove_cleans_mirrored_entries(self) -> None:
        vw.sync(self.product, self.state, lambda *a: None)
        removed = vw.remove(self.product, self.state, lambda *a: None)
        self.assertEqual(removed, 3)
        self.assertEqual(self._read("launch.json")["configurations"], [])
        self.assertEqual(self._read("tasks.json")["tasks"], [])


if __name__ == "__main__":
    unittest.main()
