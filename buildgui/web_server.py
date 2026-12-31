"""本地 HTTP + SSE 服务（仅 127.0.0.1）：安全层、静态资源、/api 路由分发。

契约要点（phase1-bridge-contract.md v1.0）：
- 只绑定 127.0.0.1；Host 严格等于 127.0.0.1:<实际端口>；Origin 同源；
  Sec-Fetch-Site 只允许 same-origin / none；无 CORS；不处理 OPTIONS；
- /api/* 强制 token（X-Botyard-Token，或仅 /api/events 的 ?token=），
  hmac.compare_digest 比较；静态 webui/ 白名单文件不要求 token；
- 静态资源路径穿越/符号链接越界防护 + MIME 白名单 + 无目录列表；
- POST 仅 application/json、Content-Length 必需、1MB 上限；
- 所有 JSON ensure_ascii=False；错误统一 {ok:false,error:{code,message,details}} 信封；
- 2a 与 2b 原有 64 个业务端点 + heartbeat，以及 STM32 选项字节读取/写入 2 个端点
  （共 66 个业务端点 + heartbeat，未定义路径 404，方法错 405）。
"""
from __future__ import annotations

import hmac
import json
import queue
import select
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .controller import WebError
from .env_probe import frozen
from .web_session import (WEB_VERSION, encode_sse_comment, encode_sse_event)

MAX_BODY = 1024 * 1024

# 静态资源扩展名 → MIME 白名单（契约 2.6；.map/.bak/.tmp/.py 等一律不提供）
STATIC_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

# 路由表（契约 §3.14 的 64 个业务端点 + heartbeat；另加 STM32 选项字节 2 个端点）
API_GET = {
    # 2a
    "/api/bootstrap": "bootstrap",
    "/api/settings": "get_settings",
    "/api/env": "get_env",
    "/api/fs/list": "fs_list",
    "/api/products/discover": "products_discover",
    # 2b: VS Code
    "/api/vscode/context": "vscode_context",
    "/api/vscode/launch-text": "vscode_launch_text",
    # 2b: CMake
    "/api/cmake/tree": "cmake_tree",
    "/api/cmake/read": "cmake_read",
    "/api/cmake/inject": "cmake_inject_get",
    "/api/cmake/cache": "cmake_cache_get",
    # 2b: Git
    "/api/git/branches": "git_branches",
    "/api/git/status": "git_status",
    "/api/git/log": "git_log",
    "/api/git/worktrees": "git_worktrees",
    # 探针：STM32 选项字节读取
    "/api/options/read": "option_read",
}
API_POST = {
    # 2a
    "/api/selection": ("set_selection", 200),
    "/api/settings": ("post_settings", 200),
    "/api/heartbeat": ("heartbeat", 200),
    "/api/shutdown": ("api_shutdown", 200),
    "/api/jobs": ("start_job", 202),
    "/api/jobs/cancel": ("cancel_job", 200),
    "/api/toolchain/install": ("start_toolchain_install", 202),
    "/api/toolchain/cancel": ("cancel_toolchain_install", 200),
    "/api/skills/sync": ("start_skills_sync", 202),
    "/api/open": ("open_target", 200),
    "/api/products/scan": ("products_scan", 200),
    "/api/products/add": ("products_add", 200),
    "/api/products/edit": ("products_edit", 200),
    "/api/products/delete": ("products_delete", 200),
    "/api/products/reload": ("products_reload", 200),
    # 2b: 产物管理（10）
    "/api/artifacts/scan": ("artifacts_scan", 200),
    "/api/artifacts/preview": ("artifacts_preview", 200),
    "/api/artifacts/copy": ("artifacts_copy", 200),
    "/api/artifacts/cut": ("artifacts_cut", 200),
    "/api/artifacts/paste": ("artifacts_paste", 200),
    "/api/artifacts/export": ("artifacts_export", 200),
    "/api/artifacts/delete": ("artifacts_delete", 200),
    "/api/artifacts/rename": ("artifacts_rename", 200),
    "/api/artifacts/system-copy": ("artifacts_system_copy", 200),
    "/api/artifacts/system-paste": ("artifacts_system_paste", 200),
    # 2b: Git（9）
    "/api/git/fetch": ("git_fetch", 202),
    "/api/git/switch": ("git_switch", 200),
    "/api/git/pull": ("git_pull", 202),
    "/api/git/commit": ("git_commit", 202),
    "/api/git/worktrees/create": ("git_worktree_create", 200),
    "/api/git/worktrees/remove": ("git_worktree_remove", 200),
    "/api/git/worktrees/prune": ("git_worktree_prune", 200),
    "/api/git/worktrees/repair": ("git_worktree_repair", 200),
    "/api/git/worktrees/register": ("git_worktree_register", 200),
    # 2b: VS Code（5）
    "/api/vscode/plan": ("vscode_plan", 200),
    "/api/vscode/apply": ("vscode_apply", 200),
    "/api/vscode/restore": ("vscode_restore", 200),
    "/api/vscode/cleanup": ("vscode_cleanup", 200),
    "/api/vscode/delete-variant": ("vscode_delete_variant", 200),
    # 2b: CMake（7）
    "/api/cmake/save": ("cmake_save", 200),
    "/api/cmake/inject/add": ("cmake_inject_add", 200),
    "/api/cmake/inject/update": ("cmake_inject_update", 200),
    "/api/cmake/inject/preview": ("cmake_inject_preview", 200),
    "/api/cmake/inject/generate": ("cmake_inject_generate", 200),
    "/api/cmake/inject/remove": ("cmake_inject_remove", 200),
    "/api/cmake/cache/apply": ("cmake_cache_apply", 202),
    # 2b: 合并烧录（3）
    "/api/merge/plan": ("merge_plan", 200),
    "/api/merge/merge": ("merge_merge", 200),
    "/api/merge/flash": ("merge_flash", 202),
    # 探针：STM32 选项字节写入（同步执行；内部复用前台 busy 锁）
    "/api/options/write": ("option_write", 200),
}
API_SSE_PATH = "/api/events"


