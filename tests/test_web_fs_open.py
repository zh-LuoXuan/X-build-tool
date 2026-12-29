"""G7 文件浏览 /api/fs/list 与白名单 /api/open（3 项）。"""
from __future__ import annotations

import json
import platform
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase  # noqa: E402
from buildgui import web_session  # noqa: E402


class FsListTests(WebTestCase):
    def test_fs_list_modes_metadata_registered_exclude_and_limits(self) -> None:
        products_dir = self.world.products_dir
        hidden = products_dir / ".hidden"
        hidden.mkdir()
        broken = products_dir / "broken-worktree"
        broken.mkdir()
        (broken / ".git").write_text("gitdir: E:\\missing\\nope\n", encoding="utf-8")
        (self.world.alpha / "build" / "Debug" / "bin" / ".hidden.bin").write_bytes(b"h")
        handle = self.start_server()
        from urllib.parse import quote

        # 已登记目录 + 失效工作树 + 隐藏目录
        url = "/api/fs/list?path=" + quote(str(products_dir), safe="")
        data = handle.get(url + "&mode=dirs").json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["path"], str(products_dir.resolve()))
        self.assertEqual(data["parent"], str(products_dir.resolve().parent))
        self.assertIsInstance(data["roots"], list)
        self.assertTrue(data["roots"])
        dirs = {item["name"]: item for item in data["dirs"]}
        self.assertEqual(set(dirs), {"alpha", "beta", "broken-worktree"})
        self.assertTrue(dirs["alpha"]["registered"])
        self.assertFalse(dirs["alpha"]["broken_worktree"])
        self.assertTrue(dirs["broken-worktree"]["broken_worktree"])
        self.assertNotIn(".hidden", dirs)
        # exclude_registered=1 隐藏已登记与失效工作树
        excluded = handle.get(url + "&mode=dirs&exclude_registered=1").json()
        self.assertEqual(excluded["dirs"], [])
        # 相对路径按 registry 目录解析
        rel = handle.get("/api/fs/list?path=" + quote("products/alpha", safe="")
                         + "&mode=dirs").json()
        self.assertEqual(rel["path"], str(self.world.alpha.resolve()))

        # files / all 模式与元数据
        build = self.world.alpha / "build"
        build_url = "/api/fs/list?path=" + quote(str(build), safe="")
        only_dirs = handle.get(build_url + "&mode=dirs").json()
        self.assertEqual({item["name"] for item in only_dirs["dirs"]},
                         {"Debug", "Release"})
        self.assertEqual(only_dirs["files"], [])
        only_files = handle.get(build_url + "&mode=files").json()
        self.assertEqual([item["name"] for item in only_files["files"]],
                         ["sibling.txt"])
        self.assertIn("size", only_files["files"][0])
        self.assertIn("mtime", only_files["files"][0])
        self.assertFalse(only_files["files"][0]["is_artifact"])
        self.assertEqual(only_files["dirs"], [])
        both = handle.get(build_url + "&mode=all").json()
        self.assertEqual({item["name"] for item in both["dirs"]},
                         {"Debug", "Release"})
        self.assertEqual([item["name"] for item in both["files"]],
                         ["sibling.txt"])
        # 产物标记 + 隐藏文件跳过
        bin_url = "/api/fs/list?path=" + quote(
            str(self.world.alpha / "build" / "Debug" / "bin"), safe="")
        bin_data = handle.get(bin_url + "&mode=files").json()
        names = {item["name"]: item for item in bin_data["files"]}
        self.assertNotIn(".hidden.bin", names)
        self.assertTrue(names["old-artifact.bin"]["is_artifact"])
        self.assertFalse(names["app-alpha-s2-palm-v1.0.0.elf"]["is_artifact"])
        # max_entries 截断
        truncated = handle.get(build_url + "&mode=all&max_entries=1").json()
        self.assertTrue(truncated["truncated"])
        self.assertEqual(len(truncated["dirs"]) + len(truncated["files"]), 1)

        # 错误分支
        self.assertEqual(handle.get("/api/fs/list?path=" + quote(
            str(self.root / "missing"), safe="")).status, 404)
        self.assertEqual(handle.get("/api/fs/list?path=" + quote(
            str(self.world.alpha / "main.c"), safe="")).status, 400)
        self.assertEqual(handle.get(build_url + "&mode=nope").status, 400)
        self.assertEqual(handle.get(build_url + "&max_entries=0").status, 400)


