#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build-gui 静态 UI 检查薄包装（tools/check_ui.py）。

作用：
    调用共享 UI kit（vendor 到 webui/vendor/botyard-ui/tools/check_ui.py；缺失时回退到
    E:\\Botyard-hand\\botyard-ui-common\\tools\\check_ui.py）的 check_ui.py，
    并在未显式传参时补上 build-gui 的默认参数：
      --ui-dir webui
      --config webui/config/ui.config.json
      --labels webui/i18n/labels.zh-CN.json
      --actions webui/js/actions.js
      --tokens webui/styles/theme.css
    若 kit 工具支持 --contract（当前归档的 0.1.0 kit 尚无此参数；如后续升级支持）且
    webui/ui-contract.json 存在，还会自动补 --contract webui/ui-contract.json

用法（在工具根目录运行）：
    python tools/check_ui.py
    python tools/check_ui.py --self-test          # 透传给 kit 工具自测
    python tools/check_ui.py --ui-dir other_dir   # 显式参数优先，不覆盖
    python tools/check_ui.py --help

说明：
    - 本包装不改动 kit 源文件；不复制 kit 逻辑（只做参数拼装与进程调用）；
    - 退出码与 kit 工具一致：0 通过（允许警告）、1 存在检查错误、2 用法/目标目录错误；
    - 不联网、不写文件、不读 .gui-state.json 或任何产品仓库。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

# 共享 kit 源目录（同机备选；正常优先使用 vendor 后的副本）
SHARED_KIT_CHECK_UI = Path(r"E:\Botyard-hand\botyard-ui-common\tools\check_ui.py")


def repo_root() -> Path:
    """工具仓库根目录（tools/ 的上一级）。"""
    return Path(__file__).resolve().parent.parent


def find_kit_tool(root: Path) -> Path:
    """定位 kit 的 check_ui.py：优先 vendor 副本，其次共享目录。"""
    candidates = [
        root / "webui" / "vendor" / "botyard-ui" / "tools" / "check_ui.py",
        SHARED_KIT_CHECK_UI,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def kit_supports_contract(tool: Path) -> bool:
    """检测 kit check_ui.py 是否支持 --contract（0.2.0+ 新增，向后兼容）。"""
    try:
        return "--contract" in tool.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def has_flag(args: list, names: tuple) -> bool:
    return any(arg in names for arg in args)


def build_args(root: Path, argv: list, tool: Path) -> list:
    """在用户参数基础上补齐 build-gui 默认参数（只补未显式传入的项）。"""
    ui_dir = root / "webui"
    args = list(argv)
    passthrough_only = has_flag(args, ("-h", "--help", "--version", "--self-test"))
    if passthrough_only:
        return args

    if not has_flag(args, ("--ui-dir", "--root")):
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
    # kit 0.2.0+ 支持 --contract：默认用 webui/ui-contract.json 锁定关键锚点
    if not has_flag(args, ("--contract",)) and kit_supports_contract(tool):
        contract = ui_dir / "ui-contract.json"
        if contract.is_file():
            args += ["--contract", str(contract)]
    return args


def main(argv=None) -> int:
    root = repo_root()
    tool = find_kit_tool(root)
    if not tool.is_file():
        print("[错误] 未找到 kit 的 check_ui.py：请先 vendor 共享 kit 到 webui/vendor/botyard-ui/")
        print(f"       已尝试: {tool}")
        return 2
    args = build_args(root, list(sys.argv[1:] if argv is None else argv), tool)
    command = [sys.executable, str(tool)] + args
    try:
        return subprocess.call(command)
    except OSError as exc:
        print(f"[错误] 无法运行 check_ui.py: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
