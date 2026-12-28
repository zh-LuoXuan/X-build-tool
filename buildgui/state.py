"""GUI 状态与缓存目录。所有写入都落在工具目录 / %LOCALAPPDATA%，不碰产品工程。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def app_dir() -> Path:
    """工具所在目录：PyInstaller 单文件 exe 下是 exe 所在目录，否则是仓库里的工具目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


TOOL_DIR = app_dir()


def _state_file() -> Path:
    """状态文件；BOTYARD_BUILD_GUI_STATE 可指到别处（截图/测试用，不碰真实状态）。"""
    override = os.environ.get("BOTYARD_BUILD_GUI_STATE")
    return Path(override) if override else TOOL_DIR / ".gui-state.json"


STATE_FILE = _state_file()


def cache_dir() -> Path:
    override = os.environ.get("BOTYARD_BUILD_GUI_CACHE")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".cache"
    return root / "botyard-build-gui"


def log_dir() -> Path:
    folder = cache_dir() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


DEFAULT_STATE = {
    "product": None,
    "entries": {},     # product id -> preset
    "debug": {},       # product id -> {interface, transport, target, speedKHz, verify, erase}
    "firmware_packet": {"enabled": True, "root": ""},  # root 空 = 默认 ..\firmware_packet（相对工具目录）
    "geometry": "",
}


def load_state(path: Path = STATE_FILE) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(DEFAULT_STATE))
    merged = json.loads(json.dumps(DEFAULT_STATE))
    if isinstance(data, dict):
        for key, value in data.items():
            if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
                merged[key].update(value)
            else:
                # 未知键（vscode / cmake_inject / vscode_options / cmake_subtab …）原样保留
                merged[key] = value
    return merged


def save_state(state: dict, path: Path = STATE_FILE) -> None:
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