class OpenTests(WebTestCase):
    def test_open_targets_whitelist_allowed_roots_and_mapping(self) -> None:
        handle = self.start_server()
        is_windows = platform.system() == "Windows"
        with mock.patch.object(web_session.runner, "open_vscode",
                               return_value=True) as open_vscode, \
                mock.patch.object(web_session.runner, "open_editor",
                                  return_value=True) as open_editor, \
                mock.patch.object(web_session, "launch_folder",
                                  return_value=("explorer.exe", True)) as folder_launch, \
                mock.patch.object(web_session, "launch_file",
                                  return_value=("os.startfile", True)) as file_launch:
            # vscode：按 product 或 path
            resp = handle.post("/api/open", {"target": "vscode",
                                             "product": "alpha"})
            self.assertEqual(resp.status, 200, resp.text())
            data = resp.json()
            self.assertTrue(data["launched"])
            self.assertEqual(data["path"], str(self.world.alpha.resolve()))
            self.assertEqual(data["program"], "cmd.exe" if is_windows else "code")
            open_vscode.assert_called_once()
            self.assertEqual(Path(open_vscode.call_args.args[0]).resolve(),
                             self.world.alpha.resolve())
            main_c = self.world.alpha / "main.c"
            resp2 = handle.post("/api/open", {"target": "vscode",
                                              "path": str(main_c)})
            self.assertEqual(resp2.status, 200)
            self.assertEqual(Path(resp2.json()["path"]), main_c)
            open_vscode.assert_called_with(main_c.parent.resolve(), main_c)
            # 缺省用当前选择产品
            resp3 = handle.post("/api/open", {"target": "vscode"})
            self.assertEqual(resp3.status, 200)

            # editor：文件 + 行号
            resp = handle.post("/api/open", {"target": "editor",
                                             "path": str(main_c), "line": 42})
            self.assertEqual(resp.status, 200, resp.text())
            data = resp.json()
            self.assertEqual(data["line"], 42)
            self.assertTrue(data["launched"])
            self.assertIn(data["program"], ("code", "explorer.exe", "xdg-open"))
            self.assertEqual(open_editor.call_args.args[0], main_c.resolve())
            self.assertEqual(open_editor.call_args.args[1], 42)

            # folder
            build_dir = self.world.alpha / "build"
            resp = handle.post("/api/open", {"target": "folder",
                                             "path": str(build_dir)})
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.json()["program"], "explorer.exe")
            folder_launch.assert_called_once_with(build_dir.resolve())

            # file：仅 .bin/.hex 产物
            artifact = (self.world.alpha / "build" / "Debug" / "bin" /
                        "old-artifact.bin")
            resp = handle.post("/api/open", {"target": "file",
                                             "path": str(artifact)})
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.json()["program"], "os.startfile")
            file_launch.assert_called_once_with(artifact.resolve())

            # log_dir / products_json
            resp = handle.post("/api/open", {"target": "log_dir"})
            self.assertEqual(resp.status, 200)
            self.assertEqual(Path(resp.json()["path"]),
                             (self.world.cache_dir / "logs").resolve())
            resp = handle.post("/api/open", {"target": "products_json"})
            self.assertEqual(resp.status, 200)
            self.assertEqual(Path(resp.json()["path"]),
                             self.world.registry_path.resolve())
            self.assertTrue(open_editor.called)

    def test_open_rejections_and_launch_failure_fallback(self) -> None:
        handle = self.start_server()
        main_c = self.world.alpha / "main.c"
        cases = [
            ({"target": "command", "path": "calc.exe"}, 400, "invalid_field"),
            ({"target": "vscode", "product": "nope"}, 404, "product_not_found"),
            ({"target": "vscode", "path": str(Path.home())}, 403, "path_not_allowed"),
            ({"target": "editor", "path": str(Path.home() / "x.txt")}, 403,
             "path_not_allowed"),
            ({"target": "editor", "path": str(main_c), "line": 0}, 400,
             "invalid_field"),
            ({"target": "editor", "path": str(main_c), "line": "5"}, 400,
             "invalid_field"),
            ({"target": "editor", "path": str(main_c), "line": True}, 400,
             "invalid_field"),
            ({"target": "editor"}, 400, "invalid_field"),
            ({"target": "editor", "path": str(self.world.alpha / "missing.c")},
             404, "file_not_found"),
            ({"target": "folder", "path": str(Path.home())}, 403,
             "path_not_allowed"),
            ({"target": "folder", "path": str(main_c)}, 404, "file_not_found"),
            ({"target": "file", "path": str(main_c)}, 403, "path_not_allowed"),
            ({"target": "file", "path": str(Path.home() / "no-such.bin")}, 403,
             "path_not_allowed"),
        ]
        for payload, status, code in cases:
            response = handle.post("/api/open", payload)
            self.assertEqual(response.status, status, payload)
            self.assertEqual(response.json()["error"]["code"], code, payload)

        # 启动失败：200 + launched:false + 中文提示（不抛 500）
        with mock.patch.object(web_session.runner, "open_vscode",
                               return_value=False), \
                mock.patch.object(web_session.runner, "open_editor",
                                  return_value=False), \
                mock.patch.object(web_session, "launch_folder",
                                  return_value=("explorer.exe", False)), \
                mock.patch.object(web_session, "launch_file",
                                  return_value=("os.startfile", False)):
            for target, extra in (("vscode", {"product": "alpha"}),
                                  ("editor", {"path": str(main_c)}),
                                  ("folder", {"path": str(main_c.parent)}),
                                  ("file", {"path": str(self.world.alpha /
                                                        "build" / "Debug" /
                                                        "bin" / "old-artifact.bin")})):
                response = handle.post("/api/open", {"target": target, **extra})
                self.assertEqual(response.status, 200, target)
                data = response.json()
                self.assertTrue(data["ok"])
                self.assertFalse(data["launched"], target)
                self.assertTrue(data.get("message"), target)


if __name__ == "__main__":
    unittest.main()
