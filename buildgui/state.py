"""GUI 状态与缓存目录。所有写入都落在工具目录 / %LOCALAPPDATA%，不碰产品工程。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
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
    """原子写状态文件：同目录临时文件写完再 os.replace。

    保持原签名与输出格式（ensure_ascii=False, indent=2），旧 Tk 版可原样读回；
    写失败时清理临时文件并抛 OSError，原状态文件保持不动（冻结决定 #7）。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state, ensure_ascii=False, indent=2)
    # 临时文件名带 pid/线程号，避免并发写同一状态文件时互相覆盖临时文件
    temp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, target)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def backup_state(path: Path | None = None, backup_dir: Path | None = None) -> Path | None:
    """把现有状态文件复制一份到 cache_dir()/backups/state-<时间戳>.json。

    首次 Web 版写盘前调用（冻结决定 #7）：文件不存在返回 None；备份失败向上抛
    OSError，由调用方决定是否只记警告（启动阶段不阻塞）。同一秒内多次备份
    自动追加序号，绝不覆盖已有备份。
    """
    source = Path(path) if path is not None else STATE_FILE
    if not source.is_file():
        return None
    folder = Path(backup_dir) if backup_dir is not None else cache_dir() / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = folder / f"state-{stamp}.json"
    counter = 2
    while target.exists():
        target = folder / f"state-{stamp}-{counter}.json"
        counter += 1
    shutil.copy2(source, target)
    return target
