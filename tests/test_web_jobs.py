"""G5 任务/互斥/取消/日志/clean/test/flash/debug（6+ 项）。"""
from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import (DIAG_LINE, FakeRunner, WebTestCase,  # noqa: E402
                         use_fake_toolchain, wait_until)
from buildgui import web_session  # noqa: E402
from buildgui import firmware_packet  # noqa: E402


class JobTests(WebTestCase):
    def _job_session(self, runner=None):
        runner = runner or FakeRunner()
        session = self.new_session(runner_obj=runner)
        tc = use_fake_toolchain(session)
        return session, runner, tc

    def _wait_idle(self, session, timeout: float = 4.0) -> None:
        self.assertTrue(wait_until(lambda: not session.busy, timeout=timeout),
                        "job 未在超时内结束")

    def test_compile_job_lifecycle_streams_logs_and_writes_log_file(self) -> None:
        runner = FakeRunner(rc=0, lines=[
            "[1/3] Building C object ...",
            "warning: unused variable",
            DIAG_LINE,
        ])
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        response = handle.post("/api/jobs", {
            "kind": "compile",
            "product": "alpha",
            "preset": "palm-debug",
            "options": {
                "verify": True, "erase": False,
                "interface": "interface/stlink.cfg",
                "transport": "swd",
                "target": "target/stm32g7x.cfg",
                "speed_khz": 1234,
                "packet_enabled": True,
            },
        })
        self.assertEqual(response.status, 202, response.text())
        started = response.json()
        self.assertTrue(started["ok"])
        self.assertTrue(started["job_id"].startswith("job-"))
        self.assertEqual(started["kind"], "compile")
        self.assertEqual(started["product"], "alpha")
        self.assertEqual(started["preset"], "palm-debug")
        self.assertIsInstance(started["started_at"], float)
        self.assertTrue(started["log_file"])
        self._wait_idle(session)
        self.assertEqual(len(runner.calls), 2)
        self.assertEqual(runner.calls[0],
                         [str(tc.cmake.path), "--preset", "palm-debug"])
        self.assertEqual(runner.calls[1],
                         [str(tc.cmake.path), "--build", "--preset", "palm-debug"])

        events = self.sse_events(handle, since=0, until_type="env", timeout=4.0)
        seqs = [item["seq"] for item in events]
        self.assertEqual(seqs, sorted(set(seqs)))
        for item in events:
            self.assertEqual(set(item), {"seq", "type", "payload"})
        types = [item["type"] for item in events]
        self.assertIn("job_started", types)
        self.assertIn("log", types)
        self.assertIn("job_done", types)
        first = events[0]
        self.assertEqual(first["type"], "job_started")
        self.assertEqual(first["payload"]["job_id"], started["job_id"])
        self.assertEqual(first["payload"]["kind"], "compile")
        self.assertEqual(first["payload"]["product"], "alpha")
        self.assertEqual(first["payload"]["preset"], "palm-debug")

        log_lines = [line for item in events if item["type"] == "log"
                     for line in item["payload"]["lines"]]
        texts = [line["text"] for line in log_lines]
        self.assertIn("===== 编译 · Alpha / palm-debug =====", texts)
        warn_lines = [line for line in log_lines
                      if line["text"] == "warning: unused variable"]
        self.assertEqual(warn_lines[0]["kind"], "warn")
        diag_lines = [line for line in log_lines if line["text"] == DIAG_LINE]
        self.assertEqual(diag_lines[0]["kind"], "err")
        self.assertEqual(diag_lines[0]["diag"]["line"], 42)
        self.assertEqual(diag_lines[0]["diag"]["col"], 5)
        self.assertTrue(any("非 Release 档，跳过" in text for text in texts))

        done = [item for item in events if item["type"] == "job_done"][-1]["payload"]
        self.assertEqual(done["job_id"], started["job_id"])
        self.assertEqual(done["kind"], "compile")
        self.assertEqual(done["rc"], 0)
        self.assertGreaterEqual(done["elapsed"], 0)
        self.assertEqual(done["product"], "alpha")
        self.assertEqual(done["preset"], "palm-debug")
        self.assertTrue(done["artifact_unchanged"])
        self.assertFalse(done["artifact_changed"])
        self.assertGreaterEqual(done["errors"], 1)
        self.assertGreaterEqual(done["warnings"], 1)
        self.assertEqual(done["log_file"], started["log_file"])
        self.assertEqual(done["extra"], {})
        self.assertIn("finished_at", done)

        env_event = [item for item in events if item["type"] == "env"][-1]["payload"]
        self.assertEqual(env_event["reason"], "job_done")
        self.assertEqual(env_event["product"], "alpha")

        log_path = Path(started["log_file"])
        self.assertTrue(log_path.is_file())
        text = log_path.read_text(encoding="utf-8")
        self.assertIn("===== 编译 · Alpha / palm-debug =====", text)
        self.assertIn(DIAG_LINE, text)

        saved = self.state_data()
        debug = saved["debug"]["alpha:palm-debug"]
        self.assertEqual(debug["target"], "target/stm32g7x.cfg")
        self.assertEqual(debug["speedKHz"], 1234)
        self.assertEqual(debug["interface"], "interface/stlink.cfg")

    def test_invalid_kind_no_target_unknown_product_and_bad_options(self) -> None:
        # 空产品清单会话：验证 kind 校验在 no_target 之前，无目标 → 409 no_target
        empty_registry = self.root / "empty-products.json"
        empty_registry.write_text(json.dumps({"schemaVersion": 1, "products": []}),
                                  encoding="utf-8")
        empty_session = self.new_session()
        empty_session.registry_path = empty_registry
        empty_session.products = []
        empty_session.problems = []
        empty_session.state["product"] = None
        empty_handle = self.start_server(empty_session)
        for kind in ("merge_flash", "cmake_cache_apply", "bogus", None):
            response = empty_handle.post("/api/jobs", {"kind": kind})
            self.assertEqual(response.status, 400, kind)
            self.assertEqual(response.json()["error"]["code"], "invalid_kind")
        no_target = empty_handle.post("/api/jobs", {"kind": "compile"})
        self.assertEqual(no_target.status, 409)
        self.assertEqual(no_target.json()["error"]["code"], "no_target")

        handle = self.start_server(self._job_session()[0])
        unknown = handle.post("/api/jobs", {"kind": "compile", "product": "nope",
                                            "preset": "palm-debug"})
        self.assertEqual(unknown.status, 404)
        self.assertEqual(unknown.json()["error"]["code"], "product_not_found")
        no_preset = handle.post("/api/jobs", {"kind": "compile", "product": "alpha",
                                              "preset": "nope"})
        self.assertEqual(no_preset.status, 404)
        self.assertEqual(no_preset.json()["error"]["code"], "entry_not_found")
        bad_opt = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug",
            "options": {"bogus": 1}})
        self.assertEqual(bad_opt.status, 400)
        self.assertEqual(bad_opt.json()["error"]["code"], "invalid_option")
        bad_elf = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug",
            "options": {"elf": str(self.world.alpha / "main.c")}})
        self.assertEqual(bad_elf.status, 400)
        self.assertEqual(bad_elf.json()["error"]["code"], "invalid_elf")
        bad_flag = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug",
            "options": {"verify": "yes"}})
        self.assertEqual(bad_flag.status, 400)
        self.assertEqual(bad_flag.json()["error"]["code"], "invalid_option")

    def test_busy_while_running_and_second_job_after_done(self) -> None:
        runner = FakeRunner(rc=0, block=True)
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        first = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(first.status, 202)
        first_id = first.json()["job_id"]
        self.assertTrue(runner.started_event.wait(3.0))
        bootstrap = handle.get("/api/bootstrap").json()
        self.assertTrue(bootstrap["jobs"]["busy"])
        self.assertEqual(bootstrap["jobs"]["current"]["job_id"], first_id)
        busy = handle.post("/api/jobs", {
            "kind": "configure", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(busy.status, 409)
        self.assertEqual(busy.json()["error"]["code"], "busy")
        # 放行并关掉阻塞，再启动第二个任务
        runner.release_event.set()
        self._wait_idle(session)
        runner.block = False
        second = handle.post("/api/jobs", {
            "kind": "configure", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(second.status, 202)
        self.assertNotEqual(second.json()["job_id"], first_id)
        self._wait_idle(session)
        self.assertEqual(len(runner.calls), 3)

    def test_cancel_calls_runner_cancel_and_finishes_job(self) -> None:
        runner = FakeRunner(rc=0, block=True)
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        started = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(started.status, 202)
        job_id = started.json()["job_id"]
        self.assertTrue(runner.started_event.wait(3.0))
        mismatch = handle.post("/api/jobs/cancel", {"job_id": "job-9999"})
        self.assertEqual(mismatch.status, 409)
        self.assertEqual(mismatch.json()["error"]["code"], "job_mismatch")
        cancelled = handle.post("/api/jobs/cancel", {"job_id": job_id})
        self.assertEqual(cancelled.status, 200)
        data = cancelled.json()
        self.assertTrue(data["had_job"])
        self.assertTrue(data["killed"])
        self.assertTrue(data["cancelled"])
        self.assertEqual(data["job_id"], job_id)
        self.assertIn("中断", data["message"])
        self.assertEqual(runner.cancel_calls, 1)
        self._wait_idle(session)
        events = self.sse_events(handle, since=0, until_type="job_done")
        done = [item for item in events if item["type"] == "job_done"][-1]
        self.assertEqual(done["payload"]["rc"], 1)
        self.assertFalse(done["payload"]["artifact_unchanged"])
        # 无任务时取消：had_job=false, killed=false
        empty_cancel = handle.post("/api/jobs/cancel", {})
        self.assertEqual(empty_cancel.status, 200)
        empty_data = empty_cancel.json()
        self.assertFalse(empty_data["had_job"])
        self.assertFalse(empty_data["killed"])
        self.assertEqual(empty_data["message"], "没有正在运行的操作")

    def test_artifact_changed_when_elf_changes(self) -> None:
        elf_path = (self.world.alpha / "build" / "Debug" / "bin" /
                    "app-alpha-s2-palm-v1.0.0.elf")

        class TouchingRunner(FakeRunner):
            def run_blocking(self, argv, cwd, env, on_line, on_command=None):
                elf_path.write_bytes(elf_path.read_bytes() + b"x")
                return super().run_blocking(argv, cwd, env, on_line, on_command)

        runner = TouchingRunner(rc=0)
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        response = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(response.status, 202)
        self._wait_idle(session)
        events = self.sse_events(handle, since=0, until_type="job_done")
        done = [item for item in events if item["type"] == "job_done"][-1]["payload"]
        self.assertEqual(done["rc"], 0)
        self.assertFalse(done["artifact_unchanged"])
        self.assertTrue(done["artifact_changed"])

    def test_clean_only_removes_build_dir(self) -> None:
        runner = FakeRunner(rc=0)
        session = self.new_session(runner_obj=runner)
        # 故意不注入假工具链：clean 不需要完整工具链，验证其可用
        handle = self.start_server(session)
        build_dir = self.world.alpha / "build" / "Debug"
        self.assertTrue(build_dir.is_dir())
        response = handle.post("/api/jobs", {
            "kind": "clean", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(response.status, 202, response.text())
        self._wait_idle(session)
        events = self.sse_events(handle, since=0, until_type="job_done")
        done = [item for item in events if item["type"] == "job_done"][-1]["payload"]
        self.assertEqual(done["rc"], 0)
        self.assertFalse(build_dir.exists())
        self.assertTrue((self.world.alpha / "main.c").is_file())
        self.assertTrue((self.world.alpha / "team-dev.json").is_file())
        self.assertTrue((self.world.alpha / "build" / "Release").is_dir())
        self.assertEqual(runner.calls, [])

    def test_test_connection_command_and_openocd_cfg(self) -> None:
        runner = FakeRunner(rc=0, lines=["openocd output"])
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        response = handle.post("/api/jobs", {
            "kind": "test", "product": "alpha", "preset": "palm-debug",
            "options": {
                "interface": "interface/stlink.cfg", "transport": "jtag",
                "target": "target/stm32h7x.cfg", "speed_khz": 500,
                "verify": False, "erase": True,
            },
        })
        self.assertEqual(response.status, 202, response.text())
        self._wait_idle(session)
        self.assertEqual(len(runner.calls), 1)
        argv = runner.calls[0]
        cfg = Path(argv[2])
        self.assertEqual(argv[0], str(tc.openocd.path))
        self.assertEqual(argv[1], "-f")
        self.assertEqual(argv[3:], ["-c", "init", "-c", "shutdown"])
        self.assertTrue(cfg.is_file())
        self.assertEqual(cfg.parent, self.world.cache_dir / "openocd")
        cfg_text = cfg.read_text(encoding="utf-8")
        self.assertIn("source [find interface/stlink.cfg]", cfg_text)
        self.assertIn("transport select jtag", cfg_text)
        self.assertIn("adapter speed 500", cfg_text)
        self.assertIn("source [find target/stm32h7x.cfg]", cfg_text)
        events = self.sse_events(handle, since=0, until_type="job_done")
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertTrue(any("探针连接正常" in text for text in texts))

    def test_flash_job_honors_erase_verify_and_elf(self) -> None:
        runner = FakeRunner(rc=0)
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        elf = self.world.alpha / "build" / "Debug" / "bin" / "app-alpha-s2-palm-v1.0.0.elf"
        response = handle.post("/api/jobs", {
            "kind": "flash", "product": "alpha", "preset": "palm-debug",
            "options": {"elf": str(elf), "erase": True, "verify": False},
        })
        self.assertEqual(response.status, 202, response.text())
        self._wait_idle(session)
        self.assertEqual(len(runner.calls), 2)
        erase_cmd = runner.calls[0]
        flash_cmd = runner.calls[1]
        self.assertIn("flash erase_sector 0 0 last", erase_cmd)
        self.assertEqual(erase_cmd[0], str(tc.openocd.path))
        program = flash_cmd[-1]
        self.assertIn("program {", program)
        self.assertNotIn("verify", program)
        self.assertTrue(program.endswith("reset exit"))
        events = self.sse_events(handle, since=0, until_type="job_done")
        done = [item for item in events if item["type"] == "job_done"][-1]["payload"]
        self.assertEqual(done["rc"], 0)
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertTrue(any("烧录完成" in text for text in texts))

    def test_watcher_waits_for_busy_job_then_reloads_and_broadcasts(self) -> None:
        runner = FakeRunner(rc=0, block=True)
        session = self.new_session(runner_obj=runner, watch_interval=0.05)
        use_fake_toolchain(session)
        handle = self.start_server(session)
        started = handle.post("/api/jobs", {
            "kind": "compile", "product": "alpha", "preset": "palm-debug"})
        self.assertEqual(started.status, 202)
        self.assertTrue(runner.started_event.wait(3.0))
        presets_path = self.world.alpha / "CMakePresets.json"
        doc = json.loads(presets_path.read_text(encoding="utf-8"))
        doc["configurePresets"].append({
            "name": "palm-extra", "displayName": "Palm Extra",
            "binaryDir": "${sourceDir}/build/Extra",
            "cacheVariables": {"BOTYARD_VARIANT": "palm"},
        })
        presets_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        # 前台任务运行中：watcher 不打断、不重载、不广播
        time.sleep(0.25)
        alpha = next(item for item in session.products if item.id == "alpha")
        self.assertNotIn("palm-extra", [entry.preset for entry in alpha.entries])
        self.assertFalse(any(item.get("type") == "products_changed"
                             for item in list(session.bus._buffer)))
        # 任务结束后下一周期自动重载并广播 products_changed {reason:"watcher"}
        runner.release_event.set()
        self._wait_idle(session)
        self.assertTrue(wait_until(
            lambda: any(entry.preset == "palm-extra"
                        for item in session.products if item.id == "alpha"
                        for entry in item.entries),
            timeout=3.0))
        events = self.sse_events(handle, since=0, until_type="products_changed",
                                 timeout=3.0)
        changed = [item for item in events
                   if item["type"] == "products_changed"]
        self.assertTrue(changed, events)
        self.assertEqual(changed[-1]["payload"]["reason"], "watcher")
        self.assertIn("检测到工程配置变化", changed[-1]["payload"]["message"])
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertIn("检测到工程配置变化，自动重新加载产品和构建目标…", texts)

    def test_debug_job_writes_launch_config_and_opens_vscode(self) -> None:
        runner = FakeRunner(rc=0)
        session, runner, tc = self._job_session(runner)
        handle = self.start_server(session)
        with mock.patch.object(web_session.runner, "port_open", return_value=False), \
                mock.patch.object(web_session.runner, "open_vscode",
                                  return_value=True) as opener:
            response = handle.post("/api/jobs", {
                "kind": "debug", "product": "alpha", "preset": "palm-debug"})
            self.assertEqual(response.status, 202, response.text())
            self._wait_idle(session)
            opener.assert_called_once()
        events = self.sse_events(handle, since=0, until_type="job_done")
        done = [item for item in events if item["type"] == "job_done"][-1]["payload"]
        self.assertEqual(done["rc"], 0)
        texts = [line["text"] for item in events if item["type"] == "log"
                 for line in item["payload"]["lines"]]
        self.assertTrue(any("已写入 VS Code 调试配置" in text for text in texts))
        self.assertTrue(any("已打开 VS Code" in text for text in texts))
        launch = self.world.alpha / ".vscode" / "launch.json"
        self.assertTrue(launch.is_file())
        doc = json.loads(launch.read_text(encoding="utf-8"))
        names = [item.get("name") for item in doc.get("configurations", [])]
        self.assertIn("[Botyard] palm — 烧写并调试", names)
        saved = self.state_data()
        self.assertIn("[Botyard] palm — 烧写并调试",
                      saved["vscode_debug"]["alpha"]["launches"])


if __name__ == "__main__":
    unittest.main()
