"""模型层测试：预设展开、目标枚举、产物发现。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import model  # noqa: E402
from buildgui.model import Registry, list_elfs, load_product  # noqa: E402


PRESETS = {
    "version": 3,
    "configurePresets": [
        {"name": "base", "hidden": True, "generator": "Ninja",
         "binaryDir": "${sourceDir}/build/${hostSystemName}/${presetName}"},
        {"name": "alpha", "inherits": "base", "cacheVariables": {"BOTYARD_VARIANT": "alpha"}},
        {"name": "alpha-debug", "inherits": "base", "cacheVariables": {"BOTYARD_VARIANT": "alpha"}},
        {"name": "beta", "inherits": "base", "cacheVariables": {"BOTYARD_VARIANT": "beta"}},
        {"name": "beta-debug", "inherits": "base", "cacheVariables": {"BOTYARD_VARIANT": "beta"}},
        {"name": "all", "inherits": "base",
         "cacheVariables": {"BOTYARD_BUILD_ALL_VARIANTS": "ON"}},
        {"name": "host-tests", "inherits": "base",
         "cacheVariables": {"BOTYARD_HOST_TESTS_ONLY": "ON"}},
    ],
}

TEAM_DEV = {
    "schemaVersion": 1,
    "project": "fake",
    "variants": [
        {"name": "alpha", "description": "A", "artifactName": "alpha"},
        {"name": "beta", "description": "B"},
    ],
    "profiles": [{"suffix": "", "buildType": "Release"}, {"suffix": "-debug", "buildType": "Debug"}],
    "debug": {"configFile": "tools/debug/x.cfg", "interface": "interface/cmsis-dap.cfg",
              "target": "target/stm32g4x.cfg", "transport": "swd", "speedKHz": 1000},
}


def make_product(folder: Path) -> Path:
    root = folder / "fake-product"
    (root / "tools" / "debug").mkdir(parents=True)
    (root / "team-dev.json").write_text(json.dumps(TEAM_DEV), encoding="utf-8")
    (root / "CMakePresets.json").write_text(json.dumps(PRESETS), encoding="utf-8")
    (root / "tools" / "debug" / "x.cfg").write_text("adapter speed 1000\n", encoding="utf-8")
    return root


class ModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("model")
        self.root = make_product(self.temp)

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_entries_follow_team_dev_variants_and_profiles(self) -> None:
        product = load_product(self.root, {"id": "fake", "kind": "team-dev"})
        presets = [entry.preset for entry in product.entries]
        self.assertEqual(presets, ["alpha", "alpha-debug", "beta", "beta-debug", "all", "host-tests"])
        profiles = {entry.preset: entry.profile for entry in product.entries}
        self.assertEqual(profiles["alpha"], "Release")
        self.assertEqual(profiles["alpha-debug"], "Debug")
        self.assertEqual(profiles["all"], "全部")
        self.assertFalse(product.entry("host-tests").flashable)
        self.assertTrue(product.entry("all").is_all)

    def test_binary_dir_expands_host_system(self) -> None:
        product = load_product(self.root, {"id": "fake", "kind": "team-dev"})
        self.assertEqual(
            product.entry("alpha-debug").binary_dir,
            (self.root / "build" / model.host_system_name() / "alpha-debug").resolve())

    def test_debug_config_from_team_dev(self) -> None:
        registry = {"id": "fake", "kind": "team-dev",
                    "debug": {"targetRules": [{"match": "_h7", "target": "target/stm32h7x.cfg"}]}}
        product = load_product(self.root, registry)
        entry = product.entry("alpha-debug")
        self.assertEqual(product.debug_for(entry).target, "target/stm32g4x.cfg")
        self.assertIsNotNone(product.debug.cfg_path)
        self.assertEqual(product.debug.interface, "interface/cmsis-dap.cfg")

    def test_target_rule_matches_h7_variant(self) -> None:
        presets = json.loads(json.dumps(PRESETS))
        presets["configurePresets"].append(
            {"name": "soc_h7", "inherits": "base", "cacheVariables": {"BOTYARD_VARIANT": "soc_h7"}})
        (self.root / "CMakePresets.json").write_text(json.dumps(presets), encoding="utf-8")
        team = json.loads(json.dumps(TEAM_DEV))
        team["variants"] = [{"name": "soc_h7"}]
        (self.root / "team-dev.json").write_text(json.dumps(team), encoding="utf-8")
        registry = {"id": "fake", "kind": "team-dev",
                    "debug": {"targetRules": [{"match": "_h7", "target": "target/stm32h7x.cfg"}]}}
        product = load_product(self.root, registry)
        self.assertEqual(product.debug_for(product.entry("soc_h7")).target, "target/stm32h7x.cfg")

    def test_variant_targets_follow_cmake_family_table(self) -> None:
        root = self.temp / "boot"
        (root / "cmake").mkdir(parents=True)
        presets = {"version": 3, "configurePresets": [
            {"name": "daq-s2-finger", "binaryDir": "${sourceDir}/build/${presetName}"},
            {"name": "ctrl-s2-core_h7", "binaryDir": "${sourceDir}/build/${presetName}"},
            {"name": "daq-s2-palm", "binaryDir": "${sourceDir}/build/${presetName}"},
        ]}
        (root / "CMakePresets.json").write_text(json.dumps(presets), encoding="utf-8")
        family = root / "cmake" / "botyard-firmware.cmake"
        family.write_text(
            "set(BOTYARD_VARIANT_FAMILY_DAQ_S2_FINGER g0)\n"
            "set(BOTYARD_VARIANT_FAMILY_CTRL_S2_CORE_H7 h7)\n"
            "set(BOTYARD_VARIANT_FAMILY_DAQ_S2_PALM g4)\n", encoding="utf-8")
        product = load_product(root, {"id": "boot", "kind": "presets-only"})
        self.assertEqual(product.debug_for(product.entry("daq-s2-finger")).target,
                         "target/stm32g0x.cfg")
        self.assertEqual(product.debug_for(product.entry("ctrl-s2-core_h7")).target,
                         "target/stm32h7x.cfg")
        self.assertEqual(product.debug_for(product.entry("daq-s2-palm")).target,
                         "target/stm32g4x.cfg")
        # 工程更新家族表后重新加载，目标跟着变。
        family.write_text(family.read_text(encoding="utf-8").replace(
            "DAQ_S2_FINGER g0", "DAQ_S2_FINGER g4"), encoding="utf-8")
        self.assertEqual(load_product(root, {"id": "boot", "kind": "presets-only"})
                         .debug_for(product.entry("daq-s2-finger")).target,
                         "target/stm32g4x.cfg")

    def test_source_signature_changes_with_project_files(self) -> None:
        registry = Registry(self.temp / "products.json")
        registry.data = {"products": [
            {"id": "fake", "path": "fake-product", "kind": "team-dev"}]}
        before = model.source_signature(registry)
        manifest = self.root / "CMakePresets.json"
        manifest.write_text(manifest.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.assertNotEqual(model.source_signature(registry), before)

    def test_presets_only_product_lists_every_visible_preset(self) -> None:
        root = self.temp / "boot"
        root.mkdir()
        (root / "CMakePresets.json").write_text(json.dumps(PRESETS), encoding="utf-8")
        product = load_product(root, {"id": "boot", "kind": "presets-only",
                                      "debug": {"interface": "interface/cmsis-dap.cfg",
                                                "target": "target/stm32g4x.cfg",
                                                "transport": "swd", "speedKHz": 1000}})
        self.assertEqual([entry.preset for entry in product.entries],
                         ["alpha", "alpha-debug", "beta", "beta-debug", "all", "host-tests"])
        self.assertEqual(product.entry("alpha").profile, "Debug")
        self.assertEqual(product.debug.target, "target/stm32g4x.cfg")

    def test_elf_listing_prefers_newest(self) -> None:
        bindir = self.root / "build" / model.host_system_name() / "alpha-debug" / "bin"
        bindir.mkdir(parents=True)
        old = bindir / "alpha.debug.elf"
        new = bindir / "alpha2.debug.elf"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        os.utime(old, (1_600_000_000, 1_600_000_000))
        elfs = list_elfs(bindir.parent)
        self.assertEqual(elfs[0].path.name, "alpha2.debug.elf")
        self.assertEqual(elfs[0].size, 3)

    def test_artifact_signature_changes_after_relink(self) -> None:
        from buildgui import ops
        product = load_product(self.root, {"id": "fake", "kind": "team-dev"})
        entry = product.entry("alpha")
        bindir = entry.binary_dir / "bin"
        bindir.mkdir(parents=True)
        elf = bindir / "alpha.debug.elf"
        elf.write_bytes(b"one")
        before = ops.artifact_signature(entry)
        self.assertEqual(ops.artifact_signature(entry), before)  # 增量无变化
        old = 1_700_000_000
        os.utime(elf, (old, old))
        after = ops.artifact_signature(entry)
        self.assertNotEqual(after, before)  # 重新链接后时间变了
        self.assertEqual(ops.artifact_signature(entry), after)

    def test_missing_manifest_is_reported(self) -> None:
        root = self.temp / "empty"
        root.mkdir()
        product = load_product(root, {"id": "empty", "kind": "team-dev"})
        self.assertEqual(product.entries, [])
        self.assertTrue(any("CMakePresets.json" in item for item in product.warnings))

    def test_registry_reports_missing_directory(self) -> None:
        registry = Registry(self.temp / "products.json")
        registry.data = {"products": [{"id": "ghost", "path": "nowhere"}]}
        products, problems = registry.load()
        self.assertEqual(products, [])
        self.assertEqual(len(problems), 1)

    def test_registry_loads_registered_product(self) -> None:
        registry = Registry(self.temp / "products.json")
        registry.data = {"products": [{"id": "fake", "path": "fake-product", "kind": "team-dev"}]}
        products, problems = registry.load()
        self.assertEqual(problems, [])
        self.assertEqual(products[0].id, "fake")
        self.assertEqual(products[0].display_name, "fake-product")


class RegistryWriteTests(unittest.TestCase):
    """products.json 的图形化编辑（保存 / 推测记录）。"""

    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("regwrite")
        self.registry_path = self.temp / "products.json"
        self.registry_path.write_text(json.dumps({
            "schemaVersion": 1,
            "_comment": "说明",
            "products": [{"id": "a", "path": "../a", "kind": "team-dev"}],
        }), encoding="utf-8")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_save_roundtrip_keeps_comment(self) -> None:
        registry = Registry(self.registry_path)
        records = registry.records()
        records.append({"id": "b", "path": "../b", "kind": "presets-only"})
        registry.save(records)
        again = Registry(self.registry_path)
        self.assertEqual([rec["id"] for rec in again.records()], ["a", "b"])
        self.assertEqual(again.data.get("_comment"), "说明")
        self.assertEqual(again.data.get("schemaVersion"), 1)

    def test_infer_record_reads_kind(self) -> None:
        root = self.temp / "my-board"
        root.mkdir()
        (root / "team-dev.json").write_text("{}", encoding="utf-8")
        registry = Registry(self.registry_path)
        record = registry.infer_record(root)
        self.assertEqual(record["id"], "my-board")
        self.assertEqual(record["kind"], "team-dev")
        self.assertIn("my-board", record["path"])

    def test_infer_presets_only(self) -> None:
        root = self.temp / "boot"
        root.mkdir()
        (root / "CMakePresets.json").write_text("{}", encoding="utf-8")
        registry = Registry(self.registry_path)
        self.assertEqual(registry.infer_record(root)["kind"], "presets-only")

    def test_sync_loaded_kinds_updates_stale_record(self) -> None:
        make_product(self.temp)
        self.registry_path.write_text(json.dumps({
            "schemaVersion": 1,
            "products": [{"id": "fake", "path": "fake-product", "kind": "git-only",
                          "note": "当前没有 CMake 配置"}],
        }), encoding="utf-8")
        registry = Registry(self.registry_path)
        products, _problems = registry.load()
        self.assertEqual(registry.sync_loaded_kinds(products), ["fake"])
        record = Registry(self.registry_path).records()[0]
        self.assertEqual(record["kind"], "team-dev")
        self.assertEqual(record["note"], "")

    def test_relative_path_outside_base_is_absolute(self) -> None:
        registry = Registry(self.registry_path)
        outside = Path(tempdirs.temp_dir("outside"))
        try:
            self.assertTrue(Path(registry.relative_path(outside)).is_absolute())
        finally:
            tempdirs.cleanup(outside)


class RealRegistryTests(unittest.TestCase):
    """把随工具提交的 products.json 也过一遍。"""

    def test_repo_products_json_parses(self) -> None:
        registry = Registry(TOOL_DIR / "products.json")
        records = registry.records()
        ids = [rec["id"] for rec in records]
        self.assertTrue(ids)
        self.assertEqual(len(ids), len(set(ids)))
        for rec in records:
            self.assertTrue(rec.get("path"))
            self.assertTrue((registry.base_dir / rec["path"]).is_dir(), rec["id"])


if __name__ == "__main__":
    unittest.main()
