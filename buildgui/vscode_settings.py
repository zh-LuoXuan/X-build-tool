"""把工具链绝对路径写进产品的 .vscode/settings.json（VS Code 构建/调试用）。"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import model
from .toolchain import Toolchain

REQUIRED_KEYS = (
    "cmake.cmakePath",
    "botyard.toolchainRoot",
    "cortex-debug.openocdPath",
    "cortex-debug.gdbPath",
    "cortex-debug.armToolchainPath",
)


def desired(tc: Toolchain) -> dict:
    return {
        "cmake.useCMakePresets": "always",
        "cmake.cmakePath": str(tc.cmake.path),
        "botyard.toolchainRoot": str(tc.root),
        "cortex-debug.openocdPath": str(tc.openocd.path),
        "cortex-debug.gdbPath": str(tc.gdb.path),
        "cortex-debug.armToolchainPath": str(tc.gcc.path.parent),
    }


def missing_keys(product) -> list[str]:
    path = Path(product.root) / ".vscode" / "settings.json"
    if not path.is_file():
        return list(REQUIRED_KEYS)
    data = model.load_json(path)
    if not isinstance(data, dict):
        return list(REQUIRED_KEYS)
    return [key for key in REQUIRED_KEYS if not data.get(key)]


def ensure(product, tc: Toolchain, backup_dir: Path, emit=None) -> int:
    """补齐缺失的工具路径键，保留其他设置。返回改动项数。"""
    emit = emit or (lambda text, tag="out": None)
    path = Path(product.root) / ".vscode" / "settings.json"
    data: dict = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError):
            emit(f"{product.id}: .vscode/settings.json 含注释或格式特殊，跳过自动补写", "warn")
            return 0
        if not isinstance(data, dict):
            emit(f"{product.id}: .vscode/settings.json 不是对象，跳过自动补写", "warn")
            return 0

    changes = {key: value for key, value in desired(tc).items() if data.get(key) != value}
    if not changes:
        return 0

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"settings.json.{time.strftime('%Y%m%d-%H%M%S')}.bak"
        shutil.copy2(path, backup)
    data.update(changes)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    emit(f"{product.id}: 已写入 VS Code 工具路径（{len(changes)} 项）", "info")
    return len(changes)
