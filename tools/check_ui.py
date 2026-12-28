#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build-gui 静态 UI 检查薄包装（tools/check_ui.py）。

作用：
    调用随仓库自包含的 build-gui 自有 UI 基础资产里的检查工具
    （webui/vendor/botyard-ui/tools/check_ui.py，原 0.1.0 UI 基线并入本仓库，
    build-gui 自己维护，不读取、不依赖任何仓库外部目录），
    并在未显式传参时补上 build-gui 的默认参数：
      --ui-dir webui
      --config webui/config/ui.config.json
      --labels webui/i18n/labels.zh-CN.json
      --actions webui/js/actions.js
      --tokens webui/styles/theme.css

用法（在工具根目录运行）：
    python tools/check_ui.py
    python tools/check_ui.py --self-test          # 透传给内置 check_ui.py 自测
    python tools/check_ui.py --ui-dir other_dir   # 显式参数优先，不覆盖
    python tools/check_ui.py --help

说明：
    - 本包装不改动 webui/vendor/botyard-ui/ 下的工具文件，只做参数拼装与进程调用；
    - 退出码与内置工具一致：0 通过（允许警告）、1 存在检查错误、2 用法/目标目录错误；
    - 不联网、不写文件、不读 .gui-state.json 或任何产品仓库；
    - 使用 0.1.0 基线内置工具参数（--ui-dir/--config/--labels/--actions/--tokens/
      --exclude/--self-test），已足够覆盖 Phase 1 检查，不引入跨工具契约参数。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def repo_root() -> Path:
    """工具仓库根目录（tools/ 的上一级）。"""
    return Path(__file__).resolve().parent.parent


def find_builtin_tool(root: Path) -> Path:
    """定位随仓库自包含的内置检查工具（不读取仓库外部目录）。"""
    return root / "webui" / "vendor" / "botyard-ui" / "tools" / "check_ui.py"


def has_flag(args: list, names: tuple) -> bool:
    return any(arg in names for arg in args)


def build_args(root: Path, argv: list) -> list:
    """在用户参数基础上补齐 build-gui 默认参数（只补未显式传入的项）。"""
    ui_dir = root / "webui"
    args = list(argv)
    if has_flag(args, ("-h", "--help", "--version", "--self-test")):
        return args

    if not has_flag(args, ("--ui-dir",)):
        args += ["--ui-dir", str(ui_dir)]
    if not has_flag(args, ("--config",)):
        config = ui_dir / "config" / "ui.config.json"
        if config.is_file():
            args += ["--config", str(config)]
    if not has_flag(args, ("--labels",)):
        labels = ui_dir / "i18n" / "labels.zh-CN.json"
        if labels.is_file():
            args += ["--labels", str(labels)]
    if not has_flag(args, ("--actions",)):
        actions = ui_dir / "js" / "actions.js"
        if actions.is_file():
            args += ["--actions", str(actions)]
    if not has_flag(args, ("--tokens",)):
        tokens = ui_dir / "styles" / "theme.css"
        if tokens.is_file():
            args += ["--tokens", str(tokens)]
    return args


def main(argv=None) -> int:
    root = repo_root()
    tool = find_builtin_tool(root)
    if not tool.is_file():
        print(f"[错误] 未找到内置检查工具（应随仓库自包含）: {tool}")
        return 2
    args = build_args(root, list(sys.argv[1:] if argv is None else argv))
    command = [sys.executable, str(tool)] + args
    try:
        return subprocess.call(command)
    except OSError as exc:
        print(f"[错误] 无法运行 check_ui.py: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
