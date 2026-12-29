"""Phase 2b 后端测试：VS Code 端点（契约 §3.9 / G10）。

全部在 tests/.tmp 临时产品工程 + 临时 registry/state/cache 上运行；
工具链注入 FakeToolchain，不触碰真实产品仓库/工具链/硬件。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, use_fake_toolchain  # noqa: E402


class VscodeEndpointTests(WebTestCase):
    def add_product_record(self, root: Path, product_id: str, *,
                           extra: dict | None = None, kind: str = "team-dev") -> None:
        root = Path(root).resolve()
        try:
            rel_path = root.relative_to(self.world.root.resolve()).as_posix()
        except ValueError:
            rel_path = root.as_posix()
        record = {"id": product_id, "displayName": product_id,
                  "path": rel_path, "kind": kind, "note": ""}
        if extra:
            record.update(extra)
        data = json.loads(self.world.registry_path.read_text(encoding="utf-8"))
        data.setdefault("products", []).append(record)
        self.world.registry_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def make_supported_product(self, product_id: str = "gamma",
                               *, extra: dict | None = None) -> Path:
        """带 team-dev + 优化变量的临时工程（支持生成追加 preset）。"""
        root = self.world.add_project(f"products/{product_id}", team_dev=True)
        (root / "CMakeLists.txt").write_text(
            'cmake_minimum_required(VERSION 3.20)\n'
            'set(BOTYARD_OPT_LEVEL "-Og" CACHE STRING "opt level")\n',
            encoding="utf-8")
        self.add_product_record(root, product_id, extra=extra)
        return root

    def start(self):
        session = self.new_session()
        use_fake_toolchain(session)
        return self.start_server(session)

    # ------------------------------------------------------------ context
    def test_context_fields_and_errors(self):
        root = self.make_supported_product("gamma",
                                           extra={"optimizationVariable": "BOTYARD_OPT_LEVEL"})
        handle = self.start()

        res = handle.get("/api/vscode/context?product=gamma")
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["product"], "gamma")
        self.assertTrue(data["supported"])
        self.assertEqual(data["project"], "gamma")
        self.assertEqual(data["variant_variable"], "BOTYARD_VARIANT")
        self.assertEqual(data["opt_variable"], "BOTYARD_OPT_LEVEL")
        self.assertEqual(data["default_level"], "-Og")
        self.assertEqual(data["variants"], [{
            "variant": "demo", "base_preset": "demo-debug",
            "artifact": "gamma-demo", "note": "",
        }])
        self.assertEqual(data["saved_options"], {})
        self.assertIn("-O2", data["valid_levels"])
        self.assertEqual(data["valid_profiles"], ["Debug", "Release"])
        self.assertIn("优化变量 BOTYARD_OPT_LEVEL", data["hint"])

        # 无优化变量的工程：supported=false 且给出提示/说明
        res_alpha = handle.get("/api/vscode/context?product=alpha")
        self.assertEqual(res_alpha.status, 200)
        alpha = res_alpha.json()
        self.assertFalse(alpha["supported"])
        self.assertIn("没有可编辑的优化变量", alpha["hint"])
        self.assertEqual(alpha["variants"][0]["note"], "没有优化变量")

        # 未知产品 404；损坏的 CMakePresets.json → 400 context_error
        self.assertEqual(handle.get("/api/vscode/context?product=nope").status, 404)
        self.assertEqual(handle.get("/api/vscode/context?product=nope").json()
                         ["error"]["code"], "product_not_found")
        (root / "CMakePresets.json").write_text("{broken json", encoding="utf-8")
        bad = handle.get("/api/vscode/context?product=gamma")
        self.assertEqual(bad.status, 400)
        self.assertEqual(bad.json()["error"]["code"], "context_error")

    # ------------------------------------------------------------ plan
    def test_plan_saves_state_and_settings_only(self):
        root = self.make_supported_product("gamma")
        presets_before = (root / "CMakePresets.json").read_text(encoding="utf-8")
        handle = self.start()
        payload = {
            "product": "gamma",
            "options": [{
                "variant": "demo", "profile": "Debug", "level": "-O2",
                "lto": True, "printf_float": False, "attach": True,
            }],
        }
        res = handle.post("/api/vscode/plan", payload)
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        self.assertTrue(data["options_saved"])
        self.assertEqual(data["settings"]["required_missing"], [])
        self.assertGreaterEqual(data["settings"]["written"], 1)
        plan = data["plan"]
        self.assertFalse(plan["empty"])
        self.assertEqual(plan["presets"], ["demo-debug-O2"])
        self.assertEqual(len(plan["tasks"]), 2)
        self.assertEqual(len(plan["launches"]), 2)
        files = {item["relative"]: item for item in plan["files"]}
        self.assertEqual(set(files), {"CMakePresets.json", ".vscode/tasks.json",
                                      ".vscode/launch.json"})
        self.assertIn("demo-debug-O2", files["CMakePresets.json"]["content"])
        self.assertEqual(len(plan["cfg_files"]), 1)
        self.assertIsNone(plan["cfg_files"][0]["relative"])
        self.assertIn("source [find interface/cmsis-dap.cfg]",
                      plan["cfg_files"][0]["content"])

        # 仅保存 state.vscode_options 与补 .vscode/settings.json；不写工程三文件/缓存 cfg
        state = self.state_data()
        saved = state["vscode_options"]["gamma"]["demo"]
        self.assertEqual(saved, {"profile": "Debug", "level": "-O2",
                                 "lto": True, "printf": False, "attach": True})
        self.assertEqual((root / "CMakePresets.json").read_text(encoding="utf-8"),
                         presets_before)
        self.assertFalse((root / ".vscode" / "tasks.json").exists())
        self.assertFalse((root / ".vscode" / "launch.json").exists())
        self.assertFalse(list((self.world.cache_dir / "openocd").glob("*.cfg"))
                         if (self.world.cache_dir / "openocd").is_dir() else [])
        self.assertTrue((root / ".vscode" / "settings.json").is_file())

        # 选项类型非法 → 400 invalid_option
        bad = handle.post("/api/vscode/plan", {
            "product": "gamma", "options": [{"variant": "demo", "lto": "yes"}]})
        self.assertEqual(bad.status, 400)
        self.assertEqual(bad.json()["error"]["code"], "invalid_option")
        dup = handle.post("/api/vscode/plan", {
            "product": "gamma", "options": [{"variant": "demo", "level": "-O2"},
                                            {"variant": "demo", "level": "-O1"}]})
        self.assertEqual(dup.status, 400)
        self.assertEqual(dup.json()["error"]["code"], "invalid_option")

    # ------------------------------------------------------------ apply / restore
    def test_apply_backs_up_syncs_workspace_and_restore(self):
        root = self.make_supported_product("gamma")
        # 预置三个被管理的工程文件，验证写前备份与 restore 还原
        (root / ".vscode").mkdir(parents=True, exist_ok=True)
        (root / ".vscode" / "tasks.json").write_text(
            json.dumps({"version": "2.0.0", "tasks": [{"label": "team task"}]}),
            encoding="utf-8")
        (root / ".vscode" / "launch.json").write_text(
            json.dumps({"version": "0.2.0", "configurations": [{"name": "team launch"}]}),
            encoding="utf-8")
        presets_original = (root / "CMakePresets.json").read_text(encoding="utf-8")
        # 外层工作区（products/.vscode）存在：sync 应把条目镜像到那里
        outer_vscode = self.world.products_dir / ".vscode"
        outer_vscode.mkdir(parents=True, exist_ok=True)
        (outer_vscode / "settings.json").write_text(json.dumps({
            "cmake.cmakePath": "x", "botyard.toolchainRoot": "x",
            "cortex-debug.openocdPath": "x", "cortex-debug.gdbPath": "x",
            "cortex-debug.armToolchainPath": "x",
        }), encoding="utf-8")
        handle = self.start()
        options = [{"variant": "demo", "profile": "Debug", "level": "-O2",
                    "lto": False, "printf_float": True, "attach": True}]

        # 未确认 → 409 confirm_required
        no_confirm = handle.post("/api/vscode/apply",
                                 {"product": "gamma", "options": options})
        self.assertEqual(no_confirm.status, 409)
        self.assertEqual(no_confirm.json()["error"]["code"], "confirm_required")

        res = handle.post("/api/vscode/apply",
                          {"product": "gamma", "options": options, "confirm": True})
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        self.assertEqual(len(data["written"]), 3)
        self.assertEqual(set(data["backups"]),
                         {"CMakePresets.json", ".vscode/tasks.json", ".vscode/launch.json"})
        for backup in data["backups"].values():
            self.assertTrue(Path(backup).is_file(), backup)
        self.assertTrue(data["workspace_synced"])
        self.assertEqual(data["record"]["presets"], ["demo-debug-O2"])
        self.assertIn("demo-debug-O2", (root / "CMakePresets.json").read_text(encoding="utf-8"))
        self.assertIn("demo [Debug O2]", (root / ".vscode" / "launch.json").read_text(encoding="utf-8"))
        outer_tasks = json.loads((outer_vscode / "tasks.json").read_text(encoding="utf-8"))
        labels = [item["label"] for item in outer_tasks["tasks"]]
        self.assertIn("gamma · configure demo-debug-O2", labels)
        outer_launch = json.loads((outer_vscode / "launch.json").read_text(encoding="utf-8"))
        names = [item["name"] for item in outer_launch["configurations"]]
        self.assertTrue(any(name.startswith("gamma · demo [Debug O2]") for name in names))
        # 生成了 products_changed 事件
        events = self.sse_events(handle, since=0, until_type="products_changed")
        changed = [e for e in events if e["type"] == "products_changed"]
        self.assertTrue(any(e["payload"]["reason"] == "vscode" for e in changed))

        # 再次 apply 不覆盖最初备份
        first_backup = data["backups"]["CMakePresets.json"]
        handle.post("/api/vscode/apply",
                    {"product": "gamma", "options": [
                        {"variant": "demo", "profile": "Debug", "level": "-O3"}],
                     "confirm": True})
        state = self.state_data()
        self.assertEqual(state["vscode"]["gamma"]["backups"]["CMakePresets.json"],
                         first_backup)
        self.assertEqual(Path(first_backup).read_text(encoding="utf-8"),
                         presets_original)

        # restore 还原三文件并移除外层工作区镜像
        restored = handle.post("/api/vscode/restore", {"product": "gamma"})
        self.assertEqual(restored.status, 200, restored.text())
        rdata = restored.json()
        self.assertEqual(rdata["restored"], 3)
        self.assertGreater(rdata["workspace_removed"], 0)
        self.assertIn("已恢复 3 个文件", rdata["message"])
        self.assertEqual((root / "CMakePresets.json").read_text(encoding="utf-8"),
                         presets_original)
        self.assertNotIn("gamma · ", (outer_vscode / "tasks.json").read_text(encoding="utf-8"))
        self.assertEqual(handle.post("/api/vscode/restore",
                                     {"product": "gamma"}).status, 409)
        self.assertEqual(handle.post("/api/vscode/restore",
                                     {"product": "gamma"}).json()["error"]["code"],
                         "no_backup")

    # ------------------------------------------------------------ cleanup / delete-variant
    def test_delete_variant_and_cleanup(self):
        self.make_supported_product("gamma")
        handle = self.start()
        options = [{"variant": "demo", "profile": "Debug", "level": "-O2",
                    "lto": False, "printf_float": True, "attach": True}]
        self.assertEqual(handle.post("/api/vscode/apply", {
            "product": "gamma", "options": options, "confirm": True}).status, 200)
        root = self.world.root / "products" / "gamma"

        # 团队 preset 不可删；未知/空 presets 400
        team = handle.post("/api/vscode/delete-variant",
                           {"product": "gamma", "presets": ["demo-debug"]})
        self.assertEqual(team.status, 400)
        self.assertEqual(team.json()["error"]["code"], "not_generated")
        unknown = handle.post("/api/vscode/delete-variant",
                              {"product": "gamma", "presets": ["nope"]})
        self.assertEqual(unknown.status, 400)
        self.assertEqual(unknown.json()["error"]["code"], "unknown_preset")
        self.assertEqual(handle.post("/api/vscode/delete-variant",
                                     {"product": "gamma", "presets": []}).status, 400)

        deleted = handle.post("/api/vscode/delete-variant",
                              {"product": "gamma", "presets": ["demo-debug-O2"]})
        self.assertEqual(deleted.status, 200, deleted.text())
        ddata = deleted.json()
        self.assertEqual(ddata["removed_presets"], ["demo-debug-O2"])
        self.assertGreater(ddata["total_entries"], 0)
        self.assertIn("已删除 1 个变体", ddata["message"])
        self.assertNotIn("demo-debug-O2",
                         (root / "CMakePresets.json").read_text(encoding="utf-8"))
        self.assertIn("demo-debug", json.dumps(json.loads(
            (root / "CMakePresets.json").read_text(encoding="utf-8"))["configurePresets"]))

        # 清理生成项：再 apply 后 cleanup 删除条目；再次 cleanup → 409 no_generated
        self.assertEqual(handle.post("/api/vscode/apply", {
            "product": "gamma", "options": options, "confirm": True}).status, 200)
        cleaned = handle.post("/api/vscode/cleanup", {"product": "gamma"})
        self.assertEqual(cleaned.status, 200, cleaned.text())
        cdata = cleaned.json()
        self.assertIn("已清理本工具生成的", cdata["message"])
        self.assertNotIn("demo-debug-O2",
                         (root / "CMakePresets.json").read_text(encoding="utf-8"))
        again = handle.post("/api/vscode/cleanup", {"product": "gamma"})
        self.assertEqual(again.status, 409)
        self.assertEqual(again.json()["error"]["code"], "no_generated")

    # ------------------------------------------------------------ launch-text
    def test_launch_text(self):
        root = self.make_supported_product("gamma")
        handle = self.start()
        missing = handle.get("/api/vscode/launch-text?product=gamma")
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "no_launch_json")
        (root / ".vscode").mkdir(exist_ok=True)
        (root / ".vscode" / "launch.json").write_text('{"version":"0.2.0"}',
                                                      encoding="utf-8")
        ok = handle.get("/api/vscode/launch-text?product=gamma")
        self.assertEqual(ok.status, 200)
        data = ok.json()
        self.assertTrue(data["exists"])
        self.assertEqual(data["text"], '{"version":"0.2.0"}')
        self.assertTrue(data["path"].endswith("launch.json"))
        self.assertEqual(handle.get("/api/vscode/launch-text?product=nope").status, 404)
