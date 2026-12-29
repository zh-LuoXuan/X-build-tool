"""进程执行：流式读取输出、按进程树取消、独立控制台窗口。"""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if platform.system() == "Windows" else 0


def decode_line(raw: bytes) -> str:
    """Windows 下 cmake 可能输出 UTF-8 或 GBK，逐个尝试。"""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding).rstrip("\r\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace").rstrip("\r\n")


class Runner:
    """同一时刻只跑一个前台进程；cancel() 按进程树杀。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._cancelled = False

    @property
    def running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def reset_cancel(self) -> None:
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _spawn(self, argv: list[str], cwd: Path, env: dict) -> subprocess.Popen:
        proc = subprocess.Popen(
            [str(part) for part in argv],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        with self._lock:
            self._proc = proc
        return proc

    def _clear(self, proc: subprocess.Popen) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None

    def run_blocking(self, argv: list[str], cwd: Path, env: dict,
                     on_line, on_command=None) -> int:
        if on_command:
            on_command(argv)
        proc = self._spawn(argv, cwd, env)
        try:
            for raw in iter(proc.stdout.readline, b""):
                on_line(decode_line(raw))
        finally:
            code = proc.wait()
            self._clear(proc)
        return code

    def start(self, argv: list[str], cwd: Path, env: dict, on_line,
              on_command=None) -> subprocess.Popen:
        if on_command:
            on_command(argv)
        proc = self._spawn(argv, cwd, env)

        def pump() -> None:
            try:
                for raw in iter(proc.stdout.readline, b""):
                    on_line(decode_line(raw))
            finally:
                on_line(f"[进程退出] 返回码 {proc.poll() if proc.poll() is not None else '?'}", )

        threading.Thread(target=pump, daemon=True).start()
        return proc

    def cancel(self) -> bool:
        self._cancelled = True
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return False
        return kill_tree(proc)


def kill_tree(proc: subprocess.Popen) -> bool:
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=10)
        else:
            proc.terminate()
        return True
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
            return True
        except OSError:
            return False


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_port(port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        time.sleep(0.2)
    return False


def kill_port_owner(port: int) -> bool:
    """找到监听该端口的 PID 并结束（仅 Windows；其余平台返回 False）。"""
    if platform.system() != "Windows":
        return False
    ps = ("$c = Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue | "
          "Select-Object -First 1; if ($c) { $c.OwningProcess }" % port)
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "-NoProfile", "-Command", ps], capture_output=True,
                             text=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        pid = out.stdout.strip().splitlines()[-1].strip() if out.stdout.strip() else ""
        if not pid.isdigit():
            return False
        subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True,
                       creationflags=CREATE_NO_WINDOW, timeout=10)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def open_console(bat: Path, title: str = "Botyard GDB") -> bool:
    """在新控制台窗口打开脚本（用系统默认终端；bat 里自带 title 和 pause）。

    Windows 行为不变（`cmd.exe /c start "" <bat>`）；非 Windows（Linux）没有
    cmd.exe/.bat 控制台，退化为用 `xdg-open` 打开脚本文件（不执行 .bat）。
    Web 版不提供控制台（调试统一交 VS Code），此分支为 Phase 3 铺路。
    """
    if platform.system() == "Windows":
        argv = ["cmd.exe", "/c", "start", "", str(bat)]
        kwargs: dict = {"creationflags": CREATE_NO_WINDOW}
    else:
        argv = ["xdg-open", str(bat)]
        kwargs = {}
    try:
        subprocess.Popen(argv, **kwargs)
        return True
    except OSError:
        return False


def open_vscode(root: Path, file: Path | None = None) -> bool:
    """用 VS Code 打开产品目录（可选定位到某个文件）。"""
    code = shutil.which("code")
    if not code:
        return False
    target = str(file) if file else str(root)
    try:
        if platform.system() == "Windows":
            # Windows 保持原实现：通过 cmd.exe /c 启动 code（code 可能是 .cmd 包装）。
            subprocess.Popen(["cmd.exe", "/c", code, target],
                             creationflags=CREATE_NO_WINDOW)
        else:
            # 非 Windows（Linux）：没有 cmd.exe，直接启动 code。
            subprocess.Popen([code, target])
        return True
    except OSError:
        return False


def open_editor(path: Path, line: int | None = None) -> bool:
    """点日志里的报错跳到 VS Code；没有 code 就退回资源管理器（Linux：xdg-open）。"""
    code = shutil.which("code")
    target = f"{path}:{line}" if line else str(path)
    try:
        if code:
            if platform.system() == "Windows":
                subprocess.Popen([code, "-g", target],
                                 creationflags=CREATE_NO_WINDOW)
            else:
                # 非 Windows（Linux）：code 直启（参数语义与 Windows 分支一致）。
                subprocess.Popen([code, "-g", target])
            return True
        if line is None and path.parent.is_dir():
            if platform.system() == "Windows":
                subprocess.Popen(["explorer.exe", f"/select,{path}"])
            else:
                # 非 Windows：xdg-open 不能像 explorer /select 那样高亮文件，
                # 打开文件所在目录作为等价回退。
                subprocess.Popen(["xdg-open", str(path.parent)])
            return True
    except OSError:
        return False
    return False


def open_path(path: Path) -> bool:
    """用系统默认程序打开文件（Windows `os.startfile` / Linux `xdg-open`）。

    供 `/api/open`（target=file）与产物管理器「打开」使用（原 `ui.py:1881`、
    `artifacts_ui.py:626`）；不做路径白名单校验，调用方必须先完成校验。
    启动失败返回 False，不抛异常。
    """
    path = Path(path)
    try:
        if platform.system() == "Windows":
            os.startfile(str(path))  # 只有 Windows 才有 os.startfile；非 Windows 走 xdg-open
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except OSError:
        return False


def open_folder(path: Path) -> bool:
    """在系统文件管理器里打开目录（Windows `explorer` / Linux `xdg-open`）。

    等价 `artifacts_ui.py:630-638` 的 `_open_folder`，供 `/api/open`（target=folder）
    与产物页「打开所在目录」使用；启动失败返回 False，不抛异常。
    """
    path = Path(path)
    try:
        if platform.system() == "Windows":
            subprocess.Popen(["explorer", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except OSError:
        return False
