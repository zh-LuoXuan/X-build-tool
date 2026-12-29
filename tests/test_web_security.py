"""G1 鉴权与安全（8 项）+ G2 静态资源与路径穿越（4+ 项）。"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, wait_until  # noqa: E402
import web_main  # noqa: E402
from buildgui import web_session  # noqa: E402


class SecurityTests(WebTestCase):
    def test_missing_token_all_api_returns_401(self) -> None:
        handle = self.start_server()
        for path in ("/api/bootstrap", "/api/settings", "/api/env",
                     "/api/fs/list", "/api/products/discover",
                     "/api/products/reload"):
            response = handle.request("GET", path, token=False)
            self.assertEqual(response.status, 401, path)
            data = response.json()
            self.assertFalse(data["ok"])
            self.assertEqual(data["error"]["code"], "token_missing", path)
        for path in ("/api/heartbeat", "/api/jobs", "/api/shutdown",
                     "/api/settings"):
            response = handle.request("POST", path, token=False, body={})
            self.assertEqual(response.status, 401, path)
            self.assertEqual(response.json()["error"]["code"], "token_missing")
        events = handle.request("GET", "/api/events", token=False)
        self.assertEqual(events.status, 401)
        self.assertEqual(events.json()["error"]["code"], "token_missing")

    def test_wrong_token_header_and_sse_query_returns_401_invalid(self) -> None:
        handle = self.start_server()
        response = handle.request("GET", "/api/bootstrap", token="wrong-token")
        self.assertEqual(response.status, 401)
        self.assertEqual(response.json()["error"]["code"], "token_invalid")
        stream = handle.open_sse(token="wrong-token")
        try:
            self.assertEqual(stream.status, 401)
        finally:
            stream.close()
        # 非 SSE 端点不接受 query token；值错误报 token_invalid，值正确按缺失 401
        wrong_query = handle.request(
            "GET", "/api/bootstrap?token=wrong", token=False)
        self.assertEqual(wrong_query.status, 401)
        self.assertEqual(wrong_query.json()["error"]["code"], "token_invalid")
        right_query = handle.request(
            "GET", f"/api/bootstrap?token={handle.token}", token=False)
        self.assertEqual(right_query.status, 401)
        self.assertEqual(right_query.json()["error"]["code"], "token_missing")

    def test_correct_token_header_and_sse_query(self) -> None:
        handle = self.start_server()
        response = handle.get("/api/bootstrap")
        self.assertEqual(response.status, 200)
        self.assertTrue(response.json()["ok"])
        stream = handle.open_sse()
        try:
            self.assertEqual(stream.status, 200)
            self.assertTrue(stream.header("Content-Type").startswith(
                "text/event-stream; charset=utf-8"))
            self.assertIn("no-cache", stream.header("Cache-Control"))
        finally:
            stream.close()

    def test_forged_host_rejected(self) -> None:
        handle = self.start_server()
        port = handle.port
        for value in ("evil.com", f"127.0.0.1.evil:{port}",
                      f"127.0.0.1:{port + 1}", f"[::1]:{port}",
                      f"localhost:{port}", "127.0.0.1"):
            response = handle.get("/api/bootstrap", headers={"Host": value})
            self.assertEqual(response.status, 403, value)
            self.assertEqual(response.json()["error"]["code"], "forbidden_host",
                             value)
        # 无 Host 的 HTTP/1.0 请求也拒绝
        raw = handle.raw(
            b"GET /api/bootstrap HTTP/1.0\r\nX-Botyard-Token: " +
            handle.token.encode("ascii") + b"\r\n\r\n")
        self.assertIn(b"403", raw.split(b"\r\n", 1)[0])

    def test_cross_origin_rejected(self) -> None:
        handle = self.start_server()
        port = handle.port
        for origin in ("http://evil.example", f"http://localhost:{port}",
                       "null", f"https://127.0.0.1:{port}"):
            response = handle.get("/api/bootstrap", headers={"Origin": origin})
            self.assertEqual(response.status, 403, origin)
            self.assertEqual(response.json()["error"]["code"],
                             "forbidden_origin", origin)
        same = handle.get(
            "/api/bootstrap", headers={"Origin": f"http://127.0.0.1:{port}"})
        self.assertEqual(same.status, 200)
        # 非浏览器客户端不带 Origin 允许
        self.assertEqual(handle.get("/api/bootstrap").status, 200)

    def test_sec_fetch_site_options_and_no_cors_headers(self) -> None:
        handle = self.start_server()
        for value in ("cross-site", "same-site"):
            response = handle.get("/api/bootstrap",
                                  headers={"Sec-Fetch-Site": value})
            self.assertEqual(response.status, 403, value)
            self.assertEqual(response.json()["error"]["code"], "forbidden_origin")
        for value in ("same-origin", "none"):
            response = handle.get("/api/bootstrap",
                                  headers={"Sec-Fetch-Site": value})
            self.assertEqual(response.status, 200, value)
        # OPTIONS 预检直接拒绝，不输出 CORS 头
        options = handle.request("OPTIONS", "/api/bootstrap", token=False)
        self.assertEqual(options.status, 405)
        self.assertEqual(options.json()["error"]["code"], "method_not_allowed")
        self.assertNotIn("access-control-allow-origin", options.headers)
        self.assertNotIn("access-control-allow-methods", options.headers)
        # 普通响应也带统一安全头且无 CORS
        response = handle.get("/api/bootstrap")
        self.assertNotIn("access-control-allow-origin", response.headers)
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertEqual(response.headers.get("referrer-policy"), "no-referrer")
        self.assertEqual(response.headers.get("cross-origin-resource-policy"),
                         "same-origin")
        static = handle.get("/")
        self.assertNotIn("access-control-allow-origin", static.headers)
        self.assertEqual(static.headers.get("x-content-type-options"), "nosniff")

    def test_post_body_limits_content_type_and_bad_json(self) -> None:
        handle = self.start_server()
        port = handle.port
        token = handle.token
        base_headers = (
            f"Host: 127.0.0.1:{port}\r\n"
            f"X-Botyard-Token: {token}\r\n"
            "Content-Type: application/json\r\n"
        )
        # >1MB：不读取体，直接 413
        raw = handle.raw((
            "POST /api/heartbeat HTTP/1.1\r\n" + base_headers +
            f"Content-Length: {1024 * 1024 + 1}\r\n\r\n").encode("ascii"))
        self.assertIn(b"413", raw.split(b"\r\n", 1)[0])
        self.assertIn(b"payload_too_large", raw)
        # 缺 Content-Length → 411
        raw = handle.raw((
            "POST /api/heartbeat HTTP/1.1\r\n" + base_headers + "\r\n").encode("ascii"))
        self.assertIn(b"411", raw.split(b"\r\n", 1)[0])
        self.assertIn(b"length_required", raw)
        # chunked → 411
        raw = handle.raw((
            "POST /api/heartbeat HTTP/1.1\r\n" + base_headers +
            "Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n").encode("ascii"))
        self.assertIn(b"411", raw.split(b"\r\n", 1)[0])
        # 非 application/json → 415
        response = handle.request("POST", "/api/heartbeat", body={},
                                  content_type="text/plain")
        self.assertEqual(response.status, 415)
        self.assertEqual(response.json()["error"]["code"],
                         "unsupported_media_type")
        # 坏 JSON → 400
        response = handle.request("POST", "/api/heartbeat", raw_body=b"{bad",
                                  content_type="application/json")
        self.assertEqual(response.status, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_json")
        # 非对象 JSON → 400
        response = handle.request("POST", "/api/heartbeat", raw_body=b"[1,2]",
                                  content_type="application/json")
        self.assertEqual(response.status, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_json")
        # 畸形 UTF-8 → 400
        response = handle.request("POST", "/api/heartbeat", raw_body=b"\xff\xfe",
                                  content_type="application/json")
        self.assertEqual(response.status, 400)
        self.assertEqual(response.json()["error"]["code"], "invalid_json")
        # 正常带 charset 的 Content-Type 允许
        response = handle.request("POST", "/api/heartbeat", body={},
                                  content_type="application/json; charset=utf-8")
        self.assertEqual(response.status, 200)

    def test_open_whitelist_and_no_shell_audit(self) -> None:
        handle = self.start_server()
        with mock.patch.object(web_session.subprocess, "Popen") as popen:
            bad = handle.post("/api/open", {"target": "command",
                                            "path": "calc.exe"})
            self.assertEqual(bad.status, 400)
            self.assertEqual(bad.json()["error"]["code"], "invalid_field")
            outside = handle.post("/api/open", {
                "target": "folder", "path": str(Path.home())})
            self.assertEqual(outside.status, 403)
            self.assertEqual(outside.json()["error"]["code"], "path_not_allowed")
            arg_bad = handle.post("/api/open", {
                "target": "editor",
                "path": str(self.world.alpha / "main.c"), "line": -1})
            self.assertEqual(arg_bad.status, 400)
            self.assertFalse(popen.called)
        # 源码审计：新模块不含 shell=True / os.system
        for name in ("web_main.py", "buildgui/web_server.py",
                     "buildgui/web_session.py", "buildgui/controller.py",
                     "buildgui/env_probe.py"):
            source = (TOOL_DIR / name).read_text(encoding="utf-8")
            self.assertNotIn("shell=True", source, name)
            self.assertNotIn("os.system", source, name)

    # ------------------------------------------------------------ G2 静态资源

    def test_static_resources_and_mime_without_token(self) -> None:
        handle = self.start_server()
        index = handle.get("/", token=False)
        self.assertEqual(index.status, 200)
        self.assertTrue(index.headers.get("content-type", "").startswith(
            "text/html"))
        self.assertIn("botyard gui", index.text())
        mimes = {
            "/styles/theme.css": "text/css",
            "/js/app.js": "text/javascript",
            "/assets/icon.svg": "image/svg+xml",
            "/assets/data.json": "application/json",
        }
        for path, mime in mimes.items():
            response = handle.get(path, token=False)
            self.assertEqual(response.status, 200, path)
            self.assertTrue(response.headers.get("content-type", "").startswith(mime),
                            path)
        # 不提供目录列表/备份目录
        for path in ("/js/", "/styles", "/backups/old.css"):
            response = handle.get(path, token=False)
            self.assertIn(response.status, (403, 404), path)

    def test_static_traversal_blocked(self) -> None:
        handle = self.start_server()
        attempts = [
            "/../products.json",
            "/..%2fproducts.json",
            "/%2e%2e%2fproducts.json",
            "/%252e%252e%252fproducts.json",
            "/js/../../products.json",
            "/styles%5ctheme.css",
            "/C:%5CWindows%5Cwin.ini",
            "//products.json",
            "/%00index.html",
        ]
        before = self.world.registry_path.read_bytes()
        for path in attempts:
            response = handle.get(path, token=False)
            self.assertIn(response.status, (403, 404), path)
            self.assertNotIn(b"schemaVersion", response.raw, path)
            self.assertNotIn(b"products", response.raw.lower(), path)
        self.assertEqual(self.world.registry_path.read_bytes(), before)
        # 符号链接指向 webui 外：能创建才测（Windows 无权限自动跳过该子项）
        try:
            link = self.world.webui_dir / "escape.txt"
            os.symlink(self.world.registry_path, link)
        except (OSError, NotImplementedError):
            return
        response = handle.get("/escape.txt", token=False)
        self.assertIn(response.status, (403, 404))
        self.assertNotIn(b"schemaVersion", response.raw)

    def test_static_non_whitelist_extensions_and_missing(self) -> None:
        handle = self.start_server()
        for path in ("/secret.bak", "/source.map", "/notes.md",
                     "/missing.html", "/js/views/missing.js",
                     "/web_main.py", "/products.json"):
            response = handle.get(path, token=False)
            self.assertEqual(response.status, 404, path)
            self.assertEqual(response.json()["error"]["code"], "not_found")

    def test_static_dev_no_store_and_dev_watcher_reload(self) -> None:
        handle = self.start_server()
        default = handle.get("/", token=False)
        self.assertEqual(default.headers.get("cache-control"), "no-cache")
        dev_session = self.new_session(dev=True, dev_watch_interval=0.05,
                                       dev_debounce=0.05)
        dev_handle = self.start_server(dev_session, dev=True)
        response = dev_handle.get("/", token=False)
        self.assertEqual(response.status, 200)
        self.assertIn("no-store", response.headers.get("cache-control", ""))
        self.assertEqual(response.headers.get("pragma"), "no-cache")
        api = dev_handle.get("/api/bootstrap")
        self.assertIn("no-store", api.headers.get("cache-control", ""))
        # --dev 监听 webui/ mtime 并推 reload {reason:"dev"}
        stream = dev_handle.open_sse({"since": 0})
        try:
            self.assertEqual(stream.status, 200)
            time.sleep(0.15)
            (self.world.webui_dir / "styles" / "theme.css").write_text(
                "body { color: #222; }", encoding="utf-8")
            events = stream.collect_until("reload", timeout=3.0)
            reloads = [item for item in events if item.get("type") == "reload"]
            self.assertTrue(reloads, events)
            payload = reloads[-1]["payload"]
            self.assertEqual(payload["reason"], "dev")
            self.assertTrue(any("theme.css" in path.replace("\\", "/")
                                for path in payload["files"]))
        finally:
            stream.close()
        # frozen 下 --dev 只警告不监听外部 webui（冻结决定 #9）
        with mock.patch.object(web_main, "frozen", return_value=True):
            dev, warning = web_main.resolve_dev(mock.Mock(dev=True))
            self.assertTrue(dev)
            self.assertIn("frozen", warning)
        with mock.patch.object(web_main, "frozen", return_value=False):
            self.set_env("BOTYARD_WEB_DEV", "1")
            dev, warning = web_main.resolve_dev(mock.Mock(dev=False))
            self.assertTrue(dev)
            self.assertIsNone(warning)


if __name__ == "__main__":
    unittest.main()