def default_webui_root() -> Path:
    """静态资源根：源码为仓库 webui/；frozen 为 sys._MEIPASS/webui（Phase 3 使用）。"""
    if frozen():
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "webui"
    return Path(__file__).resolve().parent.parent / "webui"


class WebHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上 SO_REUSEADDR 可能允许重复绑定同一端口，禁用以便准确检测占用
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self, address, handler, *, session, token: str, dev: bool,
                 webui_root: Path, sse_heartbeat: float = 15.0):
        self.session = session
        self.token = token
        self.dev = bool(dev)
        self.webui_root = Path(webui_root)
        self.sse_heartbeat = float(sse_heartbeat)
        super().__init__(address, handler)

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class WebServer:
    """启动/停止 ThreadingHTTPServer 的小包装（web_main 与测试共用）。"""

    def __init__(self, session, token: str, *, dev: bool = False,
                 webui_root: Path | None = None, port: int = 0,
                 sse_heartbeat: float = 15.0):
        self.session = session
        self.token = token
        self.dev = bool(dev)
        self.webui_root = Path(webui_root) if webui_root is not None else default_webui_root()
        self.httpd = WebHTTPServer(
            ("127.0.0.1", int(port)), WebHandler,
            session=session, token=token, dev=self.dev,
            webui_root=self.webui_root, sse_heartbeat=sse_heartbeat)
        self.port = self.httpd.port
        self.thread: threading.Thread | None = None
        self.session.attach_server(self.httpd)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def url_with_token(self) -> str:
        return f"{self.base_url}/?token={self.token}"

    def start(self):
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.1},
                                       daemon=True, name="web-http-server")
        self.thread.start()
        return self.thread

    def wait_stopped(self, timeout: float = 5.0) -> bool:
        if self.thread is not None:
            self.thread.join(timeout=timeout)
            return not self.thread.is_alive()
        return True

    def close_http(self) -> None:
        try:
            self.httpd.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.httpd.server_close()
        except Exception:  # noqa: BLE001
            pass


class WebHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"BotyardBuildGui/{WEB_VERSION}"
    sys_version = ""

    # 不把访问日志打到 stdout/stderr（测试与 exe 无控制台场景都安静）
    def log_message(self, format, *args):  # noqa: A002 - 基类签名
        return

    # ------------------------------------------------------------ 方法入口

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_OPTIONS(self):
        self._handle("OPTIONS")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_TRACE(self):
        self._handle("TRACE")

    def do_CONNECT(self):
        self._handle("CONNECT")

    # ------------------------------------------------------------ 主分发

    def _handle(self, method: str) -> None:
        self._body_read = False
        try:
            split = urllib.parse.urlsplit(self.path)
            raw_path = split.path or "/"
            query = {key: values[0] for key, values in
                     urllib.parse.parse_qs(split.query, keep_blank_values=True).items()
                     if values}
            self._check_security(raw_path)
            if raw_path.startswith("/api/"):
                self._handle_api(method, raw_path, query)
            elif method == "GET":
                self._serve_static(raw_path)
            else:
                # 静态资源只允许 GET；其它方法（含 OPTIONS）一律 405
                raise WebError(405, "method_not_allowed",
                               f"方法 {method} 不允许")
        except WebError as error:
            self._send_error_envelope(error)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as error:  # noqa: BLE001 - 兜底不泄漏堆栈
            try:
                self.server.session._log_exception(error)
            except Exception:  # noqa: BLE001
                pass
            self._send_error_envelope(WebError(500, "internal_error", "服务器内部错误"))

    # ------------------------------------------------------------ 安全校验

    def _check_security(self, path: str) -> None:
        port = self.server.port
        expected_host = f"127.0.0.1:{port}"
        expected_origin = f"http://127.0.0.1:{port}"
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip() != expected_host:
            raise WebError(403, "forbidden_host",
                           "Host 校验失败：只允许 127.0.0.1 访问")
        origins = self.headers.get_all("Origin") or []
        if origins:
            if len(origins) != 1 or origins[0].strip() != expected_origin:
                raise WebError(403, "forbidden_origin", "Origin 校验失败：只允许同源请求")
        fetch_sites = self.headers.get_all("Sec-Fetch-Site") or []
        if fetch_sites:
            value = fetch_sites[0].strip().lower() if len(fetch_sites) == 1 else ""
            if value not in ("same-origin", "none"):
                raise WebError(403, "forbidden_origin",
                               "Sec-Fetch-Site 校验失败：只允许本机同源页面")

    def _check_token(self, path: str, query: dict, *, allow_query: bool) -> None:
        expected = self.server.token
        headers = self.headers.get_all("X-Botyard-Token") or []
        token: str | None = None
        if headers:
            if len(headers) != 1:
                raise WebError(401, "token_invalid", "token 不正确")
            token = headers[0].strip()
            if not token:
                token = None
        elif allow_query:
            token = query.get("token")
            if token is not None and not str(token).strip():
                token = None
        elif query.get("token") is not None:
            # 非 SSE 端点不接受 query token：若值错误报 token_invalid，否则按缺失处理
            candidate = str(query.get("token")).strip()
            if candidate and not hmac.compare_digest(
                    candidate.encode("utf-8"), expected.encode("utf-8")):
                raise WebError(401, "token_invalid", "token 不正确")
        if token is None:
            raise WebError(401, "token_missing",
                           "缺少 token；请从构建工具重新启动获取访问链接")
        if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
            raise WebError(401, "token_invalid",
                           "token 不正确；请从构建工具重新启动获取访问链接")

    # ------------------------------------------------------------ API 分发

    def _handle_api(self, method: str, path: str, query: dict) -> None:
        if method == "GET" and path == API_SSE_PATH:
            self._check_token(path, query, allow_query=True)
            if self.server.session.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            self._serve_sse(query)
            return
        if method == "POST":
            self._check_token(path, query, allow_query=False)
        elif method == "GET":
            self._check_token(path, query, allow_query=False)
        else:
            # 未定义方法（OPTIONS/PUT/DELETE/...）：契约要求直接 405（不做预检/CORS）
            self._raise_method_not_allowed(path, method)

        if method == "GET":
            handler = API_GET.get(path)
            if handler is None:
                self._raise_unknown_or_method(path, "GET")
            if self.server.session.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            result = getattr(self.server.session, handler)(query)
            self._send_json(200, result)
            return

        # POST
        if path == "/api/shutdown":
            handler_info = API_POST[path]
            self._read_json_body()
            result = getattr(self.server.session, handler_info[0])({})
            self._send_json(handler_info[1], result)
            return
        if self.server.session.closing:
            raise WebError(503, "shutting_down", "服务正在退出")
        handler_info = API_POST.get(path)
        if handler_info is None:
            self._raise_unknown_or_method(path, "POST")
        payload = self._read_json_body()
        result = getattr(self.server.session, handler_info[0])(payload)
        self._send_json(handler_info[1], result)

    def _raise_method_not_allowed(self, path: str, method: str) -> None:
        allowed: set[str] = set()
        if path in API_GET or path == API_SSE_PATH:
            allowed.add("GET")
        if path in API_POST:
            allowed.add("POST")
        details = {"allowed": sorted(allowed)} if allowed else None
        raise WebError(405, "method_not_allowed", f"方法 {method} 不允许", details)

    def _raise_unknown_or_method(self, path: str, method: str) -> None:
        allowed: set[str] = set()
        if path in API_GET or path == API_SSE_PATH:
            allowed.add("GET")
        if path in API_POST:
            allowed.add("POST")
        if not allowed:
            raise WebError(404, "not_found", f"接口不存在：{path}")
        raise WebError(405, "method_not_allowed", f"方法 {method} 不允许",
                       {"allowed": sorted(allowed)})

    def _read_json_body(self) -> dict:
        """POST 体校验：仅 application/json、Content-Length 必需、1MB 上限。"""
        transfer = self.headers.get("Transfer-Encoding")
        if transfer:
            self.close_connection = True
            raise WebError(411, "length_required",
                           "POST 请求必须提供 Content-Length（不支持 chunked）")
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            self.close_connection = True
            raise WebError(411, "length_required", "缺少合法的 Content-Length")
        raw_length = lengths[0].strip()
        if not raw_length.isdigit():
            self.close_connection = True
            raise WebError(411, "length_required", "Content-Length 不合法")
        length = int(raw_length)
        if length > MAX_BODY:
            # 契约要求超限直接 413，不读取请求体；关闭连接避免残余字节串到下一请求
            self.close_connection = True
            raise WebError(413, "payload_too_large", "请求体超过 1 MB 上限")
        ctype = self.headers.get("Content-Type", "")
        media = ctype.split(";")[0].strip().lower() if ctype else ""
        if media != "application/json":
            raise WebError(415, "unsupported_media_type",
                           "POST 请求必须使用 Content-Type: application/json")
        data = b""
        if length > 0:
            self._body_read = True
            try:
                data = self.rfile.read(length)
            except OSError as error:
                raise WebError(400, "invalid_json", f"读取请求体失败：{error}") from None
            if len(data) != length:
                raise WebError(400, "invalid_json", "请求体不完整")
        else:
            self._body_read = True
        if not data:
            return {}
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise WebError(400, "invalid_json", "请求体不是合法 UTF-8") from None
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            raise WebError(400, "invalid_json", "请求体不是合法 JSON") from None
        if not isinstance(value, dict):
            raise WebError(400, "invalid_json", "JSON 请求体必须是对象")
        return value

    # ------------------------------------------------------------ SSE

    def _serve_sse(self, query: dict) -> None:
        session = self.server.session
        raw_since = query.get("since")
        if raw_since is None:
            raw_since = self.headers.get("Last-Event-ID")
        since: int | None = None
        since_invalid = False
        if raw_since is not None and str(raw_since).strip() != "":
            try:
                value = int(str(raw_since).strip())
                if value < 0:
                    since_invalid = True
                else:
                    since = value
            except ValueError:
                since_invalid = True
        sub, replay, expired, latest = session.bus.subscribe(
            since, since_invalid=since_invalid)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            if self.server.dev:
                self.send_header("Cache-Control", "no-cache, no-transform, no-store")
                self.send_header("Pragma", "no-cache")
                self.send_header("Expires", "0")
            else:
                self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self._send_security_headers()
            self.end_headers()
            self.wfile.flush()
            try:
                self.connection.settimeout(5.0)
            except OSError:
                pass
            for event in replay:
                self.wfile.write(encode_sse_event(event))
            if expired:
                # since 过期/非法：补发缓冲全部后追加 reload 提示全量重建（seq=0）
                self.wfile.write(encode_sse_event({
                    "seq": 0, "type": "reload",
                    "payload": {"reason": "since_expired", "latest_seq": latest},
                }))
            if replay or expired:
                self.wfile.flush()
            elif not session.closing:
                # 无补发时立即发一个注释心跳，便于客户端/冒烟确认连接已建立且存活
                self.wfile.write(encode_sse_comment())
                self.wfile.flush()
            heartbeat = float(self.server.sse_heartbeat)
            last_beat = time.monotonic()
            while not session.closing:
                # 每 0.1s 检查一次队列与对端关闭，既避免 15s 心跳前无法发现断线，
                # 也保证关闭客户端后及时退订（不影响空闲退出判定）。
                try:
                    kind, data = sub.queue.get(timeout=min(0.1, heartbeat))
                except queue.Empty:
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable:
                            peek = self.connection.recv(1, socket.MSG_PEEK)
                            if peek == b"":
                                break
                    except (OSError, ValueError):
                        break
                    if time.monotonic() - last_beat >= heartbeat:
                        self.wfile.write(encode_sse_comment())
                        self.wfile.flush()
                        last_beat = time.monotonic()
                    continue
                if kind == "__close__":
                    break
                self.wfile.write(encode_sse_event(data))
                self.wfile.flush()
                last_beat = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError,
                TimeoutError, OSError):
            pass
        finally:
            session.bus.unsubscribe(sub)
            self.close_connection = True

    # ------------------------------------------------------------ 静态资源

    def _serve_static(self, raw_path: str) -> None:
        root = Path(self.server.webui_root).resolve()
        try:
            decoded = urllib.parse.unquote(raw_path, encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            raise WebError(403, "path_not_allowed", "路径编码非法") from None
        if (not decoded.startswith("/") or "\x00" in decoded or "\\" in decoded
                or ":" in decoded or decoded.startswith("//") or "//" in decoded):
            raise WebError(403, "path_not_allowed", "路径不允许")
        lowered = decoded.lower()
        # 双编码绕过（%252e → 解码后仍含 %2e）一律拒绝
        if any(token in lowered for token in ("%2e", "%2f", "%5c", "%00")):
            raise WebError(403, "path_not_allowed", "路径不允许")
        rel = decoded.lstrip("/")
        segments = [seg for seg in rel.split("/") if seg != ""]
        # 拒绝 . / .. 段、隐藏文件与 backups/ 目录（契约 2.6 明确不提供备份目录）
        if any(seg in (".", "..") or seg.startswith(".")
               or seg.casefold() == "backups" for seg in segments):
            raise WebError(403, "path_not_allowed", "路径不允许")
        if not segments:
            segments = ["index.html"]
        try:
            resolved = (root / Path(*segments)).resolve()
        except OSError:
            raise WebError(404, "not_found", "文件不存在") from None
        try:
            resolved.relative_to(root)
        except ValueError:
            raise WebError(403, "path_not_allowed", "路径越界") from None
        if not resolved.is_file():
            raise WebError(404, "not_found", "文件不存在")
        mime = STATIC_MIME.get(resolved.suffix.lower())
        if mime is None:
            raise WebError(404, "not_found", "文件不存在")
        try:
            data = resolved.read_bytes()
        except OSError:
            raise WebError(404, "not_found", "文件不存在") from None
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        if self.server.dev:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self._send_security_headers()
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

    # ------------------------------------------------------------ 响应输出

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _api_cache_headers(self) -> None:
        if self.server.dev:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        else:
            self.send_header("Cache-Control", "no-cache")

    def _send_json(self, status: int, payload: dict,
                   extra_headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._api_cache_headers()
        self._send_security_headers()
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        # 每个 JSON 响应后关闭连接：避免长连接残留处理线程，也简化测试清理
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

    def _drain_request_body(self) -> None:
        """错误响应前把未读的小请求体读掉，避免 Windows 上关闭连接触发 RST。

        413 按契约不读体（直接关闭）；其余 4xx/5xx（如 401/403/415）若客户端已带
        Content-Length，先把体读完再发响应，防止客户端读响应时收到
        ConnectionAbortedError（WinError 10053）。
        """
        if getattr(self, "_body_read", False):
            return
        self._body_read = True
        if self.command != "POST":
            return
        if self.headers.get("Transfer-Encoding"):
            return
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1:
            return
        raw = lengths[0].strip()
        if not raw.isdigit():
            return
        length = int(raw)
        if length <= 0 or length > MAX_BODY:
            return
        try:
            readable, _, _ = select.select([self.connection], [], [], 0.2)
            if readable:
                self.connection.settimeout(0.5)
                self.rfile.read(length)
        except (OSError, ValueError):
            pass

    def _send_error_envelope(self, error: WebError) -> None:
        status = int(error.status)
        extra = None
        if status == 405 and isinstance(error.details, dict):
            allowed = error.details.get("allowed")
            if allowed:
                extra = {"Allow": ", ".join(str(item) for item in allowed)}
        if status == 413:
            # 契约要求超限不读取请求体，直接关闭连接
            self.close_connection = True
        else:
            self._drain_request_body()
            if status == 411:
                self.close_connection = True
        self._send_json(status, error.envelope(), extra_headers=extra)
