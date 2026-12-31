"""G4 bootstrap/选择/设置/状态兼容/首次备份/reload（6+ 项）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase  # noqa: E402
from buildgui import state  # noqa: E402


class StateBootstrapTests(WebTestCase):
    def test_bootstrap_shape_products_entries_state_env_selection(self) -> None:
        handle = self.start_server()
        response = handle.get("/api/bootstrap")
        self.assertEqual(response.status, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        for key in ("registry", "products", "problems", "discovered",
                    "selection", "generated_presets", "state", "env",
                    "product_manager", "jobs", "installing", "skills", "ui"):
            self.assertIn(key, data, key)
        self.assertEqual(data["registry"]["path"], str(self.world.registry_path))
        products = {item["id"]: item for item in data["products"]}
        self.assertEqual(set(products), {"alpha", "beta"})
        alpha = products["alpha"]
        self.assertEqual(alpha["kind"], "team-dev")
        self.assertEqual(alpha["root"], str(self.world.alpha.resolve()))
        self.assertEqual(alpha["debug"]["speed_khz"], 1000)
        presets = {entry["preset"]: entry for entry in alpha["entries"]}
        self.assertEqual(set(presets), {"palm", "palm-debug"})
        self.assertEqual(presets["palm-debug"]["profile"], "Debug")
        self.assertEqual(presets["palm-debug"]["variant"], "palm")
        self.assertTrue(presets["palm-debug"]["flashable"])
        self.assertEqual(presets["palm-debug"]["elfs"][0]["name"],
                         "app-alpha-s2-palm-v1.0.0.elf")
        beta = products["beta"]
        self.assertEqual(beta["kind"], "presets-only")
        self.assertEqual([entry["preset"] for entry in beta["entries"]],
                         ["beta-release"])
        selection = data["selection"]
        self.assertEqual(selection["product"], "alpha")
        self.assertEqual(selection["preset"], "palm-debug")
        self.assertEqual(selection["entries"], {"alpha": "palm-debug"})
        self.assertEqual(selection["debug"]["speed_khz"], 1000)
        self.assertEqual(selection["debug"]["target"], "target/stm32g0x.cfg")
        self.assertIsNone(selection["elf"])
        self.assertEqual(data["state"]["custom_old_key"], {"keep": True})
        self.assertEqual(data["state"]["web_ui"], {})
        self.assertEqual(data["state"]["geometry"], "1389x891+-1596+390")
        self.assertEqual(data["env"]["product"], "alpha")
        self.assertIsInstance(data["env"]["tools"], list)
        self.assertIn("integrity", data["env"])
        self.assertEqual(data["jobs"], {"busy": False, "current": None})
        self.assertFalse(data["installing"])
        self.assertEqual(data["skills"], {"running": False, "last": ""})
        self.assertEqual(data["ui"], {"dev": False, "version": "web-1.1.0"})
        self.assertEqual(data["product_manager"]["records"][0]["id"], "alpha")
        self.assertIsInstance(data["product_manager"]["pending"], list)

    def test_selection_writes_state_and_validates(self) -> None:
        handle = self.start_server()
        elf_path = str(self.world.alpha / "build" / "Debug" / "bin" /
                       "app-alpha-s2-palm-v1.0.0.elf")
        response = handle.post("/api/selection", {
            "product": "alpha",
            "preset": "palm-debug",
            "debug": {
                "interface": "interface/stlink.cfg",
                "transport": "swd",
                "target": "target/stm32h7x.cfg",
                "speedKHz": 2000,
                "verify": False,
                "erase": True,
            },
            "elf": elf_path,
        })
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["state_written"], ["product", "entries", "debug"])
        self.assertEqual(data["debug"]["speed_khz"], 2000)
        self.assertEqual(data["debug"]["verify"], False)
        self.assertEqual(data["debug"]["erase"], True)
        self.assertEqual(data["elf"], elf_path)
        self.assertEqual(len(data["elfs"]), 1)
        saved = self.state_data()
        self.assertEqual(saved["product"], "alpha")
        self.assertEqual(saved["entries"]["alpha"], "palm-debug")
        debug_state = saved["debug"]["alpha:palm-debug"]
        self.assertEqual(debug_state["speedKHz"], 2000)
        self.assertFalse(debug_state["verify"])
        self.assertTrue(debug_state["erase"])
        self.assertEqual(saved["custom_old_key"], {"keep": True})

        # 切换到 beta 不传 debug：不写 beta 的 debug，也不覆盖 alpha 的
        beta_resp = handle.post("/api/selection", {
            "product": "beta", "preset": "beta-release"})
        self.assertEqual(beta_resp.status, 200)
        beta_data = beta_resp.json()
        self.assertEqual(beta_data["state_written"], ["product", "entries"])
        self.assertEqual(beta_data["debug"]["speed_khz"], 1000)
        self.assertNotIn("beta:beta-release", self.state_data()["debug"])
        self.assertEqual(self.state_data()["debug"]["alpha:palm-debug"]["speedKHz"],
                         2000)

        # 校验错误
        self.assertEqual(handle.post("/api/selection", {"preset": "palm-debug"})
                         .status, 400)
        missing = handle.post("/api/selection", {"product": "nope"})
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "product_not_found")
        bad_preset = handle.post("/api/selection", {
            "product": "alpha", "preset": "nope"})
        self.assertEqual(bad_preset.status, 404)
        self.assertEqual(bad_preset.json()["error"]["code"], "entry_not_found")
        bad_elf = handle.post("/api/selection", {
            "product": "alpha", "preset": "palm-debug",
            "elf": str(self.world.alpha / "main.c")})
        self.assertEqual(bad_elf.status, 400)
        self.assertEqual(bad_elf.json()["error"]["code"], "invalid_elf")
        bad_debug = handle.post("/api/selection", {
            "product": "alpha", "preset": "palm-debug",
            "debug": {"speedKHz": 0}})
        self.assertEqual(bad_debug.status, 400)
        self.assertEqual(bad_debug.json()["error"]["code"], "invalid_field")

    def test_settings_get_post_validation_and_shortcut_conflict(self) -> None:
        handle = self.start_server()
        got = handle.get("/api/settings")
        self.assertEqual(got.status, 200)
        data = got.json()
        self.assertTrue(data["ok"])
        settings = data["settings"]
        for key in ("firmware_packet", "shortcuts", "cmake_inject",
                    "vscode_options", "merge", "web_ui", "skills_root",
                    "skills_last"):
            self.assertIn(key, settings, key)
        self.assertEqual(settings["firmware_packet"]["enabled"], True)
        self.assertEqual(settings["firmware_packet"]["root"], "")
        self.assertTrue(settings["firmware_packet"]["effective_root"])
        self.assertEqual(settings["shortcuts"], {"compile": "F7"})
        self.assertEqual(len(data["actions"]), 8)
        self.assertIn("<Control-s>", data["shortcuts_reserved"])

        payload = {
            "firmware_packet": {"enabled": False, "root": "..\\firmware_packet"},
            "shortcuts": {"flash": "F8"},
            "cmake_inject": {"alpha": {"paths": ["cmake"],
                                       "defines": ["DEBUG=1"]}},
            "vscode_options": {"alpha": {"palm": {
                "profile": "Debug", "level": "-Og", "lto": False,
                "printf": True, "attach": True}}},
            "merge": {"alpha": {"bootPreset": "palm", "appBase": "0x08003000",
                                "linkerBase": "0x08003000"}},
            "web_ui": {"activeView": "build", "schemaVersion": 1},
            "skills_root": "E:\\skills",
        }
        response = handle.post("/api/settings", payload)
        self.assertEqual(response.status, 200, response.text())
        result = response.json()
        self.assertEqual(result["saved_keys"], list(payload.keys()))
        self.assertFalse(result["settings"]["firmware_packet"]["enabled"])
        # 默认目录存空串（ui.py 同款规范化）
        self.assertEqual(result["settings"]["firmware_packet"]["root"], "")
        self.assertEqual(result["settings"]["shortcuts"]["flash"], "F8")
        saved = self.state_data()
        self.assertEqual(saved["custom_old_key"], {"keep": True})
        self.assertEqual(saved["geometry"], "1389x891+-1596+390")
        self.assertEqual(saved["web_ui"]["activeView"], "build")
        self.assertEqual(saved["cmake_inject"]["alpha"]["defines"], ["DEBUG=1"])
        self.assertEqual(saved["vscode_options"]["alpha"]["palm"]["level"], "-Og")
        self.assertEqual(saved["merge"]["alpha"]["appBase"], "0x08003000")
        self.assertEqual(saved["skills_root"], "E:\\skills")

        # 白名单外字段 → 400 invalid_field
        bad_key = handle.post("/api/settings", {"product": "alpha"})
        self.assertEqual(bad_key.status, 400)
        self.assertEqual(bad_key.json()["error"]["code"], "invalid_field")
        # enabled 非布尔 → 400 validation_error
        bad_enabled = handle.post("/api/settings",
                                  {"firmware_packet": {"enabled": "yes"}})
        self.assertEqual(bad_enabled.status, 400)
        self.assertEqual(bad_enabled.json()["error"]["code"], "validation_error")
        # 非法快捷键（保留键/非 F 或组合）→ 400 validation_error
        for sequence in ("<Control-s>", "A", ""):
            bad_shortcut = handle.post("/api/settings",
                                       {"shortcuts": {"compile": sequence}})
            self.assertEqual(bad_shortcut.status, 400, sequence)
            self.assertEqual(bad_shortcut.json()["error"]["code"],
                             "validation_error")
        bad_action = handle.post("/api/settings",
                                 {"shortcuts": {"nope": "F9"}})
        self.assertEqual(bad_action.status, 400)
        self.assertEqual(bad_action.json()["error"]["code"], "invalid_field")
        # 快捷键冲突：先 409，再带 conflicts=overwrite 覆盖并移除旧动作
        conflict = handle.post("/api/settings", {"shortcuts": {"flash": "F7"}})
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json()["error"]["code"], "shortcut_conflict")
        overwrite = handle.post("/api/settings", {
            "shortcuts": {"flash": "F7"}, "conflicts": "overwrite"})
        self.assertEqual(overwrite.status, 200)
        shortcut_state = self.state_data()["shortcuts"]
        self.assertEqual(shortcut_state.get("flash"), "F7")
        self.assertNotIn("compile", shortcut_state)
        # vscode_options / cmake_inject 值校验
        bad_profile = handle.post("/api/settings", {
            "vscode_options": {"alpha": {"palm": {"profile": "Fast"}}}})
        self.assertEqual(bad_profile.status, 400)
        bad_level = handle.post("/api/settings", {
            "vscode_options": {"alpha": {"palm": {"level": "-Oz"}}}})
        self.assertEqual(bad_level.status, 400)
        bad_define = handle.post("/api/settings", {
            "cmake_inject": {"alpha": {"paths": [], "defines": ["1BAD=1"]}}})
        self.assertEqual(bad_define.status, 400)
        self.assertEqual(bad_define.json()["error"]["code"], "validation_error")

    def test_state_atomic_write_and_old_tk_compatibility(self) -> None:
        path = self.root / "atomic.json"
        original = {"product": "p", "entries": {"p": "x-debug"},
                    "debug": {}, "firmware_packet": {"enabled": True, "root": ""},
                    "geometry": "1x1", "custom": {"中文": "保留"}}
        state.save_state(original, path)
        before = path.read_bytes()
        self.assertIn("中文".encode("utf-8"), before)
        self.assertNotIn(b"\\u", before)
        # 模拟中断：os.replace 失败时原文件保持不变且不残留临时文件
        with mock.patch.object(state.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                state.save_state({"product": "new"}, path)
        self.assertEqual(path.read_bytes(), before)
        leftovers = [item.name for item in self.root.iterdir()
                     if item.name.startswith(f".{path.name}")]
        self.assertEqual(leftovers, [])
        # 正常保存后旧 Tk load_state 可读回全部旧键（含 web_ui 新键）
        original["web_ui"] = {"activeView": "build"}
        state.save_state(original, path)
        again = state.load_state(path)
        self.assertEqual(again["custom"], {"中文": "保留"})
        self.assertEqual(again["product"], "p")
        self.assertEqual(again["entries"], {"p": "x-debug"})
        self.assertEqual(again["web_ui"], {"activeView": "build"})
        self.assertEqual(again["geometry"], "1x1")
        # 通过 Web 会话写入也保留旧键、不更新 geometry
        handle = self.start_server()
        handle.post("/api/settings", {"web_ui": {"activeView": "env"}})
        saved = self.state_data()
        self.assertEqual(saved["custom_old_key"], {"keep": True})
        self.assertEqual(saved["geometry"], "1389x891+-1596+390")
        self.assertEqual(saved["web_ui"], {"activeView": "env"})
        self.assertIn("palm-debug", json.dumps(saved["entries"]))

    def test_first_web_write_backup_created_once(self) -> None:
        handle = self.start_server()
        original = self.world.state_path.read_bytes()
        response = handle.post("/api/settings", {"web_ui": {"activeView": "env"}})
        self.assertEqual(response.status, 200)
        backups = sorted((self.world.cache_dir / "backups").glob("state-*.json"))
        self.assertEqual(len(backups), 1, backups)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertNotIn("web_ui", json.loads(backups[0].read_text(encoding="utf-8")))
        self.assertIn("web_ui", self.state_data())
        # 第二次写不再重复备份
        handle.post("/api/settings", {"web_ui": {"activeView": "build"}})
        backups_again = sorted((self.world.cache_dir / "backups").glob("state-*.json"))
        self.assertEqual(len(backups_again), 1)
        # 备份失败只记警告不阻塞写盘
        other_state = self.root / "state2.json"
        other_state.write_text(json.dumps({"product": None}), encoding="utf-8")
        self.set_env("BOTYARD_BUILD_GUI_STATE", str(other_state))
        session2 = self.new_session()
        with mock.patch.object(state, "backup_state", side_effect=OSError("disk")):
            session2.state["web_ui"] = {"x": 1}
            session2.save_state()
        self.assertIn("web_ui", json.loads(other_state.read_text(encoding="utf-8")))

    def test_bootstrap_pure_read_and_products_reload_kinds(self) -> None:
        handle = self.start_server()
        registry_before = self.world.registry_path.read_bytes()
        state_before = self.world.state_path.read_bytes()
        mtime_before = self.world.registry_path.stat().st_mtime_ns
        for _ in range(2):
            response = handle.get("/api/bootstrap")
            self.assertEqual(response.status, 200)
        self.assertEqual(self.world.registry_path.read_bytes(), registry_before)
        self.assertEqual(self.world.registry_path.stat().st_mtime_ns, mtime_before)
        self.assertEqual(self.world.state_path.read_bytes(), state_before)

        # kind 无变化：reload 不写 products.json，也不写 state
        reload1 = handle.post("/api/products/reload", {})
        self.assertEqual(reload1.status, 200, reload1.text())
        data1 = reload1.json()
        self.assertTrue(data1["ok"])
        self.assertEqual(data1["changed_kinds"], [])
        self.assertFalse(data1["products_json_written"])
        self.assertEqual(data1["issues"], data1["problems"])
        self.assertEqual(set(item["id"] for item in data1["products"]),
                         {"alpha", "beta"})
        self.assertEqual(data1["discovered"], [])
        self.assertEqual(self.world.registry_path.read_bytes(), registry_before)
        self.assertEqual(self.world.state_path.read_bytes(), state_before)

        # 外部把 alpha 的 kind 改成错误值：reload 执行 sync_loaded_kinds 原子写回
        data = self.registry_data()
        data["products"][0]["kind"] = "presets-only"
        self.world.registry_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        reload2 = handle.post("/api/products/reload", {})
        self.assertEqual(reload2.status, 200, reload2.text())
        data2 = reload2.json()
        self.assertEqual(data2["changed_kinds"], ["alpha"])
        self.assertTrue(data2["products_json_written"])
        written = self.registry_data()
        self.assertEqual(written["products"][0]["kind"], "team-dev")
        self.assertEqual(written["_comment"], "测试清单注释（保存时必须保留）")
        self.assertEqual(written["schemaVersion"], 1)
        # reload 不写 .gui-state.json
        self.assertEqual(self.world.state_path.read_bytes(), state_before)


if __name__ == "__main__":
    unittest.main()
