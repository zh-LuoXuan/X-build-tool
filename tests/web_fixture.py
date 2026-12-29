"""Web/API 测试夹具：临时 registry/状态/缓存/静态目录 + 本地 HTTP/SSE 客户端。

约定（对齐 tests/tempdirs.py）：所有临时文件都建在 tests/.tmp/ 下，用完清理；
不启动真实工具链/硬件/网络，全部用 127.0.0.1 随机端口与 mock Runner。
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import stat
import sys
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import toolchain, web_server, web_session  # noqa: E402

DIAG_LINE = "E:\\fake\\main.c:42:5: error: unknown type name 'foo'"


# ---------------------------------------------------------------- 临时工程


class World:
    """一套临时的 products.json / .gui-state.json / 产品工程 / webui 静态目录。"""

    def __init__(self, root: Path):
        self.root = root
        self.products_dir = root / "products"
        self.products_dir.mkdir(parents=True, exist_ok=True)
        self.alpha = self.products_dir / "alpha"
        self.beta = self.products_dir / "beta"
        self.cache_dir = root / "cache"
        self.logs_dir = self.cache_dir / "logs"
        self.toolchain_root = root / "toolchains"
        self.toolchain_root.mkdir(parents=True, exist_ok=True)
        self.webui_dir = root / "webui"
        self.state_path = root / "state.json"
        self.registry_path = root / "products.json"
        self._build_alpha()
        self._build_beta()
        self._build_registry()
        self._build_state()
        self._build_webui()

    def _build_alpha(self) -> None:
        root = self.alpha
        (root / "build" / "Debug" / "bin").mkdir(parents=True, exist_ok=True)
        (root / "build" / "Release" / "bin").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "setup").mkdir(parents=True, exist_ok=True)
        (root / "tools" / "setup" / "toolchain.lock.json").write_text(json.dumps({
            "components": {
                "cmake": {"version": "4.4.4"},
                "ninja": {"version": "1.13.2"},
                "arm-none-eabi-gcc": {"version": "15.2.1-1.1"},
                "openocd": {"version": "0.12.0-7"},
            }
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "team-dev.json").write_text(json.dumps({
            "variantVariable": "BOTYARD_VARIANT",
            "variants": [{"name": "palm", "description": "Palm"}],
            "profiles": [],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "CMakePresets.json").write_text(json.dumps({
            "version": 4,
            "configurePresets": [
                {"name": "palm", "displayName": "Palm Release",
                 "binaryDir": "${sourceDir}/build/Release",
                 "cacheVariables": {"BOTYARD_VARIANT": "palm"}},
                {"name": "palm-debug", "displayName": "Palm Debug",
                 "binaryDir": "${sourceDir}/build/Debug",
                 "cacheVariables": {"BOTYARD_VARIANT": "palm"}},
            ],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n",
                                             encoding="utf-8")
        (root / "main.c").write_text("int main(void){return 0;}\n", encoding="utf-8")
        (root / "build" / "Debug" / "bin" / "app-alpha-s2-palm-v1.0.0.elf").write_bytes(
            b"\x7fELF fake elf")
        (root / "build" / "Debug" / "bin" / "old-artifact.bin").write_bytes(b"old-bin")
        (root / "build" / "Debug" / "sibling.txt").write_text("keep", encoding="utf-8")
        (root / "build" / "sibling.txt").write_text("keep-root", encoding="utf-8")
        (root / "build" / "Release" / "bin" / "app-alpha-s2-palm-v1.0.0.bin").write_bytes(
            b"release-bin")

    def _build_beta(self) -> None:
        root = self.beta
        (root / "build" / "Release" / "bin").mkdir(parents=True, exist_ok=True)
        (root / "CMakePresets.json").write_text(json.dumps({
            "version": 4,
            "configurePresets": [
                {"name": "beta-release", "displayName": "Beta Release",
                 "binaryDir": "${sourceDir}/build/Release",
                 "cacheVariables": {"BOTYARD_VARIANT": "beta"}},
            ],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n",
                                             encoding="utf-8")
        (root / "build" / "Release" / "bin" / "beta-release-v1.0.bin").write_bytes(b"beta")

    def _build_registry(self) -> None:
        data = {
            "schemaVersion": 1,
            "_comment": "测试清单注释（保存时必须保留）",
            "products": [
                {"id": "alpha", "displayName": "Alpha", "path": "products/alpha",
                 "kind": "team-dev", "note": ""},
                {"id": "beta", "displayName": "Beta", "path": "products/beta",
                 "kind": "presets-only", "note": ""},
            ],
        }
        self.registry_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")

    def _build_state(self) -> None:
        state = {
            "product": "alpha",
            "entries": {"alpha": "palm-debug"},
            "debug": {
                "alpha:palm-debug": {
                    "interface": "interface/cmsis-dap.cfg",
                    "transport": "swd",
                    "target": "target/stm32g0x.cfg",
                    "speedKHz": 1000,
                    "verify": True,
                    "erase": False,
                }
            },
            "firmware_packet": {"enabled": True, "root": ""},
            "geometry": "1389x891+-1596+390",
            "cmake_subtab": 0,
            "cmake_inject": {"alpha": {"paths": [], "defines": []}},
            "vscode_options": {},
            "merge": {},
            "shortcuts": {"compile": "F7"},
            "custom_old_key": {"keep": True},
            "vscode_debug": {},
            "vscode": {},
            "vscode_workspace": {},
        }
        self.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    def _build_webui(self) -> None:
        root = self.webui_dir
        (root / "styles").mkdir(parents=True, exist_ok=True)
        (root / "js" / "views").mkdir(parents=True, exist_ok=True)
        (root / "assets").mkdir(parents=True, exist_ok=True)
        (root / "vendor" / "botyard-ui" / "tokens").mkdir(parents=True, exist_ok=True)
        (root / "backups").mkdir(parents=True, exist_ok=True)
        (root / "index.html").write_text(
            "<!doctype html><html><body>botyard gui</body></html>", encoding="utf-8")
        (root / "styles" / "theme.css").write_text("body { color: #111; }", encoding="utf-8")
        (root / "js" / "app.js").write_text("console.log('中文');", encoding="utf-8")
        (root / "js" / "views" / "build.js").write_text("// build view", encoding="utf-8")
        (root / "assets" / "icon.svg").write_text("<svg/>", encoding="utf-8")
        (root / "assets" / "data.json").write_text("{}", encoding="utf-8")
        (root / "vendor" / "botyard-ui" / "tokens" / "theme.css").write_text(
            ":root{}", encoding="utf-8")
        (root / "secret.bak").write_text("backup", encoding="utf-8")
        (root / "source.map").write_text("{}", encoding="utf-8")
        (root / "notes.md").write_text("md", encoding="utf-8")
        (root / "backups" / "old.css").write_text("old", encoding="utf-8")

    def add_project(self, relative: str, *, team_dev: bool = True,
                    presets_only: bool = False) -> Path:
        root = self.root / relative
        root.mkdir(parents=True, exist_ok=True)
        if team_dev or not presets_only:
            (root / "team-dev.json").write_text(json.dumps({
                "variantVariable": "BOTYARD_VARIANT",
                "variants": [{"name": "demo", "description": "Demo"}],
                "profiles": [],
            }), encoding="utf-8")
        (root / "CMakePresets.json").write_text(json.dumps({
            "version": 4,
            "configurePresets": [
                {"name": "demo-debug", "displayName": "Demo Debug",
                 "binaryDir": "${sourceDir}/build/Debug",
                 "cacheVariables": {"BOTYARD_VARIANT": "demo"}},
            ],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return root


# ---------------------------------------------------------------- HTTP 客户端


class Response:
    def __init__(self, status: int, headers: dict, raw: bytes):
        self.status = status
        self.headers = headers
        self.raw = raw

    def json(self):
        return json.loads(self.raw.decode("utf-8"))

    def text(self) -> str:
        return self.raw.decode("utf-8", errors="replace")


class SSEStream:
    """读取 text/event-stream 的简单客户端（跳过注释帧，解析 data JSON）。"""

    def __init__(self, conn: HTTPConnection, resp):
        self.conn = conn
        self.resp = resp

    @property
    def status(self) -> int:
        return self.resp.status

    def header(self, name: str, default: str = "") -> str:
        return self.resp.getheader(name) or default

    def next_frame(self, timeout: float = 2.0):
        if self.conn.sock is not None:
            try:
                self.conn.sock.settimeout(timeout)
            except OSError:
                pass
        current_id = None
        data = None
        while True:
            try:
                raw = self.resp.fp.readline()
            except (socket.timeout, TimeoutError, OSError):
                return None
            if not raw:
                return None
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith(":"):
                return ("comment", line)
            if line.startswith("id:"):
                current_id = line.split(":", 1)[1].strip()
                continue
            if line.startswith("data:"):
                data = line.split(":", 1)[1].strip()
                continue
            if line == "":
                if data is not None:
                    return ("event", json.loads(data))
                continue

    def next_event(self, timeout: float = 2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.next_frame(timeout=max(0.05, deadline - time.monotonic()))
            if frame is None:
                return None
            if frame[0] == "event":
                return frame[1]
        return None

    def collect_until(self, event_type: str | None = None, timeout: float = 3.0,
                      max_events: int = 500):
        events = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            event = self.next_event(timeout=max(0.05, deadline - time.monotonic()))
            if event is None:
                break
            events.append(event)
            if event_type is not None and event.get("type") == event_type:
                break
            if len(events) >= max_events:
                break
        return events

    def close(self) -> None:
        try:
            self.resp.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001
            pass


class ServerHandle:
    def __init__(self, session, server, token: str):
        self.session = session
        self.server = server
        self.token = token
        self.port = server.port
        self.base_url = server.base_url

    def request(self, method: str, path: str, *, token=True, headers: dict | None = None,
                body=None, raw_body: bytes | None = None,
                content_type: str | None = "application/json", timeout: float = 10.0):
        hdrs = dict(headers or {})
        if token is True:
            hdrs.setdefault("X-Botyard-Token", self.token)
        elif isinstance(token, str):
            hdrs.setdefault("X-Botyard-Token", token)
        data = raw_body
        if data is None and body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if data is not None and content_type is not None:
            hdrs.setdefault("Content-Type", content_type)
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            result_headers = {key.lower(): value for key, value in resp.getheaders()}
            return Response(resp.status, result_headers, raw)
        finally:
            conn.close()

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, body=None, **kwargs):
        return self.request("POST", path, body=body if body is not None else {},
                            **kwargs)

    def open_sse(self, query: dict | None = None, *, token=True,
                 headers: dict | None = None, timeout: float = 5.0) -> SSEStream:
        params = dict(query or {})
        if token is True:
            params.setdefault("token", self.token)
        elif isinstance(token, str):
            params.setdefault("token", token)
        path = "/api/events"
        if params:
            path += "?" + urlencode(params)
        hdrs = dict(headers or {})
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        conn.request("GET", path, headers=hdrs)
        resp = conn.getresponse()
        return SSEStream(conn, resp)

    def raw(self, payload: bytes, timeout: float = 3.0) -> bytes:
        """原样发 HTTP 字节流（用于构造缺 Content-Length / chunked 等用例）。"""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
        try:
            sock.settimeout(timeout)
            sock.sendall(payload)
            chunks: list[bytes] = []
            while True:
                try:
                    data = sock.recv(4096)
                except (socket.timeout, TimeoutError, OSError):
                    break
                if not data:
                    break
                chunks.append(data)
                if sum(len(item) for item in chunks) > 200_000:
                    break
            return b"".join(chunks)
        finally:
            sock.close()

    def close(self) -> None:
        try:
            self.session.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.server.close_http()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 测试替身


class FakeRunner:
    """可控的 Runner 替身：记录 argv、可阻塞等待 cancel、可设定返回码。"""

    def __init__(self, rc: int = 0, lines: list[str] | None = None,
                 block: bool = False):
        self.rc = rc
        self.lines = list(lines or [])
        self.calls: list[list[str]] = []
        self.cancel_calls = 0
        self.cancelled = False
        self._running = False
        self.block = block
        self.release_event = threading.Event()
        self.started_event = threading.Event()
        if not block:
            self.release_event.set()

    @property
    def running(self) -> bool:
        return self._running

    def reset_cancel(self) -> None:
        self.cancelled = False

    def run_blocking(self, argv, cwd, env, on_line, on_command=None):
        self.calls.append([str(part) for part in argv])
        self._running = True
        self.started_event.set()
        if self.block:
            self.release_event.wait(5.0)
        for line in self.lines:
            on_line(line)
        self._running = False
        if self.cancelled:
            return 1
        return self.rc

    def cancel(self) -> bool:
        self.cancel_calls += 1
        self.cancelled = True
        was_running = self._running
        self.release_event.set()
        return was_running

    def start(self, argv, cwd, env, on_line, on_command=None):
        raise AssertionError("FakeRunner.start 不应被 2a 流程调用")


def make_fake_toolchain(root: Path, ok: bool = True):
    def tool(key: str):
        return toolchain.Tool(key=key, expected="test", path=Path(root) / f"{key}.exe",
                              actual="test" if ok else "", ok=ok,
                              note="" if ok else "未安装")
    return toolchain.Toolchain(
        root=Path(root), lock_path=Path(root) / "toolchain.lock.json",
        cmake=tool("cmake"), ninja=tool("ninja"), gcc=tool("gcc"),
        gdb=tool("gdb"), openocd=tool("openocd"))


def use_fake_toolchain(session, tc=None):
    """让 session 的 toolchain 解析快速返回假工具链（不执行任何工具）。"""
    fake = tc or make_fake_toolchain(session.cache_dir() / "fake-toolchain", ok=True)
    session._resolve_toolchain = lambda root, verify=True: fake
    return fake


def git_cmd(root: Path, *args: str, check: bool = True):
    """在临时测试仓库里同步执行 git（离线；只用本地仓库/本地裸远端）。"""
    import subprocess
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} 失败：{proc.stderr or proc.stdout}")
    return proc


def init_git_repo(root: Path, *, files: dict[str, str | bytes] | None = None,
                  branch: str = "main") -> Path:
    """初始化临时 git 仓库并做首个提交（测试用，不联网、不碰真实产品仓库）。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    git_cmd(root, "init")
    git_cmd(root, "checkout", "-B", branch)
    git_cmd(root, "config", "user.email", "test@example.com")
    git_cmd(root, "config", "user.name", "Test User")
    for relative, content in (files or {}).items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    git_cmd(root, "add", "-A")
    git_cmd(root, "commit", "-m", "init")
    return root


