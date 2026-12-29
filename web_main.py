"""X-build-tool（HTML/Web 版）入口（不 import tkinter）。

用法：
  python web_main.py                    # 启动本地 Web 服务并打开 Edge --app / 浏览器
  python web_main.py --no-open          # 只启动服务并打印带 token 的 URL
  python web_main.py --dev              # 开发模式：静态资源禁缓存 + webui/ mtime 监听
  python web_main.py --web-smoke        # 无界面冒烟（8 项检查），退出码 0/1
  python web_main.py --env / --list     # 兼容 CLI，输出对齐旧版命令行
  python web_main.py --smoke -p <id> -t <preset>   # 兼容 CLI：真实跑 configure+build
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http.client import HTTPConnection
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

from buildgui import env_probe, ops, toolchain_install  # noqa: E402
from buildgui.env_probe import (frozen, integrity_level, integrity_name,  # noqa: E402
                                pick_entry, resolve_registry)
from buildgui.model import Registry, list_elfs  # noqa: E402
from buildgui.runner import CREATE_NO_WINDOW  # noqa: E402
from buildgui.state import cache_dir, log_dir  # noqa: E402
from buildgui.toolchain import resolve  # noqa: E402
from buildgui.web_server import WebServer, default_webui_root  # noqa: E402
from buildgui.web_session import WebSession  # noqa: E402


# ---------------------------------------------------------------- 错误输出


def show_error(title: str, message: str) -> None:
    """源码模式打印到 stderr；frozen 无控制台时写启动日志（不依赖 tkinter）。"""
    text = f"{title}: {message}"
    if frozen():
        try:
            folder = log_dir()
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "web-startup.log", "a", encoding="utf-8") as handle:
                handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
        except OSError:
            pass
        return
    print(text, file=sys.stderr)


# ---------------------------------------------------------------- 参数与 dev 判定


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Botyard CMake 编译 / 烧录 / 调试工具（Web 版）")
    parser.add_argument("--port", type=int, default=0,
                        help="监听端口（仅 127.0.0.1；0=系统随机分配）")
    parser.add_argument("--no-open", action="store_true",
                        help="不拉起浏览器/Edge 窗口，只打印 URL")
    parser.add_argument("--dev", action="store_true",
                        help="开发模式：静态资源禁缓存 + webui/ mtime 监听")
    parser.add_argument("--web-smoke", action="store_true",
                        help="无界面冒烟：启动临时服务跑 8 项检查后退出")
    parser.add_argument("-p", "--product", help="产品 id（products.json 里的 id）")
    parser.add_argument("-t", "--preset", help="configure preset 名称")
    parser.add_argument("--registry", help="products.json 路径")
    parser.add_argument("--list", action="store_true", help="列出产品和构建目标")
    parser.add_argument("--env", action="store_true", help="打印工具链解析结果")
    parser.add_argument("--smoke", action="store_true", help="真实跑一次 configure + build")
    return parser


def resolve_dev(args) -> tuple[bool, str | None]:
    """--dev 或 BOTYARD_WEB_DEV=1（命令行优先）；frozen 下只禁缓存+警告（冻结 #9）。"""
    dev = bool(getattr(args, "dev", False))
    if not dev and os.environ.get("BOTYARD_WEB_DEV", "").strip() == "1":
        dev = True
    warning = None
    if dev and frozen():
        warning = ("警告：frozen 模式下 --dev 只禁用静态资源缓存，"
                   "不支持监听 exe 外部的 webui/ 目录（Phase 3 再评估）")
    return dev, warning


# ---------------------------------------------------------------- CLI 兼容模式


def _cli_registry(path: Path):
    # 用与 Web 会话一致的方式读取；损坏时按空清单 + 问题输出，不让入口崩溃
    return WebSession._open_registry(path)


