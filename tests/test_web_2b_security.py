"""Phase 2b 后端测试：端点完整性、鉴权/安全头、请求体限制与路径越界。

核对契约 §3.14 的 64 个业务端点 + heartbeat，以及新增的 STM32 选项字节读取/写入
端点全部路由且不再返回 501 占位；验证新端点的 token/Host/Origin、POST 限制与越界路径拒绝。
"""
from __future__ import annotations

import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, init_git_repo  # noqa: E402
from buildgui import web_server  # noqa: E402


# 契约 §3.14 索引（65 = 64 业务 + POST /api/heartbeat；另加选项字节读写 2 个端点）
EXPECTED_GET = {
    "/api/bootstrap", "/api/settings", "/api/env", "/api/fs/list",
    "/api/products/discover",
    "/api/vscode/context", "/api/vscode/launch-text",
    "/api/cmake/tree", "/api/cmake/read", "/api/cmake/inject", "/api/cmake/cache",
    "/api/git/branches", "/api/git/status", "/api/git/log", "/api/git/worktrees",
    "/api/options/read",
}
EXPECTED_POST = {
    "/api/selection", "/api/settings", "/api/heartbeat", "/api/shutdown",
    "/api/jobs", "/api/jobs/cancel",
    "/api/toolchain/install", "/api/toolchain/cancel", "/api/skills/sync",
    "/api/open",
    "/api/products/scan", "/api/products/add", "/api/products/edit",
    "/api/products/delete", "/api/products/reload",
    "/api/artifacts/scan", "/api/artifacts/preview", "/api/artifacts/copy",
    "/api/artifacts/cut", "/api/artifacts/paste", "/api/artifacts/export",
    "/api/artifacts/delete", "/api/artifacts/rename",
    "/api/artifacts/system-copy", "/api/artifacts/system-paste",
    "/api/git/fetch", "/api/git/switch", "/api/git/pull", "/api/git/commit",
    "/api/git/worktrees/create", "/api/git/worktrees/remove",
    "/api/git/worktrees/prune", "/api/git/worktrees/repair",
    "/api/git/worktrees/register",
    "/api/vscode/plan", "/api/vscode/apply", "/api/vscode/restore",
    "/api/vscode/cleanup", "/api/vscode/delete-variant",
    "/api/cmake/save", "/api/cmake/inject/add", "/api/cmake/inject/update",
    "/api/cmake/inject/preview", "/api/cmake/inject/generate",
    "/api/cmake/inject/remove", "/api/cmake/cache/apply",
    "/api/merge/plan", "/api/merge/merge", "/api/merge/flash",
    "/api/options/write",
}
EXPECTED_2B_GET = {
    "/api/vscode/context", "/api/vscode/launch-text",
    "/api/cmake/tree", "/api/cmake/read", "/api/cmake/inject", "/api/cmake/cache",
    "/api/git/branches", "/api/git/status", "/api/git/log", "/api/git/worktrees",
}
EXPECTED_2B_POST = {
    path for path in EXPECTED_POST
    if path.startswith(("/api/artifacts/", "/api/git/", "/api/vscode/",
                        "/api/cmake/", "/api/merge/"))
}


