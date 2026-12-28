"""状态与工具链路径解析测试（不执行任何工具）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import state, toolchain  # noqa: E402


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("state")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_load_defaults_when_missing(self) -> None:
        data = state.load_state(self.temp / "none.json")
        self.assertEqual(data["product"], None)
        self.assertEqual(data["entries"], {})
        self.assertEqual(data["debug"], {})

    def test_roundtrip(self) -> None:
        path = self.temp / "s.json"
        data = state.load_state(path)
        data["product"] = "p"
        data["entries"]["p"] = "x-debug"
        data["debug"]["p:x-debug"] = {"interface": "interface/stlink.cfg",
                                      "speedKHz": 2000, "verify": False}
        data["cmake_inject"] = {"p": {"paths": ["main/inc"], "defines": ["X=1"]}}
        data["cmake_subtab"] = 1
        state.save_state(data, path)
        again = state.load_state(path)
        self.assertEqual(again["product"], "p")
        self.assertEqual(again["entries"]["p"], "x-debug")
        self.assertEqual(again["debug"]["p:x-debug"]["speedKHz"], 2000)
        self.assertEqual(again["cmake_inject"]["p"]["paths"], ["main/inc"])
        self.assertEqual(again["cmake_subtab"], 1)

    def test_corrupt_file_falls_back(self) -> None:
        path = self.temp / "s.json"
        path.write_text("{not json", encoding="utf-8")
        data = state.load_state(path)
        self.assertEqual(data["product"], None)

    def test_cache_dir_override(self) -> None:
        import os
        old = os.environ.get("BOTYARD_BUILD_GUI_CACHE")
        os.environ["BOTYARD_BUILD_GUI_CACHE"] = str(self.temp / "cache")
        try:
            self.assertEqual(state.cache_dir(), self.temp / "cache")
        finally:
            if old is None:
                os.environ.pop("BOTYARD_BUILD_GUI_CACHE", None)
            else:
                os.environ["BOTYARD_BUILD_GUI_CACHE"] = old

    def test_app_dir_points_at_tool_root(self) -> None:
        # 未打包时就是仓库里的工具目录，products.json 就在旁边
        self.assertEqual(state.app_dir(), TOOL_DIR)
        self.assertTrue((state.app_dir() / "products.json").is_file())
        self.assertEqual(state.STATE_FILE, TOOL_DIR / ".gui-state.json")


class ToolchainPathTests(unittest.TestCase):
    LOCK = {
        "components": {
            "cmake": {"version": "4.4.4"},
            "ninja": {"version": "1.13.2"},
            "arm-none-eabi-gcc": {"version": "15.2.1-1.1"},
            "openocd": {"version": "0.12.0-7"},
        }
    }

    def test_resolve_paths_layout(self) -> None:
        paths = toolchain.resolve_paths(Path("C:/root"), self.LOCK)
        self.assertTrue(paths["cmake"].as_posix().endswith("cmake/4.4.4/bin/cmake" + toolchain.EXE))
        self.assertTrue(paths["ninja"].as_posix().endswith("ninja/1.13.2/ninja" + toolchain.EXE))
        self.assertTrue(paths["gcc"].as_posix().endswith(
            "arm-none-eabi-gcc/15.2.1-1.1/bin/arm-none-eabi-gcc" + toolchain.EXE))
        self.assertTrue(paths["gdb"].as_posix().endswith(
            "arm-none-eabi-gcc/15.2.1-1.1/bin/arm-none-eabi-gdb" + toolchain.EXE))
        self.assertTrue(paths["openocd"].as_posix().endswith(
            "openocd/0.12.0-7/bin/openocd" + toolchain.EXE))

    def test_lock_is_found_in_product(self) -> None:
        product = TOOL_DIR.parent / "botyard-hand4-core"
        if not (product / "tools" / "setup" / "toolchain.lock.json").is_file():
            self.skipTest("botyard-hand4-core 不在旁边")
        lock, path = toolchain.resolve_lock(product)
        self.assertEqual(lock["components"]["cmake"]["version"], "4.4.4")
        self.assertIn("toolchain.lock.json", str(path))

    def test_lock_falls_back_to_bundled_for_product_without_lock(self) -> None:
        temp = tempdirs.temp_dir("lock-fallback")
        try:
            product = temp / "boot"
            product.mkdir()
            lock, path = toolchain.resolve_lock(product)
            self.assertEqual(path.resolve(), toolchain.bundled_lock().resolve())
            self.assertIn("components", lock)
            tc = toolchain.resolve(product, verify=False)
            self.assertEqual(Path(tc.lock_path).resolve(), path.resolve())
        finally:
            tempdirs.cleanup(temp)

    def test_env_prefixes_only_existing_tool_dirs(self) -> None:
        tool = toolchain.Tool(key="cmake", expected="4.4.4",
                              path=Path("C:/does-not-exist/cmake.exe"), ok=True)
        tc = toolchain.Toolchain(root=Path("C:/t"), lock_path=Path("l"),
                                 cmake=tool, ninja=tool, gcc=tool, gdb=tool, openocd=tool)
        env = tc.env({"PATH": "C:/Windows"})
        self.assertEqual(env["BOTYARD_TOOLCHAIN_ROOT"], str(Path("C:/t")))
        self.assertEqual(env["PATH"], "C:/Windows")


if __name__ == "__main__":
    unittest.main()
