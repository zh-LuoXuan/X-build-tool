#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build-gui UI 快照薄包装（tools/snapshot_ui.py）。

作用：
    调用共享 UI kit（vendor 到 webui/vendor/botyard-ui/tools/snapshot_ui.py；缺失时回退到
    E:\\Botyard-hand\\botyard-ui-common\\tools\\snapshot_ui.py）的 snapshot_ui.py，
    在未显式传 --ui-dir 时默认快照 build-gui 的 webui/ 目录。

用法（在工具根目录运行）：
    python tools/snapshot_ui.py
    python tools/snapshot_ui.py --reason "调整界面颜色前"
    python tools/snapshot_ui.py --ui-dir webui --reason "Phase 1 验收"
    python tools/snapshot_ui.py --self-test

说明：
    - kit 的快照默认写到目标 UI 同级 backups/ 目录（即 <仓库>/backups/webui-<时间戳>/），
      本仓库 .gitignore 已忽略 backups/，快照不会提交；
    - 快照复制后逐文件校验文件数 / 大小 / SHA256，并保留 manifest.json；
    - 本包装不改动 kit 源文件；不联网、不读 .gui-state.json 或任何产品仓库。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SHARED_KIT_SNAPSHOT_UI = Path(r"E:\Botyard-hand\botyard-ui-common\tools\snapshot_ui.py")


def repo_root() -> Path:
    """工具仓库根目录（tools/ 的上一级）。"""
    return Path(__file__).resolve().parent.parent


def find_kit_tool(root: Path) -> Path:
    """定位 kit 的 snapshot_ui.py：优先 vendor 副本，其次共享目录。"""
    candidates = [
        root / "webui" / "vendor" / "botyard-ui" / "tools" / "snapshot_ui.py",
        SHARED_KIT_SNAPSHOT_UI,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def has_flag(args: list, names: tuple) -> bool:
    return any(arg in names for arg in args)


def build_args(root: Path, argv: list) -> list:
    """在用户参数基础上补齐默认 --ui-dir（只补未显式传入的项）。"""
    args = list(argv)
    if has_flag(args, ("-h", "--help", "--version", "--self-test")):
        return args
    if not has_flag(args, ("--ui-dir",)):
        args += ["--ui-dir", str(root / "webui")]
    return args


def main(argv=None) -> int:
    root = repo_root()
    tool = find_kit_tool(root)
    if not tool.is_file():
        print("[错误] 未找到 kit 的 snapshot_ui.py：请先 vendor 共享 kit 到 webui/vendor/botyard-ui/")
        print(f"       已尝试: {tool}")
        return 2
    args = build_args(root, list(sys.argv[1:] if argv is None else argv))
    command = [sys.executable, str(tool)] + args
    try:
        return subprocess.call(command)
    except OSError as exc:
        print(f"[错误] 无法运行 snapshot_ui.py: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