def wait_until(predicate, timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _rmtree_force(folder: Path) -> None:
    """清理测试临时目录（Windows 下 git 的只读对象文件会让普通 rmtree 留下目录）。"""
    folder = Path(folder)
    if not folder.exists():
        return

    def onerror(func, path, _exc_info):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onerror=onerror)


# ---------------------------------------------------------------- 测试基类


class WebTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tempdirs.temp_dir("web")
        self.world = World(self.root)
        self._old_env: dict[str, str | None] = {}
        env = {
            "BOTYARD_BUILD_GUI_STATE": str(self.world.state_path),
            "BOTYARD_BUILD_GUI_CACHE": str(self.world.cache_dir),
            "BOTYARD_TOOLCHAIN_ROOT": str(self.world.toolchain_root),
            "BOTYARD_WEB_DEV": None,
            "BOTYARD_WEB_IDLE_EXIT": None,
            "BOTYARD_TOOLCHAIN_ARCHIVE": None,
            "BOTYARD_TOOLCHAIN_MIRROR": None,
        }
        for key, value in env.items():
            self._old_env[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._web_cleanups: list = []

    def tearDown(self) -> None:
        for cleanup in reversed(self._web_cleanups):
            try:
                cleanup()
            except Exception:  # noqa: BLE001
                pass
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        # 新测试会创建临时 git 仓库（.git 内有只读对象文件），需强制清理，
        # 否则残留 web-* 目录会被 discover_unregistered 扫到影响其它测试。
        _rmtree_force(self.root)

    # -- 会话/服务构造
    def new_session(self, **kwargs):
        options = dict(smoke=False, dev=False, no_open=True, auto_start=False,
                       webui_root=self.world.webui_dir, sse_heartbeat=0.2)
        options.update(kwargs)
        session = web_session.WebSession(self.world.registry_path, **options)
        self._web_cleanups.append(session.shutdown)
        return session

    def start_server(self, session=None, *, token: str | None = None,
                     sse_heartbeat: float = 0.2, **server_kwargs) -> ServerHandle:
        if session is None:
            session = self.new_session()
        tok = token or ("test-token-" + secrets.token_urlsafe(16))
        server = web_server.WebServer(
            session, tok, webui_root=server_kwargs.pop("webui_root",
                                                       self.world.webui_dir),
            sse_heartbeat=sse_heartbeat, **server_kwargs)
        server.start()
        session.start()
        handle = ServerHandle(session, server, tok)
        self._web_cleanups.append(handle.close)
        return handle

    # -- 快捷
    def set_env(self, key: str, value: str | None) -> None:
        if key not in self._old_env:
            self._old_env[key] = os.environ.get(key)
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    def registry_data(self) -> dict:
        return json.loads(self.world.registry_path.read_text(encoding="utf-8"))

    def state_data(self) -> dict:
        return json.loads(self.world.state_path.read_text(encoding="utf-8"))

    def sse_events(self, handle: ServerHandle, since: int = 0,
                   until_type: str | None = None, timeout: float = 3.0) -> list[dict]:
        stream = handle.open_sse({"since": since}, timeout=timeout + 1)
        try:
            self.assertEqual(stream.status, 200)
            return stream.collect_until(until_type, timeout=timeout)
        finally:
            stream.close()