def run_list(registry_path: Path) -> int:
    registry, reg_problems = _cli_registry(registry_path)
    products, problems = registry.load()
    for problem in list(reg_problems) + list(problems):
        print(f"[清单] {problem}")
    for product in products:
        branch = f"{product.git_branch}@{product.git_commit}" if product.git_commit else "-"
        print(f"\n{product.id}  ({product.kind}, {branch})  {product.root}")
        for entry in product.entries:
            elfs = list_elfs(entry.binary_dir)
            stamp = elfs[0].name if elfs else "未编译"
            print(f"  {entry.preset:<34} {entry.profile:<6} {entry.variant:<24} {stamp}")
    return 0


def run_env(registry_path: Path, args) -> int:
    registry, _reg_problems = _cli_registry(registry_path)
    products, _problems = registry.load()
    product = env_probe.find_product(products, args.product)
    try:
        toolchain = resolve(product.root)
    except (OSError, ValueError) as error:
        print(f"工具链解析失败：{error}", file=sys.stderr)
        return 1
    print(f"工具链根目录 {toolchain.root}")
    print(f"进程完整性 {integrity_name(integrity_level())}"
          "（Low 说明 exe 放在被降权的目录里，编译会失败）")
    lock_path = toolchain_install.bundled_lock()
    print(f"工具链锁表 {lock_path}（存在={'是' if lock_path.is_file() else '否'}）")
    for tool in toolchain.all_tools():
        print(f"  {tool.key:<18} 期望 {tool.expected:<14} "
              f"{'OK' if tool.ok else '失败'}  {tool.path}")
    for problem in toolchain.problems:
        print(f"  ! {problem}")
    return 0 if toolchain.ok() else 1


def run_smoke(registry_path: Path, args) -> int:
    registry, _reg_problems = _cli_registry(registry_path)
    products, _problems = registry.load()
    product = env_probe.find_product(products, args.product)
    entry = pick_entry(product, args.preset)

    def emit(text: str, tag: str = "out") -> None:
        print(text)

    return int(ops.smoke(product, entry, emit))


# ---------------------------------------------------------------- 浏览器打开


