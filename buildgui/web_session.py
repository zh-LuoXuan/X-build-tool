"""Web 服务会话：产品/状态/任务/工具链/skills/事件总线/watcher/心跳/清理。

线程模型与锁（对应契约第 5 节）：
- 前台 job 锁：同一时刻一个 job（configure/compile/clean/flash/debug/
  compile_flash/debug_all/test），忙时 409 busy；
- state_lock：.gui-state.json 读改写，首次 Web 写前备份；
- products_lock：products.json 读改写与重载；
- 工具链安装/skills 同步各有独立忙标志与 daemon 线程；
- EventBus：seq 分配、5000 条环形缓冲、SSE 订阅队列、日志批量器（80ms）。

所有耗时操作都在 daemon 线程或请求线程内完成，本模块不 import tkinter。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import queue
import re
import subprocess
import threading
import time
import traceback
from collections import deque
from pathlib import Path

from . import (artifacts, cmake_cache, cmake_config, cmake_file, commands,
               controller, firmware_packet, gitops, merge, model, ops,
               option_bytes, runner, skills_sync, state, toolchain,
               toolchain_install, vscode_gen, vscode_settings, vscode_workspace)
from .controller import WebError
from .env_probe import frozen, integrity_level, integrity_name

# Web 服务版本随发布版本同步（V1.1.0）；/api/bootstrap 的 ui.version 形如 web-1.1.0
WEB_VERSION = "web-1.1.0"
# POST /api/jobs 只接受这 8 种 kind（冻结决定 #1：merge_flash 不在这里，
# cmake_cache_apply 只由 /api/cmake/cache/apply 内部创建）。
JOB_KINDS = ("configure", "compile", "clean", "flash", "debug",
             "compile_flash", "debug_all", "test")
JOB_TITLES = {
    "configure": "仅配置",
    "compile": "编译",
    "clean": "清理",
    "flash": "烧录",
    "debug": "调试（连接现有固件）",
    "compile_flash": "编译 + 烧录",
    "debug_all": "编译 + 烧录 + 调试",
    "test": "测试连接",
}
# 2b 内部前台 job（/api/jobs 不接受，仅由 cache/apply 与 merge/flash 创建）
SPECIAL_JOB_TITLES = {
    "cmake_cache_apply": "应用 CMake 缓存变量",
    "merge_flash": "合并烧录",
}
# 冻结决定 #3：分支切换自动 stash 的受保护路径（相对仓库根，POSIX 形式）。
PROTECTED_DIFF_FILE = "products/common/app/src/control.c"
# 产物扫描/预览的安全上限（契约 3.7 要求大列表保持安全大小限制）。
ARTIFACT_SCAN_LIMIT = 5000
ARTIFACT_PREVIEW_BYTES = 64 * 1024
ARTIFACT_PREVIEW_LINES = 2000
CONFLICT_CHOICES = ("overwrite", "rename")
OPEN_TARGETS = ("vscode", "editor", "folder", "file", "log_dir", "products_json")
DIAG = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*"
    r"(?P<level>fatal error|error|warning|note):\s*(?P<message>.*)$"
)
STATIC_EXTENSIONS = {".html", ".css", ".js", ".json", ".svg", ".png", ".ico",
                     ".webp", ".woff2", ".txt"}
DEV_WATCH_EXTENSIONS = {".html", ".css", ".js", ".json", ".svg", ".png",
                        ".ico", ".webp", ".woff2", ".txt"}

CLOSE_SENTINEL = ("__close__", None)


# ---------------------------------------------------------------- SSE 事件总线


class Subscriber:
    """单个 SSE 客户端的有界队列；溢出丢最旧并打标记。"""

    def __init__(self, max_queue: int = 10000):
        self.queue: queue.Queue = queue.Queue(maxsize=max_queue)
        self.overflow = False

    def offer(self, event: dict) -> None:
        try:
            self.queue.put_nowait(("event", event))
        except queue.Full:
            # 慢客户端：丢弃最旧一条腾位置，重连时依赖 since 补发/过期重载
            self.overflow = True
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.queue.put_nowait(("event", event))
            except queue.Full:
                pass

    def close(self) -> None:
        try:
            self.queue.put_nowait(CLOSE_SENTINEL)
        except queue.Full:
            try:
                self.queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.queue.put_nowait(CLOSE_SENTINEL)
            except queue.Full:
                pass


class EventBus:
    """统一事件发布：seq/环形缓冲/订阅中心/日志批量窗口（契约第 4 节）。"""

    def __init__(self, *, max_events: int = 5000, batch_window: float = 0.08,
                 max_batch_lines: int = 500, queue_size: int = 10000):
        self._lock = threading.RLock()
        self._seq = 0
        self._buffer: deque = deque(maxlen=max_events)
        self._subscribers: list[Subscriber] = []
        self._pending: list[dict] = []
        self._pending_job_id: str | None = None
        self.batch_window = float(batch_window)
        self.max_batch_lines = int(max_batch_lines)
        self.queue_size = int(queue_size)
        self._stop = threading.Event()
        self._closed = False
        self._thread = threading.Thread(target=self._batch_loop, daemon=True,
                                        name="web-log-batcher")
        self._thread.start()

    # -- 对外只读状态
    @property
    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    @property
    def buffer_size(self) -> int:
        with self._lock:
            return len(self._buffer)

    # -- 发布
    def _publish_locked(self, event_type: str, payload: dict) -> dict:
        self._seq += 1
        event = {"seq": self._seq, "type": event_type, "payload": payload}
        self._buffer.append(event)
        for sub in list(self._subscribers):
            sub.offer(event)
        return event

    def publish(self, event_type: str, payload: dict) -> dict:
        with self._lock:
            return self._publish_locked(event_type, payload)

    def enqueue_log(self, line: dict, job_id: str | None = None) -> None:
        with self._lock:
            if self._pending and self._pending_job_id != job_id:
                self._flush_locked()
            self._pending.append(line)
            self._pending_job_id = job_id
            if len(self._pending) >= self.max_batch_lines:
                self._flush_locked()

    def _flush_locked(self) -> None:
        if not self._pending:
            return
        lines = self._pending
        job_id = self._pending_job_id
        self._pending = []
        self._pending_job_id = None
        payload: dict = {"lines": lines}
        if job_id is not None:
            payload["job_id"] = job_id
        self._publish_locked("log", payload)

    def flush_logs(self) -> None:
        with self._lock:
            self._flush_locked()

    def _batch_loop(self) -> None:
        # 批量窗口：把窗口内到达的多行合并成一个 log 事件（契约 4.4）
        while not self._stop.wait(self.batch_window):
            self.flush_logs()
        self.flush_logs()

    # -- 订阅
    def subscribe(self, since: int | None, since_invalid: bool = False):
        """注册订阅并返回 (subscriber, replay_events, expired, latest_seq)。

        在锁内同时快照缓冲与注册订阅者，保证补发与实时流之间不丢/不重。
        """
        with self._lock:
            sub = Subscriber(self.queue_size)
            replay: list[dict] = []
            expired = False
            if since_invalid:
                replay = list(self._buffer)
                expired = True
            elif since is not None:
                if self._buffer:
                    oldest = self._buffer[0]["seq"]
                    if since < oldest - 1:
                        replay = list(self._buffer)
                        expired = True
                    else:
                        replay = [item for item in self._buffer
                                  if item["seq"] > since]
            latest_seq = self._seq
            self._subscribers.append(sub)
            return sub, replay, expired, latest_seq

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            try:
                self._subscribers.remove(sub)
            except ValueError:
                pass

    def close(self) -> None:
        """shutdown：停止批量线程、flush 剩余日志、通知所有 SSE 连接退出。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._flush_locked()
            subs = list(self._subscribers)
        self._stop.set()
        for sub in subs:
            sub.close()

    def join_batcher(self, timeout: float = 1.0) -> None:
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)


def encode_sse_event(event: dict) -> bytes:
    """SSE 帧：`id: seq` + 单行 data JSON（UTF-8，无 BOM，契约 4.1）。"""
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event['seq']}\ndata: {data}\n\n".encode("utf-8")


def encode_sse_comment(timestamp: float | None = None) -> bytes:
    stamp = time.time() if timestamp is None else timestamp
    return f": hb {stamp:.0f}\n\n".encode("utf-8")


# ---------------------------------------------------------------- 文件打开辅助（测试可 mock）


def launch_folder(path: Path) -> tuple[str, bool]:
    """用系统文件管理器打开目录（固定程序、argv 参数列表，不经 shell）。

    优先复用 runner.open_folder（契约计划新增的跨平台辅助）；若该函数尚未
    存在（并行任务时序差异）则用等价本地实现兜底，不重复改 runner.py。
    """
    program = "explorer.exe" if platform.system() == "Windows" else "xdg-open"
    opener = getattr(runner, "open_folder", None)
    if callable(opener):
        try:
            return program, bool(opener(Path(path)))
        except Exception as error:  # noqa: BLE001 - 启动失败不抛给 HTTP
            return program, False
    try:
        if platform.system() == "Windows":
            subprocess.Popen(["explorer.exe", str(path)],
                             creationflags=runner.CREATE_NO_WINDOW)
            return program, True
        subprocess.Popen(["xdg-open", str(path)])
        return program, True
    except OSError:
        return program, False


def launch_file(path: Path) -> tuple[str, bool]:
    """用系统默认程序打开文件（Windows os.startfile / Linux xdg-open）。"""
    program = "os.startfile" if platform.system() == "Windows" else "xdg-open"
    opener = getattr(runner, "open_path", None)
    if callable(opener):
        try:
            return program, bool(opener(Path(path)))
        except Exception as error:  # noqa: BLE001
            return program, False
    if platform.system() == "Windows":
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return program, True
        except (OSError, AttributeError):
            return program, False
    try:
        subprocess.Popen(["xdg-open", str(path)])
        return program, True
    except OSError:
        return program, False


# ---------------------------------------------------------------- WebSession


