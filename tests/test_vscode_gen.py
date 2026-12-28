"""VS Code 生成器测试：预设追加、合并、幂等、备份/恢复/清理。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import model, vscode_gen  # noqa: E402
from buildgui.vscode_gen import VariantOption  # noqa: E402

TEAM_DEV = {
    "schemaVersion": 1,
    "project": "fake",
    "variantVariable": "BOTYARD_VARIANT",
    "variants": [
        {"name": "v1", "description": "第一种"},
        {"name": "v2", "description": "第二种", "artifactName": "custom-v2"},
    ],
    "profiles": [
        {"suffix": "", "buildType": "Release",
         "cacheVariables": {"CMAKE_BUILD_TYPE": "Release", "BOTYARD_OPTIMIZATION": "-Os"}},
        {"suffix": "-debug", "buildType": "Debug",
         "cacheVariables": {"CMAKE_BUILD_TYPE": "Debug", "BOTYARD_OPTIMIZATION": "-O0"}},
    ],
    "debug": {"configFile": "tools/debug/x.cfg", "interface": "interface/cmsis-dap.cfg",
              "target": "target/stm32g4x.cfg", "transport": "swd", "speedKHz": 1000},
}


def presets_doc() -> dict:
    return {
        "version": 3,
        "configurePresets": [
            {"name": "base", "hidden": True, "generator": "Ninja",
             "binaryDir": "${sourceDir}/build/${hostSystemName}/${presetName}"},
            {"name": "v1", "inherits": "base",
             "cacheVariables": {"BOTYARD_VARIANT": "v1", "BOTYARD_OPTIMIZATION": "-Os"}},
            {"name": "v1-debug", "inherits": "base",
             "cacheVariables": {"BOTYARD_VARIANT": "v1", "BOTYARD_OPTIMIZATION": "-O0"}},
            {"name": "v2", "inherits": "base",
             "cacheVariables": {"BOTYARD_VARIANT": "v2", "BOTYARD_OPTIMIZATION": "-Os"}},
            {"name": "v2-debug", "inherits": "base",
             "cacheVariables": {"BOTYARD_VARIANT": "v2", "BOTYARD_OPTIMIZATION": "-O0"}},
        ],
        "buildPresets": [
            {"name": "v1", "configurePreset": "v1"},
            {"name": "v1-debug", "configurePreset": "v1-debug"},
            {"name": "v2", "configurePreset": "v2"},
            {"name": "v2-debug", "configurePreset": "v2-debug"},
        ],
    }


def make_product(folder: Path) -> Path:
    root = folder / "fake"
    (root / "tools" / "debug").mkdir(parents=True)
    (root / "team-dev.json").write_text(json.dumps(TEAM_DEV, ensure_ascii=False), encoding="utf-8")
    (root / "CMakePresets.json").write_text(json.dumps(presets_doc()), encoding="utf-8")
    (root / "CMakeLists.txt").write_text(
        'set(BOTYARD_OPTIMIZATION "-Os" CACHE STRING "优化等级")\n', encoding="utf-8")
    (root / "tools" / "debug" / "x.cfg").write_text("adapter speed 1000\n", encoding="utf-8")
    (root / ".vscode").mkdir()
    (root / ".vscode" / "launch.json").write_text(json.dumps({
        "version": "0.2.0",
        "configurations": [{"name": "团队默认 — 烧写并调试", "type": "cortex-debug"}],
    }), encoding="utf-8")
    (root / ".vscode" / "tasks.json").write_text(json.dumps({
        "version": "2.0.0",
        "tasks": [{"label": "build v1-debug", "type": "process"}],
    }), encoding="utf-8")
    for variant, elf in (("v1", "v1.debug.elf"), ("v2", "custom-v2.debug.elf")):
        bindir = root / "build" / model.host_system_name() / f"{variant}-debug" / "bin"
        bindir.mkdir(parents=True)
        (bindir / elf).write_bytes(b"elf")
    return root


class GeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("vscode")
        self.root = make_product(self.temp)
        self.product = model.load_product(self.root, {"id": "fake", "kind": "team-dev"})
        self.cache = self.temp / "cache"
        self.state: dict = {}

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    # ------------------------------------------------------------ 基础

    def test_normalize_level(self) -> None:
        self.assertEqual(vscode_gen.normalize_level("O2"), "-O2")
        self.assertEqual(vscode_gen.normalize_level("-Os"), "-Os")
        self.assertEqual(vscode_gen.normalize_level(" -Ofast "), "-Ofast")
        self.assertIsNone(vscode_gen.normalize_level("-O9"))
        self.assertIsNone(vscode_gen.normalize_level(""))

    def test_names(self) -> None:
        self.assertEqual(vscode_gen.preset_name("ctrl-s2-core_h7", "-O2"),
                         "ctrl-s2-core_h7-debug-O2")
        self.assertEqual(vscode_gen.preset_name("v1", "-O2", "Release"), "v1-release-O2")
        self.assertEqual(vscode_gen.launch_name("v1", "-O2"),
                         "v1 [Debug O2] — 烧写并调试")
        self.assertEqual(vscode_gen.launch_name("v1", "-O2", profile="Release"),
                         "v1 [Release O2] — 烧写并调试")
        self.assertEqual(vscode_gen.launch_name("v1", "-Os", attach=True),
                         "v1 [Debug Os] — 连接现有固件")

    def test_plan_release_profile(self) -> None:
        options = [VariantOption("v1", "-O2", profile="Release")]
        plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        presets = json.loads(plan.files[self.root / "CMakePresets.json"])["configurePresets"]
        entry = next(p for p in presets if p["name"] == "v1-release-O2")
        self.assertEqual(entry["cacheVariables"]["CMAKE_BUILD_TYPE"], "Release")
        self.assertIn("Release", entry["displayName"])
        self.assertEqual(entry["vendor"]["botyard"]["profile"], "Release")
        launch = json.loads(plan.files[self.root / ".vscode" / "launch.json"])
        self.assertIn("v1 [Release O2] — 烧写并调试",
                      [item["name"] for item in launch["configurations"]])

    def test_context_detects_variable_and_default(self) -> None:
        ctx = vscode_gen.load_context(self.product)
        self.assertEqual(ctx.opt_variable, "BOTYARD_OPTIMIZATION")
        self.assertEqual(ctx.default_level, "-O0")   # -debug preset 里的值优先
        self.assertEqual(ctx.variants, ["v1", "v2"])

    # ------------------------------------------------------------ 计划

    def test_plan_appends_presets_tasks_and_launch(self) -> None:
        options = [VariantOption("v1", "-O2"), VariantOption("v2", "-O3", attach=False)]
        plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        presets = json.loads(plan.files[self.root / "CMakePresets.json"])
        names = [p["name"] for p in presets["configurePresets"]]
        self.assertIn("v1-debug-O2", names)
        self.assertIn("v2-debug-O3", names)
        self.assertIn("v1-debug", names)   # 团队默认档保留
        entry = next(p for p in presets["configurePresets"] if p["name"] == "v1-debug-O2")
        self.assertEqual(entry["cacheVariables"]["BOTYARD_OPTIMIZATION"], "-O2")
        self.assertEqual(entry["cacheVariables"]["BOTYARD_ENABLE_LTO"], "OFF")
        self.assertTrue(any(b["name"] == "v1-debug-O2" for b in presets["buildPresets"]))

        tasks = json.loads(plan.files[self.root / ".vscode" / "tasks.json"])
        labels = [t["label"] for t in tasks["tasks"]]
        self.assertIn("build v1-debug-O2", labels)
        self.assertIn("configure v1-debug-O2", labels)
        self.assertIn("build v1-debug", labels)    # 原有任务保留

        launches = json.loads(plan.files[self.root / ".vscode" / "launch.json"])
        configs = {c["name"]: c for c in launches["configurations"]}
        self.assertIn("v1 [Debug O2] — 烧写并调试", configs)
        self.assertIn("v1 [Debug O2] — 连接现有固件", configs)
        self.assertNotIn("v2 [Debug O3] — 连接现有固件", configs)   # attach=False
        self.assertIn("团队默认 — 烧写并调试", configs)        # 原有配置保留
        launch = configs["v1 [Debug O2] — 烧写并调试"]
        self.assertIn("v1-debug-O2/bin/v1.debug.elf", launch["executable"])
        self.assertEqual(launch["preLaunchTask"], "build v1-debug-O2")
        self.assertEqual(launch["configFiles"], ["${workspaceFolder}/tools/debug/x.cfg"])

    def test_plan_is_idempotent(self) -> None:
        options = [VariantOption("v1", "-O2")]
        first = vscode_gen.apply_plan(self.product, vscode_gen.build_plan(
            self.product, options, self.state, self.cache), self.state, lambda *_: None,
            self.cache / "backups")
        launches_first = len(json.loads(
            (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))["configurations"])
        second_plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        vscode_gen.apply_plan(self.product, second_plan, self.state, lambda *_: None, self.cache / "backups")
        launches_second = json.loads(
            (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))["configurations"]
        self.assertEqual(len(launches_second), launches_first)
        names = [c["name"] for c in launches_second]
        self.assertEqual(names.count("v1 [Debug O2] — 烧写并调试"), 1)
        self.assertTrue(first["presets"])

    def test_plan_warns_when_vscode_settings_missing(self) -> None:
        plan = vscode_gen.build_plan(self.product, [VariantOption("v1", "-O2")],
                                     self.state, self.cache)
        self.assertTrue(any("settings.json" in warning for warning in plan.warnings))

    def test_no_settings_warning_when_present(self) -> None:
        settings = self.root / ".vscode" / "settings.json"
        settings.write_text(json.dumps({
            "cmake.cmakePath": "C:/cmake/bin/cmake.exe",
            "botyard.toolchainRoot": "C:/toolchains",
        }), encoding="utf-8")
        plan = vscode_gen.build_plan(self.product, [VariantOption("v1", "-O2")],
                                     self.state, self.cache)
        self.assertFalse(any("settings.json" in warning for warning in plan.warnings))

    def test_is_tool_preset(self) -> None:
        self.assertTrue(vscode_gen.is_tool_preset("daq-s2-finger-debug-Og"))
        self.assertTrue(vscode_gen.is_tool_preset("ctrl-s1-core_h7-debug-O2"))
        self.assertFalse(vscode_gen.is_tool_preset("ctrl-s1-core_h7"))
        self.assertFalse(vscode_gen.is_tool_preset("ctrl-s1-core_h7-debug"))
        self.assertFalse(vscode_gen.is_tool_preset("all"))

    def test_generated_presets_use_vendor_tag(self) -> None:
        options = [VariantOption("v1", "-O2")]
        plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None,
                              self.cache / "backups")
        doc = json.loads((self.root / "CMakePresets.json").read_text(encoding="utf-8"))
        item = next(p for p in doc["configurePresets"] if p["name"] == "v1-debug-O2")
        self.assertTrue(item["vendor"]["botyard"]["generated"])
        tagged = vscode_gen.generated_presets(self.product, {}, self.cache / "backups")
        self.assertIn("v1-debug-O2", tagged)
        self.assertNotIn("v1-debug", tagged)   # 团队档没有标签

    def test_legacy_preset_gets_tagged(self) -> None:
        options = [VariantOption("v1", "-O2")]
        plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None,
                              self.cache / "backups")
        path = self.root / "CMakePresets.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        for preset in doc["configurePresets"]:
            preset.pop("vendor", None)
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        tagged = vscode_gen.generated_presets(self.product, {}, self.cache / "backups")
        self.assertIn("v1-debug-O2", tagged)
        doc = json.loads(path.read_text(encoding="utf-8"))
        item = next(p for p in doc["configurePresets"] if p["name"] == "v1-debug-O2")
        self.assertTrue(item["vendor"]["botyard"]["generated"])

    def test_remove_single_preset_keeps_others(self) -> None:
        options = [VariantOption("v1", "-O2"), VariantOption("v2", "-O3")]
        plan = vscode_gen.build_plan(self.product, options, self.state, self.cache)
        vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None,
                              self.cache / "backups")
        removed = vscode_gen.remove_preset(self.product, "v1-debug-O2", self.state,
                                           self.cache / "backups")
        self.assertGreater(removed, 0)
        presets = json.loads((self.root / "CMakePresets.json").read_text(encoding="utf-8"))
        names = [item["name"] for item in presets["configurePresets"]]
        self.assertNotIn("v1-debug-O2", names)
        self.assertIn("v2-debug-O3", names)
        self.assertIn("v1-debug", names)          # 团队默认档不动
        tasks = json.loads((self.root / ".vscode" / "tasks.json").read_text(encoding="utf-8"))
        labels = [item["label"] for item in tasks["tasks"]]
        self.assertNotIn("build v1-debug-O2", labels)
        self.assertIn("build v2-debug-O3", labels)
        launches = json.loads(
            (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        launch_names = [item["name"] for item in launches["configurations"]]
        self.assertFalse(any("v1 [Debug O2]" in name for name in launch_names))
        self.assertTrue(any("v2 [Debug O3]" in name for name in launch_names))
        record = self.state.get("vscode", {}).get("fake", {})
        self.assertNotIn("v1-debug-O2", record.get("presets", []))
        self.assertIn("v2-debug-O3", record.get("presets", []))

    def test_remove_unknown_preset_is_noop(self) -> None:
        self.assertEqual(vscode_gen.remove_preset(
            self.product, "does-not-exist", self.state, self.cache / "backups"), 0)

    def test_plan_skips_invalid_level(self) -> None:
        plan = vscode_gen.build_plan(self.product, [VariantOption("v1", "-O9")],
                                     self.state, self.cache)
        self.assertTrue(plan.warnings)
        self.assertEqual(plan.presets, [])

    def test_bootloader_like_product_gets_launch_only(self) -> None:
        # 没有 team-dev.json 的产品：只生成 launch
        root = self.temp / "boot"
        (root / "build" / "board1" / "bin").mkdir(parents=True)
        (root / "build" / "board1" / "bin" / "bootloader-board1.debug.elf").write_bytes(b"x")
        (root / "CMakePresets.json").write_text(json.dumps({
            "version": 3,
            "configurePresets": [
                {"name": "base", "hidden": True,
                 "binaryDir": "${sourceDir}/build/${presetName}"},
                {"name": "board1", "inherits": "base"},
            ],
        }), encoding="utf-8")
        product = model.load_product(root, {"id": "boot", "kind": "presets-only",
                                            "debug": {"interface": "interface/cmsis-dap.cfg",
                                                      "target": "target/stm32g4x.cfg",
                                                      "transport": "swd", "speedKHz": 1000}})
        plan = vscode_gen.build_plan(product, [], self.state, self.cache)
        self.assertNotIn(root / "CMakePresets.json", plan.files)
        launches = json.loads(plan.files[root / ".vscode" / "launch.json"])
        self.assertEqual(len(launches["configurations"]), 2)
        self.assertIn("cfg", launches["configurations"][0]["configFiles"][0])
        self.assertTrue(plan.cfg_files)

    # ------------------------------------------------------------ 写盘 / 恢复

    def test_apply_backs_up_and_restore(self) -> None:
        original = (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8")
        plan = vscode_gen.build_plan(self.product, [VariantOption("v1", "-O2")],
                                     self.state, self.cache)
        record = vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None, self.cache / "backups")
        self.assertTrue(record["backups"])
        self.assertIn("v1 [Debug O2] — 烧写并调试",
                      (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        self.assertEqual(vscode_gen.restore_backups(self.product, self.state, lambda *_: None), 0)
        self.assertEqual((self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"),
                         original)

    # ------------------------------------------------------------ GUI 调试配置

    def test_ensure_debug_config_points_at_current_elf(self) -> None:
        entry = self.product.entry("v1-debug")
        name, error = vscode_gen.ensure_debug_config(
            self.product, entry, self.cache, self.state)
        self.assertIsNone(error)
        self.assertIn("v1", name)
        data = json.loads((self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        config = next(c for c in data["configurations"] if c["name"] == name)
        self.assertEqual(config["request"], "launch")
        self.assertNotIn("preLaunchTask", config)
        self.assertIn("v1-debug/bin/v1.debug.elf", config["executable"])
        self.assertEqual(config["configFiles"], ["${workspaceFolder}/tools/debug/x.cfg"])
        # 反复调用同名替换，不重复堆
        vscode_gen.ensure_debug_config(self.product, entry, self.cache, self.state)
        data = json.loads((self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        self.assertEqual([c["name"] for c in data["configurations"]].count(name), 1)
        self.assertEqual(len(list((self.cache / "backups" / "fake").glob("launch.json*.bak"))), 1)

    def test_ensure_debug_config_uses_actual_binary_dir(self) -> None:
        entry = self.product.entry("v1-debug")
        special = self.root / "build" / "boot-x"
        (special / "bin").mkdir(parents=True, exist_ok=True)
        (special / "bin" / "bootloader-x.debug.elf").write_bytes(b"elf")
        entry.binary_dir = special
        name, error = vscode_gen.ensure_debug_config(
            self.product, entry, self.cache, self.state)
        self.assertIsNone(error)
        data = json.loads((self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        config = next(c for c in data["configurations"] if c["name"] == name)
        self.assertEqual(config["executable"],
                         "${workspaceFolder}/build/boot-x/bin/bootloader-x.debug.elf")
        self.assertNotIn("windows", config)
        self.assertNotIn("build/Windows", config["executable"])

    def test_ensure_debug_config_without_elf(self) -> None:
        entry = self.product.entry("v1-debug")
        entry.binary_dir = self.root / "nowhere"
        name, error = vscode_gen.ensure_debug_config(
            self.product, entry, self.cache, self.state)
        self.assertIsNone(name)
        self.assertIn("没有可调试的 ELF", error)

    def test_restore_returns_to_state_before_first_generation(self) -> None:
        original = (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8")
        for level in ("-O2", "-O3"):
            plan = vscode_gen.build_plan(self.product, [VariantOption("v1", level)],
                                         self.state, self.cache)
            vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None,
                                  self.cache / "backups")
        vscode_gen.restore_backups(self.product, self.state, lambda *_: None)
        self.assertEqual((self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"),
                         original)
        self.assertEqual(len(list((self.cache / "backups").glob("launch.json.*"))), 1)

    def test_cleanup_removes_only_generated(self) -> None:
        plan = vscode_gen.build_plan(self.product, [VariantOption("v1", "-O2")],
                                     self.state, self.cache)
        vscode_gen.apply_plan(self.product, plan, self.state, lambda *_: None, self.cache / "backups")
        vscode_gen.cleanup_generated(self.product, self.state, lambda *_: None)
        launches = json.loads(
            (self.root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        names = [c["name"] for c in launches["configurations"]]
        self.assertEqual(names, ["团队默认 — 烧写并调试"])
        presets = json.loads((self.root / "CMakePresets.json").read_text(encoding="utf-8"))
        self.assertNotIn("v1-debug-O2", [p["name"] for p in presets["configurePresets"]])
        self.assertIn("v1-debug", [p["name"] for p in presets["configurePresets"]])


class PresetsOnlyPlanTests(unittest.TestCase):
    """没有优化变量的工程：按现有 preset 生成 task/launch。"""

    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("bootplan")
        self.root = self.temp / "product"
        self.root.mkdir(parents=True)
        presets = {
            "version": 3,
            "cmakeMinimumRequired": {"major": 3, "minor": 21, "patch": 0},
            "configurePresets": [
                {"name": "controller", "hidden": False,
                 "binaryDir": "${sourceDir}/build/${presetName}",
                 "cacheVariables": {"CMAKE_BUILD_TYPE": "Debug"}},
            ],
            "buildPresets": [{"name": "controller", "configurePreset": "controller"}],
        }
        (self.root / "CMakePresets.json").write_text(
            json.dumps(presets, ensure_ascii=False), encoding="utf-8")
        self.cache = self.temp / "cache"
        self.product = model.load_product(self.root, {})

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_boot_plan_generates_tasks_and_launch(self) -> None:
        plan = vscode_gen.build_plan(self.product, [], {"vscode": {}}, self.cache)
        self.assertIn("configure controller", plan.tasks)
        self.assertIn("build controller", plan.tasks)
        self.assertFalse(plan.presets)
        launch = json.loads(plan.files[self.root / ".vscode" / "launch.json"])
        config = next(item for item in launch["configurations"]
                      if item["name"].endswith("烧写并调试"))
        self.assertEqual(config["preLaunchTask"], "build controller")


if __name__ == "__main__":
    unittest.main()