def _candidate_browsers() -> list[Path]:
    """按平台列出可尝试的 Chromium 内核程序（--app 模式，argv 列表启动）。"""
    if platform.system() == "Windows":
        candidates: list[Path] = []
        for name in ("msedge", "msedge.exe"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
        env_roots = [os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("ProgramFiles"),
                     os.environ.get("LOCALAPPDATA")]
        for base in env_roots:
            if not base:
                continue
            for rel in (Path("Microsoft/Edge/Application/msedge.exe"),
                        Path("Google/Chrome/Application/chrome.exe")):
                candidate = Path(base) / rel
                if candidate.is_file():
                    candidates.append(candidate)
        for name in ("chrome", "chrome.exe"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
        return candidates
    candidates = []
    for name in ("google-chrome", "chromium", "chromium-browser",
                 "microsoft-edge", "microsoft-edge-stable"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    return candidates


def launch_browser(url: str, *, no_open: bool = False) -> str | None:
    """打开浏览器/Edge --app；全部用 argv 参数列表启动（不经 shell）；失败只提示不退出。"""
    if no_open:
        return None
    creation = CREATE_NO_WINDOW if platform.system() == "Windows" else 0
    if platform.system() != "Windows":
        for exe in _candidate_browsers():
            try:
                subprocess.Popen([str(exe), f"--app={url}"])
                return exe.name
            except OSError:
                continue
        xdg = shutil.which("xdg-open")
        if xdg:
            try:
                subprocess.Popen([xdg, url])
                return "xdg-open"
            except OSError:
                pass
    else:
        for exe in _candidate_browsers():
            try:
                subprocess.Popen([str(exe), f"--app={url}"], creationflags=creation)
                return exe.name
            except OSError:
                continue
    try:
        if webbrowser.open(url):
            return "default-browser"
    except Exception:  # noqa: BLE001 - 浏览器启动失败不影响服务
        pass
    return None


# ---------------------------------------------------------------- --web-smoke


def _http_request(port: int, method: str, path: str, *,
                  headers: dict | None = None, body: dict | None = None,
                  timeout: float = 10.0):
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=hdrs)
        response = conn.getresponse()
        raw = response.read()
        result_headers = {key.lower(): value for key, value in response.getheaders()}
        return response.status, result_headers, raw
    finally:
        conn.close()


def web_smoke(registry_path: Path, args) -> int:
    """无界面冒烟：8 项检查，临时状态/缓存目录，不写真实状态与 products.json。"""
    checks: list[tuple[str, bool, str]] = []

    def record(number: int, name: str, ok: bool, detail: str = "") -> bool:
        checks.append((name, bool(ok), detail))
        suffix = "" if ok else (f" · {detail}" if detail else "")
        print(f"[{number}/8] {name}: {'OK' if ok else '失败'}{suffix}", flush=True)
        return ok

    temp_root = Path(tempfile.mkdtemp(prefix="botyard-web-smoke-"))
    old_state_env = os.environ.get("BOTYARD_BUILD_GUI_STATE")
    old_cache_env = os.environ.get("BOTYARD_BUILD_GUI_CACHE")
    session = None
    server = None
    token = secrets.token_urlsafe(32)
    before_bytes = b""
    deadline = time.monotonic() + 30.0
    try:
        os.environ["BOTYARD_BUILD_GUI_STATE"] = str(temp_root / "state.json")
        os.environ["BOTYARD_BUILD_GUI_CACHE"] = str(temp_root / "cache")
        before_bytes = Path(registry_path).read_bytes()

        # 1. 启动服务
        try:
            session = WebSession(registry_path, smoke=True, dev=False, no_open=True,
                                 auto_start=False, sse_heartbeat=0.5)
            server = WebServer(session, token, dev=False, port=0,
                               webui_root=default_webui_root(), sse_heartbeat=0.5)
            server.start()
            session.start()
            alive = bool(server.thread and server.thread.is_alive())
            record(1, "启动临时服务（127.0.0.1:0）", alive,
                   "服务线程未存活")
            if not alive:
                return 1
            port = server.port
        except Exception as error:  # noqa: BLE001
            record(1, "启动临时服务（127.0.0.1:0）", False, repr(error))
            return 1

        # 2. GET / 静态首页（不要求 token）
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status, headers, _body = _http_request(port, "GET", "/")
            ctype = headers.get("content-type", "")
            record(2, "GET / 返回 200 且为 text/html",
                   status == 200 and ctype.startswith("text/html"),
                   f"status={status} content-type={ctype}")
        except Exception as error:  # noqa: BLE001
            record(2, "GET / 返回 200 且为 text/html", False, repr(error))

        # 3. bootstrap：无 token 401 / 带 token 200 字段齐全 / products.json 未改
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status0, _h0, raw0 = _http_request(port, "GET", "/api/bootstrap")
            code0 = ""
            try:
                code0 = json.loads(raw0.decode("utf-8"))["error"]["code"]
            except Exception:  # noqa: BLE001
                pass
            status1, _h1, raw1 = _http_request(
                port, "GET", "/api/bootstrap",
                headers={"X-Botyard-Token": token})
            data = json.loads(raw1.decode("utf-8")) if status1 == 200 else {}
            has_fields = all(key in data for key in ("products", "state", "selection"))
            after_bytes = Path(registry_path).read_bytes()
            unchanged = after_bytes == before_bytes
            ok = (status0 == 401 and code0 == "token_missing" and status1 == 200
                  and has_fields and unchanged)
            detail = (f"无token={status0}/{code0} 带token={status1} "
                      f"字段齐全={has_fields} products.json未改={unchanged}")
            record(3, "GET /api/bootstrap 401/200 字段齐全且纯读不写盘", ok, detail)
        except Exception as error:  # noqa: BLE001
            record(3, "GET /api/bootstrap 401/200 字段齐全且纯读不写盘", False, repr(error))

        # 4. events：无 token 401 / 带 query token 200 且 Content-Type 正确
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status0, _h0, _raw0 = _http_request(port, "GET", "/api/events")
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                quoted = urllib.parse.quote(token, safe="")
                conn.request("GET", f"/api/events?token={quoted}")
                response = conn.getresponse()
                status1 = response.status
                ctype = response.getheader("Content-Type", "")
                response.close()
            finally:
                conn.close()
            ok = (status0 == 401 and status1 == 200
                  and ctype.lower().startswith("text/event-stream"))
            record(4, "GET /api/events 401/200 且为 text/event-stream",
                   ok, f"无token={status0} 带token={status1} content-type={ctype}")
        except Exception as error:  # noqa: BLE001
            record(4, "GET /api/events 401/200 且为 text/event-stream", False, repr(error))

        # 5. env：200 且含 tools 数组
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status_b, _hb, raw_b = _http_request(
                port, "GET", "/api/bootstrap",
                headers={"X-Botyard-Token": token})
            bootstrap = json.loads(raw_b.decode("utf-8")) if status_b == 200 else {}
            products = bootstrap.get("products") or []
            path = "/api/env"
            if products:
                first_id = products[0].get("id")
                if first_id:
                    path += "?product=" + urllib.parse.quote(first_id, safe="")
            status, _h, raw = _http_request(
                port, "GET", path, headers={"X-Botyard-Token": token})
            data = json.loads(raw.decode("utf-8")) if status == 200 else {}
            ok = status == 200 and isinstance(data.get("tools"), list)
            record(5, "GET /api/env 返回 200 且含 tools 数组",
                   ok, f"status={status} tools={type(data.get('tools')).__name__}")
        except Exception as error:  # noqa: BLE001
            record(5, "GET /api/env 返回 200 且含 tools 数组", False, repr(error))

        # 6. heartbeat：无 token 401 / 带 token 200 {"ok": true}
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status0, _h0, _raw0 = _http_request(
                port, "POST", "/api/heartbeat", body={})
            status1, _h1, raw1 = _http_request(
                port, "POST", "/api/heartbeat",
                headers={"X-Botyard-Token": token}, body={})
            data = json.loads(raw1.decode("utf-8")) if status1 == 200 else {}
            ok = status0 == 401 and status1 == 200 and data == {"ok": True}
            record(6, "POST /api/heartbeat 401/200 且仅返回 ok",
                   ok, f"无token={status0} 带token={status1} body={data}")
        except Exception as error:  # noqa: BLE001
            record(6, "POST /api/heartbeat 401/200 且仅返回 ok", False, repr(error))

        # 7. shutdown：200 且服务 5 秒内停止
        try:
            if time.monotonic() > deadline:
                raise TimeoutError("整体超时 30s")
            status, _h, raw = _http_request(
                port, "POST", "/api/shutdown",
                headers={"X-Botyard-Token": token}, body={})
            data = json.loads(raw.decode("utf-8")) if status == 200 else {}
            stopped = server.wait_stopped(5.0) and session.shutdown_finished.wait(5.0)
            ok = (status == 200 and data.get("ok") is True
                  and data.get("shutting_down") is True and stopped)
            record(7, "POST /api/shutdown 200 且 5 秒内停止服务",
                   ok, f"status={status} stopped={stopped}")
        except Exception as error:  # noqa: BLE001
            record(7, "POST /api/shutdown 200 且 5 秒内停止服务", False, repr(error))

        # 8. 汇总（含 products.json 全程未改动、总耗时 < 30s）
        try:
            final_unchanged = Path(registry_path).read_bytes() == before_bytes
            elapsed = 30.0 - max(0.0, deadline - time.monotonic())
            prior_ok = all(ok for _name, ok, _detail in checks)
            ok = prior_ok and final_unchanged and elapsed < 30.0
            detail = "" if ok else (
                f"products.json未改={final_unchanged} 耗时={elapsed:.1f}s")
            record(8, "汇总全部检查通过", ok, detail)
        except Exception as error:  # noqa: BLE001
            record(8, "汇总全部检查通过", False, repr(error))
    finally:
        try:
            if session is not None and not session._shutdown_done:
                session.shutdown(save_state_file=False)
            if server is not None:
                try:
                    server.close_http()
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        if old_state_env is None:
            os.environ.pop("BOTYARD_BUILD_GUI_STATE", None)
        else:
            os.environ["BOTYARD_BUILD_GUI_STATE"] = old_state_env
        if old_cache_env is None:
            os.environ.pop("BOTYARD_BUILD_GUI_CACHE", None)
        else:
            os.environ["BOTYARD_BUILD_GUI_CACHE"] = old_cache_env
        shutil.rmtree(temp_root, ignore_errors=True)
    failed = [name for name, ok, _detail in checks if not ok]
    if failed:
        print(f"web-smoke 失败（{len(failed)} 项）：{'；'.join(failed)}", flush=True)
        return 1
    print("web-smoke 全部通过（8/8）", flush=True)
    return 0


# ---------------------------------------------------------------- 正常服务启动


def _install_signal_handlers(session: WebSession) -> None:
    def handler(_signum, _frame):
        session.request_shutdown("signal", delay=0)

    for name in ("SIGTERM", "SIGINT"):
        signal_value = getattr(signal, name, None)
        if signal_value is None:
            continue
        try:
            signal.signal(signal_value, handler)
        except (ValueError, OSError):
            pass


def serve(registry_path: Path, args) -> int:
    dev, dev_warning = resolve_dev(args)
    if dev_warning:
        print(dev_warning, file=sys.stderr)
    token = secrets.token_urlsafe(32)
    webui_root = default_webui_root()
    session = WebSession(registry_path, dev=dev, smoke=False,
                         no_open=bool(args.no_open), webui_root=webui_root,
                         # 仅正常打开窗口模式做启动自动工具链/skills 检查
                         auto_start=not args.no_open and not dev)
    server = None
    try:
        server = WebServer(session, token, dev=dev, port=int(args.port),
                           webui_root=webui_root)
    except (OSError, OverflowError) as error:
        session.shutdown(save_state_file=False)
        show_error("启动失败",
                   f"无法监听 127.0.0.1:{args.port}：{error}\n"
                   "端口可能已被占用；请换一个端口或关闭占用该端口的程序。")
        return 2
    try:
        server.start()
        session.start()
        url = server.url_with_token()
        print(f"X-build-tool Web 服务已启动：{url}", flush=True)
        if args.no_open:
            print("（--no-open：请手动复制上面的地址到浏览器打开）", flush=True)
        else:
            launched = launch_browser(url, no_open=False)
            if launched is None:
                print("未能自动打开浏览器；请手动复制上面的地址到浏览器打开", flush=True)
        _install_signal_handlers(session)
        try:
            session.stop_event.wait()
        except KeyboardInterrupt:
            session.request_shutdown("ctrl_c", delay=0)
    except Exception as error:  # noqa: BLE001 - 启动失败返回 1
        show_error("启动失败", repr(error))
        session.shutdown(save_state_file=False)
        return 1
    finally:
        # 正常退出也走同一清理；幂等
        session.shutdown()
        if server is not None:
            server.wait_stopped(5.0)
    return 0


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    modes = [bool(args.env), bool(args.list), bool(args.smoke), bool(args.web_smoke)]
    if sum(modes) > 1:
        print("参数冲突：--env / --list / --smoke / --web-smoke 只能选一个",
              file=sys.stderr)
        return 2
    if args.port < 0 or args.port > 65535:
        print(f"端口不合法：{args.port}（有效范围 0–65535）", file=sys.stderr)
        return 2

    registry_path = resolve_registry(args.registry)
    if not registry_path.is_file():
        show_error("缺少产品清单",
                   f"找不到 products.json：\n{registry_path}\n\n"
                   "把它放在程序所在目录（exe 旁边 / 工具根目录）。")
        return 2

    try:
        if args.list:
            return run_list(registry_path)
        if args.env:
            return run_env(registry_path, args)
        if args.smoke:
            return run_smoke(registry_path, args)
        if args.web_smoke:
            return web_smoke(registry_path, args)
        return serve(registry_path, args)
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return 1
        return int(code) if isinstance(code, int) else 1


if __name__ == "__main__":
    raise SystemExit(main())