class WebSession:
    def __init__(self, registry_path: Path, *,
                 state_path: Path | None = None,
                 cache_dir: Path | None = None,
                 dev: bool = False,
                 smoke: bool = False,
                 no_open: bool = True,
                 idle_seconds: float | None = None,
                 webui_root: Path | None = None,
                 sse_heartbeat: float = 15.0,
                 log_batch_window: float = 0.08,
                 event_buffer_size: int = 5000,
                 watch_interval: float = 2.0,
                 dev_watch_interval: float = 0.4,
                 dev_debounce: float = 0.2,
                 auto_start: bool | None = None,
                 runner_obj=None):
        self.registry_path = Path(registry_path).resolve()
        self.registry, reg_problems = self._open_registry(self.registry_path)
        self.dev = bool(dev)
        self.smoke = bool(smoke)
        self.no_open = bool(no_open)
        self.webui_root = Path(webui_root) if webui_root is not None else None
        self.sse_heartbeat = float(sse_heartbeat)
        self.watch_interval = float(watch_interval)
        self.dev_watch_interval = float(dev_watch_interval)
        self.dev_debounce = float(dev_debounce)
        self._cache_dir_override = Path(cache_dir) if cache_dir is not None else None

        # ---- 状态（只读加载；web_ui 仅内存补默认键，写盘前才备份）
        self.state_path = Path(state_path) if state_path is not None else self._default_state_path()
        loaded = state.load_state(self.state_path)
        self._missing_web_ui = bool(self.state_path.is_file() and "web_ui" not in loaded)
        if not isinstance(loaded.get("entries"), dict):
            loaded["entries"] = {}
        if not isinstance(loaded.get("debug"), dict):
            loaded["debug"] = {}
        if not isinstance(loaded.get("firmware_packet"), dict):
            loaded["firmware_packet"] = {"enabled": True, "root": ""}
        if not isinstance(loaded.get("web_ui"), dict):
            loaded["web_ui"] = {}
        self.state = loaded
        self._backup_done = False
        self.state_lock = threading.Lock()
        self.products_lock = threading.Lock()
        self._guard = threading.RLock()
        self._log_lock = threading.RLock()

        # ---- 产品缓存（只读加载，不 sync_loaded_kinds）
        self.products, load_problems, discovered = controller.load_products_readonly(self.registry)
        self.problems = reg_problems + load_problems
        self.discovered = discovered
        try:
            controller.migrate_debug_settings(self.state, [], self.products)
        except Exception:  # noqa: BLE001 - 迁移失败不阻塞启动
            pass
        self._source_signature = None
        try:
            self._source_signature = model.source_signature(self.registry)
        except OSError:
            self._source_signature = None
        self.scan_session = controller.ProductScanSession()

        # ---- 事件总线 / 订阅
        self.bus = EventBus(max_events=event_buffer_size,
                            batch_window=log_batch_window)

        # ---- 任务/线程状态
        self.runner = runner_obj or runner.Runner()
        self._tc_lock = threading.Lock()
        self._tc_cache: dict[Path, object] = {}
        self.busy = False
        self.current_job: dict | None = None
        self._job_thread: threading.Thread | None = None
        self._job_counter = 0
        self._job_started = 0.0
        self._artifact_before = None
        self._errors = 0
        self._warnings = 0
        self._log_handle = None
        self.session_proc = None  # 2b 合并/调试会话进程（1:1 主流程通常不启动）

        self._installing = False
        self.install_stop = threading.Event()
        self._install_id: str | None = None
        self._install_product = None
        self._install_thread: threading.Thread | None = None
        self._install_counter = 0

        self._skills_running = False
        self._skills_thread: threading.Thread | None = None
        self._skills_counter = 0
        self._skills_checked = False

        self._products_loading = False
        self._git_locks: dict[str, threading.Lock] = {}
        self._git_counter = 0
        # 2b 文件写锁（CMake 保存/注入、VS Code 写盘、产物操作、合并写文件）
        self._fs_lock = threading.RLock()
        # 冻结决定 #11：产物剪贴板为服务端会话内存（等价 Tk _clip，重启为空）
        self._clip: tuple[str, list[Path]] | None = None
        # 最近一次 artifacts/scan scope=browse 选的目录（供允许根判定）
        self._artifact_browse_root: Path | None = None

        # ---- 心跳/空闲退出（冻结决定 #2）
        if idle_seconds is None:
            idle_seconds = self._env_idle_seconds()
        self.idle_seconds = float(idle_seconds)
        self.heartbeat_seen = False
        self.last_heartbeat: float | None = None
        self.idle_exit_allowed = (
            not self.smoke and not self.no_open and not self.dev
            and self.idle_seconds > 0)
        self._started = False
        self.closing = False
        self.shutdown_reason = ""
        self.stop_event = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self.shutdown_finished = threading.Event()
        self._server = None
        self._watcher_stop = threading.Event()
        self._watcher_thread: threading.Thread | None = None
        self._dev_stop = threading.Event()
        self._dev_thread: threading.Thread | None = None
        self._idle_stop = threading.Event()
        self._idle_thread: threading.Thread | None = None
        if auto_start is None:
            # 默认不做启动自动检查/安装（避免测试/脚本直接实例化会话时后台联网）；
            # web_main 在正常打开窗口模式显式传 auto_start=True 启用（见报告说明）。
            auto_start = False
        self.auto_start = bool(auto_start)
        # 空闲退出计时器在显式允许时随会话创建即可启动（测试也可直接实例化验证）
        self._ensure_idle_thread()

    # ------------------------------------------------------------ 基础辅助

    @staticmethod
    def _open_registry(path: Path):
        try:
            return model.Registry(path), []
        except (OSError, ValueError) as error:
            # products.json 损坏：按 load 语义返回空清单 + 问题说明（契约 3.6.6）
            registry = object.__new__(model.Registry)
            registry.path = Path(path).resolve()
            registry.base_dir = registry.path.parent
            registry.data = {"products": []}
            return registry, [f"products.json 读取失败：{error}"]

    def _default_state_path(self) -> Path:
        override = os.environ.get("BOTYARD_BUILD_GUI_STATE")
        return Path(override) if override else state.STATE_FILE

    def _env_idle_seconds(self) -> float:
        raw = os.environ.get("BOTYARD_WEB_IDLE_EXIT")
        if raw is None:
            return 120.0
        try:
            value = int(str(raw).strip())
        except ValueError:
            return 120.0
        if value < 0:
            return 120.0
        return float(value)

    def cache_dir(self) -> Path:
        if self._cache_dir_override is not None:
            return self._cache_dir_override
        return state.cache_dir()

    def attach_server(self, server) -> None:
        self._server = server

    # ------------------------------------------------------------ 状态写

    def save_state(self, *, backup: bool = True) -> None:
        """持 state_lock 原子写状态；首次 Web 写盘前备份旧状态（冻结决定 #7）。"""
        if self.smoke:
            # --web-smoke 不产生任何状态文件改动
            return
        with self.state_lock:
            if backup and not self._backup_done and self._missing_web_ui:
                self._backup_done = True
                try:
                    state.backup_state(self.state_path, self.cache_dir() / "backups")
                except OSError as error:
                    self.emit_log(f"备份状态文件失败（继续启动）：{error}", "warn")
            try:
                state.save_state(self.state, self.state_path)
            except OSError as error:
                raise WebError(500, "save_failed", f"保存状态失败：{error}") from None

    def _state_product(self, products: list[model.Product] | None = None):
        products = self.products if products is None else products
        pid = self.state.get("product")
        for product in products:
            if product.id == pid:
                return product
        return products[0] if products else None

    def _selection_brief(self, products: list[model.Product] | None = None) -> dict:
        products = self.products if products is None else products
        product = self._state_product(products)
        if product is None:
            return {"product": None, "preset": None}
        entries = self.state.get("entries") or {}
        wanted = entries.get(product.id) if isinstance(entries, dict) else None
        entry = product.entry(wanted) if wanted else None
        if entry is None and product.entries:
            entry = product.entries[0]
        return {"product": product.id, "preset": entry.preset if entry else None}

    def _env_payload(self, product, reason: str | None = None) -> dict:
        integrity = integrity_name(integrity_level())
        payload: dict = {
            "product": product.id if product else None,
            "root": str(toolchain.default_root()),
            "lock_path": str(toolchain_install.bundled_lock()),
            "ready": False,
            "problems": [],
            "tools": [],
            "integrity": integrity,
        }
        if reason:
            payload["reason"] = reason
        if product is None:
            payload["problems"] = ["没有可用产品"]
            payload["error"] = "products.json 里没有可用产品"
            return payload
        try:
            tc = self._resolve_toolchain(Path(product.root))
        except (OSError, ValueError) as error:
            message = str(error)
            payload["problems"] = [message]
            payload["error"] = message
            return payload
        with self._tc_lock:
            self._tc_cache[Path(product.root).resolve()] = tc
        payload.update({
            "root": str(tc.root),
            "lock_path": str(tc.lock_path),
            "ready": bool(tc.ok()),
            "problems": list(tc.problems),
            "tools": [{
                "key": tool.key,
                "expected": tool.expected,
                "actual": tool.actual,
                "path": str(tool.path),
                "ok": bool(tool.ok),
                "note": tool.note,
            } for tool in tc.all_tools()],
        })
        return payload

    def _resolve_toolchain(self, root: Path, verify: bool = True):
        """抽成方法便于测试注入假工具链（默认调用 toolchain.resolve）。"""
        return toolchain.resolve(Path(root), verify=verify)

    def _get_toolchain(self, root: Path, *, fresh: bool = False):
        key = Path(root).resolve()
        with self._tc_lock:
            cached = self._tc_cache.get(key)
        if cached is not None and not fresh:
            return cached
        tc = self._resolve_toolchain(key)
        with self._tc_lock:
            self._tc_cache[key] = tc
        return tc

    def invalidate_toolchain_cache(self) -> None:
        with self._tc_lock:
            self._tc_cache.clear()

    def _emit_env_event(self, product, reason: str) -> None:
        try:
            payload = self._env_payload(product, reason=reason)
        except Exception as error:  # noqa: BLE001 - 事件失败不影响主流程
            self._log_exception(error)
            return
        self.publish_control("env", payload)

    # ------------------------------------------------------------ 日志/事件

    def emit_log(self, text: str, tag: str = "out", job_id: str | None = None) -> None:
        text = str(text)
        diag_match = DIAG.match(text)
        kind = tag or "out"
        lowered = text.lower()
        if "error:" in lowered or " error " in lowered or "fatal" in lowered:
            kind = "err"
        elif "warning:" in lowered:
            kind = "warn"
        line: dict = {"text": text, "kind": kind}
        if diag_match:
            diag: dict = {"path": diag_match.group("path"),
                          "line": int(diag_match.group("line"))}
            if diag_match.group("col") is not None:
                diag["col"] = int(diag_match.group("col"))
            line["diag"] = diag
        with self._log_lock:
            if "error:" in lowered or " error " in lowered or text.startswith("[失败]"):
                self._errors += 1
            if "warning:" in lowered:
                self._warnings += 1
            handle = self._log_handle
            if handle is not None:
                try:
                    handle.write(text + "\n")
                    handle.flush()
                except OSError:
                    pass
        self.bus.enqueue_log(line, job_id)

    def publish_event(self, event_type: str, payload: dict) -> dict:
        return self.bus.publish(event_type, payload)

    def publish_control(self, event_type: str, payload: dict) -> dict:
        """控制事件前先 flush 日志批次，保证日志 seq 一定小于控制事件（契约 4.4）。"""
        self.bus.flush_logs()
        return self.bus.publish(event_type, payload)

    def _log_exception(self, error: BaseException) -> None:
        """异常堆栈写服务日志文件（HTTP 响应不泄漏堆栈/token）。"""
        if self.smoke:
            return
        try:
            folder = self.cache_dir() / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "web-errors.log", "a", encoding="utf-8") as handle:
                handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {error!r}\n")
                handle.write(traceback.format_exc())
                handle.write("\n")
        except OSError:
            pass

    # ------------------------------------------------------------ 日志文件

    def _open_log_file(self, title: str) -> Path | None:
        self._close_log_handle()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = re.sub(r"[^\w\-]+", "_", title)
        folder = self.cache_dir() / "logs"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{stamp}-{safe}.log"
            self._log_handle = open(path, "a", encoding="utf-8")
            return path
        except OSError:
            self._log_handle = None
            return None

    def _close_log_handle(self) -> None:
        with self._log_lock:
            handle = self._log_handle
            self._log_handle = None
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass

    # ------------------------------------------------------------ 启动后台

    def start(self) -> None:
        """启动 watcher / 空闲计时 / 启动自检（web_main 绑定成功后调用）。"""
        with self._guard:
            if self._started or self.closing:
                return
            self._started = True
        if not self.smoke:
            self._watcher_thread = threading.Thread(
                target=self._watch_sources_loop, daemon=True, name="web-watcher")
            self._watcher_thread.start()
            if self.dev and not frozen():
                self._dev_thread = threading.Thread(
                    target=self._dev_watch_loop, daemon=True, name="web-dev-watcher")
                self._dev_thread.start()
        self._ensure_idle_thread()
        if self.auto_start and not self.smoke:
            threading.Thread(target=self._startup_auto_checks, daemon=True,
                             name="web-startup-auto").start()

    def _ensure_idle_thread(self) -> None:
        """启动空闲退出计时线程（幂等；只有非 --no-open/--dev/--web-smoke 才启用）。"""
        with self._guard:
            if not self.idle_exit_allowed or self._idle_stop.is_set():
                return
            if self._idle_thread is not None and self._idle_thread.is_alive():
                return
            self._idle_thread = threading.Thread(
                target=self._idle_loop, daemon=True, name="web-idle-exit")
            self._idle_thread.start()

    def _startup_auto_checks(self) -> None:
        """启动自检：工具链缺失自动安装、skills 自动检查（对齐 ui.py）。

        仅在正常打开窗口模式（非 --no-open/--dev/--web-smoke）执行。
        """
        time.sleep(0.2)
        if self.closing:
            return
        product = self._state_product()
        if product is not None:
            try:
                tc = self._resolve_toolchain(Path(product.root))
            except (OSError, ValueError) as error:
                self.emit_log(f"工具链检查失败：{error}", "err")
            else:
                if tc.ok():
                    with self._tc_lock:
                        self._tc_cache[Path(product.root).resolve()] = tc
                    self._emit_env_event(product, "startup")
                else:
                    self.emit_log("检测到工具链缺失：" + "；".join(tc.problems), "warn")
                    try:
                        self._start_install_internal(product, None)
                    except WebError:
                        pass
        if self.closing or self._skills_running:
            return
        time.sleep(1.0)
        if self.closing or self._skills_running:
            return
        # 自动检查 skills：只做跳过判定/同步，失败写入 error 日志不打扰
        try:
            self._start_skills_internal(auto=True, root=None)
        except WebError as error:
            if error.code != "skills_repo_not_found":
                self.emit_log(f"自动检查 botyard-skills 失败：{error.message}", "info")
        except Exception as error:  # noqa: BLE001
            self.emit_log(f"自动检查 botyard-skills 失败：{error!r}", "info")

    # ------------------------------------------------------------ watcher

    def _watch_sources_loop(self) -> None:
        """每 2s 对比 source_signature；忙时保留旧基线，结束后再触发（契约 5.4）。"""
        baseline = self._source_signature
        while not self._watcher_stop.wait(self.watch_interval):
            if self.closing:
                break
            try:
                current = model.source_signature(self.registry)
            except OSError:
                continue
            if current is None:
                continue
            if baseline is None:
                baseline = current
                self._source_signature = current
                continue
            if current == baseline:
                continue
            with self._guard:
                allowed = (not self.busy and not self._installing
                           and not self._products_loading)
                if allowed:
                    self._products_loading = True
            if not allowed:
                # 编译/烧录/安装中不打断，保留旧基线等下一周期
                continue
            try:
                self.emit_log("检测到工程配置变化，自动重新加载产品和构建目标…", "info")
                self.invalidate_toolchain_cache()
                result = self._reload_products_locked(write_kinds=True, emit_logs=True)
                if result is not None:
                    baseline = self._source_signature
                    self._broadcast_products_changed(
                        "watcher", "检测到工程配置变化，自动重新加载产品和构建目标…")
            except Exception as error:  # noqa: BLE001 - watcher 不能挂
                self._log_exception(error)
                self.emit_log(f"加载产品失败：{error!r}", "err")
                self.publish_control("error", {
                    "source": "products", "code": "products_failed",
                    "message": f"加载产品失败：{error}", "detail": None})
            finally:
                with self._guard:
                    self._products_loading = False

    def _scan_webui(self) -> dict[str, tuple[int, int]]:
        root = self.webui_root
        snapshot: dict[str, tuple[int, int]] = {}
        if root is None or not Path(root).is_dir():
            return snapshot
        try:
            for current, dirs, files in os.walk(root):
                dirs[:] = [name for name in dirs
                           if not name.startswith(".") and name.lower() != "backups"]
                for name in files:
                    if name.startswith(".") or name.lower().endswith((".bak", ".tmp")):
                        continue
                    path = Path(current) / name
                    if path.suffix.lower() not in DEV_WATCH_EXTENSIONS:
                        continue
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    rel = path.relative_to(root).as_posix()
                    snapshot[rel] = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            return snapshot
        return snapshot

    def _dev_watch_loop(self) -> None:
        """--dev：轮询 webui/ mtime，防抖后推 SSE reload {reason:"dev"}（契约第 6 节）。"""
        root = Path(self.webui_root) if self.webui_root else None
        if root is None or not root.is_dir():
            self.emit_log(f"开发模式：静态目录不存在，跳过监听：{root}", "warn")
            return
        previous = self._scan_webui()
        warned = False
        while not self._dev_stop.wait(self.dev_watch_interval):
            if self.closing:
                break
            try:
                current = self._scan_webui()
            except Exception as error:  # noqa: BLE001 - 监听异常只记一次日志
                if not warned:
                    warned = True
                    self.emit_log(f"开发模式静态监听异常：{error}", "warn")
                continue
            changed = set()
            for rel, stamp in current.items():
                if previous.get(rel) != stamp:
                    changed.add(rel)
            for rel in previous:
                if rel not in current:
                    changed.add(rel)
            if not changed:
                continue
            # 防抖：等文件写完再扫一轮，合并变化
            if self._dev_stop.wait(self.dev_debounce):
                break
            current2 = self._scan_webui()
            for rel, stamp in current2.items():
                if current.get(rel) != stamp:
                    changed.add(rel)
            for rel in current:
                if rel not in current2:
                    changed.add(rel)
            previous = current2
            files = [str(root / rel) for rel in sorted(changed)]
            self.bus.publish("reload", {
                "reason": "dev",
                "files": files,
                "mtime": time.time(),
            })

    # ------------------------------------------------------------ 产品重载/广播

    def _apply_reloaded(self, result: dict) -> None:
        self.products = result["products"]
        self.problems = result["problems"]
        self.discovered = result["discovered"]
        try:
            self._source_signature = model.source_signature(self.registry)
        except OSError:
            self._source_signature = None
        self.invalidate_toolchain_cache()

    def _reload_products_locked(self, *, write_kinds: bool = True,
                                emit_logs: bool = True) -> dict | None:
        """持 products_lock 重载产品（add/edit/delete/reload/skills/watcher 共用）。"""
        with self.products_lock:
            old_products = list(self.products)
            result = controller.reload_products_data(
                self.registry, self.state, old_products, write_kinds=write_kinds,
                emit=self.emit_log if emit_logs else None)
            self._apply_reloaded(result)
            return result

    def _broadcast_products_changed(self, reason: str, message: str = "",
                                    product: str | None = None) -> None:
        self.publish_control("products_changed", {
            "reason": reason, "message": message, "product": product})

    # ------------------------------------------------------------ 端点：bootstrap

    def bootstrap(self, query: dict | None = None) -> dict:
        """GET /api/bootstrap：纯读，不写 products.json / state / 工程文件（冻结 #6）。"""
        products, problems, discovered = controller.load_products_readonly(self.registry)
        old_products = self.products
        try:
            controller.migrate_debug_settings(self.state, old_products, products)
        except Exception:  # noqa: BLE001 - 迁移仅内存，失败不影响响应
            pass
        self.products = products
        self.problems = problems
        self.discovered = discovered
        old_baseline = self._source_signature
        if old_baseline is None:
            try:
                self._source_signature = model.source_signature(self.registry)
            except OSError:
                pass

        product, entry, selection = self._selection_summary(products)
        env_product = product or (products[0] if products else None)
        env_payload = self._env_payload(env_product)
        with self._guard:
            busy = self.busy
            current_job = None
            if self.current_job is not None:
                current_job = {
                    "job_id": self.current_job["job_id"],
                    "kind": self.current_job["kind"],
                    "product": self.current_job["product"].id,
                    "preset": self.current_job["entry"].preset,
                }
            installing = self._installing
            skills_running = self._skills_running
        return {
            "ok": True,
            "registry": {"path": str(self.registry.path),
                         "base_dir": str(self.registry.base_dir)},
            "products": [controller.product_to_dict(item, with_elfs=True)
                         for item in products],
            "problems": list(problems),
            "discovered": [str(path) for path in discovered],
            "selection": selection,
            "generated_presets": controller.generated_presets_for(product, self.state),
            "state": copy.deepcopy(self.state),
            "env": env_payload,
            "product_manager": {
                "records": copy.deepcopy(self.registry.records()),
                "pending": self.scan_session.payload(self.registry),
            },
            "jobs": {"busy": busy, "current": current_job},
            "installing": installing,
            "skills": {"running": skills_running,
                       "last": str(self.state.get("skills_last") or "")},
            "ui": {"dev": bool(self.dev), "version": WEB_VERSION},
        }

    def _selection_summary(self, products: list[model.Product]):
        entries = self.state.get("entries")
        entries = entries if isinstance(entries, dict) else {}
        pid = self.state.get("product")
        product = next((item for item in products if item.id == pid), None)
        if product is None and products:
            product = products[0]
        entry = None
        if product is not None:
            wanted = entries.get(product.id)
            entry = product.entry(wanted) if wanted else None
            if entry is None and product.entries:
                entry = product.entries[0]
        debug = controller.selection_debug(product, entry, self.state) if entry else None
        selection = {
            "product": product.id if product else None,
            "preset": entry.preset if entry else None,
            "entries": dict(entries),
            "debug": debug,
            "elf": None,
        }
        return product, entry, selection

    # ------------------------------------------------------------ 端点：selection / settings / env

    def set_selection(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        product_id = payload.get("product")
        if not isinstance(product_id, str) or not product_id.strip():
            raise WebError(400, "invalid_field", "缺少 product", {"field": "product"})
        product = next((item for item in self.products if item.id == product_id), None)
        if product is None:
            raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                           {"field": "product"})
        preset_provided = "preset" in payload
        preset = payload.get("preset")
        if preset is not None and not isinstance(preset, str):
            raise WebError(400, "invalid_field", "preset 必须是字符串或 null",
                           {"field": "preset"})
        if preset_provided:
            if preset:
                entry = product.entry(preset)
                if entry is None:
                    raise WebError(404, "entry_not_found",
                                   f"产品 {product_id} 没有 preset {preset!r}",
                                   {"field": "preset"})
            else:
                entry = None
        else:
            wanted = (self.state.get("entries") or {}).get(product_id)
            entry = product.entry(wanted) if wanted else None
            if entry is None and product.entries:
                entry = product.entries[0]
            preset = entry.preset if entry else None

        debug_payload = payload.get("debug")
        if debug_payload is not None and not isinstance(debug_payload, dict):
            raise WebError(400, "invalid_field", "debug 必须是对象", {"field": "debug"})
        if debug_payload is not None and entry is None:
            raise WebError(400, "invalid_field", "没有选中构建目标时不能保存探针设置",
                           {"field": "debug"})

        # 先校验 elf（避免先写 state 再 400 造成半更新）
        elfs = model.list_elfs(entry.binary_dir) if entry is not None else []
        raw_elf = payload.get("elf")
        chosen_elf = None
        if raw_elf is not None and raw_elf != "":
            if not isinstance(raw_elf, str):
                raise WebError(400, "invalid_field", "elf 必须是路径字符串或 null",
                               {"field": "elf"})
            target_resolved = Path(raw_elf)
            try:
                target_resolved = target_resolved.resolve()
            except OSError:
                pass
            matched = None
            for info in elfs:
                try:
                    if Path(info.path).resolve() == target_resolved:
                        matched = info
                        break
                except OSError:
                    continue
            if matched is None:
                raise WebError(400, "invalid_elf", f"elf 不在该目标的产物列表里：{raw_elf}",
                               {"field": "elf"})
            chosen_elf = str(matched.path)
        elif elfs:
            chosen_elf = str(elfs[0].path)

        written: list[str] = []
        with self.state_lock:
            self.state["product"] = product_id
            written.append("product")
            entries_state = self.state.setdefault("entries", {})
            if preset:
                entries_state[product_id] = preset
                written.append("entries")
            if debug_payload is not None and entry is not None:
                base = controller.selection_debug(product, entry, self.state)
                values = controller.normalize_debug_payload(debug_payload, base)
                controller.save_debug_state(self.state, product_id, preset, values)
                written.append("debug")
        self.save_state()
        debug = controller.selection_debug(product, entry, self.state) if entry else None
        return {
            "ok": True,
            "product": product_id,
            "preset": preset,
            "debug": debug,
            "state_written": written,
            "elfs": [controller.elf_to_dict(info) for info in elfs],
            "elf": chosen_elf,
            "generated_presets": controller.generated_presets_for(product, self.state),
            "entries": [controller.entry_to_dict(item) for item in product.entries],
            "warnings": list(product.warnings),
        }

    def get_settings(self, query: dict | None = None) -> dict:
        return {
            "ok": True,
            "settings": controller.settings_snapshot(self.state),
            "actions": controller.settings_actions(),
            "shortcuts_reserved": list(controller.SHORTCUTS_RESERVED),
        }

    def post_settings(self, payload: dict) -> dict:
        with self.state_lock:
            saved = controller.apply_settings_payload(self.state, payload)
        self.save_state()
        return {
            "ok": True,
            "saved_keys": saved,
            "settings": controller.settings_snapshot(self.state),
        }

    def get_env(self, query: dict | None = None) -> dict:
        query = query or {}
        product_id = query.get("product")
        if product_id:
            product = next((item for item in self.products if item.id == product_id), None)
            if product is None:
                raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                               {"field": "product"})
        else:
            product = self._state_product()
        payload = self._env_payload(product)
        return {"ok": True, **payload}

    # ------------------------------------------------------------ 端点：heartbeat

    def record_heartbeat(self) -> None:
        with self._guard:
            self.last_heartbeat = time.monotonic()
            self.heartbeat_seen = True

    def heartbeat(self, payload: dict | None = None) -> dict:
        self.record_heartbeat()
        return {"ok": True}

    def api_shutdown(self, payload: dict | None = None) -> dict:
        """POST /api/shutdown：先返回 200，再由独立线程触发优雅退出（契约 1.5）。"""
        self.request_shutdown("api", delay=0.05)
        return {"ok": True, "shutting_down": True}

    # ------------------------------------------------------------ 前台任务

    def _ensure_toolchain(self, product, emit):
        root = Path(product.root).resolve()
        with self._tc_lock:
            cached = self._tc_cache.get(root)
        if cached is None:
            emit("解析工具链…", "info")
            try:
                cached = self._resolve_toolchain(root)
            except (OSError, ValueError) as error:
                emit(f"工具链解析失败：{error}", "err")
                return None
            with self._tc_lock:
                self._tc_cache[root] = cached
        for tool in cached.all_tools():
            emit(f"  {tool.key:<18} {tool.expected:<14} "
                 f"{'OK' if tool.ok else '缺失/不符'}  {tool.path}", "info")
        if not cached.ok():
            emit("工具链不完整：打开「环境」页看详情，或运行安装脚本", "err")
            return None
        return cached

    @staticmethod
    def _dummy_toolchain(root: Path):
        """clean 不需要真实工具链；解析失败时用占位 Toolchain 让 ops.clean 可运行。"""
        def blank(key: str):
            return toolchain.Tool(key=key, expected="", path=Path(root) / key,
                                  ok=False, note="未安装")
        return toolchain.Toolchain(root=Path(root), lock_path=Path(root) / "toolchain.lock.json",
                                   cmake=blank("cmake"), ninja=blank("ninja"),
                                   gcc=blank("gcc"), gdb=blank("gdb"),
                                   openocd=blank("openocd"))

    def _make_ctx(self, job: dict, tc):
        product = job["product"]
        entry = job["entry"]
        base = product.debug_for(entry)
        values = job["debug_values"]
        debug = model.DebugConfig(
            interface=values.get("interface") or base.interface,
            transport=values.get("transport") or base.transport,
            target=values.get("target") or base.target,
            speed_khz=int(values.get("speedKHz") or base.speed_khz),
            cfg_path=base.cfg_path,
            note=base.note,
        )
        return ops.Context(
            tc=tc, product=product, entry=entry, debug=debug, env=tc.env(),
            elf=job.get("elf"), verify=bool(job.get("verify", True)),
            erase=bool(job.get("erase", False)),
            packet_enabled=bool(job.get("packet_enabled", True)),
            packet_root=job.get("packet_root"),
        )

    def start_job(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        kind = payload.get("kind")
        if not isinstance(kind, str) or kind not in JOB_KINDS:
            raise WebError(400, "invalid_kind", f"不支持的 job 类型：{kind!r}",
                           {"kind": kind, "allowed": list(JOB_KINDS)})

        product_id = payload.get("product")
        preset = payload.get("preset")
        if product_id is not None and not isinstance(product_id, str):
            raise WebError(400, "invalid_field", "product 必须是字符串",
                           {"field": "product"})
        if preset is not None and not isinstance(preset, str):
            raise WebError(400, "invalid_field", "preset 必须是字符串",
                           {"field": "preset"})
        if product_id:
            product = next((item for item in self.products if item.id == product_id), None)
            if product is None:
                raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                               {"field": "product"})
        else:
            product = self._state_product()
            if product is None:
                raise WebError(409, "no_target",
                               "还没有选目标：先在左边选工程，再在中间选构建目标。")
        if preset is not None:
            entry = product.entry(preset)
            if entry is None:
                raise WebError(404, "entry_not_found",
                               f"产品 {product.id} 没有 preset {preset!r}",
                               {"field": "preset"})
        else:
            wanted = (self.state.get("entries") or {}).get(product.id)
            entry = product.entry(wanted) if wanted else None
            if entry is None and product.entries:
                entry = product.entries[0]
            if entry is None:
                raise WebError(409, "no_target",
                               "还没有选目标：先在左边选工程，再在中间选构建目标。")

        options = payload.get("options")
        if options is None:
            options = {}
        if not isinstance(options, dict):
            raise WebError(400, "invalid_option", "options 必须是对象",
                           {"field": "options"})
        allowed_options = {"elf", "verify", "erase", "interface", "transport",
                           "target", "speed_khz", "speedKHz", "packet_enabled",
                           "packet_root"}
        unknown = [key for key in options if key not in allowed_options]
        if unknown:
            raise WebError(400, "invalid_option",
                           f"不支持的选项：{', '.join(unknown)}",
                           {"field": "options", "unknown": unknown})
        for flag in ("verify", "erase", "packet_enabled"):
            if flag in options and not isinstance(options[flag], bool):
                raise WebError(400, "invalid_option", f"{flag} 必须是布尔值",
                               {"field": f"options.{flag}"})

        # ELF 校验（同 /api/selection）
        elfs = model.list_elfs(entry.binary_dir)
        raw_elf = options.get("elf")
        elf_path = None
        if raw_elf is not None and raw_elf != "":
            if not isinstance(raw_elf, str):
                raise WebError(400, "invalid_option", "elf 必须是路径字符串或 null",
                               {"field": "options.elf"})
            try:
                target_resolved = Path(raw_elf).resolve()
            except OSError:
                target_resolved = Path(raw_elf)
            matched = None
            for info in elfs:
                try:
                    if Path(info.path).resolve() == target_resolved:
                        matched = info
                        break
                except OSError:
                    continue
            if matched is None:
                raise WebError(400, "invalid_elf", f"elf 不在该目标的产物列表里：{raw_elf}",
                               {"field": "options.elf"})
            elf_path = matched.path

        base_view = controller.selection_debug(product, entry, self.state)
        debug_input = {key: options[key] for key in
                       ("interface", "transport", "target", "speed_khz",
                        "speedKHz", "verify", "erase") if key in options}
        debug_values = controller.normalize_debug_payload(debug_input, base_view)

        default_enabled, default_root = firmware_packet.config_from_state(self.state)
        packet_enabled = options.get("packet_enabled", default_enabled)
        if "packet_root" in options:
            raw_root = options.get("packet_root")
            if raw_root is not None and not isinstance(raw_root, str):
                raise WebError(400, "invalid_option", "packet_root 必须是字符串",
                               {"field": "options.packet_root"})
            if raw_root is None or not raw_root.strip():
                packet_root = None
            else:
                packet_root = firmware_packet.resolve_root(raw_root)
        else:
            packet_root = default_root

        # 原子占用前台 job 锁 + 发布 job_started（锁内只做内存操作）
        with self._guard:
            if self.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            if self.busy:
                raise WebError(409, "busy", "当前还有操作在跑。")
            self.busy = True
            self._job_counter += 1
            job_id = f"job-{self._job_counter:04d}"
            started_mono = time.monotonic()
            started_at = time.time()
            self._job_started = started_mono
            try:
                artifact_before = (ops.artifact_signature(entry)
                                   if kind in ("compile", "compile_flash", "debug_all")
                                   else None)
            except OSError:
                artifact_before = None
            self._artifact_before = artifact_before
            with self._log_lock:
                self._errors = 0
                self._warnings = 0
            job = {
                "job_id": job_id, "kind": kind, "product": product, "entry": entry,
                "debug_values": debug_values, "elf": elf_path,
                "verify": bool(debug_values["verify"]),
                "erase": bool(debug_values["erase"]),
                "packet_enabled": bool(packet_enabled), "packet_root": packet_root,
                "started_mono": started_mono, "started_at": started_at,
                "log_file": None,
            }
            self.current_job = job
            if hasattr(self.runner, "reset_cancel"):
                try:
                    self.runner.reset_cancel()
                except Exception:  # noqa: BLE001
                    pass
            # 启动前写回探针设置（对齐 ui.py:1143）
            try:
                with self.state_lock:
                    controller.save_debug_state(self.state, product.id, entry.preset,
                                                debug_values)
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
            self.bus.flush_logs()
            self.bus.publish("job_started", {
                "job_id": job_id, "kind": kind, "product": product.id,
                "preset": entry.preset, "started_at": started_at,
            })
        try:
            self.save_state()
        except WebError as error:
            self.emit_log(f"读写状态失败：{error.message}", "warn", job_id=job_id)
        log_path = self._open_log_file(JOB_TITLES[kind])
        job["log_file"] = str(log_path) if log_path else None
        self.emit_log(
            f"===== {JOB_TITLES[kind]} · {product.display_name} / {entry.preset} =====",
            "cmd", job_id=job_id)
        thread = threading.Thread(target=self._job_worker, args=(job,), daemon=True,
                                  name=f"web-job-{job_id}")
        self._job_thread = thread
        thread.start()
        return {
            "ok": True, "job_id": job_id, "kind": kind, "product": product.id,
            "preset": entry.preset, "started_at": started_at,
            "log_file": job["log_file"],
        }

    def _job_worker(self, job: dict) -> None:
        job_id = job["job_id"]
        result = 1

        def emit(text: str, tag: str = "out") -> None:
            self.emit_log(text, tag, job_id=job_id)

        try:
            product = job["product"]
            entry = job["entry"]
            kind = job["kind"]
            if kind == "clean":
                try:
                    tc = self._get_toolchain(Path(product.root))
                except (OSError, ValueError):
                    tc = self._dummy_toolchain(Path(product.root))
                ctx = self._make_ctx(job, tc)
                result = ops.clean(ctx, self.runner, emit)
            else:
                tc = self._ensure_toolchain(product, emit)
                if tc is None:
                    result = 4
                else:
                    ctx = self._make_ctx(job, tc)
                    if kind == "configure":
                        result = ops.configure(ctx, self.runner, emit)
                    elif kind == "compile":
                        result = ops.compile_only(ctx, self.runner, emit)
                    elif kind == "flash":
                        result = ops.flash(ctx, self.runner, emit)
                    elif kind == "compile_flash":
                        result = ops.compile_flash(ctx, self.runner, emit)
                    elif kind == "debug":
                        result = self._debug_worker(ctx, emit, flash_first=False)
                    elif kind == "debug_all":
                        result = self._debug_worker(ctx, emit, flash_first=True)
                    elif kind == "test":
                        result = self._test_connection(ctx, emit)
                    else:
                        emit(f"未知操作 {kind}", "err")
        except Exception as error:  # noqa: BLE001 - 任务异常必须兜住并发 job_done
            self._log_exception(error)
            emit(f"操作异常：{error!r}", "err")
            result = 1
        finally:
            self._finish_job(job, result)

    def _debug_worker(self, ctx: ops.Context, emit, flash_first: bool) -> int:
        """等价 ui.py:1191-1213：写 launch 配置 + 外层工作区同步 + 打开 VS Code。"""
        if flash_first:
            rc = ops.compile_flash(ctx, self.runner, emit)
            if rc:
                return rc
        name, error = vscode_gen.ensure_debug_config(
            ctx.product, ctx.entry, self.cache_dir(), self.state)
        if name is None:
            emit(error or "无法生成 VS Code 调试配置", "err")
            return 4
        emit(f"已写入 VS Code 调试配置：{name}", "info")
        try:
            vscode_workspace.sync(ctx.product, self.state, emit, tc=ctx.tc)
        except Exception as error:  # noqa: BLE001
            emit(f"外层工作区同步失败：{error}", "warn")
        if runner.port_open(3333):
            emit("注意：本地 3333 端口已被占用，VS Code 启动 OpenOCD 会失败；先关掉残留的 OpenOCD", "warn")
        if not runner.open_vscode(ctx.product.root):
            emit("没有找到 VS Code 的 code 命令；请手动打开产品目录，选择调试配置「" + name + "」", "warn")
            return 5
        emit(f"已打开 VS Code：{ctx.product.root}", "ok")
        emit(f"在 VS Code 里按 F5（或 Ctrl+Shift+D 选「{name}」）开始源码调试", "info")
        return 0

    def _test_connection(self, ctx: ops.Context, emit) -> int:
        """等价 ui.py:1215-1227：openocd -f cfg -c init -c shutdown。"""
        cfg, generated = commands.ensure_openocd_cfg(
            ctx.debug, self.cache_dir(), f"{ctx.product.id}-{ctx.entry.preset}")
        emit(f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}", "info")
        argv = [str(ctx.tc.openocd.path), "-f", str(cfg), "-c", "init", "-c", "shutdown"]
        emit(commands.display(argv), "cmd")
        rc = self.runner.run_blocking(argv, ctx.workdir, ctx.env,
                                      lambda line: emit(line, "out"))
        if rc == 0:
            emit("探针连接正常", "ok")
        else:
            emit("探针没有连上：检查 USB 线、驱动和接口选择", "err")
        return rc

    # ------------------------------------------------------------ 选项字节

    def _option_target(self, data: dict):
        """按当前选择或请求里的 product/preset 定位目标；复用 job 的定位规则。"""
        product_id = data.get("product")
        preset = data.get("preset")
        if product_id is not None and not isinstance(product_id, str):
            raise WebError(400, "invalid_field", "product 必须是字符串",
                           {"field": "product"})
        if preset is not None and not isinstance(preset, str):
            raise WebError(400, "invalid_field", "preset 必须是字符串",
                           {"field": "preset"})
        if product_id:
            product = next((item for item in self.products if item.id == product_id), None)
            if product is None:
                raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                               {"field": "product"})
        else:
            product = self._state_product()
            if product is None:
                raise WebError(409, "no_target",
                               "还没有选目标：先在左边选工程，再在中间选构建目标。")
        if preset is not None:
            entry = product.entry(preset)
            if entry is None:
                raise WebError(404, "entry_not_found",
                               f"产品 {product.id} 没有 preset {preset!r}",
                               {"field": "preset"})
        else:
            wanted = (self.state.get("entries") or {}).get(product.id)
            entry = product.entry(wanted) if wanted else None
            if entry is None and product.entries:
                entry = product.entries[0]
            if entry is None:
                raise WebError(409, "no_target",
                               "还没有选目标：先在左边选工程，再在中间选构建目标。")
        return product, entry

    def _option_debug(self, product, entry) -> model.DebugConfig:
        """取当前探针配置（.gui-state 覆盖后的值），cfg_path 仍用产品自带配置。"""
        base = product.debug_for(entry)
        values = controller.selection_debug(product, entry, self.state)
        return model.DebugConfig(
            interface=values.get("interface") or base.interface,
            transport=values.get("transport") or base.transport,
            target=values.get("target") or base.target,
            speed_khz=int(values.get("speed_khz") or base.speed_khz),
            cfg_path=base.cfg_path,
            note=base.note,
        )

    def _option_toolchain(self, product):
        try:
            tc = self._get_toolchain(Path(product.root))
        except (OSError, ValueError) as error:
            raise WebError(409, "toolchain_missing",
                           f"工具链解析失败：{error}", {"tool": "openocd"}) from None
        if not getattr(tc.openocd, "ok", False):
            raise WebError(409, "toolchain_missing",
                           "OpenOCD 未安装或版本不符：请先在「环境」页安装/修复工具链",
                           {"tool": "openocd"})
        return tc

    @staticmethod
    def _option_family(product, entry, debug):
        family = option_bytes.family_for_target(debug.target)
        if family is None:
            raise WebError(
                400, "unsupported_target",
                f"暂不支持该芯片系列的选项字节：{debug.target}（仅支持 STM32G0/G4/H7）",
                {"target": debug.target})
        return family

    def _option_prepare(self, data: dict):
        """解析目标/工具链/OpenOCD 配置；不占用 busy，不触碰硬件。"""
        product, entry = self._option_target(data)
        debug = self._option_debug(product, entry)
        family = self._option_family(product, entry, debug)
        tc = self._option_toolchain(product)
        cfg, generated = commands.ensure_openocd_cfg(
            debug, self.cache_dir(), f"{product.id}-{entry.preset}")
        return product, entry, debug, family, tc, cfg, generated

    def _option_run(self, tc, product, argv: list[str]) -> tuple[int, str]:
        """执行一次 OpenOCD 命令并把输出既写日志又返回给解析器。"""
        lines: list[str] = []
        self.emit_log(commands.display(argv), "cmd")

        def on_line(line: str) -> None:
            lines.append(line)
            self.emit_log(line, "out")

        rc = self.runner.run_blocking(argv, product.root, tc.env(), on_line)
        self.emit_log(f"[返回码 {rc}]", "ok" if rc == 0 else "err")
        return rc, "\n".join(lines)

    @staticmethod
    def _option_acquire(session) -> bool:
        """占用前台 busy 锁（与编译/烧录互斥）；返回本次是否成功占用。"""
        with session._guard:
            if session.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            if session.busy:
                raise WebError(409, "busy", "当前还有操作在跑。")
            session.busy = True
            session.current_job = None
        return True

    def _option_release(self) -> None:
        with self._guard:
            self.busy = False
            self.current_job = None

    def _option_read_locked(self, product, entry, family, tc, cfg) -> dict:
        """已在 busy 锁内：执行读取并解析；失败抛 WebError(502)。"""
        argv = option_bytes.read_argv(str(tc.openocd.path), str(cfg), family)
        rc, output = self._option_run(tc, product, argv)
        if rc != 0:
            hint = option_bytes.error_hint(output)
            message = f"选项字节读取失败（OpenOCD 返回码 {rc}）"
            if hint:
                message += f"：{hint}"
            raise WebError(502, "option_read_failed", message,
                           {"rc": rc, "output": output[-3000:]})
        try:
            values = option_bytes.parse_read_output(output, family)
        except ValueError as error:
            raise WebError(502, "option_read_failed", f"选项字节读取结果解析失败：{error}",
                           {"output": output[-3000:]}) from None
        device = option_bytes.parse_device_info(output)
        return {
            "ok": True,
            "product": product.id,
            "preset": entry.preset,
            "family": family["key"],
            "family_label": family["label"],
            "target": self._option_debug(product, entry).target,
            "device": device,
            "registers": option_bytes.decode_registers(family, values, device),
            "read_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "timestamp": time.time(),
        }

    def option_read(self, query: dict | None = None) -> dict:
        query = query or {}
        product, entry, _debug, family, tc, cfg, generated = self._option_prepare(query)
        acquired = False
        try:
            acquired = self._option_acquire(self)
            self.emit_log(
                f"===== 读取选项字节 · {product.display_name} / {entry.preset} =====",
                "cmd")
            self.emit_log(
                f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}",
                "info")
            result = self._option_read_locked(product, entry, family, tc, cfg)
            self.emit_log(
                f"已读取 {len(result['registers'])} 个选项寄存器"
                f"（{family['label']}）", "ok")
            return result
        finally:
            if acquired:
                self._option_release()

    def _option_backup(self, product, entry, family, debug, current: dict[str, int],
                       changes: dict[str, int], apply: bool) -> Path:
        """写入前把当前值落盘备份；备份失败则中止写入，避免无法回退。"""
        folder = self.cache_dir() / "backups" / "option-bytes"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_product = re.sub(r"[^\w.-]+", "_", product.id) or "product"
        safe_preset = re.sub(r"[^\w.-]+", "_", entry.preset) or "preset"
        path = folder / f"{safe_product}-{safe_preset}-{stamp}.json"
        counter = 1
        while path.exists():
            path = folder / f"{safe_product}-{safe_preset}-{stamp}-{counter}.json"
            counter += 1
        backup = {
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "product": product.id,
            "preset": entry.preset,
            "family": family["key"],
            "target": debug.target,
            "apply": bool(apply),
            "registers": {key: int(value) & 0xFFFFFFFF for key, value in current.items()},
            "changes": {key: int(value) & 0xFFFFFFFF for key, value in changes.items()},
            "note": "写入前自动备份；数值为选项字节寄存器原始 32 位值",
        }
        try:
            path.write_text(json.dumps(backup, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        except OSError as error:
            raise WebError(500, "backup_failed",
                           f"写入前备份当前选项字节失败，已中止写入：{error}",
                           {"path": str(path)}) from None
        return path

    def option_write(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        if payload.get("confirm") is not True:
            raise WebError(409, "confirm_required",
                           "修改选项字节有风险，请确认后再写入", {"field": "confirm"})
        raw_registers = payload.get("registers")
        if not isinstance(raw_registers, dict) or not raw_registers:
            raise WebError(409, "nothing_to_change", "没有要修改的选项字节",
                           {"field": "registers"})
        raw_expected = payload.get("expected")
        if not isinstance(raw_expected, dict):
            raise WebError(400, "invalid_field",
                           "expected 必须是读取时得到的选项寄存器对象",
                           {"field": "expected"})
        apply = payload.get("apply", True)
        if not isinstance(apply, bool):
            raise WebError(400, "invalid_field", "apply 必须是布尔值", {"field": "apply"})
        product, entry, debug, family, tc, cfg, generated = self._option_prepare(payload)
        # 先校验寄存器名和取值范围，避免占用 busy 后才发现参数错误。
        requested: dict[str, int] = {}
        for key, value in raw_registers.items():
            if not isinstance(key, str) or option_bytes.register_by_key(family, key) is None:
                raise WebError(400, "invalid_field", f"未知的选项寄存器：{key}",
                               {"field": "registers"})
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 0 or value > 0xFFFFFFFF:
                raise WebError(400, "invalid_field",
                               f"{key} 必须是 0..0xFFFFFFFF 的整数",
                               {"field": f"registers.{key}"})
            requested[key] = value
        expected: dict[str, int] = {}
        for register in family["registers"]:
            key = register["key"]
            if key not in raw_expected:
                raise WebError(400, "invalid_field",
                               f"expected 缺少寄存器 {key}（请先完整读取一次）",
                               {"field": "expected"})
            value = raw_expected[key]
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 0 or value > 0xFFFFFFFF:
                raise WebError(400, "invalid_field",
                               f"expected.{key} 必须是 0..0xFFFFFFFF 的整数",
                               {"field": f"expected.{key}"})
            expected[key] = value

        acquired = False
        try:
            acquired = self._option_acquire(self)
            self.emit_log(
                f"===== 写入选项字节 · {product.display_name} / {entry.preset} =====",
                "cmd")
            self.emit_log(
                f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}",
                "info")
            # 写入前重新读取，既用于校验当前值未变化，也用于备份当前值。
            current_result = self._option_read_locked(product, entry, family, tc, cfg)
            current = {item["key"]: int(item["value"]) & 0xFFFFFFFF
                       for item in current_result["registers"]}
            changed_expected = [
                key for key in (register["key"] for register in family["registers"])
                if current.get(key) != expected.get(key)
            ]
            if changed_expected:
                raise WebError(409, "option_changed",
                               "目标芯片的选项字节已变化，请重新读取后再修改",
                               {"registers": changed_expected,
                                "current": current})
            changes: dict[str, int] = {}
            effective: dict[str, int] = dict(current)
            for key, value in requested.items():
                register = option_bytes.register_by_key(family, key)
                masked = value & int(register["write_mask"]) & 0xFFFFFFFF
                if (current[key] & int(register["write_mask"])) != masked:
                    changes[key] = masked
                    effective[key] = (current[key] & ~int(register["write_mask"]) & 0xFFFFFFFF) | masked
            if not changes:
                raise WebError(409, "nothing_to_change", "没有需要写入的改动",
                               {"field": "registers"})
            # RDP 安全复核：Level2 需显式确认；Level1→Level0 会触发全片擦除，需确认；
            # 处于 Level2 时直接拒绝任何写入。
            rdp = option_bytes.rdp_field(family)
            if rdp is not None:
                rdp_register = next(reg for reg in family["registers"]
                                    if rdp in reg.get("fields", []))
                old_rdp = option_bytes.field_value(rdp, current[rdp_register["key"]])
                new_rdp = option_bytes.field_value(rdp, effective[rdp_register["key"]])
                if old_rdp == option_bytes.RDP_LEVEL2:
                    raise WebError(409, "rdp_level2_locked",
                                   "目标处于 RDP Level 2（0xCC），选项字节不可再修改",
                                   {"rdp": old_rdp})
                if new_rdp == option_bytes.RDP_LEVEL2 and payload.get("confirm_level2") is not True:
                    raise WebError(409, "confirm_level2_required",
                                   "将 RDP 设为 Level 2 后芯片将永久无法解锁/调试，需明确确认后才能写入",
                                   {"field": "confirm_level2"})
                if (old_rdp in option_bytes.RDP_LEVEL1_VALUES
                        and new_rdp == option_bytes.RDP_LEVEL0
                        and payload.get("confirm_erase") is not True):
                    raise WebError(409, "confirm_erase_required",
                                   "从 RDP Level 1 降到 Level 0 会触发全片擦除，需确认后才能写入",
                                   {"field": "confirm_erase"})
            backup_path = self._option_backup(
                product, entry, family, debug, current, changes, apply)
            self.emit_log(f"写入前已备份当前选项字节：{backup_path}", "info")
            argv = option_bytes.write_argv(
                str(tc.openocd.path), str(cfg), family, changes, apply=apply)
            rc, output = self._option_run(tc, product, argv)
            if rc != 0:
                hint = option_bytes.error_hint(output)
                message = f"选项字节写入失败（OpenOCD 返回码 {rc}）"
                if hint:
                    message += f"：{hint}"
                raise WebError(502, "option_write_failed", message,
                               {"rc": rc, "output": output[-3000:],
                                "backup_path": str(backup_path)})
            self.emit_log(
                f"选项字节已写入 {len(changes)} 个寄存器"
                f"（{family['label']}{'，已加载并复位' if apply else '，未立即加载'}）；"
                f"备份：{backup_path}", "ok")
            return {
                "ok": True,
                "product": product.id,
                "preset": entry.preset,
                "family": family["key"],
                "family_label": family["label"],
                "changes": changes,
                "backup_path": str(backup_path),
                "applied": bool(apply),
                "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "output": output[-3000:],
            }
        finally:
            if acquired:
                self._option_release()

    def _finish_job(self, job: dict, result: int) -> None:
        job_id = job["job_id"]
        elapsed = time.monotonic() - job["started_mono"]
        product = job["product"]
        entry = job["entry"]
        unchanged = False
        try:
            unchanged = (result == 0 and self._artifact_before is not None
                         and ops.artifact_signature(entry) == self._artifact_before)
        except OSError:
            unchanged = False
        changed = self._artifact_before is not None and not unchanged
        if result == 0:
            self.emit_log(f"===== 完成（{elapsed:.1f}s）=====", "ok", job_id=job_id)
        else:
            self.emit_log(f"===== 失败（返回码 {result}，{elapsed:.1f}s）=====",
                          "err", job_id=job_id)
        if unchanged:
            elfs = model.list_elfs(entry.binary_dir)
            stamp = (f"，仍是 {time.strftime('%m-%d %H:%M', time.localtime(elfs[0].mtime))} 的那份"
                     if elfs else "")
            self.emit_log(
                "没有重新链接：源码和 Git 状态都没有变化，现有产物已是最新" + stamp +
                "。改了源码再编译、或先「清理构建目录」再编译，才会生成新的产物时间。",
                "info", job_id=job_id)
        with self._log_lock:
            errors = self._errors
            warnings = self._warnings
        self._close_log_handle()
        payload = {
            "job_id": job_id,
            "kind": job["kind"],
            "rc": int(result),
            "elapsed": round(elapsed, 3),
            "product": product.id,
            "preset": entry.preset,
            "artifact_changed": bool(changed),
            "artifact_unchanged": bool(unchanged),
            "errors": int(errors),
            "warnings": int(warnings),
            "log_file": job.get("log_file"),
            "finished_at": time.time(),
            "extra": copy.deepcopy(job.get("extra") or {}),
        }
        # 冻结决定 #14：merge_flash 先发 merge_flash_done（业务字段），再发
        # job_done（解锁/计时）；控制事件前先 flush 日志批次保证顺序。
        merge_done = job.get("merge_flash_done")
        if job["kind"] == "merge_flash" and merge_done is not None:
            event_payload = {
                "job_id": job_id,
                "ok": bool(merge_done.get("ok")),
                "message": merge_done.get("message", ""),
                "dump": merge_done.get("dump", ""),
                "product": product.id,
                "preset": entry.preset,
                "elapsed": round(elapsed, 3),
            }
            self.publish_control("merge_flash_done", event_payload)
        # 锁内发布 job_done 并释放 busy：客户端收到事件后立刻发新 job 不会撞 409
        with self._guard:
            self.bus.flush_logs()
            self.bus.publish("job_done", payload)
            self.busy = False
            self.current_job = None
            self._artifact_before = None
        try:
            self.save_state()
        except WebError as error:
            self.emit_log(f"保存状态失败：{error.message}", "warn")
        if job["kind"] in ("compile", "configure", "compile_flash", "debug_all"):
            self._emit_env_event(product, "job_done")

    def cancel_job(self, payload: dict | None = None) -> dict:
        payload = payload or {}
        requested_id = payload.get("job_id") if isinstance(payload, dict) else None
        with self._guard:
            had_job = self.current_job is not None
            job_id = self.current_job["job_id"] if had_job else None
        if requested_id is not None and job_id is not None and requested_id != job_id:
            raise WebError(409, "job_mismatch",
                           f"当前任务是 {job_id}，不是 {requested_id}",
                           {"job_id": job_id})
        try:
            killed = bool(self.runner.cancel())
        except Exception as error:  # noqa: BLE001
            self._log_exception(error)
            killed = False
        cancelled = bool(killed or had_job)
        message = "已中断当前操作" if (had_job or killed) else "没有正在运行的操作"
        return {
            "ok": True,
            "had_job": had_job,
            "job_id": job_id,
            "killed": killed,
            "cancelled": cancelled,
            "message": message,
        }

    # ------------------------------------------------------------ 工具链安装

    def _start_install_internal(self, product, offline_dir: Path | None) -> dict:
        with self._guard:
            if self.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            if self._installing:
                raise WebError(409, "install_busy", "工具链已经在装了，看日志。")
            if product is None:
                raise WebError(409, "no_product", "先在 products.json 里登记一个工程。")
            self._installing = True
            self._install_counter += 1
            install_id = f"install-{self._install_counter:04d}"
            stop = threading.Event()
            self.install_stop = stop
            self._install_id = install_id
            self._install_product = product
            started_at = time.time()
            thread = threading.Thread(
                target=self._toolchain_install_worker,
                args=(product, install_id, stop, offline_dir), daemon=True,
                name=f"web-install-{install_id}")
            self._install_thread = thread
        thread.start()
        return {"ok": True, "accepted": True, "install_id": install_id,
                "product": product.id, "started_at": started_at}

    def start_toolchain_install(self, payload: dict | None = None) -> dict:
        payload = payload or {}
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        product_id = payload.get("product")
        if product_id is not None and not isinstance(product_id, str):
            raise WebError(400, "invalid_field", "product 必须是字符串",
                           {"field": "product"})
        offline_raw = payload.get("offline_dir")
        if offline_raw is not None and not isinstance(offline_raw, str):
            raise WebError(400, "invalid_field", "offline_dir 必须是字符串",
                           {"field": "offline_dir"})
        if product_id:
            product = next((item for item in self.products if item.id == product_id), None)
            if product is None:
                raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                               {"field": "product"})
        else:
            product = self._state_product()
        with self._guard:
            if self._installing:
                raise WebError(409, "install_busy", "工具链已经在装了，看日志。")
        if product is None:
            raise WebError(409, "no_product", "先在 products.json 里登记一个工程。")
        offline = (Path(offline_raw) if offline_raw and offline_raw.strip() else None)
        if offline is not None and not offline.is_absolute():
            offline = (self.registry.base_dir / offline).resolve()
        return self._start_install_internal(product, offline)

    def _toolchain_install_worker(self, product, install_id: str, stop,
                                  offline_dir: Path | None) -> None:
        def emit(text: str, tag: str = "out") -> None:
            self.emit_log(text, tag)

        def progress(percent, text: str = "") -> None:
            self.bus.publish("progress", {
                "install_id": install_id,
                "percent": percent,
                "text": text,
            })

        rc = 1
        try:
            rc = toolchain_install.install(
                product_root=Path(product.root), emit=emit, stop=stop,
                offline_dir=offline_dir, progress=progress)
        except Exception as error:  # noqa: BLE001 - 安装异常不能让服务挂掉
            self._log_exception(error)
            emit(f"安装异常：{error!r}", "err")
            rc = 1
        with self._guard:
            self._installing = False
            self._install_product = None
        if rc == 0:
            emit("工具链安装完成", "ok")
            message = "工具链安装完成"
        elif rc == 3:
            emit("工具链安装已取消", "warn")
            message = "工具链安装已取消"
        else:
            message = "工具链安装失败，检查网络或离线目录后重试"
            emit(message, "err")
        self.publish_control("toolchain_done", {
            "install_id": install_id, "rc": int(rc),
            "product": product.id, "message": message,
        })
        if rc == 0:
            self.invalidate_toolchain_cache()
            self._emit_env_event(self._state_product() or product, "toolchain_done")
            tc = None
            try:
                tc = self._resolve_toolchain(Path(product.root))
            except (OSError, ValueError) as error:
                emit(f"工具链解析失败：{error}", "warn")
            controller.sync_vscode_settings(self.products, self.cache_dir(), tc=tc,
                                            emit=emit)

    def cancel_toolchain_install(self, payload: dict | None = None) -> dict:
        with self._guard:
            installing = self._installing
            install_id = self._install_id if installing else None
            stop = self.install_stop if installing else None
        if installing and stop is not None:
            stop.set()
            return {"ok": True, "requested": True, "installing": True,
                    "install_id": install_id}
        return {"ok": True, "requested": False, "installing": False}

    # ------------------------------------------------------------ skills 同步

    def _start_skills_internal(self, *, auto: bool, root: Path | None) -> dict:
        with self._guard:
            if self.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            if self._skills_running:
                raise WebError(409, "skills_busy", "正在同步，看日志。")
        if root is None:
            roots = controller.skills_roots(self.registry, self.products)
            root = skills_sync.find_repo(roots, self.state.get("skills_root"))
            if root is None:
                old = skills_sync.find_old_dir(roots)
                hint = f"（检测到旧目录 {old}，请改用 botyard-skills）" if old else ""
                raise WebError(404, "skills_repo_not_found",
                               f"未找到 botyard-skills 仓库{hint}",
                               {"old_dir": str(old) if old else None})
            root = Path(root).resolve()
        with self._guard:
            if self._skills_running:
                raise WebError(409, "skills_busy", "正在同步，看日志。")
            self._skills_running = True
            self._skills_counter += 1
            task_id = f"skills-{self._skills_counter:04d}"
            thread = threading.Thread(
                target=self._skills_worker,
                args=(task_id, auto, root, list(self.products)), daemon=True,
                name=f"web-skills-{task_id}")
            self._skills_thread = thread
        thread.start()
        return {"ok": True, "accepted": True, "task_id": task_id,
                "auto": auto, "root": str(root)}

    def start_skills_sync(self, payload: dict | None = None) -> dict:
        payload = payload or {}
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        with self._guard:
            if self._skills_running:
                raise WebError(409, "skills_busy", "正在同步，看日志。")
        auto = payload.get("auto", False)
        if not isinstance(auto, bool):
            raise WebError(400, "invalid_field", "auto 必须是布尔值", {"field": "auto"})
        root_raw = payload.get("root")
        root: Path | None = None
        if root_raw is not None:
            if not isinstance(root_raw, str) or not root_raw.strip():
                raise WebError(400, "invalid_field", "root 必须是非空字符串",
                               {"field": "root"})
            candidate = Path(root_raw).expanduser()
            if not candidate.is_absolute():
                candidate = self.registry.base_dir / candidate
            try:
                candidate = candidate.resolve()
            except OSError:
                pass
            if not candidate.is_dir() or not skills_sync.is_skills_repo(candidate):
                raise WebError(400, "not_skills_repo",
                               "这个目录不是 botyard-skills（缺少 "
                               "skills/active/keil-to-cmake/scripts/sync-project.py）。",
                               {"field": "root", "path": str(candidate)})
            root = candidate
            with self.state_lock:
                self.state["skills_root"] = str(root)
            self.save_state()
        return self._start_skills_internal(auto=auto, root=root)

    def _skills_worker(self, task_id: str, auto: bool, root: Path,
                       products: list[model.Product]) -> None:
        skipped: str | None = None
        summary: dict | None = None

        def emit(text: str, tag: str = "out") -> None:
            self.emit_log(text, tag)

        def finish(skipped_value, summary_value):
            nonlocal skipped, summary
            skipped = skipped_value
            summary = summary_value
            with self._guard:
                self.bus.flush_logs()
                self.bus.publish("skills_done", {
                    "task_id": task_id, "auto": auto,
                    "skipped": skipped, "summary": summary,
                })
                self._skills_running = False

        try:
            emit("===== 检查 botyard-skills =====", "cmd")
            emit(f"找到 botyard-skills：{root}", "info")
            if auto:
                if skills_sync.repo_dirty(root):
                    emit("botyard-skills 有未提交修改，跳过自动同步", "info")
                    emit("botyard-skills 同步：没有执行", "info")
                    finish("dirty", None)
                    return
                try:
                    code, out, err = gitops.run(root, "fetch", "--all", "--prune",
                                                timeout=60)
                except gitops.GitError as error:
                    code, out, err = 1, "", str(error)
                if code != 0:
                    emit(f"检查更新失败（网络？）：{err or out}", "info")
                    behind = 0
                else:
                    behind = skills_sync.behind_count(root)
                lock_changed = skills_sync.lock_differs(root)
                if behind <= 0 and not lock_changed:
                    emit("botyard-skills 已是最新，跳过自动同步", "info")
                    emit("botyard-skills 同步：没有执行", "info")
                    finish("up_to_date", None)
                    return
                locks = "，锁表有变化" if lock_changed else ""
                emit(f"发现 botyard-skills 更新（{behind} 个提交{locks}），自动同步…", "info")
            try:
                summary = skills_sync.sync(root, products, emit, do_pull=True)
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
                emit(f"同步 botyard-skills 异常：{error!r}", "err")
                summary = None
            if summary is None:
                emit("botyard-skills 同步：没有执行", "info")
            else:
                items = summary.get("products") or []
                total = len(items)
                ok = sum(1 for item in items if item and item[1])
                resolved_n = len(summary.get("resolved_products") or [])
                resolve_note = (f"；合并保留本地修改 {resolved_n} 个（已备份）"
                                if resolved_n else "")
                tag = "ok" if not summary.get("errors") else "warn"
                emit(
                    f"botyard-skills 同步完成：产品 {ok}/{total}{resolve_note}；"
                    f"锁表{'已更新' if summary.get('lock_changed') else '未变'}；"
                    f"skills 安装{'完成' if summary.get('installed') else '未完成'}", tag)
                with self.state_lock:
                    self.state["skills_last"] = time.strftime("%Y-%m-%d %H:%M:%S")
                try:
                    self.save_state()
                except WebError as error:
                    emit(f"保存状态失败：{error.message}", "warn")
                self.invalidate_toolchain_cache()
            products_changed = bool(summary and summary.get("products"))
            finish(skipped, summary)
            if summary is not None:
                if products_changed:
                    try:
                        result = self._reload_products_locked(write_kinds=True,
                                                              emit_logs=True)
                        if result is not None:
                            self._broadcast_products_changed("skills", "", None)
                    except Exception as error:  # noqa: BLE001
                        self._log_exception(error)
                        emit(f"加载产品失败：{error!r}", "err")
                self._emit_env_event(self._state_product(), "skills_done")
        except Exception as error:  # noqa: BLE001 - 同步异常兜底
            self._log_exception(error)
            emit(f"同步 botyard-skills 异常：{error!r}", "err")
            finish(skipped, None)

    # ------------------------------------------------------------ 端点：fs/list

    def _resolve_user_path(self, text: str) -> Path:
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = self.registry.base_dir / path
        return path.resolve()

    @staticmethod
    def _drives() -> list[str]:
        if platform.system() == "Windows":
            return [f"{chr(code)}:\\" for code in range(ord("A"), ord("Z") + 1)
                    if os.path.exists(f"{chr(code)}:\\")]
        home = Path.home()
        return ["/", str(home)] if str(home) != "/" else ["/"]

    def fs_list(self, query: dict | None = None) -> dict:
        query = query or {}
        raw_path = query.get("path")
        if raw_path is not None:
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise WebError(400, "invalid_field", "path 不能为空", {"field": "path"})
            if "\x00" in raw_path:
                raise WebError(400, "invalid_field", "path 含非法字符", {"field": "path"})
            try:
                path = self._resolve_user_path(raw_path)
            except OSError as error:
                raise WebError(400, "invalid_path", f"路径无效：{error}") from None
        else:
            path = Path.home().resolve()
        mode = query.get("mode") or "dirs"
        if mode not in ("dirs", "files", "all"):
            raise WebError(400, "invalid_field", "mode 只能是 dirs / files / all",
                           {"field": "mode", "value": mode})
        exclude_raw = str(query.get("exclude_registered", "") or "").strip().lower()
        exclude_registered = exclude_raw in ("1", "true", "yes", "on")
        max_raw = query.get("max_entries")
        if max_raw is None or max_raw == "":
            max_entries = 2000
        else:
            try:
                max_entries = int(str(max_raw))
            except ValueError:
                raise WebError(400, "invalid_field", "max_entries 必须是整数",
                               {"field": "max_entries"}) from None
            if max_entries <= 0:
                raise WebError(400, "invalid_field", "max_entries 必须大于 0",
                               {"field": "max_entries"})
            max_entries = min(max_entries, 5000)
        if not path.exists():
            raise WebError(404, "file_not_found", f"路径不存在：{path}",
                           {"path": str(path)})
        if not path.is_dir():
            raise WebError(400, "invalid_path", f"不是目录：{path}", {"path": str(path)})
        try:
            entries = list(path.iterdir())
        except PermissionError:
            raise WebError(403, "permission_denied", f"没有权限读取：{path}",
                           {"path": str(path)}) from None
        except OSError as error:
            raise WebError(403, "permission_denied", f"无法读取目录：{error}") from None
        registered_set: set[Path] = set()
        try:
            registered_set = {Path(root).resolve() for root in self.registry.product_roots()}
        except OSError:
            registered_set = set()
        dirs: list[dict] = []
        files: list[dict] = []
        for entry in entries:
            try:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    if mode not in ("dirs", "all"):
                        continue
                    resolved = entry.resolve()
                    is_registered = resolved in registered_set
                    broken = model.broken_worktree(entry)
                    if exclude_registered and (is_registered or broken):
                        continue
                    dirs.append({
                        "name": entry.name,
                        "path": str(resolved),
                        "registered": bool(is_registered),
                        "broken_worktree": bool(broken),
                    })
                else:
                    if mode not in ("files", "all"):
                        continue
                    try:
                        stat = entry.stat()
                    except OSError:
                        continue
                    files.append({
                        "name": entry.name,
                        "path": str(entry.resolve()),
                        "size": int(stat.st_size),
                        "mtime": float(stat.st_mtime),
                        "is_artifact": entry.suffix.lower() in (".bin", ".hex"),
                    })
            except OSError:
                continue
        dirs.sort(key=lambda item: item["name"].casefold())
        files.sort(key=lambda item: item["name"].casefold())
        truncated = False
        if len(dirs) + len(files) > max_entries:
            truncated = True
            dirs = dirs[:max_entries]
            remaining = max_entries - len(dirs)
            files = files[:remaining] if remaining > 0 else []
            if mode == "dirs":
                files = []
        return {
            "ok": True,
            "path": str(path),
            "parent": str(path.parent),
            "roots": self._drives(),
            "mode": mode,
            "dirs": dirs,
            "files": files,
            "truncated": truncated,
        }

    # ------------------------------------------------------------ 端点：open

    def _allowed_roots(self) -> list[Path]:
        roots: set[Path] = set()
        for product in self.products:
            try:
                roots.add(Path(product.root).resolve())
            except OSError:
                continue
        try:
            roots.add(Path(self.registry.base_dir).resolve())
            roots.add(Path(self.cache_dir()).resolve())
        except OSError:
            pass
        try:
            roots.add(firmware_packet.resolve_root(
                firmware_packet.root_text_from_state(self.state)).resolve())
        except OSError:
            pass
        try:
            for root in self.registry.scan_roots():
                roots.add(Path(root).resolve())
            for root in self.registry.product_roots():
                roots.add(Path(root).resolve())
        except OSError:
            pass
        return [root for root in roots if root is not None]

    def _check_allowed(self, path: Path) -> Path:
        try:
            resolved = path.resolve()
        except OSError:
            raise WebError(403, "path_not_allowed", "路径不在允许的范围内",
                           {"path": str(path)}) from None
        for root in self._allowed_roots():
            try:
                resolved.relative_to(root)
                return resolved
            except ValueError:
                continue
            except OSError:
                continue
        raise WebError(403, "path_not_allowed", "路径不在允许的范围内",
                       {"path": str(resolved)})

    @staticmethod
    def _require_path(value, field: str = "path") -> str:
        if not isinstance(value, str) or not value.strip():
            raise WebError(400, "invalid_field", "缺少路径", {"field": field})
        return value

    def open_target(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        target = payload.get("target")
        if target not in OPEN_TARGETS:
            raise WebError(400, "invalid_field",
                           f"不支持的打开目标：{target!r}",
                           {"field": "target", "allowed": list(OPEN_TARGETS)})
        is_windows = platform.system() == "Windows"

        if target == "vscode":
            raw_product = payload.get("product")
            raw_path = payload.get("path")
            if raw_path is not None:
                text = self._require_path(raw_path)
                path = self._check_allowed(self._resolve_user_path(text))
                if not path.exists():
                    raise WebError(404, "file_not_found", f"路径不存在：{path}",
                                   {"path": str(path)})
                root = path if path.is_dir() else path.parent
                file = None if path.is_dir() else path
                opened_path = path
            elif raw_product is not None:
                if not isinstance(raw_product, str):
                    raise WebError(400, "invalid_field", "product 必须是字符串",
                                   {"field": "product"})
                product = next((item for item in self.products
                                if item.id == raw_product), None)
                if product is None:
                    raise WebError(404, "product_not_found",
                                   f"产品 {raw_product!r} 不存在", {"field": "product"})
                root = Path(product.root)
                file = None
                opened_path = root
            else:
                product = self._state_product()
                if product is None:
                    raise WebError(400, "invalid_field", "缺少 product 或 path",
                                   {"field": "product"})
                root = Path(product.root)
                file = None
                opened_path = root
            launched = bool(runner.open_vscode(root, file))
            program = "cmd.exe" if is_windows else "code"
            response = {"ok": True, "target": target, "path": str(opened_path),
                        "program": program, "launched": launched}
            if not launched:
                response["message"] = "没有找到 VS Code 的 code 命令；请手动打开产品目录"
            return response

        if target in ("editor", "products_json"):
            if target == "products_json":
                path = Path(self.registry.path)
                line = None
            else:
                text = self._require_path(payload.get("path"))
                path = self._check_allowed(self._resolve_user_path(text))
                if not path.exists() or not path.is_file():
                    raise WebError(404, "file_not_found", f"文件不存在：{path}",
                                   {"path": str(path)})
                line = payload.get("line")
                if line is not None:
                    if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
                        raise WebError(400, "invalid_field", "line 必须是正整数",
                                       {"field": "line"})
            try:
                launched = bool(runner.open_editor(path, line))
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
                launched = False
            code = None
            try:
                import shutil
                code = shutil.which("code")
            except Exception:  # noqa: BLE001
                code = None
            program = "code" if code else ("explorer.exe" if is_windows else "xdg-open")
            response = {"ok": True, "target": target, "path": str(path),
                        "line": line, "program": program, "launched": launched}
            if not launched:
                response["message"] = "无法打开编辑器，请手动打开"
            return response

        if target == "folder":
            text = self._require_path(payload.get("path"))
            path = self._check_allowed(self._resolve_user_path(text))
            if not path.exists() or not path.is_dir():
                raise WebError(404, "file_not_found", f"目录不存在：{path}",
                               {"path": str(path)})
            program, launched = launch_folder(path)
            response = {"ok": True, "target": target, "path": str(path),
                        "program": program, "launched": launched}
            if not launched:
                response["message"] = "无法打开目录，请手动打开"
            return response

        if target == "file":
            text = self._require_path(payload.get("path"))
            path = self._check_allowed(self._resolve_user_path(text))
            if not path.exists() or not path.is_file():
                raise WebError(404, "file_not_found", f"文件不存在：{path}",
                               {"path": str(path)})
            if path.suffix.lower() not in (".bin", ".hex"):
                raise WebError(403, "path_not_allowed",
                               "只能打开 .bin / .hex 产物文件",
                               {"path": str(path)})
            program, launched = launch_file(path)
            response = {"ok": True, "target": target, "path": str(path),
                        "program": program, "launched": launched}
            if not launched:
                response["message"] = "无法打开文件，请手动打开"
            return response

        # log_dir（与 session.cache_dir()/logs 一致；默认即 state.log_dir()）
        folder = self.cache_dir() / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        program, launched = launch_folder(folder)
        response = {"ok": True, "target": target, "path": str(folder),
                    "program": program, "launched": launched}
        if not launched:
            response["message"] = "无法打开日志目录，请手动打开"
        return response

    # ------------------------------------------------------------ 端点：产品清单

    def products_discover(self, query: dict | None = None) -> dict:
        query = query or {}
        controller.refresh_registry_data(self.registry)
        raw_path = query.get("path")
        max_depth = query.get("max_depth")
        limit = query.get("limit")
        try:
            max_depth = int(str(max_depth)) if max_depth not in (None, "") else 4
            limit = int(str(limit)) if limit not in (None, "") else 2000
        except ValueError:
            raise WebError(400, "invalid_field", "max_depth / limit 必须是整数",
                           {"field": "max_depth"}) from None
        if max_depth < 0 or limit <= 0:
            raise WebError(400, "invalid_field", "max_depth / limit 取值不合法",
                           {"field": "max_depth"})
        if raw_path is not None:
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise WebError(400, "invalid_field", "path 不能为空", {"field": "path"})
            folder = self._resolve_user_path(raw_path)
            if not folder.is_dir():
                raise WebError(400, "invalid_field", f"目录不存在：{folder}",
                               {"field": "path"})
            try:
                found = model.discover_in(folder, max_depth=max_depth, limit=limit)
            except OSError as error:
                raise WebError(403, "permission_denied", f"无法扫描目录：{error}") from None
        else:
            try:
                found = self.registry.discover_unregistered(max_depth=max_depth)
            except OSError as error:
                raise WebError(403, "permission_denied", f"无法发现工程：{error}") from None
        known = {str(Path(root).resolve()) for root in self.registry.product_roots()}
        discovered = [
            {"root": str(path), "record": self.registry.infer_record(path)}
            for path in found if str(Path(path).resolve()) not in known
        ]
        return {"ok": True, "records": copy.deepcopy(self.registry.records()),
                "discovered": discovered}

    def products_scan(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise WebError(400, "invalid_field", "缺少 path", {"field": "path"})
        result = controller.scan_products_into_pending(
            self.registry, self.scan_session, Path(raw_path))
        return {
            "ok": True,
            "path": str(result["path"]),
            "found": result["found"],
            "added": [str(path) for path in result["added"]],
            "pending": result["pending"],
            "message": result["message"],
        }

    def products_add(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        roots = payload.get("roots")
        if (not isinstance(roots, list) or not roots
                or not all(isinstance(item, str) and item.strip() for item in roots)):
            raise WebError(400, "invalid_field", "roots 必须是非空字符串数组",
                           {"field": "roots"})
        source = payload.get("source", "chooser")
        if source not in ("chooser", "discovered"):
            raise WebError(400, "invalid_field", "source 只能是 chooser 或 discovered",
                           {"field": "source"})
        folders = []
        for raw in roots:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self.registry.base_dir / path
            try:
                folders.append(path.resolve())
            except OSError:
                folders.append(path)
        messages: list[tuple[str, str]] = []
        with self.products_lock:
            if source == "chooser":
                added_raw, skipped_raw = controller.add_product_directories(
                    self.registry, folders)
            else:
                added_raw, skipped_raw = controller.add_discovered_products(
                    self.registry, folders)
            added_payload = [{
                "id": entry["record"]["id"],
                "display_name": entry["record"].get("displayName", entry["record"]["id"]),
                "path": entry["record"].get("path", ""),
                "kind": entry["record"].get("kind", ""),
            } for entry in added_raw]
            skipped_payload = [{"path": str(path), "reason": reason}
                               for path, reason in skipped_raw]
            state_product = self.state.get("product")
            if added_raw:
                with self.state_lock:
                    self.state["product"] = added_raw[0]["record"]["id"]
                state_product = added_raw[0]["record"]["id"]
                self.scan_session.remove([entry["folder"] for entry in added_raw])
                names = "、".join(item["id"] for item in added_payload)
                git_only = [item["id"] for item in added_payload
                            if item["kind"] == "git-only"]
                note = (f"（{len(git_only)} 个没有 CMake 配置，切到有 CMake 的分支后即可构建）"
                        if git_only else "")
                messages.append((f"已添加 {len(added_payload)} 个工程：{names}{note}", "ok"))
                self.save_state()
                result = controller.reload_products_data(
                    self.registry, self.state, list(self.products),
                    write_kinds=True, emit=self.emit_log)
                self._apply_reloaded(result)
            if skipped_raw:
                text = "、".join(f"{path.name}（{reason}）"
                                 for path, reason in skipped_raw)
                messages.append((f"已跳过：{text}", "warn"))
            records = copy.deepcopy(self.registry.records())
        for text, tag in messages:
            self.emit_log(text, tag)
        if added_payload:
            self._broadcast_products_changed("products", "", None)
        return {
            "ok": True,
            "added": added_payload,
            "skipped": skipped_payload,
            "product": added_payload[0]["id"] if added_payload else None,
            "state_product": state_product,
            "records": records,
        }

    def products_edit(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        original_id = payload.get("original_id")
        if not isinstance(original_id, str) or not original_id.strip():
            raise WebError(400, "invalid_field", "缺少 original_id",
                           {"field": "original_id"})
        record_payload = payload.get("record")
        if not isinstance(record_payload, dict):
            raise WebError(400, "invalid_field", "缺少 record", {"field": "record"})
        with self.products_lock:
            result = controller.update_product_record(
                self.registry, original_id, record_payload)
            reload_result = controller.reload_products_data(
                self.registry, self.state, list(self.products),
                write_kinds=True, emit=self.emit_log)
            self._apply_reloaded(reload_result)
            records = copy.deepcopy(self.registry.records())
        self._broadcast_products_changed("products", "", None)
        return {"ok": True, "record": copy.deepcopy(result), "records": records,
                "product": result["id"]}

    def products_delete(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        product_id = payload.get("id")
        if not isinstance(product_id, str) or not product_id.strip():
            raise WebError(400, "invalid_field", "缺少 id", {"field": "id"})
        with self.products_lock:
            controller.delete_product_record(self.registry, product_id)
            reload_result = controller.reload_products_data(
                self.registry, self.state, list(self.products),
                write_kinds=True, emit=self.emit_log)
            self._apply_reloaded(reload_result)
            products = reload_result["products"]
            if self.state.get("product") == product_id:
                # 按 Tk _apply_products 回落：首个产品/None，并保存状态
                fallback = products[0].id if products else None
                with self.state_lock:
                    self.state["product"] = fallback
                self.save_state()
            selection = self._selection_brief(products)
            records = copy.deepcopy(self.registry.records())
        self._broadcast_products_changed("products", "", None)
        return {"ok": True, "deleted": product_id, "records": records,
                "selection": selection}

    def products_reload(self, payload: dict | None = None) -> dict:
        if payload is not None and not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        with self.products_lock:
            result = controller.reload_products_data(
                self.registry, self.state, list(self.products),
                write_kinds=True, emit=self.emit_log)
            self._apply_reloaded(result)
            products_payload = [controller.product_to_dict(item, with_elfs=True)
                                for item in result["products"]]
            records = copy.deepcopy(self.registry.records())
        self._broadcast_products_changed("reload", "", None)
        return {
            "ok": True,
            "products": products_payload,
            "problems": list(result["problems"]),
            "issues": list(result["problems"]),
            "changed_kinds": list(result["changed_kinds"]),
            "discovered": [str(path) for path in result["discovered"]],
            "records": records,
            "products_json_written": bool(result["changed_kinds"]),
        }

    # ------------------------------------------------------------ 2b 通用辅助

    @staticmethod
    def _resolved_str(path) -> str:
        try:
            return str(Path(path).resolve())
        except OSError:
            return str(path)

    def _payload_product(self, payload: dict):
        """POST 端点：product 必填；返回 Product 或抛 400/404。"""
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        raw = payload.get("product")
        if not isinstance(raw, str) or not raw.strip():
            raise WebError(400, "invalid_field", "缺少 product", {"field": "product"})
        return self._find_product(raw)

    def _find_product(self, product_id: str):
        product = next((item for item in self.products if item.id == product_id), None)
        if product is None:
            raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                           {"field": "product"})
        return product

    def _query_product(self, query: dict):
        """GET 端点：product 缺省时回落到当前选中产品（与 /api/env 一致）。"""
        raw = (query or {}).get("product")
        if raw is None or raw == "":
            product = self._state_product()
            if product is None:
                raise WebError(400, "invalid_field", "缺少 product", {"field": "product"})
            return product
        if not isinstance(raw, str) or not raw.strip():
            raise WebError(400, "invalid_field", "product 必须是字符串",
                           {"field": "product"})
        return self._find_product(raw)

    @staticmethod
    def _bool_value(payload: dict, field: str, default: bool = False) -> bool:
        if field not in payload or payload.get(field) is None:
            return default
        value = payload.get(field)
        if not isinstance(value, bool):
            raise WebError(400, "invalid_field", f"{field} 必须是布尔值", {"field": field})
        return value

    def _reload_and_broadcast(self, reason: str, message: str = "",
                              product_id: str | None = None) -> None:
        """写操作后重载产品（对齐 Tk _load_products）并广播 products_changed。"""
        try:
            self.invalidate_toolchain_cache()
            with self.products_lock:
                result = controller.reload_products_data(
                    self.registry, self.state, list(self.products),
                    write_kinds=True, emit=self.emit_log)
                self._apply_reloaded(result)
        except Exception as error:  # noqa: BLE001 - 重载失败不丢已成功写盘的结果
            self._log_exception(error)
            self.emit_log(f"重载产品失败：{error!r}", "warn")
        self._broadcast_products_changed(reason, message, product_id)

    # ------------------------------------------------------------ 端点：VS Code

    def _vscode_context_payload(self, product, ctx) -> dict:
        saved = (self.state.get("vscode_options") or {}).get(product.id, {})
        supported = ctx.team_dev is not None and ctx.opt_variable is not None
        if not supported:
            hint = "该工程没有可编辑的优化变量：按现有 preset 生成 task/launch（不新增 preset）"
        elif (product.registry or {}).get("optimizationVariable"):
            hint = (f"优化变量 {ctx.opt_variable}；生成会在 CMakePresets.json 追加 "
                    f"<variant>-<档位>-<O2> 这类 preset（Debug 档即 <variant>-debug-O2，"
                    f"不改团队默认档）")
        else:
            hint = ""

        def note(variant: str) -> str:
            if product.id == "botyard-hand-d22-palm-v4":
                return "工程注释：-O2 会导致运行异常，谨慎选"
            if ctx.team_dev is not None and ctx.opt_variable is None:
                return "没有优化变量"
            if variant not in ctx.base_preset_of:
                return "缺少 -debug preset"
            return ""

        return {
            "ok": True,
            "product": product.id,
            "supported": bool(supported),
            "project": ctx.project,
            "variant_variable": ctx.variant_variable,
            "opt_variable": ctx.opt_variable,
            "default_level": ctx.default_level,
            "variants": [{
                "variant": variant,
                "base_preset": ctx.base_preset_of.get(variant, ""),
                "artifact": ctx.artifact_of.get(variant, ""),
                "note": note(variant),
            } for variant in ctx.variants],
            "saved_options": copy.deepcopy(saved) if isinstance(saved, dict) else {},
            "valid_levels": list(vscode_gen.VALID_LEVELS),
            "valid_profiles": list(vscode_gen.VALID_PROFILES),
            "hint": hint,
        }

    def vscode_context(self, query: dict | None = None) -> dict:
        product = self._query_product(query or {})
        try:
            ctx = vscode_gen.load_context(product)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise WebError(400, "context_error", f"读取工程配置失败：{error}",
                           {"field": "product"}) from None
        return self._vscode_context_payload(product, ctx)

    def _vscode_build_options(self, product, ctx, payload: dict):
        """校验 options → (VariantOption 列表, 待存 state 字典, 是否请求提供过)。"""
        raw = payload.get("options")
        saved_root = (self.state.get("vscode_options") or {}).get(product.id, {})
        if not isinstance(saved_root, dict):
            saved_root = {}
        if raw is None:
            # 省略 options：使用已存 vscode_options（apply 契约允许）
            options = []
            for variant in ctx.variants:
                item = saved_root.get(variant)
                item = item if isinstance(item, dict) else {}
                profile = str(item.get("profile") or "Debug")
                level = item.get("level")
                level = level if isinstance(level, str) else ctx.default_level
                options.append(vscode_gen.VariantOption(
                    variant=variant, level=level,
                    lto=bool(item.get("lto", False)),
                    printf_float=bool(item.get("printf", True)),
                    attach=bool(item.get("attach", True)),
                    profile=profile))
            return options, {}, False
        if not isinstance(raw, list):
            raise WebError(400, "invalid_option", "options 必须是数组", {"field": "options"})
        options = []
        options_map: dict = {}
        seen: set[str] = set()
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise WebError(400, "invalid_option", "options 每一项必须是对象",
                               {"field": f"options[{index}]"})
            variant = item.get("variant")
            if not isinstance(variant, str) or not variant.strip():
                raise WebError(400, "invalid_option", "variant 不能为空",
                               {"field": f"options[{index}].variant"})
            variant = variant.strip()
            if variant in seen:
                raise WebError(400, "invalid_option", f"variant 重复：{variant}",
                               {"field": f"options[{index}].variant"})
            seen.add(variant)
            profile_raw = item.get("profile", "Debug")
            if profile_raw is None:
                profile_raw = "Debug"
            if not isinstance(profile_raw, str):
                raise WebError(400, "invalid_option", "profile 必须是字符串",
                               {"field": f"options[{index}].profile"})
            profile = profile_raw.strip() or "Debug"
            level_raw = item.get("level", ctx.default_level)
            if level_raw is None:
                level_raw = ""
            if not isinstance(level_raw, str):
                raise WebError(400, "invalid_option", "level 必须是字符串",
                               {"field": f"options[{index}].level"})
            level = level_raw.strip()
            flag_values: dict[str, bool] = {}
            for field, default in (("lto", False), ("attach", True)):
                value = item.get(field, default)
                if value is None:
                    value = default
                if not isinstance(value, bool):
                    raise WebError(400, "invalid_option", f"{field} 必须是布尔值",
                                   {"field": f"options[{index}].{field}"})
                flag_values[field] = value
            printf_value = item.get("printf_float", item.get("printf", True))
            if printf_value is None:
                printf_value = True
            if not isinstance(printf_value, bool):
                raise WebError(400, "invalid_option", "printf_float 必须是布尔值",
                               {"field": f"options[{index}].printf_float"})
            options.append(vscode_gen.VariantOption(
                variant=variant, level=level, lto=flag_values["lto"],
                printf_float=printf_value, attach=flag_values["attach"],
                profile=profile))
            options_map[variant] = {
                "profile": profile, "level": level, "lto": flag_values["lto"],
                "printf": printf_value, "attach": flag_values["attach"],
            }
        return options, options_map, True

    def _vscode_store_options(self, product, options_map: dict) -> None:
        """把选项写入 state.vscode_options[pid]（键用 printf/attach，对齐 ui.py:630-636）。"""
        with self.state_lock:
            container = self.state.setdefault("vscode_options", {})
            if not isinstance(container, dict):
                container = {}
                self.state["vscode_options"] = container
            target = container.setdefault(product.id, {})
            if not isinstance(target, dict):
                target = {}
                container[product.id] = target
            target.update(options_map)
        self.save_state()

    def _vscode_ensure_settings(self, product) -> dict:
        """尝试补齐 .vscode/settings.json（失败只记日志不阻塞，对齐 ui.py:1317-1332）。"""
        emit = lambda text, tag="info": self.emit_log(text, tag)
        try:
            missing = list(vscode_settings.missing_keys(product))
        except (OSError, ValueError, KeyError) as error:
            self.emit_log(f"{product.id}: 检查 .vscode/settings.json 失败：{error}", "warn")
            return {"required_missing": [], "written": 0}
        if not missing:
            return {"required_missing": [], "written": 0}
        written = 0
        try:
            tc = self._get_toolchain(Path(product.root))
            if tc is not None and tc.ok():
                written = int(vscode_settings.ensure(
                    product, tc, self.cache_dir() / "backups" / product.id, emit) or 0)
        except Exception as error:  # noqa: BLE001 - 自动补齐失败不阻塞生成
            self.emit_log(f"{product.id}: 自动补 .vscode/settings.json 失败：{error}", "warn")
        try:
            remaining = list(vscode_settings.missing_keys(product))
        except (OSError, ValueError, KeyError):
            remaining = missing
        return {"required_missing": remaining, "written": written}

    def _vscode_plan_payload(self, product, plan) -> dict:
        root = Path(product.root).resolve()

        def rel_of(path: Path) -> str | None:
            try:
                return Path(path).resolve().relative_to(root).as_posix()
            except (ValueError, OSError):
                return None

        files = []
        for path, content in plan.files.items():
            files.append({"path": self._resolved_str(path),
                          "relative": rel_of(path) or Path(path).name,
                          "content": content})
        cfg_files = []
        for path, content in plan.cfg_files.items():
            cfg_files.append({"path": self._resolved_str(path),
                              "relative": rel_of(path), "content": content})
        return {
            "empty": bool(plan.empty),
            "presets": list(plan.presets),
            "tasks": list(plan.tasks),
            "launches": list(plan.launches),
            "warnings": list(plan.warnings),
            "files": files,
            "cfg_files": cfg_files,
        }

    def _vscode_compute_plan(self, product, payload: dict):
        """保存选项（如提供）+ 补 settings + build_plan（plan/apply 共用）。"""
        try:
            ctx = vscode_gen.load_context(product)
            options, options_map, provided = self._vscode_build_options(product, ctx, payload)
            if provided:
                self._vscode_store_options(product, options_map)
            settings_info = self._vscode_ensure_settings(product)
            plan = vscode_gen.build_plan(product, options, self.state, self.cache_dir())
        except WebError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise WebError(400, "plan_error", f"生成计划失败：{error}") from None
        return plan, settings_info, provided

    def vscode_plan(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        plan, settings_info, provided = self._vscode_compute_plan(product, payload)
        return {
            "ok": True,
            "product": product.id,
            "options_saved": bool(provided),
            "settings": settings_info,
            "plan": self._vscode_plan_payload(product, plan),
        }

    def vscode_apply(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        # 防误写：apply 必须显式确认（前端确认弹窗后带 confirm:true 重发）
        if payload.get("confirm") is not True:
            raise WebError(409, "confirm_required",
                           "请先确认写入文件（写前会自动备份）", {"field": "confirm"})
        plan, _settings, _provided = self._vscode_compute_plan(product, payload)
        if plan.empty:
            raise WebError(409, "plan_empty", "当前设置不会产生任何文件改动。")
        emit = lambda text, tag="out": self.emit_log(text, tag)
        with self._fs_lock:
            try:
                record = vscode_gen.apply_plan(
                    product, plan, self.state, emit,
                    self.cache_dir() / "backups" / product.id)
            except OSError as error:
                raise WebError(500, "write_failed", f"写入失败：{error}") from None
            workspace_synced = False
            try:
                workspace_synced = bool(vscode_workspace.sync(product, self.state, emit))
            except Exception as error:  # noqa: BLE001 - 外层工作区同步失败只警告
                self._log_exception(error)
                emit(f"外层工作区同步失败：{error}", "warn")
            try:
                self.save_state()
            except WebError as error:
                raise WebError(500, "write_failed", error.message) from None
        self.emit_log(f"===== 已生成 VS Code 配置：{product.id} =====", "ok")
        self._reload_and_broadcast("vscode")
        return {
            "ok": True,
            "product": product.id,
            "written": [self._resolved_str(path) for path in plan.files],
            "backups": copy.deepcopy(record.get("backups") or {}),
            "record": {"presets": list(plan.presets), "tasks": list(plan.tasks),
                       "launches": list(plan.launches)},
            "workspace_synced": workspace_synced,
            "warnings": list(plan.warnings),
        }

    def vscode_restore(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        emit = lambda text, tag="out": self.emit_log(text, tag)
        record = (self.state.get("vscode") or {}).get(product.id) or {}
        backups = record.get("backups") if isinstance(record, dict) else None
        if not isinstance(backups, dict) or not backups:
            raise WebError(409, "no_backup", "没有可恢复的备份")
        # 先统计可恢复的备份数；若全部备份文件丢失则不改内存状态直接 409
        restorable = [rel for rel, path in backups.items() if Path(path).is_file()]
        if not restorable:
            raise WebError(409, "no_backup", "没有可恢复的备份")
        with self._fs_lock:
            try:
                rc = vscode_gen.restore_backups(product, self.state, emit)
            except OSError as error:
                raise WebError(500, "restore_failed", f"恢复失败：{error}") from None
            if rc != 0:
                raise WebError(409, "no_backup", "没有可恢复的备份")
            removed = 0
            try:
                removed = int(vscode_workspace.remove(product, self.state, emit) or 0)
            except Exception as error:  # noqa: BLE001
                emit(f"清理外层工作区配置失败：{error}", "warn")
            self.save_state()
        restored = len(restorable)
        self._reload_and_broadcast("vscode")
        return {
            "ok": True,
            "product": product.id,
            "restored": restored,
            "workspace_removed": removed,
            "message": f"已恢复 {restored} 个文件",
        }

    def vscode_cleanup(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        messages: list[str] = []

        def emit(text, tag="out"):
            messages.append(str(text))
            self.emit_log(text, tag)

        with self._fs_lock:
            try:
                rc = vscode_gen.cleanup_generated(product, self.state, emit)
            except OSError as error:
                raise WebError(500, "cleanup_failed", f"清理失败：{error}") from None
            if rc != 0:
                raise WebError(409, "no_generated", "没有本工具生成的条目")
            removed = 0
            try:
                removed = int(vscode_workspace.remove(product, self.state, emit) or 0)
            except Exception as error:  # noqa: BLE001
                emit(f"清理外层工作区配置失败：{error}", "warn")
            self.save_state()
        message = next((item for item in reversed(messages)
                        if item.startswith("已清理本工具生成的")),
                       "已清理本工具生成的条目")
        self._reload_and_broadcast("vscode")
        return {"ok": True, "product": product.id, "message": message,
                "workspace_removed": removed}

    def vscode_delete_variant(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        presets = payload.get("presets")
        if (not isinstance(presets, list) or not presets
                or not all(isinstance(item, str) and item.strip() for item in presets)):
            raise WebError(400, "invalid_field", "presets 必须是非空字符串数组",
                           {"field": "presets"})
        with self._fs_lock:
            try:
                result = controller.delete_generated_variants(
                    product, presets, self.state, self.cache_dir(), self.emit_log)
            except WebError:
                raise
            except OSError as error:
                raise WebError(500, "delete_failed", f"删除失败：{error}") from None
            self.save_state()
        removed = list(result.get("removed_presets") or [])
        total = int(result.get("total_entries") or 0)
        message = f"已删除 {len(removed)} 个变体（{total} 个条目）"
        self.emit_log(message, "ok")
        self._reload_and_broadcast("vscode")
        return {"ok": True, "product": product.id, "removed_presets": removed,
                "total_entries": total, "message": message}

    def vscode_launch_text(self, query: dict | None = None) -> dict:
        product = self._query_product(query or {})
        path = Path(product.root) / vscode_gen.LAUNCH_FILE
        if not path.is_file():
            raise WebError(404, "no_launch_json", "还没有 launch.json",
                           {"path": str(path)})
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            raise WebError(500, "read_failed", f"读取 launch.json 失败：{error}") from None
        return {"ok": True, "product": product.id, "path": self._resolved_str(path),
                "exists": True, "text": text}

    # ------------------------------------------------------------ 端点：CMake

    def _cmake_path(self, product, raw, *, field: str = "path") -> Path:
        """把请求 path 解析到产品根内；越界 403 path_not_allowed。"""
        if not isinstance(raw, str) or not raw.strip():
            raise WebError(400, "invalid_field", "缺少路径", {"field": field})
        if "\x00" in raw:
            raise WebError(400, "invalid_field", "路径含非法字符", {"field": field})
        try:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = Path(product.root) / path
            resolved = path.resolve()
        except (OSError, ValueError) as error:
            raise WebError(400, "invalid_field", f"路径无效：{error}",
                           {"field": field}) from None
        try:
            resolved.relative_to(Path(product.root).resolve())
        except ValueError:
            raise WebError(403, "path_not_allowed", "路径不在产品根目录内",
                           {"path": str(resolved)}) from None
        return resolved

    def cmake_tree(self, query: dict | None = None) -> dict:
        query = query or {}
        product = self._query_product(query)
        raw = query.get("path")
        if raw is None or raw == "":
            folder = Path(product.root).resolve()
        else:
            folder = self._cmake_path(product, raw)
        if not folder.exists():
            raise WebError(404, "file_not_found", f"目录不存在：{folder}",
                           {"path": str(folder)})
        if not folder.is_dir():
            raise WebError(404, "file_not_found", f"不是目录：{folder}",
                           {"path": str(folder)})
        entries = []
        for item in cmake_file.list_tree(folder, product.root):
            entry = dict(item)
            entry["path"] = self._resolved_str(item.get("path"))
            entries.append(entry)
        return {"ok": True, "product": product.id, "path": str(folder),
                "entries": entries}

    def cmake_read(self, query: dict | None = None) -> dict:
        query = query or {}
        product = self._query_product(query)
        path = self._cmake_path(product, query.get("path"))
        if not path.exists() or not path.is_file():
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)})
        try:
            loaded = cmake_file.read_text_file(path)
        except cmake_file.FileTooLarge as error:
            raise WebError(413, "file_too_large", str(error),
                           {"path": str(path)}) from None
        except cmake_file.NotTextFile as error:
            raise WebError(415, "not_text", str(error),
                           {"path": str(path)}) from None
        except FileNotFoundError:
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)}) from None
        except OSError as error:
            raise WebError(500, "read_failed", f"读取失败：{error}",
                           {"path": str(path)}) from None
        editable = bool(cmake_file.is_editable(path, product.root))
        return {"ok": True, "product": product.id, "path": str(path),
                "text": loaded["text"], "editable": editable,
                "read_only": not editable, "meta": loaded["meta"]}

    def _try_start_configure_job(self, product, payload: dict | None = None):
        """保存/生成后可选启动 configure 任务；忙时返回 (None, "busy") 不丢保存结果。"""
        preset = None
        if isinstance(payload, dict):
            raw = payload.get("preset")
            if isinstance(raw, str) and raw.strip():
                preset = raw.strip()
        job_payload = {"kind": "configure", "product": product.id}
        if preset:
            job_payload["preset"] = preset
        try:
            job = self.start_job(job_payload)
        except WebError as error:
            if error.status == 409 and error.code == "busy":
                return None, "busy"
            return None, error.code or "error"
        return job["job_id"], None

    def cmake_save(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        path = self._cmake_path(product, payload.get("path"))
        text = payload.get("text")
        if not isinstance(text, str):
            raise WebError(400, "invalid_field", "text 必须是字符串", {"field": "text"})
        confirm_presets = self._bool_value(payload, "confirm_presets_save", False)
        confirm_overwrite = self._bool_value(payload, "confirm_overwrite", False)
        configure = self._bool_value(payload, "configure", False)
        base_meta = payload.get("base_meta")
        if (not isinstance(base_meta, dict)
                or not isinstance(base_meta.get("mtime"), (int, float))
                or isinstance(base_meta.get("mtime"), bool)
                or not isinstance(base_meta.get("size"), (int, float))
                or isinstance(base_meta.get("size"), bool)):
            raise WebError(400, "base_meta_required",
                           "缺少 base_meta（打开文件时的 mtime/size），请重新打开文件后再保存",
                           {"field": "base_meta"})
        if not path.exists() or not path.is_file():
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)})
        with self._fs_lock:
            try:
                result = cmake_file.save_text(
                    path, text, dict(base_meta), product_root=product.root,
                    product_id=product.id, confirm_presets=confirm_presets,
                    confirm_external=confirm_overwrite)
            except OSError as error:
                raise WebError(500, "write_failed", f"保存失败：{error}") from None
        if not result.get("ok"):
            code = result.get("code", "write_failed")
            message = result.get("message", "保存失败")
            status = {"readonly": 403, "confirm_presets": 409,
                      "external_change": 409, "write_failed": 500}.get(code, 500)
            details = result.get("details")
            raise WebError(status, code, message,
                           details if isinstance(details, dict) else None)
        configure_job_id = None
        configure_warning = None
        if configure:
            configure_job_id, configure_warning = self._try_start_configure_job(product, payload)
        return {
            "ok": True, "product": product.id, "path": str(path), "saved": True,
            "meta": result.get("meta"), "backup": result.get("backup"),
            "configure_job_id": configure_job_id,
            "configure_warning": configure_warning,
        }

    def _cmake_inject_state(self, product) -> tuple[list[str], list[str]]:
        cfg = (self.state.get("cmake_inject") or {}).get(product.id)
        cfg = cfg if isinstance(cfg, dict) else {}
        paths = cfg.get("paths")
        if paths is None:
            paths = cfg.get("includeDirs", [])
        defines = cfg.get("defines", [])
        paths = [str(item) for item in paths] if isinstance(paths, list) else []
        defines = [str(item) for item in defines] if isinstance(defines, list) else []
        return paths, defines

    def _cmake_inject_store(self, product, paths: list[str], defines: list[str]) -> None:
        with self.state_lock:
            container = self.state.setdefault("cmake_inject", {})
            if not isinstance(container, dict):
                container = {}
                self.state["cmake_inject"] = container
            container[product.id] = {"paths": list(paths), "defines": list(defines)}
        self.save_state()

    @staticmethod
    def _string_list(value, field: str) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise WebError(400, "invalid_field", f"{field} 必须是字符串数组",
                           {"field": field})
        result: list[str] = []
        for index, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                raise WebError(400, "invalid_field",
                               f"{field}[{index}] 必须是非空字符串",
                               {"field": f"{field}[{index}]"})
            result.append(item.strip())
        return result

    @staticmethod
    def _validate_defines(defines: list[str]) -> None:
        invalid = []
        for text in defines:
            error = cmake_config.validate_define(text)
            if error:
                invalid.append({"text": text, "error": error})
        if invalid:
            raise WebError(
                400, "invalid_define",
                "宏定义不合法：" + "；".join(f"{item['text']}（{item['error']}）"
                                        for item in invalid),
                invalid)

    def cmake_inject_get(self, query: dict | None = None) -> dict:
        product = self._query_product(query or {})
        paths, defines = self._cmake_inject_state(product)
        root = Path(product.root)
        gen_path = (root / cmake_config.GEN_REL).resolve()
        cmakelists = root / "CMakeLists.txt"
        hook = False
        warning = None
        if cmakelists.is_file():
            try:
                hook = cmake_config.hook_present(
                    cmakelists.read_text(encoding="utf-8", errors="replace"))
            except OSError as error:
                warning = f"读取 CMakeLists.txt 失败：{error}"
        else:
            warning = f"找不到 {cmakelists}"
        response = {
            "ok": True, "product": product.id, "paths": paths, "defines": defines,
            "gen_path": str(gen_path), "gen_rel": cmake_config.GEN_REL,
            "generated_exists": gen_path.is_file(), "hook_present": bool(hook),
        }
        if warning:
            response["warning"] = warning
        return response

    def cmake_inject_add(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        if "paths" not in payload and "defines" not in payload:
            raise WebError(400, "invalid_field", "缺少 paths 或 defines",
                           {"field": "paths"})
        paths_in = self._string_list(payload.get("paths"), "paths")
        defines_in = self._string_list(payload.get("defines"), "defines")
        self._validate_defines(defines_in)
        paths, defines = self._cmake_inject_state(product)
        root = Path(product.root).resolve()
        added_paths: list[str] = []
        skipped: list[dict] = []
        for raw in paths_in:
            try:
                candidate = Path(raw).expanduser()
                if not candidate.is_absolute():
                    candidate = root / candidate
                candidate = candidate.resolve()
            except (OSError, ValueError):
                skipped.append({"path": raw, "reason": "路径无效"})
                continue
            if not candidate.exists():
                skipped.append({"path": str(candidate), "reason": "路径不存在"})
                continue
            reason = cmake_config.conflict_reason(root, paths, candidate)
            if reason:
                skipped.append({"path": str(candidate), "reason": reason})
                continue
            item = cmake_config.normalize_path(root, candidate)
            paths.append(item)
            added_paths.append(item)
        added_defines: list[str] = []
        for text in defines_in:
            if text in defines:
                continue
            defines.append(text)
            added_defines.append(text)
        if added_paths or added_defines:
            self._cmake_inject_store(product, paths, defines)
        return {"ok": True, "product": product.id, "paths": paths, "defines": defines,
                "added": {"paths": added_paths, "defines": added_defines},
                "skipped": skipped}

    def cmake_inject_update(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        paths, defines = self._cmake_inject_state(product)
        changed = False
        if "paths" in payload:
            paths = self._string_list(payload.get("paths"), "paths")
            changed = True
        if "defines" in payload:
            defines = self._string_list(payload.get("defines"), "defines")
            self._validate_defines(defines)
            changed = True
        if changed:
            self._cmake_inject_store(product, paths, defines)
        return {"ok": True, "product": product.id, "paths": paths, "defines": defines}

    def _cmake_inject_config(self, product, paths: list[str], defines: list[str]):
        root = Path(product.root)
        dirs: list[str] = []
        files: list[str] = []
        for row in paths:
            p = Path(row)
            target = p if p.is_absolute() else root / p
            (dirs if target.is_dir() else files).append(row)
        return cmake_config.InjectConfig(
            include_dirs=dirs, defines=defines, include_files=files).clean()

    def cmake_inject_preview(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        stored_paths, stored_defines = self._cmake_inject_state(product)
        if "paths" in payload:
            paths = self._string_list(payload.get("paths"), "paths")
        else:
            paths = stored_paths
        if "defines" in payload:
            defines = self._string_list(payload.get("defines"), "defines")
            self._validate_defines(defines)
        else:
            defines = stored_defines
        root = Path(product.root)
        cmakelists = root / "CMakeLists.txt"
        if not cmakelists.is_file():
            raise WebError(409, "cmakelists_missing", f"找不到 {cmakelists}",
                           {"path": str(cmakelists)})
        try:
            hook = cmake_config.hook_present(
                cmakelists.read_text(encoding="utf-8", errors="replace"))
        except OSError as error:
            raise WebError(500, "read_failed",
                           f"读取 CMakeLists.txt 失败：{error}") from None
        config = self._cmake_inject_config(product, paths, defines)
        text = cmake_config.generated_text(config)
        header = (f"将写入 {root / cmake_config.GEN_REL}\n"
                  f"{'CMakeLists.txt 已包含 hook' if hook else 'CMakeLists.txt 会插入一行 include'}\n"
                  f"{'-' * 60}\n")
        return {
            "ok": True, "product": product.id, "header": header,
            "hook_present": bool(hook), "text": text,
            "config": {"include_dirs": list(config.include_dirs),
                       "include_files": list(config.include_files),
                       "defines": list(config.defines)},
            "warnings": [],
        }

    @staticmethod
    def _snapshot_dir(folder: Path) -> dict[str, tuple[int, str]]:
        """备份目录快照（mtime_ns + sha256），用于确定本次生成了哪些备份。"""
        snapshot: dict[str, tuple[int, str]] = {}
        try:
            if folder.is_dir():
                for item in folder.iterdir():
                    if not item.is_file():
                        continue
                    try:
                        digest = hashlib.sha256(item.read_bytes()).hexdigest()
                        snapshot[str(item)] = (item.stat().st_mtime_ns, digest)
                    except OSError:
                        continue
        except OSError:
            pass
        return snapshot

    @staticmethod
    def _new_files_since(folder: Path, before: dict) -> list[str]:
        after = WebSession._snapshot_dir(Path(folder))
        return sorted(path for path, sig in after.items() if before.get(path) != sig)

    def cmake_inject_generate(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        stored_paths, stored_defines = self._cmake_inject_state(product)
        if "paths" in payload or "defines" in payload:
            paths = (self._string_list(payload.get("paths"), "paths")
                     if "paths" in payload else stored_paths)
            defines = (self._string_list(payload.get("defines"), "defines")
                       if "defines" in payload else stored_defines)
            self._validate_defines(defines)
            self._cmake_inject_store(product, paths, defines)
        else:
            paths, defines = stored_paths, stored_defines
        configure = self._bool_value(payload, "configure", False)
        root = Path(product.root)
        config = self._cmake_inject_config(product, paths, defines)

        def entry_abs(row: str) -> Path:
            p = Path(row)
            return p if p.is_absolute() else root / p

        missing = [item for item in config.include_dirs if not entry_abs(item).is_dir()]
        missing += [item for item in config.include_files if not entry_abs(item).is_file()]
        if missing:
            raise WebError(400, "missing_paths",
                           "这些路径不存在：\n" + "\n".join(missing),
                           {"missing": missing})
        backup_dir = self.cache_dir() / "backups" / product.id
        with self._fs_lock:
            before = self._snapshot_dir(backup_dir)
            try:
                generated = cmake_config.write_generated(root, config, backup_dir)
                hook_added = cmake_config.apply_hook(root, backup_dir)
            except FileNotFoundError as error:
                raise WebError(404, "cmakelists_missing", str(error),
                               {"path": str(root / "CMakeLists.txt")}) from None
            except OSError as error:
                raise WebError(500, "write_failed", f"生成失败：{error}") from None
            backups = self._new_files_since(backup_dir, before)
        configure_job_id = None
        configure_warning = None
        if configure:
            configure_job_id, configure_warning = self._try_start_configure_job(product, payload)
        return {
            "ok": True, "product": product.id, "generated": self._resolved_str(generated),
            "hook_added": bool(hook_added), "backups": backups,
            "configure_job_id": configure_job_id,
            "configure_warning": configure_warning,
            "message": f"已生成 {Path(generated).name} 并在 CMakeLists.txt 插入 hook",
        }

    def cmake_inject_remove(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        if payload.get("confirm") is not True:
            raise WebError(409, "confirm_required",
                           "删除 cmake/botyard-gui.cmake，并从 CMakeLists.txt 删除工具插入的 include 行？",
                           {"field": "confirm"})
        root = Path(product.root)
        with self._fs_lock:
            try:
                removed_lines = int(cmake_config.remove_hook(root))
                removed_file = bool(cmake_config.remove_generated(root))
            except OSError as error:
                raise WebError(500, "remove_failed", f"移除失败：{error}") from None
        return {"ok": True, "product": product.id,
                "removed_hook_lines": removed_lines, "removed_file": removed_file}

    def _cmake_entry(self, product, payload_or_query: dict, field: str = "preset"):
        raw = payload_or_query.get(field)
        if not isinstance(raw, str) or not raw.strip():
            raise WebError(400, "invalid_field", f"缺少 {field}", {"field": field})
        entry = product.entry(raw.strip())
        if entry is None:
            raise WebError(404, "entry_not_found",
                           f"产品 {product.id} 没有 preset {raw!r}", {"field": field})
        return entry

    def cmake_cache_get(self, query: dict | None = None) -> dict:
        query = query or {}
        product = self._query_product(query)
        entry = self._cmake_entry(product, query)
        show_all_raw = query.get("show_all")
        if show_all_raw is None or str(show_all_raw).strip() == "":
            show_all = False
        else:
            text = str(show_all_raw).strip().lower()
            if text in ("1", "true", "yes", "on"):
                show_all = True
            elif text in ("0", "false", "no", "off"):
                show_all = False
            else:
                raise WebError(400, "invalid_field", "show_all 必须是布尔值",
                               {"field": "show_all"})
        cache_path = Path(entry.binary_dir) / "CMakeCache.txt"
        base = {"ok": True, "product": product.id, "preset": entry.preset,
                "path": str(cache_path), "show_all": show_all}
        if not cache_path.is_file():
            base.update({
                "exists": False, "variables": [], "hidden_count": 0,
                "hint": "这个构建目录还没有 CMakeCache.txt，先在构建页点「编译/仅配置」",
            })
            return base
        all_vars = cmake_cache.parse_cache(cache_path)
        shown = cmake_cache.visible(all_vars, show_all)
        hidden = cmake_cache.hidden_count(all_vars, show_all)
        variables = [{
            "name": item.name, "type": item.type, "value": item.value,
            "doc": item.doc, "editable": bool(item.editable),
            "is_bool": bool(item.is_bool),
        } for item in shown]
        hint = f"{len(shown)} 个变量（双击编辑，改完点「应用并配置」）"
        if hidden and not show_all:
            hint += f"；另有 {hidden} 个内部/CMAKE_ 变量已隐藏"
        base.update({"exists": True, "variables": variables,
                     "hidden_count": hidden, "hint": hint})
        return base

    def _reserve_front_job(self, *, kind: str, product, entry,
                           extra: dict | None = None) -> dict:
        """占用统一前台 job 锁并初始化 job（不发布 job_started，供 merge/flash
        在写盘失败时干净地释放锁而不产生孤儿事件）。"""
        with self._guard:
            if self.closing:
                raise WebError(503, "shutting_down", "服务正在退出")
            if self.busy:
                raise WebError(409, "busy", "当前还有操作在跑。")
            self.busy = True
            self._job_counter += 1
            job_id = f"job-{self._job_counter:04d}"
            started_mono = time.monotonic()
            started_at = time.time()
            self._job_started = started_mono
            self._artifact_before = None
            with self._log_lock:
                self._errors = 0
                self._warnings = 0
            job = {
                "job_id": job_id, "kind": kind, "product": product, "entry": entry,
                "debug_values": None, "elf": None, "verify": True, "erase": False,
                "packet_enabled": True, "packet_root": None,
                "started_mono": started_mono, "started_at": started_at,
                "log_file": None, "extra": dict(extra or {}),
            }
            self.current_job = job
            if hasattr(self.runner, "reset_cancel"):
                try:
                    self.runner.reset_cancel()
                except Exception:  # noqa: BLE001
                    pass
        return job

    def _publish_job_started(self, job: dict) -> None:
        with self._guard:
            self.bus.flush_logs()
            self.bus.publish("job_started", {
                "job_id": job["job_id"], "kind": job["kind"],
                "product": job["product"].id, "preset": job["entry"].preset,
                "started_at": job["started_at"],
            })

    def _abort_reserved_job(self, job: dict) -> None:
        with self._guard:
            if self.current_job is job:
                self.busy = False
                self.current_job = None
                self._artifact_before = None

    def _begin_front_job(self, *, kind: str, product, entry,
                         extra: dict | None = None) -> dict:
        job = self._reserve_front_job(kind=kind, product=product, entry=entry, extra=extra)
        self._publish_job_started(job)
        return job

    def cmake_cache_apply(self, payload: dict) -> dict:
        product = self._payload_product(payload)
        entry = self._cmake_entry(product, payload)
        changes_raw = payload.get("changes")
        if changes_raw is None:
            changes_raw = {}
        if not isinstance(changes_raw, dict):
            raise WebError(400, "invalid_field", "changes 必须是对象", {"field": "changes"})
        if not changes_raw:
            raise WebError(409, "nothing_to_apply", "没有要应用的改动")
        changes: dict[str, str] = {}
        for key, value in changes_raw.items():
            if not isinstance(key, str) or not key.strip():
                raise WebError(400, "invalid_field", "changes 的键必须是非空字符串",
                               {"field": "changes"})
            if not isinstance(value, str):
                raise WebError(400, "invalid_field", f"{key} 的值必须是字符串",
                               {"field": f"changes.{key}"})
            changes[key] = value
        cache_path = Path(entry.binary_dir) / "CMakeCache.txt"
        by_name = {item.name: item for item in cmake_cache.parse_cache(cache_path)}
        not_editable = [name for name in changes
                        if name not in by_name or not by_name[name].editable]
        if not_editable:
            raise WebError(400, "not_editable",
                           "这些变量不存在或不可编辑：" + "、".join(not_editable),
                           {"names": not_editable})
        try:
            tc = self._resolve_toolchain(Path(product.root))
        except (OSError, ValueError) as error:
            raise WebError(400, "toolchain_error", f"工具链解析失败：{error}") from None
        argv = cmake_cache.apply_argv(tc.cmake.path, Path(product.root),
                                      Path(entry.binary_dir), changes)
        # 冻结决定 #5：统一前台 job 锁；busy 409；job_done 带 extra.changes。
        job = self._begin_front_job(kind="cmake_cache_apply", product=product,
                                    entry=entry, extra={"changes": dict(changes)})
        job_id = job["job_id"]
        log_path = self._open_log_file(SPECIAL_JOB_TITLES["cmake_cache_apply"])
        job["log_file"] = str(log_path) if log_path else None
        self.emit_log(
            f"===== {SPECIAL_JOB_TITLES['cmake_cache_apply']} · "
            f"{product.display_name} / {entry.preset} =====", "cmd", job_id=job_id)
        thread = threading.Thread(
            target=self._cmake_cache_apply_worker,
            args=(job, [str(part) for part in argv], tc, dict(changes)),
            daemon=True, name=f"web-job-{job_id}")
        self._job_thread = thread
        thread.start()
        return {"ok": True, "accepted": True, "job_id": job_id,
                "kind": "cmake_cache_apply",
                "argv": [str(part) for part in argv]}

    def _cmake_cache_apply_worker(self, job: dict, argv: list[str], tc,
                                  changes: dict) -> None:
        job_id = job["job_id"]

        def emit(text: str, tag: str = "out") -> None:
            self.emit_log(text, tag, job_id=job_id)

        result = 1
        try:
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            rc = self.runner.run_blocking(argv, Path(job["product"].root), tc.env(),
                                          lambda line: emit(line, "out"))
            result = int(rc)
            if result == 0:
                emit(f"已应用 {len(changes)} 个缓存变量并重新配置", "ok")
        except Exception as error:  # noqa: BLE001 - 异常也必须发 job_done 释放锁
            self._log_exception(error)
            emit(f"应用缓存变量异常：{error!r}", "err")
            result = 1
        finally:
            self._finish_job(job, result)

    # ------------------------------------------------------------ 端点：Git

    def _git_lock(self, product_id: str) -> threading.Lock:
        with self._guard:
            lock = self._git_locks.get(product_id)
            if lock is None:
                lock = threading.Lock()
                self._git_locks[product_id] = lock
            return lock

    def _acquire_git_lock(self, product) -> threading.Lock:
        """每产品 git 锁（不同产品可并行；重入 409 git_busy）。"""
        lock = self._git_lock(product.id)
        if not lock.acquire(blocking=False):
            raise WebError(409, "git_busy",
                           "该产品的 Git 操作正在进行中，请稍候再试",
                           {"product": product.id})
        return lock

    def _git_target(self, payload_or_query: dict, *, from_payload: bool):
        """校验产品存在且是 git 仓库（否则 404 product_not_found / 409 not_a_repo）。"""
        product = (self._payload_product(payload_or_query) if from_payload
                   else self._query_product(payload_or_query))
        root = Path(product.root)
        try:
            repo = gitops.is_repo(root)
        except gitops.GitError:
            repo = False
        if not repo:
            raise WebError(
                409, "not_a_repo",
                f"{product.display_name} 不是有效的 git 仓库（如果是工作树，链接可能已损坏）。",
                {"product": product.id})
        return product, root

    @staticmethod
    def _git_entries_payload(root: Path) -> list[dict]:
        entries = gitops.status_entries(root)
        return [{"status": status, "path": path} for status, path in entries]

    @staticmethod
    def _is_protected_diff_path(path: str) -> bool:
        """相对仓库根规范化匹配 products/common/app/src/control.c（Windows 大小写不敏感）。"""
        norm = str(path).replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        if platform.system() == "Windows":
            return norm.casefold() == PROTECTED_DIFF_FILE.casefold()
        return norm == PROTECTED_DIFF_FILE

    def git_branches(self, query: dict | None = None) -> dict:
        product, root = self._git_target(query or {}, from_payload=False)
        try:
            locals_, remotes = gitops.branches(root)
            current = gitops.current_branch(root)
        except gitops.GitError as error:
            raise WebError(500, "git_error", str(error)) from None
        return {"ok": True, "product": product.id, "current": current,
                "locals": locals_, "remotes": remotes}

    def git_status(self, query: dict | None = None) -> dict:
        product, root = self._git_target(query or {}, from_payload=False)
        try:
            branch = gitops.current_branch(root)
            commit = gitops.current_commit(root)
            upstream = gitops.upstream(root)
            entries = self._git_entries_payload(root)
        except gitops.GitError as error:
            raise WebError(500, "git_error", str(error)) from None
        return {"ok": True, "product": product.id, "branch": branch,
                "commit": commit, "upstream": upstream,
                "dirty": bool(entries), "entries": entries}

    def git_log(self, query: dict | None = None) -> dict:
        query = query or {}
        product, root = self._git_target(query, from_payload=False)
        raw_limit = query.get("limit")
        if raw_limit is None or raw_limit == "":
            limit = 300
        else:
            text = str(raw_limit).strip()
            if not re.fullmatch(r"-?\d+", text):
                raise WebError(400, "invalid_field", "limit 必须是 1..1000 的整数",
                               {"field": "limit"})
            limit = int(text)
            if not 1 <= limit <= 1000:
                raise WebError(400, "invalid_field", "limit 必须是 1..1000 的整数",
                               {"field": "limit"})
        try:
            output = gitops.log_graph(root, limit=limit)
        except gitops.GitError as error:
            raise WebError(500, "git_error", str(error)) from None
        return {"ok": True, "product": product.id, "limit": limit,
                "text": output, "lines": len(output.splitlines())}

    def _registered_roots(self) -> list[Path]:
        roots: list[Path] = []
        for record in self.registry.records():
            try:
                roots.append((Path(self.registry.base_dir)
                              / record.get("path", "")).resolve())
            except OSError:
                continue
        return roots

    def git_worktrees(self, query: dict | None = None) -> dict:
        product, root = self._git_target(query or {}, from_payload=False)
        try:
            items = gitops.worktrees(root)
        except gitops.GitError as error:
            raise WebError(500, "git_error", str(error)) from None
        registered = self._registered_roots()
        registered_set = set(registered)
        try:
            main_resolved = root.resolve()
        except OSError:
            main_resolved = root
        worktrees_payload = []
        for item in items:
            try:
                item_resolved = item.path.resolve()
            except OSError:
                item_resolved = item.path
            worktrees_payload.append({
                "path": str(item_resolved),
                "branch": item.branch,
                "branch_label": item.branch_label,
                "head": item.head,
                "detached": bool(item.detached),
                "bare": bool(item.bare),
                "prunable": bool(item.prunable),
                "locked": bool(item.locked),
                "is_main": bool(item_resolved == main_resolved),
                "is_dir": bool(item.path.is_dir()),
                "registered": bool(item_resolved in registered_set),
                "tags": [],
            })
        return {"ok": True, "product": product.id,
                "count": len(worktrees_payload), "worktrees": worktrees_payload,
                "registered_roots": [str(path) for path in registered]}

    def _start_git_task(self, product, title: str, action, *,
                        lock: threading.Lock | None = None,
                        announce: str | None = None) -> str:
        """后台线程跑 git 写任务（fetch/pull/commit），输出→log，结束→git_done。"""
        if lock is None:
            lock = self._acquire_git_lock(product)
        try:
            with self._guard:
                self._git_counter += 1
                task_id = f"git-{self._git_counter:04d}"
            if announce:
                self.emit_log(announce, "info")

            def worker() -> None:
                rc = 1
                error_text = ""
                released = False
                try:
                    try:
                        rc, out, err = action()
                        text = "\n".join(part for part in (out, err) if part)
                        tag = "out" if rc == 0 else "err"
                        for line in text.splitlines():
                            self.emit_log(line, tag)
                        if rc != 0:
                            error_text = err or out or ""
                    except Exception as error:  # noqa: BLE001
                        self._log_exception(error)
                        rc = 1
                        error_text = str(error)
                    if rc == 0:
                        try:
                            self.invalidate_toolchain_cache()
                            with self.products_lock:
                                result = controller.reload_products_data(
                                    self.registry, self.state, list(self.products),
                                    write_kinds=True, emit=self.emit_log)
                                self._apply_reloaded(result)
                        except Exception as error:  # noqa: BLE001
                            self._log_exception(error)
                    self.emit_log(f"{title}：{'完成' if rc == 0 else '失败'}",
                                  "ok" if rc == 0 else "err")
                    # 先释放锁再发 git_done：前端收到完成事件立刻发起下一个
                    # git 操作时不会误撞 git_busy。
                    lock.release()
                    released = True
                    self.publish_control("git_done", {
                        "task_id": task_id, "product": product.id, "title": title,
                        "rc": int(rc), "error": error_text,
                    })
                    if rc == 0:
                        self._broadcast_products_changed(
                            "git", f"{product.id}: {title}", product.id)
                finally:
                    if not released:
                        try:
                            lock.release()
                        except RuntimeError:
                            pass

            thread = threading.Thread(target=worker, daemon=True,
                                      name=f"web-git-{task_id}")
            thread.start()
        except Exception:
            # 线程创建失败等：归还锁
            if lock.locked():
                try:
                    lock.release()
                except RuntimeError:
                    pass
            raise
        return task_id

    def git_fetch(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        title = f"获取 {product.id}"
        task_id = self._start_git_task(
            product, title, lambda: gitops.fetch(root),
            announce=f"{product.id}: 正在获取远端…")
        return {"ok": True, "accepted": True, "task_id": task_id,
                "title": title, "product": product.id}

    def git_switch(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        branch = payload.get("branch")
        if not isinstance(branch, str) or not branch.strip():
            raise WebError(400, "invalid_field", "缺少 branch", {"field": "branch"})
        branch = branch.strip()
        remote = self._bool_value(payload, "remote", False)
        stash_confirm = self._bool_value(payload, "stash_confirm", False)
        lock = self._acquire_git_lock(product)
        try:
            try:
                if not remote and branch == gitops.current_branch(root):
                    raise WebError(409, "already_on_branch", "已经是当前分支。",
                                   {"branch": branch})
                entries = self._git_entries_payload(root)
            except gitops.GitError as error:
                raise WebError(500, "git_error", str(error)) from None
            stashed = False
            if entries:
                protected = [item for item in entries
                             if self._is_protected_diff_path(item["path"])]
                if protected:
                    # 冻结决定 #3：红线守卫优先于 stash_confirm，绝不 stash/切换
                    raise WebError(
                        409, "protected_dirty_file",
                        "受保护文件 products/common/app/src/control.c 有未提交改动，"
                        "不能用自动 stash 切换分支；请手工处理后再切换",
                        {"protected": [PROTECTED_DIFF_FILE], "entries": entries})
                if not stash_confirm:
                    raise WebError(
                        409, "dirty",
                        "工作区有未提交修改。\n\n"
                        "是 = 先 stash（含未跟踪文件）再切换\n否 = 取消",
                        {"entries": entries})
                try:
                    gitops.stash_push(root, f"botyard-gui: before switch to {branch}")
                except gitops.GitError as error:
                    raise WebError(409, "stash_failed", str(error)) from None
                stashed = True
            try:
                gitops.switch_branch(root, branch, remote=remote)
            except gitops.GitError as error:
                raise WebError(409, "switch_failed", str(error)) from None
            self.emit_log(f"{product.id}: 已切换到 {branch}", "ok")
            with self.products_lock:
                result = controller.reload_products_data(
                    self.registry, self.state, list(self.products),
                    write_kinds=True, emit=self.emit_log)
                self._apply_reloaded(result)
        finally:
            lock.release()
        self._broadcast_products_changed("git",
                                         f"{product.id}: 已切换到 {branch}",
                                         product.id)
        return {"ok": True, "product": product.id, "branch": branch,
                "remote": remote, "stashed": stashed, "switched": True}

    def git_pull(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        mode = payload.get("mode")
        if mode not in ("ff", "merge", "rebase"):
            raise WebError(400, "invalid_option", f"未知拉取策略：{mode!r}",
                           {"field": "mode", "allowed": ["ff", "merge", "rebase"]})
        lock = self._acquire_git_lock(product)
        handed_off = False
        try:
            try:
                entries = self._git_entries_payload(root)
            except gitops.GitError as error:
                raise WebError(500, "git_error", str(error)) from None
            if entries:
                raise WebError(409, "dirty", "先提交或 stash 再拉取。",
                               {"entries": entries})
            title = f"拉取 {product.id}"
            task_id = self._start_git_task(
                product, title, lambda: gitops.pull(root, mode), lock=lock)
            handed_off = True
        finally:
            # _start_git_task 在线程创建失败时会自行归还锁；这里避免二次释放
            if not handed_off and lock.locked():
                lock.release()
        return {"ok": True, "accepted": True, "task_id": task_id,
                "title": title, "mode": mode, "product": product.id}

    @staticmethod
    def _validate_commit_files(files) -> list[str]:
        if (not isinstance(files, list) or not files
                or not all(isinstance(item, str) and item.strip() for item in files)):
            raise WebError(400, "validation_error", "没有勾选要提交的文件",
                           {"field": "files"})
        cleaned: list[str] = []
        for index, item in enumerate(files):
            text = item.strip()
            if ("\x00" in text or Path(text).is_absolute()
                    or re.match(r"^[A-Za-z]:", text)
                    or text.startswith(("/", "\\\\"))):
                raise WebError(400, "validation_error",
                               f"文件路径不合法：{item}",
                               {"field": f"files[{index}]"})
            parts = text.replace("\\", "/").split("/")
            if ".." in parts:
                raise WebError(400, "validation_error",
                               f"文件路径不合法：{item}",
                               {"field": f"files[{index}]"})
            cleaned.append(text)
        return cleaned

    def git_commit(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        files = self._validate_commit_files(payload.get("files"))
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            raise WebError(400, "validation_error", "提交信息不能为空",
                           {"field": "message"})
        title = f"提交 {product.id}"
        task_id = self._start_git_task(
            product, title,
            lambda: gitops.commit_selected(root, files, message.strip()))
        return {"ok": True, "accepted": True, "task_id": task_id,
                "title": title, "product": product.id}

    def _find_worktree(self, root: Path, raw_path):
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise WebError(400, "invalid_field", "缺少 path", {"field": "path"})
        try:
            target = Path(raw_path).expanduser()
            if not target.is_absolute():
                target = Path(self.registry.base_dir) / target
            target = target.resolve()
        except (OSError, ValueError) as error:
            raise WebError(400, "invalid_field", f"路径无效：{error}",
                           {"field": "path"}) from None
        try:
            items = gitops.worktrees(root)
        except gitops.GitError as error:
            raise WebError(500, "git_error", str(error)) from None
        for item in items:
            try:
                item_path = item.path.resolve()
            except OSError:
                item_path = item.path
            if item_path == target:
                return item
        raise WebError(400, "unknown_worktree", f"工作树不在列表里：{target}",
                       {"path": str(target)})

    def _register_worktree_path(self, folder: Path):
        """把工作树目录登记为产品（等价 add_product_directory）；返回 (id, registered, already, record)。"""
        try:
            folder = Path(folder).resolve()
        except OSError:
            folder = Path(folder)
        added_new = False
        with self.products_lock:
            records = list(self.registry.records())
            known = controller.record_paths(self.registry, records)
            existing = known.get(folder)
            if existing is not None:
                return existing.get("id"), True, True, dict(existing)
            added, skipped = controller.add_product_directories(self.registry, [folder])
            if not added:
                reason = skipped[0][1] if skipped else "无法登记"
                raise WebError(400, "invalid_field", f"{folder}（{reason}）",
                               {"path": str(folder)})
            record = dict(added[0]["record"])
            product_id = record["id"]
            with self.state_lock:
                self.state["product"] = product_id
            self.save_state()
            result = controller.reload_products_data(
                self.registry, self.state, list(self.products),
                write_kinds=True, emit=self.emit_log)
            self._apply_reloaded(result)
            added_new = True
        if added_new:
            self._broadcast_products_changed(
                "git", f"已登记工作树：{record['id']}", record["id"])
        return product_id, True, False, record

    def git_worktree_create(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        base = payload.get("base")
        if not isinstance(base, str) or not base.strip():
            raise WebError(400, "invalid_field", "先选基准分支", {"field": "base"})
        base = base.strip()
        branch_raw = payload.get("branch")
        if branch_raw is not None and not isinstance(branch_raw, str):
            raise WebError(400, "invalid_field", "branch 必须是字符串",
                           {"field": "branch"})
        branch = (branch_raw or "").strip() or base
        if any(char.isspace() for char in branch) or branch.startswith("-"):
            raise WebError(400, "invalid_branch", "分支名不合法", {"field": "branch"})
        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
            raise WebError(400, "invalid_field", "缺少 path", {"field": "path"})
        try:
            path = Path(raw_path).expanduser()
            if not path.is_absolute():
                path = Path(self.registry.base_dir) / path
            path = path.resolve()
        except (OSError, ValueError) as error:
            raise WebError(400, "invalid_field", f"路径无效：{error}",
                           {"field": "path"}) from None
        new_branch = self._bool_value(payload, "new_branch", True)
        register = self._bool_value(payload, "register", True)
        if path.exists():
            raise WebError(400, "path_exists", "路径已存在", {"path": str(path)})
        lock = self._acquire_git_lock(product)
        registered = False
        already = False
        product_id = None
        try:
            try:
                gitops.add_worktree(root, path, branch,
                                    new_branch=new_branch, base=base)
            except gitops.GitError as error:
                raise WebError(409, "git_error", str(error)) from None
            if register:
                product_id, registered, already, _record = self._register_worktree_path(path)
        finally:
            lock.release()
        return {"ok": True, "path": str(path), "branch": branch,
                "new_branch": new_branch, "registered": registered,
                "already_registered": already, "product": product_id}

    def git_worktree_remove(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        force = self._bool_value(payload, "force", False)
        lock = self._acquire_git_lock(product)
        try:
            item = self._find_worktree(root, payload.get("path"))
            try:
                item_resolved = item.path.resolve()
                main_resolved = root.resolve()
            except OSError:
                item_resolved, main_resolved = item.path, root
            if item_resolved == main_resolved or item.path == root:
                raise WebError(400, "main_repo_cannot_remove", "主仓库不能移除。",
                               {"path": str(item.path)})
            try:
                gitops.remove_worktree(root, item.path, force=force)
            except gitops.GitError as error:
                raise WebError(409, "remove_failed", str(error),
                               {"message": str(error),
                                "path": str(item.path)}) from None
            try:
                with self.products_lock:
                    result = controller.reload_products_data(
                        self.registry, self.state, list(self.products),
                        write_kinds=True, emit=self.emit_log)
                    self._apply_reloaded(result)
            except Exception as error:  # noqa: BLE001 - 重载失败不影响已移除
                self._log_exception(error)
        finally:
            lock.release()
        self._broadcast_products_changed("git", f"已移除工作树：{item.path}",
                                         product.id)
        return {"ok": True, "path": self._resolved_str(item.path),
                "force": bool(force), "removed": True}

    def git_worktree_prune(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        lock = self._acquire_git_lock(product)
        try:
            try:
                gitops.prune_worktrees(root)
            except gitops.GitError as error:
                raise WebError(409, "git_error", str(error)) from None
        finally:
            lock.release()
        return {"ok": True, "pruned": True}

    def git_worktree_repair(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        lock = self._acquire_git_lock(product)
        try:
            item = self._find_worktree(root, payload.get("path"))
            try:
                gitops.repair_worktree(root, item.path)
            except gitops.GitError as error:
                raise WebError(409, "git_error", str(error)) from None
        finally:
            lock.release()
        return {"ok": True, "repaired": True}

    def git_worktree_register(self, payload: dict) -> dict:
        product, root = self._git_target(payload, from_payload=True)
        lock = self._acquire_git_lock(product)
        try:
            item = self._find_worktree(root, payload.get("path"))
            try:
                folder = item.path.resolve()
            except OSError:
                folder = item.path
            product_id, registered, already, record = self._register_worktree_path(folder)
        finally:
            lock.release()
        response = {"ok": True, "registered": bool(registered),
                    "already": bool(already)}
        if product_id:
            response["product"] = product_id
        if record:
            response["record"] = copy.deepcopy(record)
        return response

    # ------------------------------------------------------------ 端点：产物管理

    def _artifact_allowed_roots(self) -> list[Path]:
        """产物源路径允许的根：已登记产品根 + 扫描根 + 会话 browse_root。"""
        roots: set[Path] = set()
        for product in self.products:
            try:
                roots.add(Path(product.root).resolve())
            except OSError:
                continue
        try:
            for root in self.registry.scan_roots():
                roots.add(Path(root).resolve())
        except OSError:
            pass
        if self._artifact_browse_root is not None:
            try:
                roots.add(Path(self._artifact_browse_root).resolve())
            except OSError:
                pass
        return list(roots)

    def _artifact_path_in_allowed(self, path: Path) -> bool:
        for root in self._artifact_allowed_roots():
            try:
                path.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def _resolve_artifact_path(self, raw, field: str = "path") -> Path:
        if not isinstance(raw, str) or not raw.strip():
            raise WebError(400, "invalid_field", "缺少路径", {"field": field})
        if "\x00" in raw:
            raise WebError(400, "invalid_field", "路径含非法字符", {"field": field})
        try:
            path = self._resolve_user_path(raw)
        except (OSError, ValueError) as error:
            raise WebError(400, "invalid_field", f"路径无效：{error}",
                           {"field": field}) from None
        if not self._artifact_path_in_allowed(path):
            raise WebError(403, "path_not_allowed", "路径不在允许的范围内",
                           {"path": str(path)})
        return path

    def _artifact_paths(self, payload: dict, field: str = "paths") -> list[Path]:
        raw = payload.get(field)
        if (not isinstance(raw, list) or not raw
                or not all(isinstance(item, str) and item.strip() for item in raw)):
            raise WebError(400, "invalid_field", f"{field} 必须是非空字符串数组",
                           {"field": field})
        return [self._resolve_artifact_path(item, field=f"{field}[{index}]")
                for index, item in enumerate(raw)]

    @staticmethod
    def _artifact_validate_files(paths: list[Path]) -> list[Path]:
        for path in paths:
            if not path.exists() or not path.is_file():
                raise WebError(404, "file_not_found", f"文件不存在：{path}",
                               {"path": str(path)})
            if not artifacts.is_artifact(path):
                raise WebError(400, "invalid_artifact",
                               "只能操作 .bin / .hex 产物文件", {"path": str(path)})
        return paths

    @staticmethod
    def _validate_conflict(payload: dict):
        conflict = payload.get("conflict")
        if conflict in (None, ""):
            return None
        if not isinstance(conflict, str) or conflict not in CONFLICT_CHOICES:
            raise WebError(400, "invalid_field",
                           "conflict 只能是 overwrite 或 rename",
                           {"field": "conflict"})
        return conflict

    def _artifact_target_dir(self, raw) -> Path:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise WebError(400, "invalid_field", "缺少 target", {"field": "target"})
        try:
            target = self._resolve_user_path(raw)
        except (OSError, ValueError) as error:
            raise WebError(400, "invalid_field", f"target 无效：{error}",
                           {"field": "target"}) from None
        if not target.exists() or not target.is_dir():
            raise WebError(400, "target_not_dir", f"目标目录不存在：{target}",
                           {"target": str(target)})
        return target

    def _run_copy_items(self, paths: list[Path], target: Path, conflict,
                        *, move: bool = False):
        conflicts = artifacts.conflict_names(paths, target)
        if conflicts and conflict is None:
            raise WebError(409, "artifact_conflict",
                           f"{len(conflicts)} 个文件在目标目录已存在。",
                           {"conflicts": conflicts, "target": str(target)})
        overwrite = conflict == "overwrite"
        rename = conflict == "rename"
        try:
            done, errors = artifacts.copy_items(
                paths, target, move=move, overwrite=overwrite, rename=rename)
        except Exception as error:  # noqa: BLE001
            self._log_exception(error)
            raise WebError(500, "copy_failed", f"复制失败：{error}") from None
        return [str(Path(item).resolve()) for item in done], [str(item) for item in errors]

    def _artifact_scan_roots(self, scope: str, product, browse_root):
        if scope == "current":
            return [Path(product.root) / "build"]
        if scope == "all":
            return [Path(item.root) / "build" for item in self.products]
        if scope == "browse":
            return [browse_root]
        return list(self.registry.scan_roots())

    def _artifacts_tree(self, items: list[dict], roots: list[Path]) -> list[dict]:
        groups: dict[str, dict] = {}
        order: list[str] = []
        for item in items:
            path = Path(item["path"])
            owner = artifacts.owner_of(path, self.products)
            if owner is not None:
                key = f"owner:{owner.id}"
                base = Path(owner.root).resolve()
                label = owner.display_name
                owner_id = owner.id
            else:
                base = Path(roots[0]) if roots else path.parent
                key = f"other:{base}"
                label = f"其他（{base.name}）"
                owner_id = None
            group = groups.get(key)
            if group is None:
                group = {"owner_id": owner_id, "label": label,
                         "root": str(base), "tree": {}, "items": []}
                groups[key] = group
                order.append(key)
            group["items"].append(path)
            try:
                rel = path.parent.resolve().relative_to(Path(base).resolve())
                parts = rel.parts
            except (ValueError, OSError):
                parts = (path.parent.name,)
            node = group["tree"]
            for part in parts:
                node = node.setdefault(part, {})

        def build(nodes: dict, prefix: Path, group_items: list[Path]) -> list[dict]:
            out = []
            for name in sorted(nodes.keys(), key=lambda text: str(text).casefold()):
                child = nodes[name]
                dir_path = prefix / name
                direct = sum(1 for item in group_items if item.parent == dir_path)
                out.append({
                    "name": name, "path": str(dir_path), "count": direct,
                    "children": build(child, dir_path, group_items),
                })
            return out

        result = []
        for key in order:
            group = groups[key]
            result.append({
                "owner_id": group["owner_id"], "label": group["label"],
                "root": group["root"],
                "dirs": build(group["tree"], Path(group["root"]), group["items"]),
            })
        return result

    def artifacts_scan(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        scope = payload.get("scope")
        if scope is None:
            scope = "auto"
        if scope not in ("auto", "current", "all", "browse"):
            raise WebError(400, "invalid_field", "scope 只能是 auto/current/all/browse",
                           {"field": "scope"})
        kind = payload.get("kind")
        if kind is None:
            kind = "bin"
        if kind == "全部":
            kind = "all"
        if kind not in ("bin", "hex", "all"):
            raise WebError(400, "invalid_field", "kind 只能是 bin/hex/all",
                           {"field": "kind"})
        include_metadata = self._bool_value(payload, "include_metadata", False)
        all_dirs = self._bool_value(payload, "all_dirs", False)
        product = None
        product_raw = payload.get("product")
        if product_raw is not None and product_raw != "":
            if not isinstance(product_raw, str):
                raise WebError(400, "invalid_field", "product 必须是字符串",
                               {"field": "product"})
            product = self._find_product(product_raw)
        if scope == "current" and product is None:
            product = self._state_product()
            if product is None:
                raise WebError(400, "invalid_field", "缺少 product",
                               {"field": "product"})
        browse_root = None
        if scope == "browse":
            raw_root = payload.get("browse_root")
            if (not isinstance(raw_root, str) or not raw_root.strip()
                    or "\x00" in raw_root):
                raise WebError(400, "invalid_field", "browse 范围需要 browse_root",
                               {"field": "browse_root"})
            try:
                browse_root = self._resolve_user_path(raw_root)
            except (OSError, ValueError) as error:
                raise WebError(400, "invalid_field", f"browse_root 无效：{error}",
                               {"field": "browse_root"}) from None
            if not browse_root.exists() or not browse_root.is_dir():
                raise WebError(404, "file_not_found", f"浏览目录不存在：{browse_root}",
                               {"field": "browse_root", "path": str(browse_root)})
            with self._fs_lock:
                self._artifact_browse_root = browse_root
        roots = self._artifact_scan_roots(scope, product, browse_root)
        resolved_roots: list[Path] = []
        for root in roots:
            try:
                resolved_roots.append(Path(root).resolve())
            except OSError:
                resolved_roots.append(Path(root))
        scanned = artifacts.scan_artifacts(
            resolved_roots, include_metadata=include_metadata, all_dirs=all_dirs)
        filtered = artifacts.filter_kind(scanned, kind)
        truncated = len(filtered) > ARTIFACT_SCAN_LIMIT
        if truncated:
            filtered = filtered[:ARTIFACT_SCAN_LIMIT]
        items: list[dict] = []
        for art in filtered:
            try:
                resolved = art.path.resolve()
            except OSError:
                resolved = art.path
            owner = artifacts.owner_of(resolved, self.products)
            variant, profile = artifacts.labels_for_path(resolved, self.products)
            items.append({
                "path": str(resolved), "name": resolved.name,
                "size": int(art.size), "mtime": float(art.mtime),
                "variant": variant, "profile": profile,
                "owner_id": owner.id if owner is not None else None,
                "owner_name": owner.display_name if owner is not None else None,
                "parent_dir": str(resolved.parent),
            })
        tree = self._artifacts_tree(items, resolved_roots)
        return {"ok": True, "scope": scope,
                "roots": [str(root) for root in resolved_roots],
                "kind": kind, "count": len(items), "items": items,
                "tree": tree, "truncated": truncated}

    def artifacts_preview(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        path = self._resolve_artifact_path(payload.get("path"))
        if not path.exists() or not path.is_file():
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)})
        if not artifacts.is_artifact(path):
            raise WebError(403, "path_not_allowed",
                           "只能预览 .bin / .hex 产物文件", {"path": str(path)})
        try:
            text = artifacts.preview_text(
                path, max_bytes=ARTIFACT_PREVIEW_BYTES,
                max_lines=ARTIFACT_PREVIEW_LINES)
            if path.suffix.lower() == ".hex":
                truncated = "…（已截断，共 " in text
            else:
                truncated = path.stat().st_size > ARTIFACT_PREVIEW_BYTES
        except FileNotFoundError:
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)}) from None
        except OSError as error:
            raise WebError(500, "read_failed", f"读取失败：{error}",
                           {"path": str(path)}) from None
        return {"ok": True, "path": str(path), "name": path.name,
                "text": text, "truncated": bool(truncated)}

    def _artifacts_clip_write(self, payload: dict, mode: str) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        paths = self._artifact_paths(payload)
        self._artifact_validate_files(paths)
        with self._fs_lock:
            self._clip = (mode, list(paths))
        label = "已复制" if mode == "copy" else "已剪切"
        return {"ok": True, "mode": mode, "count": len(paths),
                "paths": [str(path) for path in paths],
                "status": f"{label} {len(paths)} 个文件，选目录后点「粘贴」"}

    def artifacts_copy(self, payload: dict) -> dict:
        return self._artifacts_clip_write(payload, "copy")

    def artifacts_cut(self, payload: dict) -> dict:
        return self._artifacts_clip_write(payload, "cut")

    def artifacts_paste(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        target = self._artifact_target_dir(payload.get("target"))
        conflict = self._validate_conflict(payload)
        with self._fs_lock:
            clip = self._clip
            if clip is None or not clip[1]:
                raise WebError(409, "clipboard_empty", "剪贴板是空的")
            mode, clip_paths = clip
            existing = [Path(path) for path in clip_paths if Path(path).is_file()]
            if not existing:
                self._clip = None
                raise WebError(409, "clipboard_stale", "剪贴板里的文件已不存在",
                               {"paths": [str(path) for path in clip_paths]})
            done, errors = self._run_copy_items(
                existing, target, conflict, move=(mode == "cut"))
            cleared = False
            if mode == "cut" and not errors:
                self._clip = None
                cleared = True
        status = (f"粘贴完成 {len(done)} 个到 {target}"
                  + ("；有错误" if errors else ""))
        return {"ok": True, "mode": mode, "target": str(target), "done": done,
                "errors": errors, "clipboard_cleared": cleared, "status": status}

    def artifacts_export(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        paths = self._artifact_paths(payload)
        self._artifact_validate_files(paths)
        target = self._artifact_target_dir(payload.get("target"))
        conflict = self._validate_conflict(payload)
        with self._fs_lock:
            done, errors = self._run_copy_items(paths, target, conflict, move=False)
        status = (f"已导出 {len(done)} 个文件到 {target}"
                  + ("；有错误" if errors else ""))
        return {"ok": True, "target": str(target), "done": done,
                "errors": errors, "status": status}

    def artifacts_delete(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        raw_paths = payload.get("paths")
        if (not isinstance(raw_paths, list) or not raw_paths
                or not all(isinstance(item, str) and item.strip() for item in raw_paths)):
            raise WebError(400, "invalid_field", "paths 必须是非空字符串数组",
                           {"field": "paths"})
        paths = [self._resolve_artifact_path(item, field=f"paths[{index}]")
                 for index, item in enumerate(raw_paths)]
        deleted: list[str] = []
        errors: list[str] = []
        with self._fs_lock:
            try:
                for path in paths:
                    if not path.exists():
                        errors.append(f"{path.name}：文件不存在")
                        continue
                    if not path.is_file():
                        errors.append(f"{path.name}：不是文件，不能删除")
                        continue
                    if not artifacts.is_artifact(path):
                        errors.append(f"{path.name}：只能删除 .bin / .hex 产物文件")
                        continue
                    try:
                        path.unlink()
                        deleted.append(str(path))
                    except OSError as error:
                        errors.append(f"{path.name}：{error}")
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
                raise WebError(500, "delete_failed", f"删除失败：{error}") from None
        status = f"已删除 {len(deleted)} 个文件" + ("；有错误" if errors else "")
        return {"ok": True, "deleted": deleted, "errors": errors, "status": status}

    def artifacts_rename(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        path = self._resolve_artifact_path(payload.get("path"))
        new_name = payload.get("new_name")
        if not isinstance(new_name, str) or not new_name.strip():
            raise WebError(400, "invalid_field", "缺少 new_name",
                           {"field": "new_name"})
        new_name = new_name.strip()
        # 禁路径分隔符/盘符/NUL，且不允许 . / .. 作为整个文件名（防路径穿越）
        if (new_name in (".", "..")
                or any(char in new_name for char in ("/", "\\", ":", "\x00"))):
            raise WebError(400, "invalid_name", "文件名不合法",
                           {"field": "new_name"})
        if not path.exists() or not path.is_file():
            raise WebError(404, "file_not_found", f"文件不存在：{path}",
                           {"path": str(path)})
        if not artifacts.is_artifact(path):
            raise WebError(400, "invalid_artifact",
                           "只能重命名 .bin / .hex 产物文件", {"path": str(path)})
        target = path.parent / new_name
        with self._fs_lock:
            if target.exists():
                raise WebError(409, "name_exists", "同名文件已存在",
                               {"path": str(target)})
            try:
                path.rename(target)
            except OSError as error:
                raise WebError(500, "rename_failed", f"重命名失败：{error}") from None
        return {"ok": True, "path": self._resolved_str(target), "name": new_name,
                "status": "已重命名"}

    def artifacts_system_copy(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        paths = self._artifact_paths(payload)
        self._artifact_validate_files(paths)
        if platform.system() != "Windows":
            raise WebError(501, "unsupported_platform",
                           "系统文件剪贴板只支持 Windows")
        try:
            artifacts.system_copy_files(paths)
        except OSError as error:
            raise WebError(500, "clipboard_failed",
                           f"写系统剪贴板失败：{error}") from None
        return {"ok": True, "count": len(paths),
                "status": "已放进系统剪贴板，可在资源管理器里 Ctrl+V"}

    def artifacts_system_paste(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        target = self._artifact_target_dir(payload.get("target"))
        conflict = self._validate_conflict(payload)
        if platform.system() != "Windows":
            raise WebError(501, "unsupported_platform",
                           "系统文件剪贴板只支持 Windows")
        try:
            paths = [Path(item) for item in artifacts.system_paste_files()]
        except OSError as error:
            raise WebError(500, "paste_failed",
                           f"读取系统剪贴板失败：{error}") from None
        if not paths:
            return {"ok": True, "empty": True, "done": [], "errors": [],
                    "status": "系统剪贴板里没有文件"}
        with self._fs_lock:
            try:
                done, errors = self._run_copy_items(paths, target, conflict,
                                                    move=False)
            except WebError as error:
                if error.code == "copy_failed":
                    raise WebError(500, "paste_failed", error.message) from None
                raise
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
                raise WebError(500, "paste_failed", f"粘贴失败：{error}") from None
        status = f"从系统剪贴板粘贴 {len(done)} 个" + ("；有错误" if errors else "")
        return {"ok": True, "empty": False, "target": str(target), "done": done,
                "errors": errors, "status": status}

    # ------------------------------------------------------------ 端点：合并烧录

    @staticmethod
    def _merge_base_from_text(value) -> int:
        if isinstance(value, bool):
            raise WebError(400, "invalid_app_base", "app 基址格式不对",
                           {"field": "app_base"})
        if isinstance(value, int):
            base = value
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                raise WebError(400, "invalid_app_base", "app 基址格式不对",
                               {"field": "app_base"})
            try:
                base = int(text, 0)
            except ValueError:
                raise WebError(400, "invalid_app_base",
                               f"app 基址格式不对：{text!r}（用 0x08003000 这种）",
                               {"field": "app_base"}) from None
        else:
            raise WebError(400, "invalid_app_base", "app 基址格式不对",
                           {"field": "app_base"})
        if base <= merge.BOOT_BASE:
            raise WebError(400, "invalid_app_base", "app 基址必须大于 boot 基址",
                           {"field": "app_base"})
        return base

    def _merge_resolve(self, payload: dict) -> dict:
        """按契约 3.11.1 计算合并计划（只读）；plan/merge/flash 共用。"""
        if not isinstance(payload, dict):
            raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
        product = self._payload_product(payload)
        preset = payload.get("preset")
        if not isinstance(preset, str) or not preset.strip():
            raise WebError(400, "invalid_field", "缺少 preset", {"field": "preset"})
        entry = product.entry(preset.strip())
        if entry is None:
            raise WebError(404, "entry_not_found",
                           f"产品 {product.id} 没有 preset {preset!r}",
                           {"field": "preset"})
        if entry.is_all or not entry.flashable:
            raise WebError(409, "merge_not_applicable",
                           "「all」是汇总目标，不能合并烧录；请选具体变体",
                           {"product": product.id, "preset": entry.preset})
        if merge.is_boot_product(product):
            raise WebError(
                409, "is_boot_product",
                "当前选的是 BootLoader 工程。合并烧录要从 App 产品发起：\n"
                "请先在左侧选 App 产品（如 botyard-hand-daq-finger），选好对应变体，"
                "再点「合并烧录…」。Boot 变体会按 App 变体名自动配对。",
                {"product": product.id})
        boot_raw = payload.get("boot_product")
        if boot_raw is not None and boot_raw != "":
            if not isinstance(boot_raw, str):
                raise WebError(400, "invalid_field",
                               "boot_product 必须是字符串或 null",
                               {"field": "boot_product"})
            boot_product = next((item for item in self.products
                                 if item.id == boot_raw), None)
            if (boot_product is None or boot_product.id == product.id
                    or not merge.is_boot_product(boot_product)):
                raise WebError(404, "boot_product_missing",
                               f"指定的 BootLoader 产品不存在：{boot_raw}",
                               {"field": "boot_product"})
        else:
            boot_product = merge.find_boot_product(
                self.products, entry.variant, product.id)
            if boot_product is None:
                raise WebError(404, "boot_product_missing",
                               "products.json 里没有可用的 BootLoader 产品（如 botyard-hand-boot）",
                               {"field": "boot_product"})
        saved = controller.merge_saved_state(self.state, product.id)
        boot_presets = [item.preset for item in boot_product.entries]
        raw_boot_preset = payload.get("boot_preset")
        if raw_boot_preset is not None and not isinstance(raw_boot_preset, str):
            raise WebError(400, "invalid_field",
                           "boot_preset 必须是字符串或 null",
                           {"field": "boot_preset"})
        boot_preset = (raw_boot_preset or "").strip()
        if not boot_preset:
            saved_preset = saved.get("bootPreset")
            if saved_preset and saved_preset in boot_presets:
                boot_preset = saved_preset
            else:
                boot_preset = merge.boot_preset_for(entry.variant, boot_presets) or ""
        if not boot_preset:
            raise WebError(404, "boot_preset_missing", "未选择 boot 变体",
                           {"field": "boot_preset"})
        try:
            linker_base, _length, region_source = merge.app_region(product)
        except ValueError as error:
            raise WebError(400, "merge_plan_error", str(error),
                           {"field": "product"}) from None
        raw_app_base = payload.get("app_base")
        if raw_app_base is not None and raw_app_base != "":
            chosen_base = self._merge_base_from_text(raw_app_base)
        else:
            # 对齐 merge_ui._refresh：上次沿用链接脚本默认值时随新链接脚本更新，
            # 手动改过的值保留；未存过则用链接脚本值。
            fresh = f"0x{linker_base:08X}"
            saved_base = saved.get("appBase")
            if (saved_base and saved.get("linkerBase") == saved_base
                    and saved_base != fresh):
                chosen_text = fresh
            else:
                chosen_text = saved_base or fresh
            chosen_base = self._merge_base_from_text(chosen_text)
        try:
            plan = merge.build_plan(product, entry, boot_product,
                                    boot_preset, chosen_base)
        except FileNotFoundError as error:
            message = str(error)
            if "boot 产物不存在" in message:
                raise WebError(404, "boot_bin_missing", message,
                               {"boot_product": boot_product.id,
                                "boot_preset": boot_preset}) from None
            if "app 产物不存在" in message:
                raise WebError(404, "app_bin_missing", message,
                               {"product": product.id, "preset": entry.preset}) from None
            raise WebError(404, "file_not_found", message) from None
        except ValueError as error:
            raise WebError(400, "merge_plan_error", str(error)) from None
        except OSError as error:
            raise WebError(400, "merge_plan_error",
                           f"合并计划失败：{error}") from None
        warnings = list(plan.warnings)
        tk_warnings: list[str] = []
        if plan.boot_version:
            tk_warnings.append(f"boot 版本 v{plan.boot_version}")
        if region_source is None:
            tk_warnings.append("没读到链接脚本，app 基址来自兜底表")
        if chosen_base != linker_base:
            tk_warnings.append(
                f"app 基址 {chosen_base:#x} 与链接脚本 {linker_base:#x} 不一致")
        if boot_presets and boot_preset not in boot_presets:
            tk_warnings.append("boot 变体不在可选项里")
        for item in tk_warnings:
            if item not in warnings:
                warnings.append(item)
        try:
            app_size = plan.app_bin.stat().st_size
            boot_size = plan.boot_bin.stat().st_size
        except OSError as error:
            raise WebError(404, "app_bin_missing",
                           f"读取产物信息失败：{error}") from None
        plan_payload = {
            "product_id": product.id,
            "preset": entry.preset,
            "boot_product_id": boot_product.id,
            "boot_preset": boot_preset,
            "boot_version": plan.boot_version,
            "app_bin": self._resolved_str(plan.app_bin),
            "app_bin_size": int(app_size),
            "boot_bin": self._resolved_str(plan.boot_bin),
            "boot_bin_size": int(boot_size),
            "app_base": f"0x{plan.app_base:08X}",
            "app_base_int": int(plan.app_base),
            "app_end": f"0x{plan.app_end:08X}",
            "region_source": self._resolved_str(region_source) if region_source else None,
            "linker_base": f"0x{linker_base:08X}",
            "merged_path": self._resolved_str(plan.merged),
            "warnings": warnings,
        }
        # Tk _merge 总是把 linkerBase 一并写回（只要 app_region 可解析）
        saved_payload = {
            "bootPreset": boot_preset,
            "appBase": f"0x{chosen_base:08X}",
            "linkerBase": f"0x{linker_base:08X}",
        }
        return {"product": product, "entry": entry, "plan": plan,
                "plan_payload": plan_payload, "saved": saved_payload}

    @staticmethod
    def _merge_build_data(plan) -> bytes:
        """调用 merge.build_merged 校验并拼接；失败映射 400 merge_invalid + errors。"""
        try:
            data, _errors = merge.build_merged(plan)
            return data
        except ValueError as error:
            errors: list[str] = []
            try:
                errors = merge.validate(
                    plan.boot_bin.read_bytes(), plan.app_bin.read_bytes(),
                    plan.app_base, plan.app_end)
            except OSError:
                errors = []
            if not errors:
                errors = [str(error)]
            raise WebError(400, "merge_invalid", str(error),
                           {"errors": errors}) from None
        except OSError as error:
            raise WebError(404, "file_not_found",
                           f"读取产物失败：{error}") from None

    def _merge_save_state(self, product, saved: dict) -> dict:
        """写 state.merge[pid]（bootPreset/appBase/linkerBase）并保存状态。"""
        with self.state_lock:
            merge_state = controller.save_merge_state(self.state, product.id, saved)
            result = dict(merge_state)
        self.save_state()
        return result

    def merge_plan(self, payload: dict) -> dict:
        ctx = self._merge_resolve(payload)
        return {"ok": True, "product": ctx["product"].id,
                "plan": ctx["plan_payload"], "saved": ctx["saved"]}

    def merge_merge(self, payload: dict) -> dict:
        ctx = self._merge_resolve(payload)
        product = ctx["product"]
        plan = ctx["plan"]
        self._bool_value(payload, "confirm", False)
        data = self._merge_build_data(plan)
        with self._fs_lock:
            try:
                plan.merged.parent.mkdir(parents=True, exist_ok=True)
                plan.merged.write_bytes(data)
            except OSError as error:
                raise WebError(500, "write_failed",
                               f"写入失败：{error}") from None
        state_merge = self._merge_save_state(product, ctx["saved"])
        return {"ok": True, "product": product.id,
                "merged_path": self._resolved_str(plan.merged),
                "size": len(data), "app_base": f"0x{plan.app_base:08X}",
                "plan": ctx["plan_payload"], "state_merge": state_merge}

    def merge_flash(self, payload: dict) -> dict:
        ctx = self._merge_resolve(payload)
        product = ctx["product"]
        entry = ctx["entry"]
        plan = ctx["plan"]
        self._bool_value(payload, "confirm", False)
        data = self._merge_build_data(plan)
        # 冻结决定 #12：verify/erase 取 state.debug["<pid>:<preset>"]（缺省 true/false）；
        # OpenOCD 配置在 worker 内取 product.debug_for(entry)，不叠加 state 自定义。
        saved_debug = (self.state.get("debug") or {}).get(
            controller.debug_key(product.id, entry.preset), {})
        if not isinstance(saved_debug, dict):
            saved_debug = {}
        verify = bool(saved_debug.get("verify", True))
        erase = bool(saved_debug.get("erase", False))
        # 冻结决定 #5：统一前台 job 锁；busy 409 且不写盘/不发事件。
        job = self._reserve_front_job(
            kind="merge_flash", product=product, entry=entry,
            extra={"merge_flash": {"ok": False, "message": "", "dump": ""}})
        try:
            with self._fs_lock:
                try:
                    plan.merged.parent.mkdir(parents=True, exist_ok=True)
                    plan.merged.write_bytes(data)
                except OSError as error:
                    raise WebError(500, "write_failed",
                                   f"写入失败：{error}") from None
            self._merge_save_state(product, ctx["saved"])
        except Exception:
            self._abort_reserved_job(job)
            raise
        job_id = job["job_id"]
        try:
            self._publish_job_started(job)
            log_path = self._open_log_file(SPECIAL_JOB_TITLES["merge_flash"])
            job["log_file"] = str(log_path) if log_path else None
            self.emit_log(
                f"===== {SPECIAL_JOB_TITLES['merge_flash']} · "
                f"{product.display_name} / {entry.preset} =====", "cmd", job_id=job_id)
            thread = threading.Thread(
                target=self._merge_flash_worker,
                args=(job, plan, data, verify, erase),
                daemon=True, name=f"web-job-{job_id}")
            self._job_thread = thread
            thread.start()
        except Exception as error:  # noqa: BLE001 - 线程启动失败也要释放锁
            self._log_exception(error)
            message = f"烧录失败：{error}"
            job["merge_flash_done"] = {"ok": False, "message": message, "dump": ""}
            job["extra"] = {"merge_flash": {"ok": False, "message": message, "dump": ""}}
            self._finish_job(job, 1)
            raise WebError(500, "internal_error",
                           f"启动烧录线程失败：{error}") from None
        return {"ok": True, "accepted": True, "job_id": job_id,
                "kind": "merge_flash", "product": product.id,
                "preset": entry.preset,
                "merged_path": self._resolved_str(plan.merged), "size": len(data)}

    def _merge_flash_worker(self, job: dict, plan, data: bytes,
                            verify: bool, erase: bool) -> None:
        """等价 merge_ui._flash_worker（merge_ui.py:254-305）：擦除/烧录/读回比较。"""
        job_id = job["job_id"]
        product = job["product"]
        entry = job["entry"]

        def emit(text: str, tag: str = "out") -> None:
            self.emit_log(text, tag, job_id=job_id)

        ok = False
        message = ""
        dump_text = ""
        try:
            tc = self._resolve_toolchain(Path(product.root))
            # 冻结决定 #12：严格 1:1，探针接口/目标取 product.debug_for(entry)
            debug = product.debug_for(entry)
            cfg, _created = commands.ensure_openocd_cfg(
                debug, self.cache_dir(), f"merge-{product.id}")
            env = tc.env()
            root = Path(product.root)
            if erase:
                argv = commands.erase_argv(tc.openocd.path, cfg)
                emit("$ " + " ".join(str(part) for part in argv), "cmd")
                rc = self.runner.run_blocking(
                    argv, root, env, lambda line: emit(line, "out"))
                if rc != 0:
                    message = "全片擦除失败，已停止"
                    return
            argv = commands.flash_image_argv(
                tc.openocd.path, cfg, plan.merged, merge.BOOT_BASE, verify=verify)
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            rc = self.runner.run_blocking(
                argv, root, env, lambda line: emit(line, "out"))
            if rc != 0:
                message = "烧录失败"
                return
            dump = self.cache_dir() / (
                f"merged-verify-{time.strftime('%Y%m%d-%H%M%S')}.bin")
            argv = commands.dump_image_argv(
                tc.openocd.path, cfg, dump, merge.BOOT_BASE, len(data))
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            rc = self.runner.run_blocking(
                argv, root, env, lambda line: emit(line, "out"))
            if rc != 0:
                message = "读回失败"
                return
            actual = dump.read_bytes() if dump.is_file() else b""
            matched, count, first = merge.compare_images(data, actual)
            if matched:
                ok = True
                message = f"烧录完成，读回一致（{len(data):,} 字节）"
            else:
                address = merge.BOOT_BASE + (first or 0)
                message = f"读回不一致：{count} 个字节，首个在 0x{address:08X}"
            dump_text = str(dump)
        except (OSError, ValueError) as error:
            ok = False
            message = f"烧录失败：{error}"
            dump_text = ""
        except Exception as error:  # noqa: BLE001 - 兜底也必须发双事件释放锁
            self._log_exception(error)
            ok = False
            message = f"烧录失败：{error!r}"
            dump_text = ""
        finally:
            if not message:
                message = "烧录失败"
            job["merge_flash_done"] = {"ok": bool(ok), "message": message,
                                       "dump": dump_text}
            job["extra"] = {"merge_flash": {"ok": bool(ok),
                                            "message": message,
                                            "dump": dump_text}}
            self._finish_job(job, 0 if ok else 1)

    # ------------------------------------------------------------ 心跳空闲退出

    def _idle_loop(self) -> None:
        interval = min(1.0, max(0.02, self.idle_seconds / 5.0))
        # 记录 SSE 从有到无的时间：休眠唤醒/网络抖动后浏览器需要一点时间才能重新连上
        # SSE 或补心跳；只在“无 SSE 且无心跳都超过空闲阈值”时才退出，避免刚唤醒就
        # 误判无人使用而关闭服务（随后页面操作就会报 Failed to fetch）。
        sse_absent_since: float | None = None
        while not self._idle_stop.wait(interval):
            if self.closing:
                break
            if not self.idle_exit_allowed:
                continue
            now = time.monotonic()
            if self.bus.subscriber_count > 0:
                sse_absent_since = None
                continue
            if sse_absent_since is None:
                sse_absent_since = now
            with self._guard:
                seen = self.heartbeat_seen
                last = self.last_heartbeat
            if not seen or last is None:
                continue
            if (now - last > self.idle_seconds
                    and now - sse_absent_since > self.idle_seconds):
                self.shutdown_reason = "idle"
                self.emit_log(
                    f"超过 {self.idle_seconds:g}s 没有心跳且无活跃事件连接，自动退出",
                    "warn")
                self.request_shutdown("idle")
                break

    # ------------------------------------------------------------ 关停

    def request_shutdown(self, reason: str = "api", delay: float = 0.02) -> None:
        """返回响应后再在独立线程触发优雅退出（契约 1.5）。"""
        self.shutdown_reason = reason or self.shutdown_reason

        def worker() -> None:
            if delay > 0:
                time.sleep(delay)
            self.shutdown()

        threading.Thread(target=worker, daemon=True,
                         name="web-shutdown").start()

    def shutdown(self, *, save_state_file: bool = True) -> None:
        """清理顺序严格按契约 1.5：watcher → 任务/会话进程 → 安装/同步 →
        SSE/服务器 → 状态落盘/日志 → 退出。幂等，可被多个线程同时调用。"""
        with self._shutdown_lock:
            if self._shutdown_done:
                self.shutdown_finished.wait(5)
                return
            self.closing = True
            self.stop_event.set()
            # 1. 停止 watcher / 空闲计时 / dev 静态监听
            self._watcher_stop.set()
            self._dev_stop.set()
            self._idle_stop.set()
            current = threading.current_thread()
            for thread in (self._watcher_thread, self._dev_thread, self._idle_thread):
                if thread is not None and thread is not current and thread.is_alive():
                    thread.join(timeout=3)
            # 2. 取消前台任务 + 遗留会话进程（等待线程退出，最多 5s）
            try:
                self.runner.cancel()
            except Exception as error:  # noqa: BLE001
                self._log_exception(error)
            if (self.session_proc is not None
                    and getattr(self.session_proc, "poll", lambda: None)() is None):
                try:
                    runner.kill_tree(self.session_proc)
                except Exception:  # noqa: BLE001
                    pass
            job_thread = self._job_thread
            if job_thread is not None and job_thread is not current and job_thread.is_alive():
                job_thread.join(timeout=5)
            # 3. 工具链安装 / skills 同步
            try:
                self.install_stop.set()
            except Exception:  # noqa: BLE001
                pass
            for thread in (self._install_thread, self._skills_thread):
                if thread is not None and thread is not current and thread.is_alive():
                    thread.join(timeout=3)
            # 4. 关闭所有 SSE 连接与服务（先唤醒 SSE 处理线程退出并退订）
            self.bus.close()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and self.bus.subscriber_count > 0:
                time.sleep(0.02)
            server = self._server
            if server is not None:
                try:
                    server.shutdown()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    server.server_close()
                except Exception:  # noqa: BLE001
                    pass
            # 5. 保存状态（Web 不写 geometry 键；smoke 不写盘）并关日志句柄
            if save_state_file:
                try:
                    self.save_state()
                except WebError as error:
                    try:
                        self._log_exception(error)
                    except Exception:  # noqa: BLE001
                        pass
            self._close_log_handle()
            self.bus.join_batcher(timeout=1.0)
            self._shutdown_done = True
            self.shutdown_finished.set()

    # ------------------------------------------------------------ 供 web_server 使用的小工具

    def current_job_payload(self) -> dict | None:
        with self._guard:
            if self.current_job is None:
                return None
            return {
                "job_id": self.current_job["job_id"],
                "kind": self.current_job["kind"],
                "product": self.current_job["product"].id,
                "preset": self.current_job["entry"].preset,
            }
