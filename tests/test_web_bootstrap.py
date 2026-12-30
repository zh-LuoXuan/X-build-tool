"""G3 进程/CLI/退出/heartbeat/--smoke（6+ 项）。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import (TOOL_DIR as FIXTURE_TOOL_DIR, WebTestCase,  # noqa: E402
                         make_fake_toolchain, wait_until)
import web_main  # noqa: E402
from buildgui import web_session  # noqa: E402


class BootstrapCliTests(WebTestCase):
    def test_web_smoke_exit_zero_and_read_only(self) -> None:
        before_registry = self.world.registry_path.read_bytes()
        before_state = self.world.state_path.read_bytes()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = web_main.web_smoke(self.world.registry_path, mock.Mock())
        self.assertEqual(code, 0, out.getvalue())
        text = out.getvalue()
        for index in range(1, 9):
            self.assertIn(f"[{index}/8]", text)
        self.assertIn("8/8", text)
        self.assertEqual(self.world.registry_path.read_bytes(), before_registry)
        self.assertEqual(self.world.state_path.read_bytes(), before_state)
        self.assertFalse((self.world.cache_dir / "backups").exists())
        # 失败项：临时替换成没有 index.html 的 webui 根 → 返回 1 并打印失败项
        empty_webui = self.root / "empty-webui"
        empty_webui.mkdir()
        out = io.StringIO()
        with mock.patch.object(web_main, "default_webui_root",
                               return_value=empty_webui), \
                contextlib.redirect_stdout(out):
            code = web_main.web_smoke(self.world.registry_path, mock.Mock())
        self.assertEqual(code, 1)
        self.assertIn("失败", out.getvalue())

    def test_web_smoke_argument_conflict_and_missing_registry(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = web_main.main(["--web-smoke", "--env",
                                  "--registry", str(self.world.registry_path)])
        self.assertEqual(code, 2)
        self.assertIn("冲突", err.getvalue())
        missing = self.world.root / "nope.json"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = web_main.main(["--web-smoke", "--registry", str(missing)])
        self.assertEqual(code, 2)
        self.assertIn("products.json", err.getvalue())

    def test_env_and_list_cli_output_and_exit_codes(self) -> None:
        # --list：0，输出产品与目标
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = web_main.main(["--list", "--registry",
                                  str(self.world.registry_path)])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("alpha", text)
        self.assertIn("palm-debug", text)
        self.assertIn("beta", text)

        # --env：工具链缺失 → 1，输出与旧版命令行保持一致
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = web_main.main(["--env", "--registry",
                                  str(self.world.registry_path)])
        self.assertEqual(code, 1)
        text = out.getvalue()
        self.assertIn("工具链根目录", text)
        self.assertIn("进程完整性", text)
        self.assertIn("工具链锁表", text)
        self.assertIn("cmake", text)

        # --env：工具链就绪 → 0
        fake = make_fake_toolchain(self.root / "fake-tc", ok=True)
        out = io.StringIO()
        with mock.patch.object(web_main, "resolve", return_value=fake), \
                contextlib.redirect_stdout(out):
            code = web_main.main(["--env", "--registry",
                                  str(self.world.registry_path)])
        self.assertEqual(code, 0)
        self.assertIn("OK", out.getvalue())

        # 缺失 products.json → 2
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = web_main.main(["--env", "--registry",
                                  str(self.world.root / "missing.json")])
        self.assertEqual(code, 2)

        # 不存在的产品 → 1
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = web_main.main(["--env", "-p", "nope", "--registry",
                                  str(self.world.registry_path)])
        self.assertEqual(code, 1)
        self.assertIn("nope", err.getvalue())

    def test_port_occupied_returns_2_and_no_browser(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            before = self.world.state_path.read_bytes()
            err = io.StringIO()
            with mock.patch.object(web_main, "launch_browser") as launcher, \
                    contextlib.redirect_stderr(err):
                code = web_main.main(["--registry", str(self.world.registry_path),
                                      "--no-open", "--port", str(port)])
            self.assertEqual(code, 2)
            self.assertIn(str(port), err.getvalue())
            launcher.assert_not_called()
            # 绑定失败不应写状态文件
            self.assertEqual(self.world.state_path.read_bytes(), before)
        finally:
            sock.close()
        # --no-open 时 launch_browser 本身也不会启动任何程序
        with mock.patch.object(web_main.subprocess, "Popen") as popen:
            self.assertIsNone(web_main.launch_browser("http://127.0.0.1:1/",
                                                       no_open=True))
            self.assertFalse(popen.called)

    def test_no_open_subprocess_serves_heartbeat_and_shutdown(self) -> None:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        before_registry = self.world.registry_path.read_bytes()
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "web_main.py",
             "--registry", str(self.world.registry_path),
             "--no-open", "--port", "0"],
            cwd=str(TOOL_DIR), env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            line = proc.stdout.readline()
            match = re.search(r"http://127\.0\.0\.1:(\d+)/\?token=([A-Za-z0-9_\-]+)",
                              line)
            self.assertIsNotNone(match, f"未解析到 URL：{line!r} stderr={proc.stderr.read() if proc.poll() is not None else ''}")
            port = int(match.group(1))
            token = match.group(2)
            out = self._http(port, "GET", "/api/bootstrap",
                             headers={"X-Botyard-Token": token})
            self.assertEqual(out[0], 200)
            self.assertTrue(json.loads(out[2])["ok"])
            beat = self._http(port, "POST", "/api/heartbeat",
                              headers={"X-Botyard-Token": token}, body=b"{}",
                              content_type="application/json")
            self.assertEqual(beat[0], 200)
            self.assertEqual(json.loads(beat[2]), {"ok": True})
            down = self._http(port, "POST", "/api/shutdown",
                              headers={"X-Botyard-Token": token}, body=b"{}",
                              content_type="application/json")
            self.assertEqual(down[0], 200)
            self.assertTrue(json.loads(down[2])["shutting_down"])
            self.assertEqual(proc.wait(timeout=10), 0)
            self.assertEqual(self.world.registry_path.read_bytes(), before_registry)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    @staticmethod
    def _http(port: int, method: str, path: str, *,
              headers: dict | None = None, body: bytes | None = None,
              content_type: str | None = None):
        from http.client import HTTPConnection
        hdrs = dict(headers or {})
        if content_type:
            hdrs["Content-Type"] = content_type
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def test_smoke_compat_mode_calls_ops_smoke(self) -> None:
        captured = {}

        def fake_smoke(product, entry, emit):
            captured["product"] = product.id
            captured["preset"] = entry.preset
            emit("fake smoke ok", "out")
            return 0

        out = io.StringIO()
        with mock.patch.object(web_main.ops, "smoke", side_effect=fake_smoke), \
                contextlib.redirect_stdout(out):
            code = web_main.main(["--smoke", "--registry",
                                  str(self.world.registry_path),
                                  "-p", "alpha", "-t", "palm-debug"])
        self.assertEqual(code, 0)
        self.assertEqual(captured, {"product": "alpha", "preset": "palm-debug"})
        self.assertIn("fake smoke ok", out.getvalue())
        with mock.patch.object(web_main.ops, "smoke", return_value=4), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(web_main.main(["--smoke", "--registry",
                                            str(self.world.registry_path)]), 4)

    def test_heartbeat_exact_response_and_no_state_write(self) -> None:
        handle = self.start_server()
        before = self.world.state_path.read_bytes()
        response = handle.post("/api/heartbeat", {})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertTrue(handle.session.heartbeat_seen)
        self.assertIsNotNone(handle.session.last_heartbeat)
        self.assertEqual(self.world.state_path.read_bytes(), before)
        # 缺 token 已由安全测试覆盖；这里确认 heartbeat 不占任务锁
        self.assertFalse(handle.session.busy)

    def test_idle_exit_after_first_heartbeat_without_sse(self) -> None:
        session = self.new_session(no_open=False, dev=False, smoke=False,
                                   idle_seconds=0.2)
        self.assertTrue(session.idle_exit_allowed)
        handle = self.start_server(session)
        # 还没收到首个心跳：不退出
        time.sleep(0.3)
        self.assertFalse(session.closing)
        self.assertEqual(handle.post("/api/heartbeat", {}).status, 200)
        self.assertTrue(wait_until(lambda: session.closing, timeout=3.0))
        self.assertTrue(wait_until(lambda: session._shutdown_done, timeout=3.0))

    def test_idle_exit_suppressed_by_active_sse_and_env_zero(self) -> None:
        session = self.new_session(no_open=False, dev=False, smoke=False,
                                   idle_seconds=0.25)
        handle = self.start_server(session, sse_heartbeat=0.05)
        stream = handle.open_sse()
        try:
            self.assertEqual(stream.status, 200)
            self.assertTrue(wait_until(
                lambda: session.bus.subscriber_count == 1, timeout=2.0))
            handle.post("/api/heartbeat", {})
            time.sleep(0.5)
            self.assertFalse(session.closing, "有活跃 SSE 连接时不应空闲退出")
        finally:
            stream.close()
        self.assertTrue(wait_until(lambda: session.closing, timeout=3.0))
        # BOTYARD_WEB_IDLE_EXIT=0 关闭自动退出；非法值回退 120
        self.set_env("BOTYARD_WEB_IDLE_EXIT", "0")
        disabled = self.new_session(no_open=False, dev=False, smoke=False)
        self.assertEqual(disabled.idle_seconds, 0.0)
        self.assertFalse(disabled.idle_exit_allowed)
        self.set_env("BOTYARD_WEB_IDLE_EXIT", "not-a-number")
        fallback = self.new_session(no_open=False, dev=False, smoke=False)
        self.assertEqual(fallback.idle_seconds, 120.0)

    def test_idle_exit_grace_after_sse_disconnect_not_immediate(self) -> None:
        # 休眠唤醒/网络抖动场景：心跳可能已经过期、SSE 也刚断开；服务应重新等待
        # 一个完整的 idle_seconds 给页面重连/补心跳，不能刚断开 SSE 就立刻退出服务。
        session = self.new_session(no_open=False, dev=False, smoke=False,
                                   idle_seconds=0.6)
        handle = self.start_server(session, sse_heartbeat=0.05)
        stream = handle.open_sse()
        try:
            self.assertTrue(wait_until(
                lambda: session.bus.subscriber_count == 1, timeout=2.0))
            handle.post("/api/heartbeat", {})
            time.sleep(0.7)  # 心跳已超过 idle_seconds，但 SSE 仍在，不退出
            self.assertFalse(session.closing)
        finally:
            stream.close()
        time.sleep(0.2)  # 断开 SSE 后才过 0.2s（小于 0.6s 宽限），不应立即退出
        self.assertFalse(session.closing,
                         "SSE 刚断开时应留出重连宽限，不应立即空闲退出")
        self.assertTrue(wait_until(lambda: session.closing, timeout=3.0))

    def test_shutdown_endpoint_closes_port_saves_state_and_threads(self) -> None:
        session = self.new_session(watch_interval=0.05)
        # watcher 在 start_server 内 session.start() 后启动
        handle = self.start_server(session, sse_heartbeat=0.05)
        self.assertTrue(wait_until(
            lambda: session._watcher_thread is not None
            and session._watcher_thread.is_alive(), timeout=2.0))
        before_products = self.world.registry_path.read_bytes()
        original_state = json.loads(self.world.state_path.read_text(encoding="utf-8"))
        response = handle.post("/api/shutdown", {})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json(), {"ok": True, "shutting_down": True})
        self.assertTrue(handle.server.wait_stopped(5.0))
        self.assertTrue(session.shutdown_finished.wait(5.0))
        self.assertTrue(session.closing)
        self.assertFalse(session._watcher_thread.is_alive())
        self.assertEqual(self.world.registry_path.read_bytes(), before_products)
        # 端口已关闭
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", handle.port), timeout=0.5)
        saved = json.loads(self.world.state_path.read_text(encoding="utf-8"))
        self.assertIn("web_ui", saved)
        for key, value in original_state.items():
            self.assertEqual(saved.get(key), value, key)
        self.assertEqual(saved.get("geometry"), original_state.get("geometry"))
        backups = list((self.world.cache_dir / "backups").glob("state-*.json"))
        self.assertEqual(len(backups), 1)
        backup_data = json.loads(backups[0].read_text(encoding="utf-8"))
        self.assertNotIn("web_ui", backup_data)
        self.assertEqual(backup_data.get("product"), "alpha")


if __name__ == "__main__":
    unittest.main()
