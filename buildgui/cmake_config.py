"""CMake 配置注入：把 GUI 里选的 include 目录/宏定义生成成 cmake/botyard-gui.cmake。

思路（2026-12 共识）：不动工程原有配置，只生成一个托管文件，并在 CMakeLists
里插一行带标记的 include；移除时把那一行删掉。
"""
from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

GEN_REL = "cmake/botyard-gui.cmake"
HOOK_MARK = "# [botyard-gui]"
HOOK_LINE = f"{HOOK_MARK} 由 Botyard 构建工具插入，移除请用工具"
HOOK_INCLUDE = "include(cmake/botyard-gui.cmake)"

DEFINE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TARGET_RE = re.compile(r"^\s*(add_executable|add_library|add_subdirectory)\s*\(", re.IGNORECASE)
PROJECT_RE = re.compile(r"^\s*project\s*\(", re.IGNORECASE)


@dataclass
class InjectConfig:
    include_dirs: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    include_files: list[str] = field(default_factory=list)

    def clean(self) -> "InjectConfig":
        seen: set[str] = set()
        dirs = []
        for item in self.include_dirs:
            item = item.strip().replace("\\", "/").rstrip("/")
            if item and item not in seen:
                seen.add(item)
                dirs.append(item)
        seen.clear()
        files = []
        for item in self.include_files:
            item = item.strip().replace("\\", "/")
            if item and item not in seen:
                seen.add(item)
                files.append(item)
        seen.clear()
        defines = []
        for item in self.defines:
            item = item.strip()
            if item and item not in seen:
                seen.add(item)
                defines.append(item)
        return InjectConfig(include_dirs=dirs, defines=defines, include_files=files)


def effective_includes(config: InjectConfig) -> list[str]:
    """真正写进 include_directories 的目录：目录条目 + 文件条目所在目录（去重保序）。"""
    result = list(config.clean().include_dirs)
    for item in config.clean().include_files:
        parent = Path(item).parent.as_posix()
        if parent in ("", "."):
            parent = "."
        if parent not in result:
            result.append(parent)
    return result


def normalize_path(root: Path, path: Path) -> str:
    """工程内写相对工程根的 posix 路径；工程外写绝对路径。"""
    resolved = Path(path).resolve()
    root = Path(root).resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def is_inside(root: Path, relative: str) -> bool:
    return not Path(relative).is_absolute()


def generated_text(config: InjectConfig) -> str:
    config = config.clean()
    lines = [
        "# 由 Botyard 构建工具生成；重跑「生成」会覆盖本文件。",
        "# 手动修改请改 CMakeLists.txt 或换用 GUI 的注入配置。",
        "",
    ]
    includes = effective_includes(config)
    if includes:
        lines.append("include_directories(")
        for item in includes:
            if item == ".":
                lines.append('    "${CMAKE_CURRENT_SOURCE_DIR}"')
            elif Path(item).is_absolute():
                lines.append(f'    "{item}"')
            else:
                lines.append(f'    "${{CMAKE_CURRENT_SOURCE_DIR}}/{item}"')
        lines.append(")")
        lines.append("")
    if config.defines:
        lines.append("add_compile_definitions(")
        for item in config.defines:
            lines.append(f"    {item}")
        lines.append(")")
        lines.append("")
    if not includes and not config.defines:
        lines.append("# 暂无配置项。")
        lines.append("")
    return "\n".join(lines)


def conflict_reason(root: Path, entries: list[str], candidate: Path) -> str | None:
    """判断 candidate 是否和已添加的文件/目录重复（或互相覆盖）。"""
    try:
        root = Path(root).resolve()
        target_candidate = Path(candidate).resolve()
    except OSError:
        return None
    for entry in entries:
        target = Path(entry) if Path(entry).is_absolute() else root / entry
        try:
            target = target.resolve()
        except OSError:
            continue
        if target_candidate == target:
            return f"已添加过：{entry}"
        if target.is_dir() and target_candidate.is_relative_to(target):
            return f"已在已添加的目录 {entry} 下"
        if target_candidate.is_dir() and target.is_relative_to(target_candidate):
            return f"已包含已添加项 {entry}"
    return None


def validate_define(text: str) -> str | None:
    """返回错误说明；合法返回 None。允许 NAME 或 NAME=VALUE。"""
    name, _, value = text.partition("=")
    if not DEFINE_RE.match(name.strip()):
        return "宏名只能包含字母、数字、下划线，且不能以数字开头"
    if " " in value and not (value.startswith('"') and value.endswith('"')):
        return "带空格的宏值需要加引号"
    return None


def write_generated(root: Path, config: InjectConfig, backup_dir: Path) -> Path:
    path = Path(root) / GEN_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_dir / f"botyard-gui.cmake.{time.strftime('%Y%m%d-%H%M%S')}.bak")
    path.write_text(generated_text(config), encoding="utf-8")
    return path


def hook_present(text: str) -> bool:
    return any(line.strip().startswith(HOOK_MARK) for line in text.splitlines())


def _insert_index(lines: list[str]) -> int:
    for index, line in enumerate(lines):
        if TARGET_RE.match(line):
            return index
    for index, line in enumerate(lines):
        if PROJECT_RE.match(line):
            end = index
            while end < len(lines) and ")" not in lines[end]:
                end += 1
            return min(end + 1, len(lines))
    return 0


def apply_hook(root: Path, backup_dir: Path) -> bool:
    """在 CMakeLists.txt 里插一次 include 行；已存在则不动。返回是否改动。"""
    path = Path(root) / "CMakeLists.txt"
    if not path.is_file():
        raise FileNotFoundError(f"找不到 {path}")
    original = path.read_text(encoding="utf-8")
    if hook_present(original):
        return False
    lines = original.splitlines()
    index = _insert_index(lines)
    block = [HOOK_LINE, HOOK_INCLUDE]
    if index > 0 and lines[index - 1].strip():
        block = [""] + block
    lines[index:index] = block + [""] if index < len(lines) and lines[index].strip() else block
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup_dir / f"CMakeLists.txt.{time.strftime('%Y%m%d-%H%M%S')}.bak")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def remove_hook(root: Path) -> int:
    """删掉标记行和紧跟的 include 行；返回删除的行数。"""
    path = Path(root) / "CMakeLists.txt"
    if not path.is_file():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    output: list[str] = []
    removed = 0
    skip_next = False
    for line in lines:
        if skip_next:
            skip_next = False
            removed += 1
            continue
        if line.strip().startswith(HOOK_MARK):
            removed += 1
            skip_next = True
            continue
        output.append(line)
    if removed:
        path.write_text("\n".join(output) + "\n", encoding="utf-8")
    return removed


def remove_generated(root: Path) -> bool:
    path = Path(root) / GEN_REL
    if path.is_file():
        path.unlink()
        return True
    return False
