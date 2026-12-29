"""G7 产品管理 discover/scan/add/edit/delete/reload（4 项）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase  # noqa: E402


class ProductTests(WebTestCase):
    def test_discover_and_scan_are_read_only_and_keep_pending(self) -> None:
        extra = self.root / "extra"
        team = self.world.add_project("extra/teamdev-proj", team_dev=True)
        presets = self.world.add_project("extra/presets-proj", team_dev=False,
                                         presets_only=True)
        before = self.world.registry_path.read_bytes()
        handle = self.start_server()

        discovered = handle.get(
            "/api/products/discover?path=" + self._quote(str(extra)))
        self.assertEqual(discovered.status, 200, discovered.text())
        data = discovered.json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["records"]), 2)
        roots = {item["root"]: item["record"] for item in data["discovered"]}
        self.assertEqual(set(roots), {str(team.resolve()), str(presets.resolve())})
        self.assertEqual(roots[str(team.resolve())]["kind"], "team-dev")
        self.assertEqual(roots[str(presets.resolve())]["kind"], "presets-only")
        self.assertIn("id", roots[str(team.resolve())])
        self.assertIn("displayName", roots[str(team.resolve())])
        self.assertIn("path", roots[str(team.resolve())])
        self.assertEqual(self.world.registry_path.read_bytes(), before)

        # 不传 path：自动发现同样只读
        auto = handle.get("/api/products/discover")
        self.assertEqual(auto.status, 200)
        auto_roots = {item["root"] for item in auto.json()["discovered"]}
        self.assertIn(str(team.resolve()), auto_roots)
        self.assertEqual(self.world.registry_path.read_bytes(), before)

        # 扫描目录：加入会话 pending，不写 products.json
        scan = handle.post("/api/products/scan", {"path": str(extra)})
        self.assertEqual(scan.status, 200, scan.text())
        scan_data = scan.json()
        self.assertTrue(scan_data["ok"])
        self.assertEqual(scan_data["found"], 2)
        self.assertEqual(set(scan_data["added"]),
                         {str(team.resolve()), str(presets.resolve())})
        self.assertEqual(len(scan_data["pending"]), 2)
        self.assertIn("扫描到 2 个工程", scan_data["message"])
        self.assertEqual({item["root"] for item in scan_data["pending"]},
                         {str(team.resolve()), str(presets.resolve())})
        self.assertEqual(self.world.registry_path.read_bytes(), before)
        # 重复扫描不重复加入 pending
        again = handle.post("/api/products/scan", {"path": str(extra)})
        self.assertEqual(again.json()["found"], 2)
        self.assertEqual(again.json()["added"], [])
        self.assertEqual(len(again.json()["pending"]), 2)
        bootstrap = handle.get("/api/bootstrap").json()
        self.assertEqual(len(bootstrap["product_manager"]["pending"]), 2)
        self.assertEqual(self.world.registry_path.read_bytes(), before)
        # 非法路径
        self.assertEqual(handle.post("/api/products/scan", {"path": ""}).status, 400)
        self.assertEqual(handle.post("/api/products/scan", {
            "path": str(self.root / "missing")}).status, 400)

    @staticmethod
    def _quote(text: str) -> str:
        from urllib.parse import quote
        return quote(text, safe="")

    def test_add_chooser_discovered_dedupe_git_only_and_register(self) -> None:
        same_a = self.world.add_project("newdirs/a/same", team_dev=True)
        same_b = self.world.add_project("newdirs/b/same", team_dev=True)
        git_only = self.root / "newdirs" / "gitonly"
        git_only.mkdir(parents=True)
        extra_team = self.world.add_project("extra/teamdev-proj", team_dev=True)
        extra_presets = self.world.add_project("extra/presets-proj",
                                               team_dev=False, presets_only=True)
        handle = self.start_server()
        before_state = self.state_data()
        response = handle.post("/api/products/add", {
            "roots": [str(same_a), str(same_b), str(git_only), str(same_a),
                      str(self.root / "missing-dir")],
            "source": "chooser",
        })
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual([item["id"] for item in data["added"]],
                         ["same", "same-2", "gitonly"])
        kinds = {item["id"]: item["kind"] for item in data["added"]}
        self.assertEqual(kinds["same"], "team-dev")
        self.assertEqual(kinds["gitonly"], "git-only")
        skipped_reasons = {item["reason"] for item in data["skipped"]}
        self.assertIn("已登记", skipped_reasons)
        self.assertIn("目录不存在", skipped_reasons)
        self.assertEqual(data["product"], "same")
        self.assertEqual(data["state_product"], "same")
        records = {item["id"]: item for item in self.registry_data()["products"]}
        self.assertEqual(records["gitonly"]["note"], "当前没有 CMake 配置")
        self.assertEqual(self.registry_data()["_comment"],
                         "测试清单注释（保存时必须保留）")
        self.assertEqual(self.registry_data()["schemaVersion"], 1)
        self.assertEqual(self.state_data()["product"], "same")
        self.assertEqual(self.state_data()["custom_old_key"], {"keep": True})
        self.assertEqual(before_state["custom_old_key"], {"keep": True})

        # discovered 来源：先用 scan 放入 pending，再添加；添加后 pending 移除该项
        scan = handle.post("/api/products/scan", {"path": str(self.root / "extra")})
        self.assertEqual(scan.status, 200)
        added = handle.post("/api/products/add", {
            "roots": [str(extra_team)], "source": "discovered"})
        self.assertEqual(added.status, 200, added.text())
        added_data = added.json()
        self.assertEqual(added_data["added"][0]["id"], "teamdev-proj")
        self.assertEqual(added_data["added"][0]["kind"], "team-dev")
        pending = handle.get("/api/bootstrap").json()["product_manager"]["pending"]
        self.assertNotIn(str(extra_team.resolve()),
                         {item["root"] for item in pending})
        # 不在 pending 的未登记工程也可以按 discovered 规则直接添加
        added2 = handle.post("/api/products/add", {
            "roots": [str(extra_presets)], "source": "discovered"})
        self.assertEqual(added2.status, 200)
        self.assertEqual(added2.json()["added"][0]["kind"], "presets-only")
        # 重复路径被 skipped
        dup = handle.post("/api/products/add", {
            "roots": [str(extra_presets)], "source": "chooser"})
        self.assertEqual(dup.json()["added"], [])
        self.assertEqual(dup.json()["skipped"][0]["reason"], "已登记")
        # 参数校验
        self.assertEqual(handle.post("/api/products/add", {"roots": []}).status, 400)
        self.assertEqual(handle.post("/api/products/add", {
            "roots": ["x"], "source": "nope"}).status, 400)

    def test_edit_validation_optimization_variable_and_path_format(self) -> None:
        handle = self.start_server()
        self.assertEqual(handle.post("/api/products/edit", {
            "record": {"id": "alpha"}}).status, 400)
        self.assertEqual(handle.post("/api/products/edit", {
            "original_id": "nope", "record": {}}).status, 404)
        base = {"original_id": "alpha", "record": {
            "id": "alpha", "displayName": "Alpha", "path": "products/alpha",
            "kind": "team-dev", "note": ""}}
        bad_id = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {**base["record"], "id": "bad id!"}})
        self.assertEqual(bad_id.status, 400)
        self.assertEqual(bad_id.json()["error"]["code"], "invalid_id")
        dup = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {**base["record"], "id": "beta"}})
        self.assertEqual(dup.status, 400)
        self.assertEqual(dup.json()["error"]["code"], "id_duplicate")
        empty_path = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {**base["record"], "path": ""}})
        self.assertEqual(empty_path.status, 400)
        self.assertEqual(empty_path.json()["error"]["code"], "path_required")
        missing_path = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {**base["record"], "path": str(self.root / "nope")}})
        self.assertEqual(missing_path.status, 400)
        self.assertEqual(missing_path.json()["error"]["code"], "path_not_found")
        bad_kind = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {**base["record"], "kind": "git-only"}})
        self.assertEqual(bad_kind.status, 400)
        self.assertEqual(bad_kind.json()["error"]["code"], "invalid_kind")

        ok = handle.post("/api/products/edit", {
            "original_id": "alpha",
            "record": {
                "id": "alpha2", "displayName": "Alpha Two",
                "path": "products\\alpha", "kind": "team-dev",
                "note": " 新说明 ", "optimizationVariable": "BOTYARD_OPT_LEVEL",
            },
        })
        self.assertEqual(ok.status, 200, ok.text())
        data = ok.json()
        self.assertEqual(data["record"]["id"], "alpha2")
        self.assertEqual(data["record"]["displayName"], "Alpha Two")
        self.assertEqual(data["record"]["path"], "products/alpha")
        self.assertEqual(data["record"]["note"], "新说明")
        self.assertEqual(data["record"]["optimizationVariable"], "BOTYARD_OPT_LEVEL")
        self.assertEqual(data["product"], "alpha2")
        records = {item["id"]: item for item in self.registry_data()["products"]}
        self.assertIn("alpha2", records)
        self.assertNotIn("alpha", records)
        self.assertEqual(self.registry_data()["_comment"],
                         "测试清单注释（保存时必须保留）")

        # 空 optimizationVariable 移除该键；空 displayName 回退为新 id
        ok2 = handle.post("/api/products/edit", {
            "original_id": "alpha2",
            "record": {"id": "alpha2", "displayName": "",
                       "path": str(self.world.alpha), "kind": "team-dev",
                       "optimizationVariable": ""}})
        self.assertEqual(ok2.status, 200, ok2.text())
        record2 = ok2.json()["record"]
        self.assertNotIn("optimizationVariable", record2)
        self.assertEqual(record2["displayName"], "alpha2")
        self.assertEqual(record2["path"], self.world.alpha.resolve().as_posix())
        self.assertNotIn("\\", record2["path"])

    def test_delete_removes_record_only_not_directory(self) -> None:
        handle = self.start_server()
        before_comment = self.registry_data()["_comment"]
        response = handle.post("/api/products/delete", {"id": "alpha"})
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["deleted"], "alpha")
        records = self.registry_data()["products"]
        self.assertEqual([item["id"] for item in records], ["beta"])
        self.assertEqual(self.registry_data()["_comment"], before_comment)
        self.assertTrue(self.world.alpha.is_dir())
        self.assertTrue((self.world.alpha / "team-dev.json").is_file())
        # state.product 原来是 alpha：回落首个产品 beta 并保存状态
        self.assertEqual(self.state_data()["product"], "beta")
        self.assertEqual(data["selection"]["product"], "beta")
        self.assertEqual(data["selection"]["preset"], "beta-release")
        self.assertEqual(data["records"][0]["id"], "beta")
        # 校验错误
        missing = handle.post("/api/products/delete", {"id": "alpha"})
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "product_not_found")
        self.assertEqual(handle.post("/api/products/delete", {}).status, 400)


if __name__ == "__main__":
    unittest.main()
