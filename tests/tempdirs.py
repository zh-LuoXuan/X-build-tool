"""测试用临时目录。

不使用 tempfile.mkdtemp：DSH 沙箱下 mode=0o700 新建的目录会变成不可访问，
这里用默认权限在工作区内建目录，用完尽量删掉。
"""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent / ".tmp"


def temp_dir(prefix: str = "t") -> Path:
    BASE.mkdir(parents=True, exist_ok=True)
    folder = BASE / f"{prefix}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    return folder


def cleanup(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