class Phase2bSecurityTests(WebTestCase):
    def test_contract_endpoint_table_and_no_placeholders(self):
        # 路由表精确覆盖契约 §3.14（64 业务 + heartbeat = 65）加选项字节 2 个端点；
        # SSE 为 GET 额外 1 条，故 API_GET + API_POST + SSE = 67。
        self.assertEqual(set(web_server.API_GET), EXPECTED_GET)
        self.assertEqual(set(web_server.API_POST), EXPECTED_POST)
        self.assertEqual(web_server.API_SSE_PATH, "/api/events")
        self.assertEqual(len(web_server.API_GET) + len(web_server.API_POST) + 1, 67)
        self.assertFalse(hasattr(web_server, "PHASE_2B_METHODS"))
        self.assertEqual(set(web_server.API_GET) & EXPECTED_2B_GET, EXPECTED_2B_GET)
        for path in EXPECTED_2B_POST:
            self.assertIn(path, web_server.API_POST)

        handle = self.start_server()
        # 2b GET 路由全部已挂接（不再 404/405/501；业务错误码才是期望的）
        for path in sorted(EXPECTED_2B_GET):
            query = "?product=alpha"
            if path == "/api/cmake/cache":
                query += "&preset=palm-debug"
            elif path == "/api/cmake/read":
                query += "&path=CMakeLists.txt"
            resp = handle.get(path + query)
            self.assertNotIn(resp.status, (405, 501), path)
            if not resp.json().get("ok"):
                code = resp.json()["error"]["code"]
                self.assertNotIn(code, ("not_found", "method_not_allowed",
                                        "not_implemented"), path)
        # 2b POST 路由：空对象请求应到达业务校验（400/200），不得 404/405/501
        for path in sorted(EXPECTED_2B_POST):
            resp = handle.post(path, {})
            self.assertNotIn(resp.status, (404, 405, 501), path)
            data = resp.json()
            if not data.get("ok"):
                self.assertNotIn(data["error"]["code"],
                                 ("not_found", "method_not_allowed",
                                  "not_implemented"), path)

        # 方法错 → 405（带 allowed），未知路径 → 404
        for method, path, expected_allowed_has in (
                ("GET", "/api/vscode/plan", "POST"),
                ("POST", "/api/vscode/context", "GET"),
                ("GET", "/api/cmake/save", "POST"),
                ("POST", "/api/git/status", "GET"),
                ("GET", "/api/merge/plan", "POST"),
                ("DELETE", "/api/cmake/save", "POST"),
                ("PUT", "/api/merge/flash", "POST"),
                ("OPTIONS", "/api/git/status", "GET"),
        ):
            resp = handle.request(method, path, token=method not in ("OPTIONS",),
                                  body={} if method == "POST" else None)
            self.assertEqual(resp.status, 405, f"{method} {path}")
            error = resp.json()["error"]
            self.assertEqual(error["code"], "method_not_allowed")
            if expected_allowed_has:
                self.assertIn(expected_allowed_has, error["details"]["allowed"])
        for path in ("/api/git/reset", "/api/git/stash", "/api/git/checkout",
                     "/api/git/clean", "/api/merge/nope",
                     "/api/cmake/inject/delete", "/api/vscode/nope"):
            resp = handle.get(path)
            self.assertEqual(resp.status, 404, path)
            self.assertEqual(resp.json()["error"]["code"], "not_found")

    def test_new_endpoints_auth_host_origin_and_headers(self):
        handle = self.start_server()
        token = handle.token
        probes = [
            ("GET", "/api/cmake/tree?product=alpha", None),
            ("GET", "/api/git/status?product=alpha", None),
            ("POST", "/api/vscode/plan", {"product": "alpha"}),
            ("POST", "/api/artifacts/scan", {}),
            ("POST", "/api/merge/plan", {"product": "alpha", "preset": "palm-debug"}),
        ]
        for method, path, body in probes:
            missing = handle.request(method, path, token=False, body=body)
            self.assertEqual(missing.status, 401, f"{method} {path}")
            self.assertEqual(missing.json()["error"]["code"], "token_missing")
            wrong = handle.request(method, path, token="wrong", body=body)
            self.assertEqual(wrong.status, 401, f"{method} {path}")
            self.assertEqual(wrong.json()["error"]["code"], "token_invalid")
            # 错误响应不回显 token（含错误 token）
            self.assertNotIn(token, wrong.text())
            bad_host = handle.request(method, path, body=body,
                                      headers={"Host": "evil.example"})
            self.assertEqual(bad_host.status, 403, f"{method} {path}")
            self.assertEqual(bad_host.json()["error"]["code"], "forbidden_host")
            bad_origin = handle.request(method, path, body=body,
                                        headers={"Origin": "http://evil.example"})
            self.assertEqual(bad_origin.status, 403, f"{method} {path}")
            self.assertEqual(bad_origin.json()["error"]["code"], "forbidden_origin")
            bad_fetch = handle.request(method, path, body=body,
                                       headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(bad_fetch.status, 403, f"{method} {path}")
            self.assertEqual(bad_fetch.json()["error"]["code"], "forbidden_origin")
        # 正确 token/Host/Origin：成功响应同样带安全头且无 CORS
        ok = handle.get("/api/cmake/inject?product=alpha",
                        headers={"Origin": f"http://127.0.0.1:{handle.port}",
                                 "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(ok.status, 200)
        self.assertNotIn("access-control-allow-origin", ok.headers)
        self.assertEqual(ok.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(ok.headers.get("x-frame-options"), "DENY")
        self.assertEqual(ok.headers.get("referrer-policy"), "no-referrer")
        self.assertEqual(ok.headers.get("cross-origin-resource-policy"),
                         "same-origin")

    def test_post_body_limits_on_new_endpoints(self):
        handle = self.start_server()
        port = handle.port
        token = handle.token
        base_headers = (f"Host: 127.0.0.1:{port}\r\n"
                        f"X-Botyard-Token: {token}\r\n"
                        "Content-Type: application/json\r\n")
        # >1MB → 413（不读体）
        path = "/api/vscode/plan"
        raw = handle.raw((
            f"POST {path} HTTP/1.1\r\n" + base_headers +
            f"Content-Length: {1024 * 1024 + 1}\r\n\r\n").encode("ascii"))
        self.assertIn(b"413", raw.split(b"\r\n", 1)[0])
        self.assertIn(b"payload_too_large", raw)
        # 缺 Content-Length → 411 / chunked → 411
        raw = handle.raw((
            f"POST {path} HTTP/1.1\r\n" + base_headers + "\r\n").encode("ascii"))
        self.assertIn(b"411", raw.split(b"\r\n", 1)[0])
        self.assertIn(b"length_required", raw)
        raw = handle.raw((
            f"POST {path} HTTP/1.1\r\n" + base_headers +
            "Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n").encode("ascii"))
        self.assertIn(b"411", raw.split(b"\r\n", 1)[0])
        # 非 JSON Content-Type → 415；坏 JSON/非对象/坏 UTF-8 → 400
        for endpoint in ("/api/vscode/plan", "/api/cmake/save",
                         "/api/artifacts/preview", "/api/merge/plan"):
            wrong_ct = handle.request("POST", endpoint, body={},
                                      content_type="text/plain")
            self.assertEqual(wrong_ct.status, 415, endpoint)
            self.assertEqual(wrong_ct.json()["error"]["code"],
                             "unsupported_media_type")
            bad_json = handle.request("POST", endpoint, raw_body=b"{bad",
                                      content_type="application/json")
            self.assertEqual(bad_json.status, 400, endpoint)
            self.assertEqual(bad_json.json()["error"]["code"], "invalid_json")
            non_obj = handle.request("POST", endpoint, raw_body=b"[1,2]",
                                     content_type="application/json")
            self.assertEqual(non_obj.status, 400, endpoint)
            bad_utf8 = handle.request("POST", endpoint, raw_body=b"\xff\xfe",
                                      content_type="application/json")
            self.assertEqual(bad_utf8.status, 400, endpoint)
            self.assertEqual(bad_utf8.json()["error"]["code"], "invalid_json")

    def test_path_traversal_rejected_on_new_endpoints(self):
        init_git_repo(self.world.alpha, files={"README.md": "hi\n"})
        handle = self.start_server()
        alpha = self.world.alpha
        beta = self.world.beta
        outside = str(self.root.parent.parent.parent / "web_main.py")

        # CMake 编辑端点：产品根外一律 403 path_not_allowed（含 .. 相对穿越）
        for path in (str(beta), str(beta / "CMakeLists.txt"),
                     str(alpha / ".." / "beta" / "CMakeLists.txt"),
                     "..\\beta\\CMakeLists.txt", "../../etc/passwd"):
            tree = handle.get("/api/cmake/tree?product=alpha&path=" + path)
            self.assertEqual(tree.status, 403, path)
            self.assertEqual(tree.json()["error"]["code"], "path_not_allowed")
            read = handle.get("/api/cmake/read?product=alpha&path=" + path)
            self.assertEqual(read.status, 403, path)
            self.assertEqual(read.json()["error"]["code"], "path_not_allowed")
        save = handle.post("/api/cmake/save", {
            "product": "alpha", "path": str(beta / "CMakeLists.txt"),
            "text": "x", "base_meta": {"mtime": 1, "size": 1}})
        self.assertEqual(save.status, 403)
        self.assertEqual(save.json()["error"]["code"], "path_not_allowed")
        # 含 NUL 的路径直接 400
        self.assertEqual(handle.post("/api/cmake/save", {
            "product": "alpha", "path": "CMakeLists.txt\x00x", "text": "x",
            "base_meta": {"mtime": 1, "size": 1}}).status, 400)

        # 产物端点：允许根之外一律 403 path_not_allowed
        for endpoint, body in (
                ("/api/artifacts/preview", {"path": outside}),
                ("/api/artifacts/copy", {"paths": [outside]}),
                ("/api/artifacts/delete", {"paths": [outside]}),
                ("/api/artifacts/system-copy", {"paths": [outside]}),
                ("/api/artifacts/rename", {"path": outside, "new_name": "x.bin"}),
        ):
            resp = handle.post(endpoint, body)
            self.assertEqual(resp.status, 403, endpoint)
            self.assertEqual(resp.json()["error"]["code"], "path_not_allowed",
                             endpoint)
        # 路径含 NUL 400
        self.assertEqual(handle.post("/api/artifacts/preview",
                                     {"path": str(alpha / "a.bin\x00")}).status, 400)
        # Git commit 文件路径不允许绝对路径/.. 穿越（未到 git 命令即拒绝）
        bad_files = handle.post("/api/git/commit", {
            "product": "alpha", "files": ["../outside.txt"], "message": "m"})
        self.assertEqual(bad_files.status, 400)
        self.assertEqual(bad_files.json()["error"]["code"], "validation_error")
