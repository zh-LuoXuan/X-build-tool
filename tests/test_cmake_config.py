"""CMake 注入与缓存变量表的纯逻辑测试。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import cmake_cache, cmake_config  # noqa: E402


class InjectConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("inject")
        self.root = self.temp / "product"
        (self.root / "cmake").mkdir(parents=True)
        (self.root / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.21)\n"
            "project(demo C)\n"
            "include(cmake/sources.cmake)\n"
            "add_executable(demo main.c)\n"
            "target_include_directories(demo PRIVATE inc)\n",
            encoding="utf-8")
        self.backup = self.temp / "backups"

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_normalize_path(self) -> None:
        inside = self.root / "main" / "inc"
        outside = self.temp / "shared"
        self.assertEqual(cmake_config.normalize_path(self.root, inside), "main/inc")
        self.assertTrue(Path(cmake_config.normalize_path(self.root, outside)).is_absolute())

    def test_generated_text(self) -> None:
        config = cmake_config.InjectConfig(
            include_dirs=["main/inc", "D:/shared/inc"],
            defines=["USE_HAL_DRIVER", "CFG_VAL=3"])
        text = cmake_config.generated_text(config)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}/main/inc"', text)
        self.assertIn('"D:/shared/inc"', text)
        self.assertIn("add_compile_definitions(", text)
        self.assertIn("CFG_VAL=3", text)
        self.assertIn("Botyard", text)

    def test_generated_text_with_files_uses_parent_dir(self) -> None:
        (self.root / "main" / "inc").mkdir(parents=True)
        (self.root / "other").mkdir()
        (self.root / "main" / "inc" / "a.h").write_text("/* */", encoding="utf-8")
        (self.root / "other" / "b.h").write_text("/* */", encoding="utf-8")
        (self.root / "root.h").write_text("/* */", encoding="utf-8")
        config = cmake_config.InjectConfig(
            include_files=["main/inc/a.h", "other/b.h", "root.h"])
        self.assertEqual(cmake_config.effective_includes(config),
                         ["main/inc", "other", "."])
        text = cmake_config.generated_text(config)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}/main/inc"', text)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}/other"', text)
        self.assertIn('"${CMAKE_CURRENT_SOURCE_DIR}"', text)

    def test_effective_includes_dedup(self) -> None:
        config = cmake_config.InjectConfig(
            include_dirs=["main/inc"], include_files=["main/inc/a.h", "main/inc/b.h"])
        self.assertEqual(cmake_config.effective_includes(config), ["main/inc"])

    def test_conflict_reason(self) -> None:
        included = self.root / "main" / "inc"
        included.mkdir(parents=True)
        (included / "a.h").write_text("/* */", encoding="utf-8")
        (included / "sub").mkdir()
        self.assertEqual(
            cmake_config.conflict_reason(self.root, ["main/inc"], included / "a.h"),
            "已在已添加的目录 main/inc 下")
        self.assertEqual(
            cmake_config.conflict_reason(self.root, ["main/inc"], included),
            "已添加过：main/inc")
        self.assertIsNone(
            cmake_config.conflict_reason(self.root, ["main/inc"], self.root / "other"))
        # 新目录覆盖已有条目
        (self.root / "other").mkdir()
        self.assertEqual(
            cmake_config.conflict_reason(self.root, ["other/x.h"], self.root / "other"),
            "已包含已添加项 other/x.h")

    def test_validate_define(self) -> None:
        self.assertIsNone(cmake_config.validate_define("USE_HAL_DRIVER"))
        self.assertIsNone(cmake_config.validate_define("CFG=1"))
        self.assertIsNotNone(cmake_config.validate_define("1BAD"))
        self.assertIsNotNone(cmake_config.validate_define("BAD NAME=1"))
        self.assertIsNotNone(cmake_config.validate_define("NAME=has space"))

    def test_hook_insert_and_remove(self) -> None:
        changed = cmake_config.apply_hook(self.root, self.backup)
        self.assertTrue(changed)
        text = (self.root / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertTrue(cmake_config.hook_present(text))
        self.assertIn("include(cmake/botyard-gui.cmake)", text)
        # 插在 add_executable 之前
        self.assertLess(text.index("include(cmake/botyard-gui.cmake)"),
                        text.index("add_executable"))
        # 幂等
        self.assertFalse(cmake_config.apply_hook(self.root, self.backup))
        removed = cmake_config.remove_hook(self.root)
        self.assertGreaterEqual(removed, 2)
        after = (self.root / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertFalse(cmake_config.hook_present(after))
        self.assertNotIn("botyard-gui.cmake", after)

    def test_write_generated_backs_up(self) -> None:
        config = cmake_config.InjectConfig(include_dirs=["main/inc"])
        first = cmake_config.write_generated(self.root, config, self.backup)
        self.assertTrue(first.is_file())
        cmake_config.write_generated(self.root, config, self.backup)
        self.assertTrue(any(self.backup.glob("botyard-gui.cmake.*.bak")))


class CacheTests(unittest.TestCase):
    SAMPLE = (
        "# This is the CMakeCache file.\n"
        "//Executable used to build\n"
        "CMAKE_C_COMPILER:STRING=C:/gcc.exe\n"
        "//Enable LTO\n"
        "BOTYARD_ENABLE_LTO:BOOL=ON\n"
        "BOTYARD_OPTIMIZATION:STRING=-O0\n"
        "//path\n"
        "SOME_PATH:PATH=C:/x\n"
        "INTERNAL_VAR:INTERNAL=1\n"
        "BOTYARD_VARIANT:STRING=ctrl-s2-core_h7\n"
        "WEIRD:STRING=a=b=c\n"
    )

    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("cache")
        self.path = self.temp / "CMakeCache.txt"
        self.path.write_text(self.SAMPLE, encoding="utf-8")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_parse(self) -> None:
        variables = cmake_cache.parse_cache(self.path)
        names = [item.name for item in variables]
        self.assertIn("BOTYARD_ENABLE_LTO", names)
        self.assertIn("INTERNAL_VAR", names)
        lto = next(item for item in variables if item.name == "BOTYARD_ENABLE_LTO")
        self.assertEqual(lto.type, "BOOL")
        self.assertTrue(lto.is_bool)
        self.assertEqual(lto.doc, "Enable LTO")
        weird = next(item for item in variables if item.name == "WEIRD")
        self.assertEqual(weird.value, "a=b=c")

    def test_visibility_filters_internal_and_cmake(self) -> None:
        variables = cmake_cache.parse_cache(self.path)
        visible = [item.name for item in cmake_cache.visible(variables)]
        self.assertNotIn("CMAKE_C_COMPILER", visible)
        self.assertNotIn("INTERNAL_VAR", visible)
        self.assertIn("BOTYARD_ENABLE_LTO", visible)
        all_names = [item.name for item in cmake_cache.visible(variables, show_all=True)]
        self.assertIn("CMAKE_C_COMPILER", all_names)
        self.assertEqual(cmake_cache.hidden_count(variables), len(variables) - len(visible))

    def test_apply_argv(self) -> None:
        argv = cmake_cache.apply_argv(Path("C:/cmake/bin/cmake.exe"),
                                      Path("C:/proj"), Path("C:/proj/build/x"),
                                      {"BOTYARD_ENABLE_LTO": "OFF", "X": "1"})
        self.assertEqual(argv[1:5], ["-S", str(Path("C:/proj")), "-B",
                                     str(Path("C:/proj/build/x"))])
        self.assertIn("BOTYARD_ENABLE_LTO=OFF", argv)
        self.assertIn("X=1", argv)
        self.assertIn("-D", argv)


if __name__ == "__main__":
    unittest.main()
