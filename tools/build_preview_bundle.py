#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build-gui 预览数据包生成器（tools/build_preview_bundle.py）。

背景（为什么需要本脚本）：
    preview.html 需要支持“直接 file:// 打开、无需任何本地服务/网络”：
    浏览器在 file:// 下不允许 fetch 本地 JSON / HTML 片段，也不使用 ES module。
    因此把唯一编辑源（labels / config / pages / dialogs）打包成一个经典脚本
    webui/js/preview-bundle.js，挂到 window.__PREVIEW_BUNDLE__：
        window.__PREVIEW_BUNDLE__ = { labels, config, pages, dialogs }
    preview.html 用 <script src="js/preview-bundle.js"> 引入，app.js 在
    preview 模式（preview.html，含 file:// 与本地 HTTP 预览）优先读取它；
    正式 index.html（HTTP 模式）不加载本文件，仍走 fetch + 真实 API。

唯一编辑源（改完重新运行本脚本即可，不改生成物）：
    webui/i18n/labels.zh-CN.json
    webui/config/ui.config.json
    webui/pages/*.html
    webui/dialogs/*.html
    （styles/*.css 不打包：preview.html 通过相对路径 <link> 直接引用，改了刷新即生效）

用法（在仓库根目录运行；仅用 Python 3 标准库，不联网、不写其它文件）：
    python tools/build_preview_bundle.py            # 生成/刷新 webui/js/preview-bundle.js
    python tools/build_preview_bundle.py --check    # 只校验生成物是否与当前源完全同步
                                                      # 同步退出 0；过期/缺失退出 1（不写文件）

幂等性：相同源文件内容始终生成逐字节相同的文本（UTF-8 / LF / 固定键顺序），
        已同步时不重写文件（保留 mtime）；`--check` 与生成共用同一套构造逻辑。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 生成物相对仓库根的位置（preview.html 以相对路径 js/preview-bundle.js 引用）
BUNDLE_REL = Path("webui") / "js" / "preview-bundle.js"
# 源文件相对仓库根
LABELS_REL = Path("webui") / "i18n" / "labels.zh-CN.json"
CONFIG_REL = Path("webui") / "config" / "ui.config.json"
PAGES_DIR_REL = Path("webui") / "pages"
DIALOGS_DIR_REL = Path("webui") / "dialogs"

# app.js 的 FRAGMENTS / DIALOG_URLS 固定清单：缺任何一个都视为源不完整，直接报错，
# 避免生成“看起来成功但预览缺页”的 bundle。
EXPECTED_PAGES = (
    "pages/build.html",
    "pages/env.html",
    "pages/vscode.html",
    "pages/cmake.html",
)
EXPECTED_DIALOGS = (
    "dialogs/products.html",
    "dialogs/artifacts.html",
    "dialogs/merge.html",
    "dialogs/options.html",
    "dialogs/git-branch.html",
    "dialogs/git-pull.html",
    "dialogs/git-commit.html",
    "dialogs/git-history.html",
    "dialogs/git-worktree.html",
    "dialogs/shortcuts.html",
    "dialogs/dir-browser.html",
    "dialogs/about.html",
)

BUNDLE_VERSION = 1

HEADER = """/* ==========================================================================
   build-gui 预览数据包（webui/js/preview-bundle.js）
   --------------------------------------------------------------------------
   [生成物 / 请勿手改] 本文件由 tools/build_preview_bundle.py 自动生成。
   重新生成：python tools/build_preview_bundle.py
   同步校验：python tools/build_preview_bundle.py --check

   唯一编辑源（改完重新运行生成命令，再刷新 preview.html 即可）：
     - webui/i18n/labels.zh-CN.json
     - webui/config/ui.config.json
     - webui/pages/*.html
     - webui/dialogs/*.html
   （styles/*.css 不打包进本文件，preview.html 以相对路径 <link> 直接加载，改完刷新即生效。）

   用途：preview.html 通过 file:// 直接打开时没有本地服务，浏览器不允许 fetch
   本地 JSON / HTML 片段；本文件用经典 <script src="js/preview-bundle.js"> 加载，
   把 labels/config/pages/dialogs 挂到 window.__PREVIEW_BUNDLE__，由 app.js 在
   preview 模式读取。正式 index.html（HTTP 模式）不加载、不使用本文件。
   ========================================================================== */
