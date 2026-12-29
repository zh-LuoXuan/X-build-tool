"""Phase 2b 后端测试：产物端点（契约 §3.7 / G8）。

覆盖扫描/标签/树、预览截断、会话剪贴板 copy/cut/paste 与冲突三选、重启为空
（冻结决定 #11）、export/delete/rename、系统剪贴板平台分支与路径越界拒绝。
全部在 tests/.tmp 临时目录，不触碰真实产品仓库/系统剪贴板/硬件。
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase  # noqa: E402


class ArtifactEndpointTests(WebTestCase):
    def make_sources(self):
        root = self.world.alpha
        palm_bin = root / "build" / "palm-debug" / "bin"
        palm_bin.mkdir(parents=True, exist_ok=True)
        (palm_bin / "a.bin").write_bytes(b"AAAA")
        (palm_bin / "b.hex").write_text(":00000001FF\n", encoding="utf-8")
        (palm_bin / "app-palm.bin").write_bytes(b"PALM")
        (palm_bin / "app-palm.hex").write_text(":00000001FF\n", encoding="utf-8")
        (palm_bin / "app-palm.metadata.bin").write_bytes(b"META")
        other = root / "build" / "other"
        other.mkdir(parents=True, exist_ok=True)
        (other / "tool.bin").write_bytes(b"TOOL")
        return root, palm_bin

    # ------------------------------------------------------------ scan
    def test_scan_scopes_filters_labels_and_tree(self):
        root, palm_bin = self.make_sources()
        ext = self.world.root / "external"
        (ext / "sub" / "bin").mkdir(parents=True, exist_ok=True)
        (ext / "sub" / "bin" / "ext.bin").write_bytes(b"EXT")
        handle = self.start_server()

        res = handle.post("/api/artifacts/scan", {
            "scope": "auto", "kind": "bin", "include_metadata": False,
            "all_dirs": False})
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        self.assertEqual(data["scope"], "auto")
        self.assertEqual(data["kind"], "bin")
        self.assertIn(str(self.world.root.resolve()), data["roots"])
        names = {item["name"] for item in data["items"]}
        self.assertIn("app-palm.bin", names)
        self.assertIn("old-artifact.bin", names)
        self.assertNotIn("app-palm.hex", names)
        self.assertNotIn("app-palm.metadata.bin", names)
        self.assertNotIn("tool.bin", names)
        palm = next(item for item in data["items"]
                    if item["name"] == "app-palm.bin")
        self.assertEqual(palm["owner_id"], "alpha")
        self.assertEqual(palm["owner_name"], "Alpha")
        self.assertEqual(palm["variant"], "palm")
        self.assertEqual(palm["profile"], "Debug")
        self.assertEqual(palm["parent_dir"], str(palm_bin.resolve()))
        self.assertEqual(palm["size"], 4)
        self.assertEqual(data["count"], len(data["items"]))
        # tree：按 owner 分组，嵌套目录含 count
        owner_group = next(group for group in data["tree"]
                           if group["owner_id"] == "alpha")
        self.assertEqual(owner_group["root"], str(root.resolve()))
        build_dir = next(d for d in owner_group["dirs"] if d["name"] == "build")
        palm_dir = next(d for d in build_dir["children"] if d["name"] == "palm-debug")
        bin_dir = next(c for c in palm_dir["children"] if c["name"] == "bin")
        self.assertEqual(bin_dir["count"], 2)  # a.bin + app-palm.bin（hex 被过滤）
        self.assertEqual(bin_dir["path"], str(palm_bin.resolve()))

        # kind=hex / all；metadata；all_dirs
        hex_res = handle.post("/api/artifacts/scan", {"kind": "hex"}).json()
        hex_names = {item["name"] for item in hex_res["items"]}
        self.assertIn("app-palm.hex", hex_names)
        self.assertNotIn("app-palm.bin", hex_names)
        all_res = handle.post("/api/artifacts/scan", {"kind": "all"}).json()
        all_names = {item["name"] for item in all_res["items"]}
        self.assertIn("app-palm.bin", all_names)
        self.assertIn("app-palm.hex", all_names)
        meta_res = handle.post("/api/artifacts/scan", {
            "kind": "bin", "include_metadata": True}).json()
        self.assertIn("app-palm.metadata.bin",
                      {item["name"] for item in meta_res["items"]})
        dirs_res = handle.post("/api/artifacts/scan", {
            "kind": "bin", "all_dirs": True}).json()
        self.assertIn("tool.bin", {item["name"] for item in dirs_res["items"]})

        # scope current / all / browse
        current = handle.post("/api/artifacts/scan", {
            "scope": "current", "product": "alpha", "kind": "all"}).json()
        self.assertEqual(current["roots"], [str((root / "build").resolve())])
        self.assertTrue(all(item["owner_id"] == "alpha"
                            for item in current["items"]))
        all_scope = handle.post("/api/artifacts/scan", {
            "scope": "all", "kind": "bin"}).json()
        self.assertIn(str((self.world.beta / "build").resolve()),
                      all_scope["roots"])
        browse = handle.post("/api/artifacts/scan", {
            "scope": "browse", "browse_root": str(ext), "kind": "bin"}).json()
        self.assertEqual(browse["roots"], [str(ext.resolve())])
        self.assertEqual([item["name"] for item in browse["items"]], ["ext.bin"])
        self.assertIsNone(browse["items"][0]["owner_id"])

        # 非法参数 / browse_root 不存在
        self.assertEqual(handle.post("/api/artifacts/scan",
                                     {"scope": "bad"}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/scan",
                                     {"kind": "exe"}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/scan", {
            "scope": "browse", "browse_root": str(self.world.root / "nope")}).status,
            404)
        self.assertEqual(handle.post("/api/artifacts/scan", {
            "scope": "browse"}).status, 400)

    # ------------------------------------------------------------ preview
    def test_preview_hexdump_truncation_and_path_checks(self):
        root = self.world.alpha
        bin_dir = root / "build" / "palm-debug" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / "small.bin").write_bytes(b"\x01\x02ABC")
        (bin_dir / "big.bin").write_bytes(bytes(range(256)) * 300)  # 76800 > 64KB
        (bin_dir / "many.hex").write_text(
            "".join(f":01000000{i:02X}FF\n" for i in range(2005)), encoding="utf-8")
        handle = self.start_server()

        small = handle.post("/api/artifacts/preview",
                            {"path": str(bin_dir / "small.bin")})
        self.assertEqual(small.status, 200, small.text())
        sdata = small.json()
        self.assertEqual(sdata["name"], "small.bin")
        self.assertFalse(sdata["truncated"])
        self.assertIn("00000000  01 02 41 42 43", sdata["text"])

        big = handle.post("/api/artifacts/preview",
                          {"path": str(bin_dir / "big.bin")}).json()
        self.assertTrue(big["truncated"])
        self.assertIn("只显示前 64.0 KB", big["text"])
        many = handle.post("/api/artifacts/preview",
                           {"path": str(bin_dir / "many.hex")}).json()
        self.assertTrue(many["truncated"])
        self.assertIn("已截断，共 2005 行", many["text"])

        # 越界 / 非产物 / 不存在 / 缺字段
        outside = self.root.parent.parent.parent / "web_main.py"
        out_res = handle.post("/api/artifacts/preview", {"path": str(outside)})
        self.assertEqual(out_res.status, 403)
        self.assertEqual(out_res.json()["error"]["code"], "path_not_allowed")
        non_artifact = handle.post("/api/artifacts/preview",
                                   {"path": str(root / "main.c")})
        self.assertEqual(non_artifact.status, 403)
        missing = handle.post("/api/artifacts/preview",
                              {"path": str(bin_dir / "nope.bin")})
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "file_not_found")
        self.assertEqual(handle.post("/api/artifacts/preview", {}).status, 400)

    # ------------------------------------------------------------ copy/cut/paste
    def test_copy_cut_paste_conflicts_and_session_clipboard(self):
        root, palm_bin = self.make_sources()
        target = root / "build" / "Release" / "bin"
        handle = self.start_server()
        a = str(palm_bin / "a.bin")
        b = str(palm_bin / "b.hex")

        # copy 存 session 剪贴板
        copied = handle.post("/api/artifacts/copy", {"paths": [a, b]})
        self.assertEqual(copied.status, 200, copied.text())
        cdata = copied.json()
        self.assertEqual(cdata["mode"], "copy")
        self.assertEqual(cdata["count"], 2)
        self.assertEqual(cdata["paths"], [a, b])
        self.assertIn("已复制 2 个文件", cdata["status"])

        # 首次粘贴无冲突
        pasted = handle.post("/api/artifacts/paste", {"target": str(target)})
        self.assertEqual(pasted.status, 200, pasted.text())
        pdata = pasted.json()
        self.assertEqual(pdata["mode"], "copy")
        self.assertEqual(len(pdata["done"]), 2)
        self.assertEqual(pdata["errors"], [])
        self.assertFalse(pdata["clipboard_cleared"])
        self.assertIn("粘贴完成 2 个", pdata["status"])
        self.assertTrue((target / "a.bin").is_file())
        self.assertTrue((target / "b.hex").is_file())

        # 冲突：未指定 → 409 artifact_conflict 带文件名；rename / overwrite 三选
        conflict = handle.post("/api/artifacts/paste", {"target": str(target)})
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json()["error"]["code"], "artifact_conflict")
        self.assertEqual(set(conflict.json()["error"]["details"]["conflicts"]),
                         {"a.bin", "b.hex"})
        renamed = handle.post("/api/artifacts/paste", {
            "target": str(target), "conflict": "rename"})
        self.assertEqual(renamed.status, 200, renamed.text())
        self.assertIn(str(target / "a (1).bin"), renamed.json()["done"])
        self.assertIn(str(target / "b (1).hex"), renamed.json()["done"])
        (palm_bin / "a.bin").write_bytes(b"NEWA")
        handle.post("/api/artifacts/copy", {"paths": [a]})
        overwritten = handle.post("/api/artifacts/paste", {
            "target": str(target), "conflict": "overwrite"})
        self.assertEqual(overwritten.status, 200)
        self.assertEqual((target / "a.bin").read_bytes(), b"NEWA")

        # 冲突参数非法 / 目标不是目录 / 剪贴板空
        self.assertEqual(handle.post("/api/artifacts/paste", {
            "target": str(target), "conflict": "skip"}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/paste", {
            "target": str(root / "main.c")}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/paste", {
            "target": str(root / "main.c")}).json()["error"]["code"],
            "target_not_dir")

        # cut 粘贴成功后清空剪贴板
        dest = self.world.root / "export-target"
        dest.mkdir(exist_ok=True)
        cut = handle.post("/api/artifacts/cut", {"paths": [str(palm_bin / "app-palm.bin")]})
        self.assertEqual(cut.status, 200)
        self.assertEqual(cut.json()["mode"], "cut")
        cut_paste = handle.post("/api/artifacts/paste", {"target": str(dest)})
        self.assertEqual(cut_paste.status, 200, cut_paste.text())
        self.assertTrue(cut_paste.json()["clipboard_cleared"])
        self.assertFalse((palm_bin / "app-palm.bin").exists())
        self.assertTrue((dest / "app-palm.bin").is_file())
        empty = handle.post("/api/artifacts/paste", {"target": str(dest)})
        self.assertEqual(empty.status, 409)
        self.assertEqual(empty.json()["error"]["code"], "clipboard_empty")

        # 源全部丢失 → 409 clipboard_stale 并清空剪贴板
        handle.post("/api/artifacts/copy", {"paths": [b]})
        (palm_bin / "b.hex").unlink()
        stale = handle.post("/api/artifacts/paste", {"target": str(dest)})
        self.assertEqual(stale.status, 409)
        self.assertEqual(stale.json()["error"]["code"], "clipboard_stale")
        self.assertEqual(handle.post("/api/artifacts/paste", {
            "target": str(dest)}).json()["error"]["code"], "clipboard_empty")

        # 重启（新会话）后剪贴板为空（冻结决定 #11）
        handle.post("/api/artifacts/copy", {"paths": [a]})
        session2 = self.new_session()
        handle2 = self.start_server(session2)
        fresh = handle2.post("/api/artifacts/paste", {"target": str(dest)})
        self.assertEqual(fresh.status, 409)
        self.assertEqual(fresh.json()["error"]["code"], "clipboard_empty")

        # copy 参数/越界/非产物校验
        self.assertEqual(handle.post("/api/artifacts/copy", {"paths": []}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/copy", {
            "paths": [str(self.root.parent.parent.parent / "web_main.py")]}).status, 403)
        self.assertEqual(handle.post("/api/artifacts/copy", {
            "paths": [str(root / "main.c")]}).status, 400)
        self.assertEqual(handle.post("/api/artifacts/copy", {
            "paths": [str(palm_bin / "missing.bin")]}).status, 404)

    # ------------------------------------------------------------ export/delete/rename
    def test_export_delete_and_rename(self):
        root, palm_bin = self.make_sources()
        handle = self.start_server()
        target = self.world.root / "export-target"
        target.mkdir(exist_ok=True)
        source = str(palm_bin / "app-palm.bin")

        exported = handle.post("/api/artifacts/export", {
            "paths": [source], "target": str(target)})
        self.assertEqual(exported.status, 200, exported.text())
        edata = exported.json()
        self.assertEqual(edata["done"], [str((target / "app-palm.bin").resolve())])
        self.assertEqual(edata["errors"], [])
        self.assertIn("已导出 1 个文件", edata["status"])
        conflict = handle.post("/api/artifacts/export", {
            "paths": [source], "target": str(target)})
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.json()["error"]["code"], "artifact_conflict")
        renamed = handle.post("/api/artifacts/export", {
            "paths": [source], "target": str(target), "conflict": "rename"})
        self.assertEqual(renamed.status, 200)
        self.assertIn(str((target / "app-palm (1).bin").resolve()),
                      renamed.json()["done"])
        missing = handle.post("/api/artifacts/export", {
            "paths": [str(palm_bin / "gone.bin")], "target": str(target)})
        self.assertEqual(missing.status, 404)
        bad_target = handle.post("/api/artifacts/export", {
            "paths": [source], "target": str(root / "main.c")})
        self.assertEqual(bad_target.status, 400)
        self.assertEqual(bad_target.json()["error"]["code"], "target_not_dir")
        self.assertEqual(handle.post("/api/artifacts/export", {
            "paths": [source], "target": str(target), "conflict": "bogus"}).status,
            400)

        # delete：只删 .bin/.hex，非产物/目录/不存在计入 errors，越界 403
        (palm_bin / "del.bin").write_bytes(b"D")
        keep = root / "build" / "palm-debug" / "keep.txt"
        keep.write_text("keep", encoding="utf-8")
        subdir = palm_bin / "subdir"
        subdir.mkdir()
        deleted = handle.post("/api/artifacts/delete", {
            "paths": [str(palm_bin / "del.bin"), str(keep),
                      str(subdir), str(palm_bin / "missing.bin")]})
        self.assertEqual(deleted.status, 200, deleted.text())
        ddata = deleted.json()
        self.assertEqual(ddata["deleted"], [str((palm_bin / "del.bin").resolve())])
        self.assertEqual(len(ddata["errors"]), 3)
        self.assertFalse((palm_bin / "del.bin").exists())
        self.assertTrue(keep.exists())
        self.assertTrue(subdir.is_dir())
        outside_del = handle.post("/api/artifacts/delete", {
            "paths": [str(self.root.parent.parent.parent / "web_main.py")]})
        self.assertEqual(outside_del.status, 403)
        self.assertEqual(outside_del.json()["error"]["code"], "path_not_allowed")

        # rename：成功 / 已存在 / 非法名称 / 不存在 / 非产物
        (palm_bin / "ren.bin").write_bytes(b"R")
        (palm_bin / "other.bin").write_bytes(b"O")
        renamed_ok = handle.post("/api/artifacts/rename", {
            "path": str(palm_bin / "ren.bin"), "new_name": "ren2.bin"})
        self.assertEqual(renamed_ok.status, 200, renamed_ok.text())
        self.assertEqual(renamed_ok.json()["name"], "ren2.bin")
        self.assertTrue((palm_bin / "ren2.bin").is_file())
        self.assertFalse((palm_bin / "ren.bin").exists())
        exists = handle.post("/api/artifacts/rename", {
            "path": str(palm_bin / "ren2.bin"), "new_name": "other.bin"})
        self.assertEqual(exists.status, 409)
        self.assertEqual(exists.json()["error"]["code"], "name_exists")
        for bad_name in ("../evil.bin", "a/b.bin", "..", "c:file.bin"):
            resp = handle.post("/api/artifacts/rename", {
                "path": str(palm_bin / "ren2.bin"), "new_name": bad_name})
            self.assertEqual(resp.status, 400, bad_name)
            self.assertEqual(resp.json()["error"]["code"], "invalid_name")
        empty_name = handle.post("/api/artifacts/rename", {
            "path": str(palm_bin / "ren2.bin"), "new_name": ""})
        self.assertEqual(empty_name.status, 400)
        self.assertIn(empty_name.json()["error"]["code"],
                      ("invalid_field", "invalid_name"))
        self.assertEqual(handle.post("/api/artifacts/rename", {
            "path": str(palm_bin / "missing.bin"), "new_name": "x.bin"}).status, 404)
        self.assertEqual(handle.post("/api/artifacts/rename", {
            "path": str(keep), "new_name": "x.bin"}).status, 400)

    # ------------------------------------------------------------ system clipboard
    def test_system_clipboard_platform_and_errors(self):
        root, palm_bin = self.make_sources()
        handle = self.start_server()
        source = str(palm_bin / "a.bin")
        target = root / "build" / "Release" / "bin"

        # 非 Windows → 501 unsupported_platform
        with mock.patch("buildgui.web_session.platform.system", return_value="Linux"):
            copy_res = handle.post("/api/artifacts/system-copy", {"paths": [source]})
            self.assertEqual(copy_res.status, 501)
            self.assertEqual(copy_res.json()["error"]["code"], "unsupported_platform")
            paste_res = handle.post("/api/artifacts/system-paste",
                                    {"target": str(target)})
            self.assertEqual(paste_res.status, 501)
            self.assertEqual(paste_res.json()["error"]["code"], "unsupported_platform")

        # Windows 分支（mock CF_HDROP 实现，不碰真实剪贴板）
        with mock.patch("buildgui.web_session.platform.system", return_value="Windows"):
            with mock.patch("buildgui.artifacts.system_copy_files") as copy_files:
                ok = handle.post("/api/artifacts/system-copy", {"paths": [source]})
                self.assertEqual(ok.status, 200, ok.text())
                self.assertEqual(ok.json()["count"], 1)
                self.assertIn("系统剪贴板", ok.json()["status"])
                copy_files.assert_called_once()
            with mock.patch("buildgui.artifacts.system_copy_files",
                            side_effect=OSError("clipboard busy")):
                failed = handle.post("/api/artifacts/system-copy", {"paths": [source]})
                self.assertEqual(failed.status, 500)
                self.assertEqual(failed.json()["error"]["code"], "clipboard_failed")

            with mock.patch("buildgui.artifacts.system_paste_files", return_value=[]):
                empty = handle.post("/api/artifacts/system-paste",
                                    {"target": str(target)})
                self.assertEqual(empty.status, 200, empty.text())
                self.assertTrue(empty.json()["empty"])
                self.assertIn("没有文件", empty.json()["status"])
            with mock.patch("buildgui.artifacts.system_paste_files",
                            return_value=[palm_bin / "a.bin"]):
                pasted = handle.post("/api/artifacts/system-paste",
                                     {"target": str(target)})
                self.assertEqual(pasted.status, 200, pasted.text())
                self.assertFalse(pasted.json()["empty"])
                self.assertEqual(len(pasted.json()["done"]), 1)
                conflict = handle.post("/api/artifacts/system-paste",
                                       {"target": str(target)})
                self.assertEqual(conflict.status, 409)
                self.assertEqual(conflict.json()["error"]["code"],
                                 "artifact_conflict")
                overwrite = handle.post("/api/artifacts/system-paste", {
                    "target": str(target), "conflict": "overwrite"})
                self.assertEqual(overwrite.status, 200)
            with mock.patch("buildgui.artifacts.system_paste_files",
                            side_effect=OSError("boom")):
                err = handle.post("/api/artifacts/system-paste",
                                  {"target": str(target)})
                self.assertEqual(err.status, 500)
                self.assertEqual(err.json()["error"]["code"], "paste_failed")
        # 非 Windows 但目标目录先校验
        with mock.patch("buildgui.web_session.platform.system", return_value="Linux"):
            self.assertEqual(handle.post("/api/artifacts/system-paste", {
                "target": str(root / "main.c")}).status, 400)
