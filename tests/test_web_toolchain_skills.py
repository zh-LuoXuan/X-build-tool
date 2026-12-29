"""G13 工具链安装/取消、skills 同步、env 输出（2a 相关 5 项）。"""
from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, use_fake_toolchain, wait_until  # noqa: E402
from buildgui import vscode_settings, web_session  # noqa: E402


class ToolchainInstallTests(WebTestCase):
    def test_toolchain_install_progress_done_busy_and_settings_sync(self) -> None:
        session = self.new_session()
        use_fake_toolchain(session)
        handle = self.start_server(session)
        settings_path = self.world.alpha / ".vscode" / "settings.json"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(json.dumps({"custom": 1, "cmake.useCMakePresets": "always"}),
                                 encoding="utf-8")
        original_settings = settings_path.read_bytes()
        gate = threading.Event()
        started = threading.Event()
        received = {}

        def fake_install(root=None, product_root=None, emit=None, offline_dir=None,
                         stop=None, progress=None):
            received["product_root"] = product_root
            received["offline_dir"] = offline_dir
            emit("开始安装工具链", "cmd")
            if progress:
                progress(42, "下载 ninja 42%")
            started.set()
            gate.wait(5.0)
            if stop is not None and stop.is_set():
                emit("安装已取消", "warn")
                return 3
            emit("工具链全部就绪", "ok")
            if progress:
                progress(100, "工具链全部就绪")
            return 0

        offline = self.root / "offline-packages"
        with mock.patch.object(web_session.toolchain_install, "install",
                               side_effect=fake_install):
            response = handle.post("/api/toolchain/install", {
                "product": "alpha", "offline_dir": str(offline)})
            self.assertEqual(response.status, 202, response.text())
            data = response.json()
            self.assertTrue(data["ok"])
            self.assertTrue(data["accepted"])
            self.assertTrue(data["install_id"].startswith("install-"))
            self.assertEqual(data["product"], "alpha")
            self.assertIsInstance(data["started_at"], float)
            self.assertTrue(started.wait(3.0))
            busy = handle.post("/api/toolchain/install", {"product": "alpha"})
            self.assertEqual(busy.status, 409)
            self.assertEqual(busy.json()["error"]["code"], "install_busy")
            gate.set()
            events = self.sse_events(handle, since=0, until_type="env", timeout=4.0)
        done_events = [item for item in events if item["type"] == "toolchain_done"]
        self.assertTrue(done_events, events)
        done = done_events[-1]["payload"]
        self.assertEqual(done["rc"], 0)
        self.assertEqual(done["product"], "alpha")
        self.assertEqual(done["install_id"], data["install_id"])
        self.assertEqual(done["message"], "工具链安装完成")
        progress_events = [item["payload"] for item in events
                           if item["type"] == "progress"]
        self.assertTrue(any(item["percent"] == 42
                            and "下载 ninja" in item["text"]
                            for item in progress_events), progress_events)
        self.assertTrue(any(item["percent"] == 100 for item in progress_events))
        env_events = [item for item in events if item["type"] == "env"]
        self.assertTrue(any(item["payload"].get("reason") == "toolchain_done"
                            for item in env_events), env_events)
        self.assertEqual(Path(received["product_root"]).resolve(),
                         self.world.alpha.resolve())
        self.assertEqual(Path(received["offline_dir"]), offline.resolve())
        # 完成后补齐 .vscode/settings.json 并备份原文件（env 事件先于 settings 写盘）
        self.assertTrue(wait_until(
            lambda: settings_path.is_file()
            and "cmake.cmakePath" in json.loads(
                settings_path.read_text(encoding="utf-8")),
            timeout=3.0))
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(settings["custom"], 1)
        for key in vscode_settings.REQUIRED_KEYS:
            self.assertIn(key, settings)
        backups = list((self.world.cache_dir / "backups" / "alpha").glob(
            "settings.json.*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original_settings)
        self.assertFalse(session._installing)

    def test_toolchain_cancel_returns_rc3_and_noop_and_errors(self) -> None:
        session = self.new_session()
        use_fake_toolchain(session)
        handle = self.start_server(session)
        started = threading.Event()

        def fake_install(root=None, product_root=None, emit=None, offline_dir=None,
                         stop=None, progress=None):
            emit("开始安装工具链", "cmd")
            started.set()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if stop is not None and stop.is_set():
                    emit("安装已取消", "warn")
                    return 3
                time.sleep(0.01)
            return 1

        with mock.patch.object(web_session.toolchain_install, "install",
                               side_effect=fake_install):
            response = handle.post("/api/toolchain/install", {"product": "alpha"})
            self.assertEqual(response.status, 202)
            install_id = response.json()["install_id"]
            self.assertTrue(started.wait(3.0))
            bootstrap = handle.get("/api/bootstrap").json()
            self.assertTrue(bootstrap["installing"])
            cancel = handle.post("/api/toolchain/cancel", {})
            self.assertEqual(cancel.status, 200)
            self.assertEqual(cancel.json(), {
                "ok": True, "requested": True, "installing": True,
                "install_id": install_id})
            events = self.sse_events(handle, since=0, until_type="toolchain_done",
                                     timeout=4.0)
        done = [item for item in events if item["type"] == "toolchain_done"][-1]
        self.assertEqual(done["payload"]["rc"], 3)
        self.assertEqual(done["payload"]["message"], "工具链安装已取消")
        self.assertFalse(session._installing)
        noop = handle.post("/api/toolchain/cancel", {})
        self.assertEqual(noop.status, 200)
        self.assertEqual(noop.json(), {"ok": True, "requested": False,
                                       "installing": False})
        # 参数/目标错误
        self.assertEqual(handle.post("/api/toolchain/install", {
            "product": "nope"}).status, 404)
        self.assertEqual(handle.post("/api/toolchain/install", {
            "offline_dir": 123}).status, 400)
        empty_session = self.new_session()
        empty_session.products = []
        empty_session.state["product"] = None
        empty_handle = self.start_server(empty_session)
        no_product = empty_handle.post("/api/toolchain/install", {})
        self.assertEqual(no_product.status, 409)
        self.assertEqual(no_product.json()["error"]["code"], "no_product")


class SkillsAndEnvTests(WebTestCase):
    def _make_skills_repo(self) -> Path:
        repo = self.root / "botyard-skills"
        script = repo / "skills" / "active" / "keil-to-cmake" / "scripts" / "sync-project.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("print('ok')\n", encoding="utf-8")
        return repo

    def test_skills_sync_errors_busy_and_success(self) -> None:
        handle = self.start_server()
        # 找不到仓库 → 404
        missing = handle.post("/api/skills/sync", {})
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()["error"]["code"], "skills_repo_not_found")
        # 旧目录 team-dev-config 提示
        old = self.root / "team-dev-config"
        old_script = old / "skills" / "active" / "keil-to-cmake" / "scripts" / "sync-project.py"
        old_script.parent.mkdir(parents=True, exist_ok=True)
        old_script.write_text("print('old')\n", encoding="utf-8")
        old_resp = handle.post("/api/skills/sync", {})
        self.assertEqual(old_resp.status, 404)
        self.assertEqual(old_resp.json()["error"]["details"]["old_dir"],
                         str(old.resolve()))
        import shutil
        shutil.rmtree(old)
        # root 不是仓库 → 400 not_skills_repo
        not_repo = self.root / "not-a-repo"
        not_repo.mkdir()
        bad = handle.post("/api/skills/sync", {"root": str(not_repo)})
        self.assertEqual(bad.status, 400)
        self.assertEqual(bad.json()["error"]["code"], "not_skills_repo")

        repo = self._make_skills_repo()
        gate = threading.Event()
        started = threading.Event()

        def fake_sync(root_arg, products_arg, emit, do_pull=True, tool_dir=None):
            emit("fake sync line", "out")
            started.set()
            gate.wait(5.0)
            return {
                "repo": str(root_arg), "pulled": True, "pull_error": "",
                "lock_changed": True,
                "products": [("alpha", True), ("beta", False)],
                "installed": True, "python": "python",
                "errors": ["beta"],
            }

        with mock.patch.object(web_session.skills_sync, "sync", side_effect=fake_sync):
            response = handle.post("/api/skills/sync", {"root": str(repo)})
            self.assertEqual(response.status, 202, response.text())
            data = response.json()
            self.assertTrue(data["ok"])
            self.assertTrue(data["accepted"])
            self.assertTrue(data["task_id"].startswith("skills-"))
            self.assertFalse(data["auto"])
            self.assertEqual(Path(data["root"]), repo.resolve())
            self.assertTrue(started.wait(3.0))
            self.assertEqual(self.state_data()["skills_root"], str(repo.resolve()))
            busy = handle.post("/api/skills/sync", {"root": str(repo)})
            self.assertEqual(busy.status, 409)
            self.assertEqual(busy.json()["error"]["code"], "skills_busy")
            gate.set()
            events = self.sse_events(handle, since=0, until_type="env", timeout=4.0)
        done_events = [item for item in events if item["type"] == "skills_done"]
        self.assertTrue(done_events, events)
        done = done_events[-1]["payload"]
        self.assertEqual(done["task_id"], data["task_id"])
        self.assertFalse(done["auto"])
        self.assertIsNone(done["skipped"])
        self.assertEqual(done["summary"]["products"],
                         [["alpha", True], ["beta", False]])
        self.assertTrue(done["summary"]["lock_changed"])
        self.assertEqual(done["summary"]["errors"], ["beta"])
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertTrue(any("找到 botyard-skills" in text for text in texts))
        self.assertTrue(any("fake sync line" in text for text in texts))
        self.assertTrue(any("botyard-skills 同步完成" in text for text in texts))
        saved = self.state_data()
        self.assertTrue(saved.get("skills_last"))
        self.assertEqual(saved["skills_root"], str(repo.resolve()))
        changed = [item for item in events if item["type"] == "products_changed"]
        self.assertTrue(any(item["payload"]["reason"] == "skills"
                            for item in changed), changed)
        env_events = [item for item in events if item["type"] == "env"]
        self.assertTrue(any(item["payload"].get("reason") == "skills_done"
                            for item in env_events), env_events)
        self.assertFalse(handle.session._skills_running)

    def test_skills_auto_skip_dirty_and_up_to_date(self) -> None:
        repo = self._make_skills_repo()
        handle = self.start_server()
        with mock.patch.object(web_session.skills_sync, "repo_dirty",
                               return_value=True):
            response = handle.post("/api/skills/sync", {"root": str(repo),
                                                        "auto": True})
            self.assertEqual(response.status, 202)
            events = self.sse_events(handle, since=0, until_type="skills_done",
                                     timeout=3.0)
        done = [item for item in events if item["type"] == "skills_done"][-1]
        self.assertEqual(done["payload"]["skipped"], "dirty")
        self.assertIsNone(done["payload"]["summary"])
        self.assertTrue(done["payload"]["auto"])
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertTrue(any("有未提交修改" in text for text in texts))
        self.assertNotIn("skills_last", self.state_data())

        since = handle.session.bus.latest_seq
        with mock.patch.object(web_session.skills_sync, "repo_dirty",
                               return_value=False), \
                mock.patch.object(web_session.gitops, "run",
                                  return_value=(0, "", "")), \
                mock.patch.object(web_session.skills_sync, "behind_count",
                                  return_value=0), \
                mock.patch.object(web_session.skills_sync, "lock_differs",
                                  return_value=False):
            response = handle.post("/api/skills/sync", {"root": str(repo),
                                                        "auto": True})
            self.assertEqual(response.status, 202)
            events = self.sse_events(handle, since=since, until_type="skills_done",
                                     timeout=3.0)
        done = [item for item in events if item["type"] == "skills_done"][-1]
        self.assertEqual(done["payload"]["skipped"], "up_to_date")
        self.assertIsNone(done["payload"]["summary"])
        self.assertTrue(done["payload"]["auto"])

    def test_env_missing_lock_and_tools_list(self) -> None:
        session = self.new_session()
        handle = self.start_server(session)
        response = handle.get("/api/env?product=alpha")
        self.assertEqual(response.status, 200, response.text())
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["product"], "alpha")
        self.assertEqual(Path(data["root"]), self.world.toolchain_root.resolve())
        self.assertFalse(data["ready"])
        self.assertTrue(data["problems"])
        self.assertIsInstance(data["tools"], list)
        keys = [tool["key"] for tool in data["tools"]]
        for key in ("cmake", "ninja", "gcc", "openocd", "gdb"):
            self.assertIn(key, keys)
        for tool in data["tools"]:
            for field in ("key", "expected", "actual", "path", "ok", "note"):
                self.assertIn(field, tool)
            self.assertFalse(tool["ok"])
        self.assertIn("integrity", data)
        self.assertEqual(handle.get("/api/env?product=nope").status, 404)

        # 锁表缺失：200 + ready:false + tools:[] + problems 提示
        def missing_lock(root, verify=True):
            raise FileNotFoundError("找不到 toolchain.lock.json")

        session._resolve_toolchain = missing_lock
        missing = handle.get("/api/env?product=alpha").json()
        self.assertTrue(missing["ok"])
        self.assertFalse(missing["ready"])
        self.assertEqual(missing["tools"], [])
        self.assertEqual(missing["problems"], ["找不到 toolchain.lock.json"])
        self.assertEqual(missing["error"], "找不到 toolchain.lock.json")

        # 无产品：ready:false, tools:[], 带 error
        empty = self.new_session()
        empty.products = []
        empty.state["product"] = None
        empty_handle = self.start_server(empty)
        no_product = empty_handle.get("/api/env").json()
        self.assertTrue(no_product["ok"])
        self.assertFalse(no_product["ready"])
        self.assertEqual(no_product["tools"], [])
        self.assertIn("error", no_product)


if __name__ == "__main__":
    unittest.main()