"""


def repo_root() -> Path:
    """仓库根目录（tools/ 的上一级）。"""
    return Path(__file__).resolve().parent.parent


def read_text(path: Path) -> str:
    """按 UTF-8（容忍 BOM）读取文本，并统一换行为 LF，保证跨平台生成结果一致。"""
    data = path.read_bytes().decode("utf-8-sig")
    return data.replace("\r\n", "\n").replace("\r", "\n")


def read_json(path: Path) -> object:
    return json.loads(read_text(path))


def collect_pages(root: Path) -> dict:
    """读取 pages/*.html，键为相对 webui/ 的 url（与 app.js FRAGMENTS 一致）。"""
    pages_dir = root / PAGES_DIR_REL
    if not pages_dir.is_dir():
        raise SystemExit(f"[错误] 未找到页面片段目录: {pages_dir}")
    pages = {}
    for path in sorted(pages_dir.glob("*.html")):
        key = f"pages/{path.name}"
        pages[key] = read_text(path)
    missing = [rel for rel in EXPECTED_PAGES if rel not in pages]
    if missing:
        raise SystemExit("[错误] 缺少预览必需的页面片段: " + ", ".join(missing))
    return pages


def collect_dialogs(root: Path) -> dict:
    """读取 dialogs/*.html，键为相对 webui/ 的 url（与 app.js DIALOG_URLS 一致）。"""
    dialogs_dir = root / DIALOGS_DIR_REL
    if not dialogs_dir.is_dir():
        raise SystemExit(f"[错误] 未找到模态片段目录: {dialogs_dir}")
    dialogs = {}
    for path in sorted(dialogs_dir.glob("*.html")):
        key = f"dialogs/{path.name}"
        dialogs[key] = read_text(path)
    missing = [rel for rel in EXPECTED_DIALOGS if rel not in dialogs]
    if missing:
        raise SystemExit("[错误] 缺少预览必需的模态片段: " + ", ".join(missing))
    return dialogs


def js_env() -> dict:
    """构造要内嵌到 bundle 的完整数据对象（固定键顺序保证幂等）。"""
    root = repo_root()
    labels_path = root / LABELS_REL
    config_path = root / CONFIG_REL
    if not labels_path.is_file():
        raise SystemExit(f"[错误] 未找到文案源文件: {labels_path}")
    if not config_path.is_file():
        raise SystemExit(f"[错误] 未找到配置源文件: {config_path}")
    return {
        "version": BUNDLE_VERSION,
        "generatedBy": "tools/build_preview_bundle.py",
        "labels": read_json(labels_path),
        "config": read_json(config_path),
        "pages": collect_pages(root),
        "dialogs": collect_dialogs(root),
    }


def render_bundle() -> str:
    """渲染 bundle 全文（UTF-8 文本，LF 结尾）。

    直接写 JS 对象字面量：JSON 是合法 JS 表达式（键带双引号、字符串转义完整），
    无需 JSON.parse；额外把 U+2028/U+2029 转义，兼容旧 JS 字符串解析。
    """
    data = js_env()
    body = json.dumps(data, ensure_ascii=False, indent=2)
    body = body.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return HEADER + "window.__PREVIEW_BUNDLE__ = " + body + ";\n"


def describe(data: dict) -> str:
    return (
        f"labels {len(data.get('labels') or {})} 键 / "
        f"config {len((data.get('config') or {}).get('tables') or {})} 表 / "
        f"pages {len(data.get('pages') or {})} / dialogs {len(data.get('dialogs') or {})}"
    )


def main(argv=None) -> int:
    # 与内置 check_ui.py 一致：Windows 管道/控制台默认可能是 GBK，统一用 UTF-8 输出中文报告
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        description="生成/校验 build-gui 离线预览数据包 webui/js/preview-bundle.js",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="只校验生成物是否与当前源同步（不写文件；不同步返回退出码 1）",
    )
    args = parser.parse_args(argv)

    root = repo_root()
    target = root / BUNDLE_REL
    try:
        expected = render_bundle()
    except SystemExit as exc:
        print(str(exc))
        return 1

    existing = ""
    if target.is_file():
        try:
            existing = read_text(target)
        except UnicodeDecodeError as exc:
            print(f"[错误] 现有生成物不是合法 UTF-8 文本: {target}（{exc}）")
            return 1

    if args.check:
        if target.is_file() and existing == expected:
            print(f"[同步] {BUNDLE_REL.as_posix()} 与源一致（{describe(js_env())}）")
            return 0
        if not target.is_file():
            print(f"[缺失] {BUNDLE_REL.as_posix()} 不存在；请运行 python tools/build_preview_bundle.py")
        else:
            print(
                f"[过期] {BUNDLE_REL.as_posix()} 与当前源不一致；"
                "请运行 python tools/build_preview_bundle.py 重新生成"
            )
        return 1

    if target.is_file() and existing == expected:
        print(f"[最新] {BUNDLE_REL.as_posix()} 已与源同步，无需改写（{describe(js_env())}）")
        return 0

    target.parent.mkdir(parents=True, exist_ok=True)
    # 固定写 UTF-8 + LF（不经 Windows 文本模式换行转换），保证幂等与 --check 可比
    target.write_bytes(expected.encode("utf-8"))
    print(f"[生成] {BUNDLE_REL.as_posix()}（{describe(js_env())}，{len(expected.encode('utf-8'))} 字节）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
