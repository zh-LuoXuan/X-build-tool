"""工程发现：放宽扫描、目录名自动重定位。"""
from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import model  # noqa: E402


def write_project(root: Path, name: str = "proj") -> None:
    root.mkdir(parents=True, exist_ok=True)
    presets = {
        "version": 3,
        "cmakeMinimumRequired": {"major": 3, "minor": 21, "patch": 0},
        "configurePresets": [
            {"name": "debug", "hidden": False,
             "binaryDir": "${sourceDir}/build/${presetName}",
             "cacheVariables": {"CMAKE_BUILD_TYPE": "Debug"}},
        ],
    }
    (root / "CMakePresets.json").write_text(
        json.dumps(presets, ensure_ascii=False), encoding="utf-8")


class DiscoverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("discover")
        self.workspace = self.temp / "work"
        self.workspace.mkdir()
        write_project(self.workspace / "deep" / "nested" / "proj")
        (self.workspace / "deep" / "build").mkdir(parents=True)
        (self.workspace / "deep" / "build" / "CMakePresets.json").write_text("{}",
                                                                             encoding="utf-8")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_discover_recurses_and_skips_build(self) -> None:
        found = model.discover_in(self.workspace, max_depth=4)
        names = [path.name for path in found]
        self.assertIn("proj", names)
        self.assertNotIn("build", names)

    def test_discovery_respects_depth(self) -> None:
        found = model.discover_in(self.workspace, max_depth=1)
        self.assertEqual(found, [])

    def test_registry_relinks_missing_record_by_dir_name(self) -> None:
        base = self.workspace / "a" / "b" / "tool"
        base.mkdir(parents=True)
        write_project(self.workspace / "a" / "moved-here" / "proj")
        (base / "products.json").write_text(json.dumps({
            "schemaVersion": 1,
            "products": [{"id": "proj", "displayName": "proj",
                          "path": "../proj", "kind": "team-dev"}],
        }, ensure_ascii=False), encoding="utf-8")
        registry = model.Registry(base / "products.json")
        products, problems = registry.load()
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0].root, (self.workspace / "a" / "moved-here" / "proj"))
        self.assertTrue(any("按目录名定位" in item for item in problems))


if __name__ == "__main__":
    unittest.main()

