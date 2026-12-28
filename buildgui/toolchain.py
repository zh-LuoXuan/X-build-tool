"""工具链解析：按 toolchain.lock.json 定位绝对路径并校验版本。

不依赖 PATH —— PATH 里的 cmake 是 4.4.2，锁里是 4.4.4。
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .model import CREATE_NO_WINDOW, load_json
from .state import app_dir

TOOL_DIR = app_dir()
_FALLBACK_SUFFIX = Path("skills") / "active" / "keil-to-cmake" / "assets" / "tools" / "setup" / "toolchain.lock.json"
EXE = ".exe" if platform.system() == "Windows" else ""


def bundled_lock() -> Path:
    """工具自带的锁表：优先工具目录里的（可被 botyard-skills 同步更新），否则用 exe 内嵌的。"""
    external = app_dir() / "tools" / "setup" / "toolchain.lock.json"
    if external.is_file():
        return external
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parent.parent
    return base / "tools" / "setup" / "toolchain.lock.json"


def fallback_locks() -> list[Path]:
    """botyard-skills（以及旧 team-dev-config）里锁表的位置。"""
    candidates: list[Path] = []
    for base in (TOOL_DIR, TOOL_DIR.parent, TOOL_DIR.parent.parent):
        for name in ("botyard-skills", "team-dev-config"):
            candidates.append(base / name / _FALLBACK_SUFFIX)
    candidates.append(TOOL_DIR.parent / "team-dev-config" / "assets" / "tools" / "setup" / "toolchain.lock.json")
    return candidates


def default_root() -> Path:
    env = os.environ.get("BOTYARD_TOOLCHAIN_ROOT")
    if env:
        return Path(env)
    return Path.home() / ".botyard" / "toolchains"


@dataclass
class Tool:
    key: str
    expected: str
    path: Path
    actual: str = ""
    ok: bool = False
    note: str = ""


@dataclass
class Toolchain:
    root: Path
    lock_path: Path
    cmake: Tool
    ninja: Tool
    gcc: Tool
    gdb: Tool
    openocd: Tool
    host_gcc: Tool | None = None
    problems: list[str] = field(default_factory=list)

    def all_tools(self) -> list[Tool]:
        tools = [self.cmake, self.ninja, self.gcc, self.openocd, self.gdb]
        if self.host_gcc is not None:
            tools.append(self.host_gcc)
        return tools

    def ok(self) -> bool:
        return all(tool.ok for tool in self.all_tools())

    def path_entries(self) -> list[str]:
        """给子进程 PATH 用的目录（cmake/ninja/gcc/openocd）。"""
        dirs: list[str] = []
        paths = [self.cmake.path, self.ninja.path, self.gcc.path, self.openocd.path]
        if self.host_gcc is not None:
            paths.append(self.host_gcc.path)
        for path in paths:
            if path and path.exists():
                folder = path.parent if path.is_file() else path
                if str(folder) not in dirs:
                    dirs.append(str(folder))
        return dirs

    def env(self, base: dict | None = None) -> dict:
        env = dict(base or os.environ)
        parts = self.path_entries()
        current = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(parts + ([current] if current else []))
        env["BOTYARD_TOOLCHAIN_ROOT"] = str(self.root)
        return env


def _run_version(exe: Path, args: tuple[str, ...]) -> str:
    try:
        out = subprocess.run([str(exe), *args], capture_output=True, text=True,
                             timeout=8, creationflags=CREATE_NO_WINDOW,
                             encoding="utf-8", errors="replace")
        text = (out.stdout or "") + (out.stderr or "")
        return text.strip().splitlines()[0].strip() if text.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _verify(key: str, expected: str, path: Path, needle: str) -> Tool:
    tool = Tool(key=key, expected=expected, path=path)
    if not path.exists():
        tool.note = "未安装"
        return tool
    tool.actual = _run_version(path, ("--version",))
    tool.ok = bool(tool.actual) and (needle in tool.actual)
    if not tool.ok:
        tool.note = f"输出里没有 {needle!r}"
    return tool


def resolve_lock(product_root: Path) -> tuple[dict, Path]:
    """优先用产品自己的锁，其次用工具自带的锁，最后退回 botyard-skills / team-dev-config 的锁。"""
    candidates = [Path(product_root) / "tools" / "setup" / "toolchain.lock.json"]
    candidates.append(bundled_lock())
    candidates += [path for path in fallback_locks() if path.is_file()]
    for candidate in candidates:
        data = load_json(candidate)
        if data:
            return data, candidate
    raise FileNotFoundError("找不到 toolchain.lock.json")


def resolve_paths(root: Path, lock: dict) -> dict[str, Path]:
    comp = lock.get("components", {})
    def version(key: str) -> str:
        return comp.get(key, {}).get("version", "")
    gcc_bin = root / "arm-none-eabi-gcc" / version("arm-none-eabi-gcc") / "bin"
    paths = {
        "cmake": root / "cmake" / version("cmake") / "bin" / f"cmake{EXE}",
        "ninja": root / "ninja" / version("ninja") / f"ninja{EXE}",
        "gcc": gcc_bin / f"arm-none-eabi-gcc{EXE}",
        "gdb": gcc_bin / f"arm-none-eabi-gdb{EXE}",
        "openocd": root / "openocd" / version("openocd") / "bin" / f"openocd{EXE}",
    }
    if "host-gcc" in comp:
        paths["host-gcc"] = root / "host-gcc" / version("host-gcc") / "bin" / f"gcc{EXE}"
    return paths


def resolve(product_root: Path, verify: bool = True) -> Toolchain:
    lock, lock_path = resolve_lock(Path(product_root))
    root = default_root()
    paths = resolve_paths(root, lock)
    comp = lock.get("components", {})

    def expected(key: str) -> str:
        return comp.get(key, {}).get("version", "")

    def needle(key: str, fallback: str) -> str:
        """优先用锁里写的 expectContains（例如 gcc 的 15.2.1、openocd 的 0.12.0）。"""
        return comp.get(key, {}).get("verify", {}).get("expectContains") or fallback

    tools = {
        key: Tool(key=key, expected=expected(key), path=paths[key])
        for key in ("cmake", "ninja", "gcc", "openocd")
    }
    tools["gdb"] = Tool(key="gdb", expected=f"随 gcc {expected('arm-none-eabi-gcc')}", path=paths["gdb"])
    if verify:
        tools["cmake"] = _verify("cmake", expected("cmake"), paths["cmake"],
                                 needle("cmake", expected("cmake")))
        tools["ninja"] = _verify("ninja", expected("ninja"), paths["ninja"],
                                 needle("ninja", expected("ninja")))
        tools["gcc"] = _verify("gcc", expected("arm-none-eabi-gcc"), paths["gcc"],
                               needle("arm-none-eabi-gcc", expected("arm-none-eabi-gcc")))
        tools["openocd"] = _verify("openocd", expected("openocd"), paths["openocd"],
                                   needle("openocd", expected("openocd")))
        # gdb 版本号跟 gcc 包一致但不是 15.2.1，只校验它能跑、且是 gdb。
        gdb = _verify("gdb", tools["gdb"].expected, paths["gdb"], "gdb")
        tools["gdb"] = gdb
    if "host-gcc" in comp:
        tools["host-gcc"] = Tool(key="host-gcc", expected=expected("host-gcc"),
                                 path=paths["host-gcc"])
        if verify:
            tools["host-gcc"] = _verify("host-gcc", expected("host-gcc"), paths["host-gcc"],
                                        needle("host-gcc", expected("host-gcc")))
    problems = [f"{tool.key}: {tool.note or '校验失败'}（{tool.path}）"
                for tool in tools.values() if not tool.ok]
    return Toolchain(root=root, lock_path=lock_path, cmake=tools["cmake"], ninja=tools["ninja"],
                     gcc=tools["gcc"], gdb=tools["gdb"], openocd=tools["openocd"],
                     host_gcc=tools.get("host-gcc"), problems=problems)
