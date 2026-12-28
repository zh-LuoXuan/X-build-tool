"""CMakeCache.txt 的读取、展示与「应用并重新配置」。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

EDITABLE_TYPES = ("BOOL", "STRING", "PATH", "FILEPATH")


@dataclass
class CacheVar:
    name: str
    type: str
    value: str
    doc: str = ""

    @property
    def editable(self) -> bool:
        return self.type in EDITABLE_TYPES

    @property
    def is_bool(self) -> bool:
        return self.type == "BOOL"


def parse_cache(path: Path) -> list[CacheVar]:
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    variables: list[CacheVar] = []
    doc_lines: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.startswith("//"):
            doc_lines.append(line[2:].strip())
            continue
        if not line or line.startswith("#"):
            doc_lines.clear()
            continue
        name, sep, rest = line.partition(":")
        if not sep:
            doc_lines.clear()
            continue
        kind, _, value = rest.partition("=")
        if not kind:
            doc_lines.clear()
            continue
        variables.append(CacheVar(name=name, type=kind.upper(), value=value,
                                  doc=" ".join(doc_lines)))
        doc_lines.clear()
    return variables


def visible(variables: list[CacheVar], show_all: bool = False) -> list[CacheVar]:
    if show_all:
        return variables
    hidden = 0
    shown: list[CacheVar] = []
    for variable in variables:
        if variable.type == "INTERNAL":
            hidden += 1
            continue
        if variable.name.startswith("CMAKE_") or variable.name.startswith("_"):
            hidden += 1
            continue
        shown.append(variable)
    return shown


def hidden_count(variables: list[CacheVar], show_all: bool = False) -> int:
    return len(variables) - len(visible(variables, show_all))


def apply_argv(cmake: Path, root: Path, binary_dir: Path, changes: dict[str, str]) -> list[str]:
    """用 -D 重新配置（保留其余 cache），相当于 cmake-gui 的 Configure。"""
    argv = [str(cmake), "-S", str(root), "-B", str(binary_dir)]
    for key, value in changes.items():
        argv.extend(["-D", f"{key}={value}"])
    return argv
