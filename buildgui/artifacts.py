"""构建产物管理：扫描 bin/hex、文件操作、预览、系统文件剪贴板。"""
from __future__ import annotations

import ctypes
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

ARTIFACT_SUFFIXES = (".bin", ".hex")
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", ".venv-exe", "dist",
    "CMakeFiles", ".vscode", ".idea", ".cache", "logs", "log",
}


@dataclass(frozen=True)
class Artifact:
    path: Path
    size: int
    mtime: float

    @property
    def name(self) -> str:
        return self.path.name


def is_artifact(path: Path) -> bool:
    return path.suffix.lower() in ARTIFACT_SUFFIXES


def scan_artifacts(roots: list[Path], max_depth: int = 6,
                   include_metadata: bool = False,
                   all_dirs: bool = False) -> list[Artifact]:
    """在 roots 下找 bin/hex；默认只收名为 bin 的目录，且跳过 *.metadata.bin。"""
    seen: set[str] = set()
    found: list[Artifact] = []
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for current, dirs, files in os.walk(root):
            rel = Path(current).relative_to(root)
            if len(rel.parts) > max_depth:
                dirs[:] = []
                continue
            dirs[:] = [item for item in dirs if item not in SKIP_DIRS]
            for name in files:
                path = Path(current) / name
                if not is_artifact(path):
                    continue
                if not include_metadata and name.lower().endswith(".metadata.bin"):
                    continue
                if not all_dirs and path.parent.name.lower() != "bin":
                    continue
                key = str(path.resolve())
                if key in seen:
                    continue
                seen.add(key)
                try:
                    stat = path.stat()
                except OSError:
                    continue
                found.append(Artifact(path=path, size=stat.st_size, mtime=stat.st_mtime))
    return sorted(found, key=lambda item: item.mtime, reverse=True)


def filter_kind(items: list[Artifact], kind: str) -> list[Artifact]:
    """kind: bin / hex / all。"""
    if kind == "bin":
        return [item for item in items if item.path.suffix.lower() == ".bin"]
    if kind == "hex":
        return [item for item in items if item.path.suffix.lower() == ".hex"]
    return list(items)


def unique_path(folder: Path, name: str) -> Path:
    """在 folder 里给 name 找一个不冲突的名字：a.bin -> a (1).bin。"""
    target = Path(folder) / name
    if not target.exists():
        return target
    stem = Path(name).stem if len(Path(name).suffixes) <= 1 else name
    suffix = Path(name).suffix
    if len(Path(name).suffixes) > 1:
        stem = name[: len(name) - len(suffix)]
    index = 1
    while True:
        candidate = Path(folder) / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def copy_items(paths: list[Path], dest: Path, move: bool = False,
               overwrite: bool = False, rename: bool = False) -> tuple[list[Path], list[str]]:
    """复制/移动文件；返回 (成功的目标路径, 错误说明)。"""
    dest = Path(dest)
    if not dest.is_dir():
        return [], [f"目标目录不存在：{dest}"]
    done: list[Path] = []
    errors: list[str] = []
    for source in paths:
        source = Path(source)
        if not source.is_file():
            errors.append(f"文件不存在：{source}")
            continue
        target = dest / source.name
        if target.exists():
            if rename:
                target = unique_path(dest, source.name)
            elif not overwrite:
                errors.append(f"已存在：{target.name}")
                continue
        try:
            if move:
                shutil.move(str(source), str(target))
            else:
                shutil.copy2(source, target)
            done.append(target)
        except OSError as error:
            errors.append(f"{source.name}：{error}")
    return done, errors


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.2f} MB"


def hexdump(data: bytes, width: int = 16) -> str:
    lines: list[str] = []
    for offset in range(0, len(data), width):
        chunk = data[offset:offset + width]
        hex_part = " ".join(f"{byte:02X}" for byte in chunk)
        hex_part = hex_part.ljust(width * 3 - 1)
        text_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)
        lines.append(f"{offset:08X}  {hex_part}  |{text_part}|")
    return "\n".join(lines)


def preview_text(path: Path, max_bytes: int = 64 * 1024,
                 max_lines: int = 2000) -> str:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".hex":
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
        truncated = len(text) > max_lines
        body = "\n".join(text[:max_lines])
        return body + (f"\n…（已截断，共 {len(text)} 行）" if truncated else "")
    data = path.read_bytes()[:max_bytes]
    truncated = path.stat().st_size > len(data)
    body = hexdump(data)
    if truncated:
        body += f"\n…（只显示前 {human_size(len(data))}，共 {human_size(path.stat().st_size)}）"
    return body


# ---------------------------------------------------------------- 系统文件剪贴板

_CF_HDROP = 15
_GMEM_MOVEABLE = 0x0002


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _DROPFILES(ctypes.Structure):
    _fields_ = [("pFiles", ctypes.c_uint32), ("pt", _POINT),
                ("fNC", ctypes.c_bool), ("fWide", ctypes.c_bool)]


def system_copy_files(paths: list[Path]) -> None:
    """把文件放进 Windows 剪贴板（CF_HDROP），可在资源管理器里 Ctrl+V。"""
    if os.name != "nt":
        raise OSError("系统文件剪贴板只支持 Windows")
    if not paths:
        return
    text = "\0".join(str(Path(item).resolve()) for item in paths) + "\0\0"
    data = text.encode("utf-16-le")
    header = _DROPFILES()
    header.pFiles = ctypes.sizeof(_DROPFILES)
    header.fWide = True
    size = ctypes.sizeof(_DROPFILES) + len(data)
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    hglobal = kernel32.GlobalAlloc(_GMEM_MOVEABLE, size)
    if not hglobal:
        raise OSError("GlobalAlloc 失败")
    pointer = kernel32.GlobalLock(hglobal)
    try:
        ctypes.memmove(pointer, ctypes.byref(header), ctypes.sizeof(_DROPFILES))
        ctypes.memmove(pointer + ctypes.sizeof(_DROPFILES), data, len(data))
    finally:
        kernel32.GlobalUnlock(hglobal)
    if not user32.OpenClipboard(None):
        raise OSError("打不开剪贴板")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(_CF_HDROP, hglobal):
            raise OSError("SetClipboardData 失败")
    finally:
        user32.CloseClipboard()


def system_paste_files() -> list[Path]:
    """从 Windows 剪贴板读文件列表（CF_HDROP）。"""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    if not user32.OpenClipboard(None):
        return []
    try:
        handle = user32.GetClipboardData(_CF_HDROP)
        if not handle:
            return []
        count = shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
        result: list[Path] = []
        for index in range(count):
            length = shell32.DragQueryFileW(handle, index, None, 0)
            buffer = ctypes.create_unicode_buffer(length + 1)
            shell32.DragQueryFileW(handle, index, buffer, length + 1)
            if buffer.value:
                result.append(Path(buffer.value))
        return result
    finally:
        user32.CloseClipboard()
