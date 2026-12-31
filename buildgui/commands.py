"""命令与脚本拼装：cmake / openocd / gdb。所有路径在这层统一转成绝对路径。"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from .model import DebugConfig


def quote(part: str) -> str:
    return f'"{part}"' if (" " in part or "\t" in part) else part


def display(argv: list[str]) -> str:
    return " ".join(quote(str(part)) for part in argv)


def _slashes(path: Path) -> str:
    return str(path).replace("\\", "/")


# ---------------------------------------------------------------- cmake

def configure_argv(cmake: Path, preset: str) -> list[str]:
    return [str(cmake), "--preset", preset]


def build_argv(cmake: Path, preset: str) -> list[str]:
    return [str(cmake), "--build", "--preset", preset]


# ---------------------------------------------------------------- openocd

def openocd_cfg_text(debug: DebugConfig) -> str:
    lines = [f"source [find {debug.interface}]"]
    # DAPLink 的 CMSIS-DAPv2 USB bulk 接口在 Windows 上无法稳定打开（cannot read IDR /
    # CMD_INFO failed），工程自带 cfg 与生成的临时 cfg 都统一改用 HID 后端。
    if "cmsis-dap" in str(debug.interface).lower():
        lines.append("cmsis-dap backend hid")
    lines.append(f"transport select {debug.transport}")
    lines.append(f"adapter speed {debug.speed_khz}")
    lines.append(f"source [find {debug.target}]")
    return "\n".join(lines) + "\n"


def ensure_openocd_cfg(debug: DebugConfig, cache_dir: Path, stem: str) -> tuple[Path, bool]:
    """有工程自带 cfg 就用它；没有就在工具缓存目录生成一份（不写产品目录）。"""
    if debug.cfg_path and Path(debug.cfg_path).is_file():
        return Path(debug.cfg_path), False
    folder = Path(cache_dir) / "openocd"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}.cfg"
    text = openocd_cfg_text(debug)
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return path, True


def erase_argv(openocd: Path, cfg: Path) -> list[str]:
    return [str(openocd), "-f", str(cfg),
            "-c", "init",
            "-c", "reset halt",
            "-c", "flash erase_sector 0 0 last",
            "-c", "shutdown"]


def flash_argv(openocd: Path, cfg: Path, elf: Path, verify: bool = True) -> list[str]:
    command = f"program {{{_slashes(elf)}}}"
    if verify:
        command += " verify"
    command += " reset exit"
    return [str(openocd), "-f", str(cfg), "-c", command]


def flash_image_argv(openocd: Path, cfg: Path, image: Path, address: int,
                     verify: bool = True) -> list[str]:
    command = f"program {{{_slashes(image)}}} 0x{address:08X}"
    if verify:
        command += " verify"
    command += " reset exit"
    return [str(openocd), "-f", str(cfg), "-c", command]


def dump_image_argv(openocd: Path, cfg: Path, image: Path, address: int,
                    length: int) -> list[str]:
    return [str(openocd), "-f", str(cfg),
            "-c", "init",
            "-c", "reset halt",
            "-c", f"dump_image {{{_slashes(image)}}} 0x{address:08X} {length}",
            "-c", "shutdown"]


def server_argv(openocd: Path, cfg: Path, port: int = 3333) -> list[str]:
    return [str(openocd), "-f", str(cfg), "-c", f"gdb_port {port}"]


# ---------------------------------------------------------------- gdb

ATTACH_SCRIPT = """set pagination off
set confirm off
set width 0
set print pretty on
set print elements 64
set remotetimeout 10
target extended-remote localhost:{port}
monitor halt
bt
echo \\n--- 已连接（目标已 halt）。continue / bt / info registers / monitor reset halt ---\\n
"""

FLASH_DEBUG_SCRIPT = """set pagination off
set confirm off
set width 0
set print pretty on
set print elements 64
set remotetimeout 10
target extended-remote localhost:{port}
monitor reset halt
tbreak main
continue
"""


def gdb_script(mode: str, port: int = 3333) -> str:
    if mode == "attach":
        return ATTACH_SCRIPT.format(port=port)
    return FLASH_DEBUG_SCRIPT.format(port=port)


def gdb_argv(gdb: Path, elf: Path, script: Path) -> list[str]:
    return [str(gdb), "-q", str(elf), "-x", str(script)]


def gdb_bat(title: str, workdir: Path, gdb: Path, elf: Path, script: Path) -> str:
    """双击/新窗口用的启动脚本。

    cmd 对批处理的要求：CRLF + 纯 ASCII（含中文或 LF 都会解析错位），
    所以这里只用 ASCII，换行由 CRLF 明确给出，写入时用二进制避免二次翻译。
    """
    return (
        "@echo off\r\n"
        f"title {title}\r\n"
        f'cd /d "{_slashes(workdir)}"\r\n'
        f'"{_slashes(gdb)}" -q "{_slashes(elf)}" -x "{_slashes(script)}"\r\n'
        "echo.\r\n"
        "echo [gdb exited - press any key to close]\r\n"
        "pause >nul\r\n"
    )


def write_gdb_files(cache_dir: Path, mode: str, elf: Path, gdb: Path,
                    title: str, workdir: Path) -> tuple[Path, Path]:
    folder = Path(cache_dir) / "gdb"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    script = folder / f"{stamp}.gdb"
    script.write_text(gdb_script(mode), encoding="utf-8")
    bat = folder / f"{stamp}.bat"
    # cmd 批处理必须 CRLF；用二进制写，避免文本模式的换行翻译
    bat.write_bytes(gdb_bat(title, workdir, gdb, elf, script).encode("ascii", errors="replace"))
    return script, bat
