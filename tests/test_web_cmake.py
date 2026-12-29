"""Phase 2b 后端测试：CMake 端点（契约 §3.10 / G11）。

覆盖文件树/读取/白名单/大小与编码限制、保存确认与外部修改冲突/备份/BOM/CRLF、
注入配置增改删预览生成移除、缓存读取与 cache/apply 统一前台 job 锁。
全部使用临时产品工程与临时 registry/state/cache，不触碰真实产品仓库/硬件。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import FakeRunner, WebTestCase, use_fake_toolchain, wait_until  # noqa: E402


class CmakeEndpointTests(WebTestCase):
    def start(self, *, runner=None, toolchain=True):
        session = self.new_session()
        if toolchain:
            use_fake_toolchain(session)
        if runner is not None:
            session.runner = runner
        return self.start_server(session)

    def prepare_alpha(self):
        root = self.world.alpha
        (root / "cmake").mkdir(exist_ok=True)
        (root / "cmake" / "helper.cmake").write_text("set(HELPER 1)\n", encoding="utf-8")
        (root / "tools" / "debug").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "debug" / "board.cfg").write_text("adapter speed 1000\n",
                                                           encoding="utf-8")
        (root / ".DS_Store").write_text("junk", encoding="utf-8")
        (root / ".git").mkdir(exist_ok=True)
        return root

    # ------------------------------------------------------------ tree / read
    def test_tree_and_read_whitelist_limits_and_meta(self):
        root = self.prepare_alpha()
        # 工具生成的 cmake/botyard-gui.cmake 不可编辑（白名单排除）
        (root / "cmake" / "botyard-gui.cmake").write_text("# generated\n", encoding="utf-8")
        # BOM + CRLF 文件
        (root / "cmake" / "bom.cmake").write_bytes(
            b"\xef\xbb\xbfset(A 1)\r\nset(B 2)\r\n")
        # >1MB 与 非 UTF-8 文件
        (root / "cmake" / "big.cmake").write_text("x" * (1024 * 1024 + 10),
                                                   encoding="utf-8")
        (root / "cmake" / "binary.cmake").write_bytes(b"\xff\xfe\x00bad")
        handle = self.start()

        tree = handle.get("/api/cmake/tree?product=alpha")
        self.assertEqual(tree.status, 200, tree.text())
        data = tree.json()
        self.assertEqual(data["path"], str(root.resolve()))
        names = [item["name"] for item in data["entries"]]
        self.assertIn("CMakeLists.txt", names)
        self.assertIn("cmake", names)
        self.assertNotIn(".git", names)
        self.assertNotIn("build", names)
        self.assertNotIn(".DS_Store", names)
        # 目录在前、按名称排序
        first_file = next(i for i, item in enumerate(data["entries"]) if not item["is_dir"])
        self.assertTrue(all(item["is_dir"] for item in data["entries"][:first_file]))
        by_name = {item["name"]: item for item in data["entries"]}
        self.assertTrue(by_name["CMakeLists.txt"]["editable"])
        self.assertFalse(by_name["main.c"]["editable"])
        self.assertFalse(by_name["cmake"]["editable"])

        # 懒加载子目录 + 相对路径按产品根解析
        sub = handle.get("/api/cmake/tree?product=alpha&path=cmake")
        self.assertEqual(sub.status, 200)
        sub_by_name = {item["name"]: item for item in sub.json()["entries"]}
        self.assertTrue(sub_by_name["helper.cmake"]["editable"])
        self.assertFalse(sub_by_name["botyard-gui.cmake"]["editable"])
        cfg = handle.get("/api/cmake/tree?product=alpha&path=tools%2Fdebug")
        self.assertTrue(cfg.json()["entries"][0]["editable"])

        # 越界 403 / 不存在 404 / 文件当目录 404
        outside = self.world.beta
        self.assertEqual(handle.get(
            "/api/cmake/tree?product=alpha&path=" + str(outside)).status, 403)
        self.assertEqual(handle.get(
            "/api/cmake/tree?product=alpha&path=missing-dir").status, 404)
        self.assertEqual(handle.get(
            "/api/cmake/tree?product=alpha&path=CMakeLists.txt").status, 404)

        # read：可编辑白名单、BOM/CRLF、大小/编码限制
        read_cm = handle.get("/api/cmake/read?product=alpha&path=CMakeLists.txt")
        self.assertEqual(read_cm.status, 200)
        cm = read_cm.json()
        self.assertTrue(cm["editable"])
        self.assertFalse(cm["read_only"])
        self.assertIn("meta", cm)

        read_gen = handle.get(
            "/api/cmake/read?product=alpha&path=cmake/botyard-gui.cmake")
        self.assertFalse(read_gen.json()["editable"])
        self.assertTrue(read_gen.json()["read_only"])

        bom = handle.get("/api/cmake/read?product=alpha&path=cmake/bom.cmake")
        self.assertEqual(bom.status, 200)
        bdata = bom.json()
        self.assertEqual(bdata["text"], "set(A 1)\nset(B 2)\n")
        self.assertTrue(bdata["meta"]["bom"])
        self.assertTrue(bdata["meta"]["crlf"])
        self.assertEqual(bdata["meta"]["size"], (root / "cmake" / "bom.cmake").stat().st_size)

        big = handle.get("/api/cmake/read?product=alpha&path=cmake/big.cmake")
        self.assertEqual(big.status, 413)
        self.assertEqual(big.json()["error"]["code"], "file_too_large")
        self.assertIn("太大", big.json()["error"]["message"])
        binary = handle.get("/api/cmake/read?product=alpha&path=cmake/binary.cmake")
        self.assertEqual(binary.status, 415)
        self.assertEqual(binary.json()["error"]["code"], "not_text")
        missing = handle.get("/api/cmake/read?product=alpha&path=cmake/none.cmake")
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "file_not_found")
        outside_read = handle.get(
            "/api/cmake/read?product=alpha&path=" + str(self.world.beta / "CMakeLists.txt"))
        self.assertEqual(outside_read.status, 403)
        self.assertEqual(outside_read.json()["error"]["code"], "path_not_allowed")
        self.assertEqual(handle.get("/api/cmake/tree?product=nope").status, 404)

    # ------------------------------------------------------------ save
    def test_save_whitelist_confirm_external_change_and_encoding(self):
        root = self.prepare_alpha()
        (root / "cmake" / "bom.cmake").write_bytes(
            b"\xef\xbb\xbfset(A 1)\r\nset(B 2)\r\n")
        handle = self.start(runner=FakeRunner())

        # 只读白名单 → 403 readonly；越界 403 path_not_allowed；缺 base_meta 400
        meta_cm = handle.get("/api/cmake/read?product=alpha&path=CMakeLists.txt").json()["meta"]
        ro = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "main.c", "text": "x",
            "base_meta": {"mtime": 1, "size": 1}})
        self.assertEqual(ro.status, 403)
        self.assertEqual(ro.json()["error"]["code"], "readonly")
        outside = handle.post("/api/cmake/save", {
            "product": "alpha", "path": str(self.world.beta / "CMakeLists.txt"),
            "text": "x", "base_meta": {"mtime": 1, "size": 1}})
        self.assertEqual(outside.status, 403)
        self.assertEqual(outside.json()["error"]["code"], "path_not_allowed")
        no_meta = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt", "text": "x"})
        self.assertEqual(no_meta.status, 400)
        self.assertEqual(no_meta.json()["error"]["code"], "base_meta_required")
        self.assertEqual(handle.post("/api/cmake/save", {
            "product": "alpha", "path": "cmake/missing.cmake", "text": "x",
            "base_meta": {"mtime": 1, "size": 1}}).status, 404)

        # CMakePresets.json 未确认 409 → 确认后保存并备份
        presets_path = root / "CMakePresets.json"
        original_presets = presets_path.read_text(encoding="utf-8")
        presets_meta = handle.get(
            "/api/cmake/read?product=alpha&path=CMakePresets.json").json()["meta"]
        no_confirm = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakePresets.json",
            "text": '{"version":4,"configurePresets":[]}\n',
            "base_meta": presets_meta})
        self.assertEqual(no_confirm.status, 409)
        self.assertEqual(no_confirm.json()["error"]["code"], "confirm_presets")
        saved = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakePresets.json",
            "text": '{"version":4,"configurePresets":[]}\n',
            "base_meta": presets_meta, "confirm_presets_save": True})
        self.assertEqual(saved.status, 200, saved.text())
        sdata = saved.json()
        self.assertTrue(sdata["saved"])
        backup = Path(sdata["backup"])
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_text(encoding="utf-8"), original_presets)
        self.assertEqual(presets_path.read_text(encoding="utf-8"),
                         '{"version":4,"configurePresets":[]}\n')

        # BOM + CRLF 保持
        bom_path = root / "cmake" / "bom.cmake"
        bom_meta = handle.get("/api/cmake/read?product=alpha&path=cmake/bom.cmake").json()["meta"]
        bom_saved = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "cmake/bom.cmake",
            "text": "set(A 3)\nset(B 4)\n", "base_meta": bom_meta})
        self.assertEqual(bom_saved.status, 200, bom_saved.text())
        raw = bom_path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        self.assertTrue(bom_saved.json()["meta"]["bom"])
        self.assertTrue(bom_saved.json()["meta"]["crlf"])

        # 外部修改冲突：旧 base_meta 保存 409 external_change → confirm_overwrite 后成功
        cm_path = root / "CMakeLists.txt"
        cm_meta = handle.get(
            "/api/cmake/read?product=alpha&path=CMakeLists.txt").json()["meta"]
        cm_path.write_text("cmake_minimum_required(VERSION 3.24)\n", encoding="utf-8")
        stat = cm_path.stat()
        conflict = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt",
            "text": "cmake_minimum_required(VERSION 3.20)\n# edited\n",
            "base_meta": cm_meta})
        self.assertEqual(conflict.status, 409)
        cdata = conflict.json()
        self.assertEqual(cdata["error"]["code"], "external_change")
        self.assertEqual(cdata["error"]["details"]["current"]["size"], stat.st_size)
        self.assertEqual(cm_path.read_text(encoding="utf-8"),
                         "cmake_minimum_required(VERSION 3.24)\n")
        overwrite = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt",
            "text": "cmake_minimum_required(VERSION 3.20)\n# edited\n",
            "base_meta": cm_meta, "confirm_overwrite": True})
        self.assertEqual(overwrite.status, 200, overwrite.text())
        self.assertIn("# edited", cm_path.read_text(encoding="utf-8"))

        # configure:true → busy 时保存成功但 warning busy；空闲时启动 configure job
        with handle.session._guard:
            handle.session.busy = True
        busy = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt",
            "text": "cmake_minimum_required(VERSION 3.20)\n",
            "base_meta": handle.get(
                "/api/cmake/read?product=alpha&path=CMakeLists.txt").json()["meta"],
            "configure": True})
        self.assertEqual(busy.status, 200)
        self.assertIsNone(busy.json()["configure_job_id"])
        self.assertEqual(busy.json()["configure_warning"], "busy")
        with handle.session._guard:
            handle.session.busy = False
        started = handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt",
            "text": "cmake_minimum_required(VERSION 3.20)\n",
            "base_meta": handle.get(
                "/api/cmake/read?product=alpha&path=CMakeLists.txt").json()["meta"],
            "configure": True})
        self.assertEqual(started.status, 200, started.text())
        job_id = started.json()["configure_job_id"]
        self.assertTrue(job_id and job_id.startswith("job-"))
        events = self.sse_events(handle, since=0, until_type="job_done", timeout=5)
        done = [e for e in events if e["type"] == "job_done"
                and e["payload"]["kind"] == "configure"]
        self.assertTrue(done)
        self.assertEqual(done[-1]["payload"]["job_id"], job_id)

    # ------------------------------------------------------------ inject
    def test_inject_get_add_update_and_legacy_key(self):
        root = self.prepare_alpha()
        (root / "include2").mkdir(exist_ok=True)
        handle = self.start()
        initial = handle.get("/api/cmake/inject?product=alpha")
        self.assertEqual(initial.status, 200, initial.text())
        idata = initial.json()
        self.assertEqual(idata["paths"], [])
        self.assertEqual(idata["defines"], [])
        self.assertEqual(idata["gen_rel"], "cmake/botyard-gui.cmake")
        self.assertTrue(idata["gen_path"].endswith("cmake/botyard-gui.cmake")
                        or idata["gen_path"].endswith("cmake\\botyard-gui.cmake"))
        self.assertFalse(idata["generated_exists"])
        self.assertFalse(idata["hook_present"])
        self.assertNotIn("warning", idata)

        missing_path = str(self.world.root / "no-such-dir")
        added = handle.post("/api/cmake/inject/add", {
            "product": "alpha", "paths": ["cmake", missing_path],
            "defines": ["DEBUG=1", "DEBUG=1"]})
        self.assertEqual(added.status, 200, added.text())
        adata = added.json()
        self.assertEqual(adata["paths"], ["cmake"])
        self.assertEqual(adata["defines"], ["DEBUG=1"])
        self.assertEqual(adata["added"], {"paths": ["cmake"], "defines": ["DEBUG=1"]})
        self.assertEqual(len(adata["skipped"]), 1)
        self.assertEqual(adata["skipped"][0]["reason"], "路径不存在")

        duplicate = handle.post("/api/cmake/inject/add", {
            "product": "alpha", "paths": ["cmake"]})
        self.assertEqual(duplicate.json()["added"]["paths"], [])
        self.assertIn("已添加过", duplicate.json()["skipped"][0]["reason"])

        # 非法宏整体 400 且不落库
        invalid = handle.post("/api/cmake/inject/add", {
            "product": "alpha", "defines": ["1BAD"]})
        self.assertEqual(invalid.status, 400)
        self.assertEqual(invalid.json()["error"]["code"], "invalid_define")
        self.assertEqual(invalid.json()["error"]["details"][0]["text"], "1BAD")
        self.assertEqual(self.state_data()["cmake_inject"]["alpha"]["defines"], ["DEBUG=1"])

        updated = handle.post("/api/cmake/inject/update", {
            "product": "alpha", "paths": ["include2", "cmake"],
            "defines": ["FEATURE_X", "DEBUG=1"]})
        self.assertEqual(updated.status, 200, updated.text())
        self.assertEqual(updated.json()["paths"], ["include2", "cmake"])
        self.assertEqual(updated.json()["defines"], ["FEATURE_X", "DEBUG=1"])
        state = self.state_data()["cmake_inject"]["alpha"]
        self.assertEqual(state, {"paths": ["include2", "cmake"],
                                 "defines": ["FEATURE_X", "DEBUG=1"]})
        self.assertEqual(handle.post("/api/cmake/inject/update", {
            "product": "alpha", "paths": [""]}).status, 400)
        self.assertEqual(handle.post("/api/cmake/inject/update", {
            "product": "alpha", "defines": ["bad name"]}).json()["error"]["code"],
            "invalid_define")

        # 旧键 includeDirs 兼容读取
        handle.session.state["cmake_inject"]["alpha"] = {"includeDirs": ["cmake"]}
        legacy = handle.get("/api/cmake/inject?product=alpha")
        self.assertEqual(legacy.json()["paths"], ["cmake"])
        self.assertEqual(legacy.json()["defines"], [])

    def test_inject_preview_generate_and_remove(self):
        root = self.prepare_alpha()
        (root / "include2").mkdir(exist_ok=True)
        (root / "include2" / "extra.h").write_text("// header\n", encoding="utf-8")
        handle = self.start()

        preview = handle.post("/api/cmake/inject/preview", {
            "product": "alpha",
            "paths": ["cmake", "include2/extra.h"],
            "defines": ["DEBUG=1"]})
        self.assertEqual(preview.status, 200, preview.text())
        pdata = preview.json()
        self.assertIn("将写入", pdata["header"])
        self.assertIn("会插入一行 include", pdata["header"])
        self.assertIn("include_directories(", pdata["text"])
        self.assertIn("add_compile_definitions(", pdata["text"])
        self.assertEqual(pdata["config"]["include_dirs"], ["cmake"])
        self.assertEqual(pdata["config"]["include_files"], ["include2/extra.h"])
        self.assertEqual(pdata["config"]["defines"], ["DEBUG=1"])
        self.assertFalse(pdata["hook_present"])
        self.assertEqual(handle.post("/api/cmake/inject/preview", {
            "product": "alpha", "defines": ["1BAD"]}).status, 400)

        # 缺失路径 → 400 missing_paths
        missing = handle.post("/api/cmake/inject/generate", {
            "product": "alpha", "paths": ["no-such"], "defines": []})
        self.assertEqual(missing.status, 400)
        self.assertEqual(missing.json()["error"]["code"], "missing_paths")
        self.assertEqual(missing.json()["error"]["details"]["missing"], ["no-such"])

        # 首次生成：写 cmake/botyard-gui.cmake + CMakeLists hook + 备份
        with handle.session._guard:
            handle.session.busy = True
        generated = handle.post("/api/cmake/inject/generate", {
            "product": "alpha", "paths": ["cmake"], "defines": ["DEBUG=1"],
            "configure": True})
        self.assertEqual(generated.status, 200, generated.text())
        gdata = generated.json()
        self.assertTrue(gdata["hook_added"])
        self.assertIsNone(gdata["configure_job_id"])
        self.assertEqual(gdata["configure_warning"], "busy")
        gen_path = root / "cmake" / "botyard-gui.cmake"
        self.assertTrue(gen_path.is_file())
        self.assertEqual(Path(gdata["generated"]), gen_path.resolve())
        self.assertIn("include_directories(", gen_path.read_text(encoding="utf-8"))
        cm_text = (root / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("# [botyard-gui]", cm_text)
        self.assertIn("include(cmake/botyard-gui.cmake)", cm_text)
        self.assertEqual(len(gdata["backups"]), 1)
        self.assertTrue(Path(gdata["backups"][0]).is_file())
        self.assertIn("CMakeLists.txt", Path(gdata["backups"][0]).name)
        state = self.state_data()["cmake_inject"]["alpha"]
        self.assertEqual(state["paths"], ["cmake"])
        self.assertEqual(state["defines"], ["DEBUG=1"])
        with handle.session._guard:
            handle.session.busy = False

        # 再次生成：hook 已在 → hook_added false；备份改生成文件
        again = handle.post("/api/cmake/inject/generate", {
            "product": "alpha", "paths": ["cmake"], "defines": ["DEBUG=2"]})
        self.assertEqual(again.status, 200, again.text())
        self.assertFalse(again.json()["hook_added"])
        self.assertTrue(any("botyard-gui.cmake" in Path(item).name
                            for item in again.json()["backups"]))
        self.assertIn("DEBUG=2", gen_path.read_text(encoding="utf-8"))

        # 移除需 confirm:true
        no_confirm = handle.post("/api/cmake/inject/remove", {"product": "alpha"})
        self.assertEqual(no_confirm.status, 409)
        self.assertEqual(no_confirm.json()["error"]["code"], "confirm_required")
        removed = handle.post("/api/cmake/inject/remove",
                              {"product": "alpha", "confirm": True})
        self.assertEqual(removed.status, 200, removed.text())
        rdata = removed.json()
        self.assertEqual(rdata["removed_hook_lines"], 2)
        self.assertTrue(rdata["removed_file"])
        self.assertFalse(gen_path.exists())
        self.assertNotIn("# [botyard-gui]",
                         (root / "CMakeLists.txt").read_text(encoding="utf-8"))

        # CMakeLists.txt 缺失：preview 409、generate 404 cmakelists_missing
        (root / "CMakeLists.txt").unlink()
        preview_missing = handle.post("/api/cmake/inject/preview",
                                      {"product": "alpha"})
        self.assertEqual(preview_missing.status, 409)
        self.assertEqual(preview_missing.json()["error"]["code"], "cmakelists_missing")
        gen_missing = handle.post("/api/cmake/inject/generate",
                                  {"product": "alpha", "paths": [], "defines": []})
        self.assertEqual(gen_missing.status, 404)
        self.assertEqual(gen_missing.json()["error"]["code"], "cmakelists_missing")
        info = handle.get("/api/cmake/inject?product=alpha")
        self.assertFalse(info.json()["hook_present"])
        self.assertIn("warning", info.json())

    # ------------------------------------------------------------ cache
    def test_cache_get_filter_and_hint(self):
        root = self.world.alpha
        cache_path = root / "build" / "Debug" / "CMakeCache.txt"
        handle = self.start()
        missing = handle.get("/api/cmake/cache?product=alpha&preset=palm-debug")
        self.assertEqual(missing.status, 200, missing.text())
        mdata = missing.json()
        self.assertFalse(mdata["exists"])
        self.assertIn("还没有 CMakeCache.txt", mdata["hint"])
        self.assertEqual(mdata["variables"], [])
        self.assertEqual(mdata["hidden_count"], 0)

        cache_path.write_text(
            "// opt level doc\n"
            "BOTYARD_OPT_LEVEL:STRING=-Og\n"
            "USE_HAL_DRIVER:BOOL=ON\n"
            "BOARD_FILE:FILEPATH=C:/board.cfg\n"
            "CMAKE_BUILD_TYPE:STRING=Debug\n"
            "CMAKE_CACHEFILE_DIR:INTERNAL=C:/build\n"
            "_PRIVATE:STRING=1\n",
            encoding="utf-8")
        shown = handle.get("/api/cmake/cache?product=alpha&preset=palm-debug")
        self.assertEqual(shown.status, 200)
        sdata = shown.json()
        self.assertTrue(sdata["exists"])
        self.assertEqual(sdata["path"], str(cache_path.resolve()))
        names = [item["name"] for item in sdata["variables"]]
        self.assertEqual(names, ["BOTYARD_OPT_LEVEL", "USE_HAL_DRIVER", "BOARD_FILE"])
        by_name = {item["name"]: item for item in sdata["variables"]}
        self.assertEqual(by_name["BOTYARD_OPT_LEVEL"]["doc"], "opt level doc")
        self.assertTrue(by_name["BOTYARD_OPT_LEVEL"]["editable"])
        self.assertFalse(by_name["BOTYARD_OPT_LEVEL"]["is_bool"])
        self.assertTrue(by_name["USE_HAL_DRIVER"]["is_bool"])
        self.assertEqual(sdata["hidden_count"], 3)
        self.assertIn("3 个变量", sdata["hint"])
        self.assertIn("另有 3 个内部/CMAKE_ 变量已隐藏", sdata["hint"])

        all_vars = handle.get(
            "/api/cmake/cache?product=alpha&preset=palm-debug&show_all=true")
        adata = all_vars.json()
        self.assertTrue(adata["show_all"])
        self.assertEqual(len(adata["variables"]), 6)
        self.assertEqual(adata["hidden_count"], 0)
        self.assertNotIn("已隐藏", adata["hint"])
        internal = next(item for item in adata["variables"]
                        if item["name"] == "CMAKE_CACHEFILE_DIR")
        self.assertFalse(internal["editable"])
        self.assertEqual(internal["type"], "INTERNAL")

        self.assertEqual(handle.get(
            "/api/cmake/cache?product=alpha&preset=nope").status, 404)
        self.assertEqual(handle.get(
            "/api/cmake/cache?product=alpha&preset=palm-debug&show_all=maybe").status,
            400)

    def test_cache_apply_job_lock_and_extra_changes(self):
        root = self.world.alpha
        cache_path = root / "build" / "Debug" / "CMakeCache.txt"
        cache_path.write_text(
            "BOTYARD_OPT_LEVEL:STRING=-Og\n"
            "USE_HAL_DRIVER:BOOL=ON\n"
            "CMAKE_BUILD_TYPE:STRING=Debug\n"
            "MY_INTERNAL:INTERNAL=secret\n",
            encoding="utf-8")
        runner = FakeRunner(rc=0, lines=["-- Configuring done"])
        handle = self.start(runner=runner)

        # 空改动 409；不可编辑键 400；值非法 400
        empty = handle.post("/api/cmake/cache/apply", {
            "product": "alpha", "preset": "palm-debug", "changes": {}})
        self.assertEqual(empty.status, 409)
        self.assertEqual(empty.json()["error"]["code"], "nothing_to_apply")
        bad_key = handle.post("/api/cmake/cache/apply", {
            "product": "alpha", "preset": "palm-debug",
            "changes": {"MY_INTERNAL": "x", "NOT_THERE": "y"}})
        self.assertEqual(bad_key.status, 400)
        self.assertEqual(bad_key.json()["error"]["code"], "not_editable")
        self.assertEqual(bad_key.json()["error"]["details"]["names"],
                         ["MY_INTERNAL", "NOT_THERE"])
        bad_value = handle.post("/api/cmake/cache/apply", {
            "product": "alpha", "preset": "palm-debug",
            "changes": {"BOTYARD_OPT_LEVEL": 2}})
        self.assertEqual(bad_value.status, 400)

        # 统一前台 job 锁：忙 → 409 busy 且不启动命令
        with handle.session._guard:
            handle.session.busy = True
        busy = handle.post("/api/cmake/cache/apply", {
            "product": "alpha", "preset": "palm-debug",
            "changes": {"BOTYARD_OPT_LEVEL": "-O2"}})
        self.assertEqual(busy.status, 409)
        self.assertEqual(busy.json()["error"]["code"], "busy")
        self.assertEqual(runner.calls, [])
        with handle.session._guard:
            handle.session.busy = False

        # 工具链解析失败 → 400 toolchain_error
        with mock.patch.object(handle.session, "_resolve_toolchain",
                               side_effect=ValueError("no lock")):
            tool_err = handle.post("/api/cmake/cache/apply", {
                "product": "alpha", "preset": "palm-debug",
                "changes": {"BOTYARD_OPT_LEVEL": "-O2"}})
        self.assertEqual(tool_err.status, 400)
        self.assertEqual(tool_err.json()["error"]["code"], "toolchain_error")

        changes = {"BOTYARD_OPT_LEVEL": "-O2", "USE_HAL_DRIVER": "OFF"}
        res = handle.post("/api/cmake/cache/apply", {
            "product": "alpha", "preset": "palm-debug", "changes": changes})
        self.assertEqual(res.status, 202, res.text())
        data = res.json()
        self.assertTrue(data["accepted"])
        self.assertEqual(data["kind"], "cmake_cache_apply")
        self.assertTrue(data["job_id"].startswith("job-"))
        self.assertIn("BOTYARD_OPT_LEVEL=-O2", data["argv"])
        self.assertIn("USE_HAL_DRIVER=OFF", data["argv"])
        self.assertTrue(wait_until(lambda: not handle.session.busy, timeout=5))
        self.assertEqual(len(runner.calls), 1)
        argv = runner.calls[0]
        self.assertIn("-S", argv)
        self.assertIn(str(root.resolve()), argv)
        self.assertIn(str((root / "build" / "Debug").resolve()), argv)
        events = self.sse_events(handle, since=0, until_type="job_done", timeout=5)
        types = [event["type"] for event in events]
        self.assertIn("job_started", types)
        self.assertIn("log", types)
        self.assertIn("job_done", types)
        started = next(e for e in events if e["type"] == "job_started")
        self.assertEqual(started["payload"]["kind"], "cmake_cache_apply")
        done = [e for e in events if e["type"] == "job_done"
                and e["payload"]["kind"] == "cmake_cache_apply"][-1]
        self.assertEqual(done["payload"]["rc"], 0)
        self.assertEqual(done["payload"]["extra"]["changes"], changes)
        log_lines = [line["text"] for e in events if e["type"] == "log"
                     for line in e["payload"]["lines"]]
        self.assertTrue(any(line.startswith("$ ") for line in log_lines))
        self.assertIn("-- Configuring done", log_lines)
