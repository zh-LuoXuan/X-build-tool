"""Botyard 构建工具入口。

用法：
  python main.py                 # 打开 GUI
  python main.py --list          # 列出 products.json 登记的产品和构建目标
  python main.py --env           # 打印当前产品的工具链解析结果
  python main.py --smoke -p botyard-hand4-core -t ctrl-s2-core_h7-debug
                                 # 不开 GUI，真实跑一次 configure + build
"""
from __future__ import annotations

import argparse
import os
import sys
import tkinter as tk
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL_DIR))

from buildgui import ops, toolchain_install  # noqa: E402
from buildgui.model import Registry, list_elfs  # noqa: E402
from buildgui.state import app_dir  # noqa: E402
from buildgui.toolchain import resolve  # noqa: E402


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def show_error(title: str, message: str) -> None:
    """exe 是窗口程序，没有控制台；出错只能弹窗。"""
    if frozen():
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
    else:
        print(f"{title}: {message}", file=sys.stderr)


def resolve_registry(explicit: str | None) -> Path:
    """products.json：显式路径 > exe 旁边 > 往上三层（兼容 dist\\ 子目录）。"""
    if explicit:
        return Path(explicit).resolve()
    start = app_dir()
    for folder in [start, *list(start.parents)[:3]]:
        candidate = folder / "products.json"
        if candidate.is_file():
            return candidate
    return start / "products.json"


def integrity_level() -> int | None:
    """当前进程的完整性级别（Windows）：0x1000 = Low，0x2000 = Medium。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

        class TOKEN_MANDATORY_LABEL(ctypes.Structure):
            _fields_ = [("Label", SID_AND_ATTRIBUTES)]

        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.HANDLE)]
        advapi.OpenProcessToken.restype = wintypes.BOOL
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                               wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        advapi.GetTokenInformation.restype = wintypes.BOOL
        advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        advapi.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD(0)
            advapi.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
            if size.value == 0:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi.GetTokenInformation(token, 25, ctypes.cast(buffer, ctypes.c_void_p),
                                              size, ctypes.byref(size)):
                return None
            label = ctypes.cast(buffer, ctypes.POINTER(TOKEN_MANDATORY_LABEL)).contents
            sub = advapi.GetSidSubAuthority(label.Label.Sid, 0)
            return int(sub.contents.value) if sub else None
        finally:
            kernel.CloseHandle(token)
    except (OSError, AttributeError, ValueError):
        return None


def integrity_name(level: int | None) -> str:
    names = {0x0000: "Untrusted", 0x1000: "Low", 0x2000: "Medium",
             0x3000: "High", 0x4000: "System"}
    if level is None:
        return "未知"
    return names.get(level, f"0x{level:x}")


def pick_entry(product, preset: str | None):
    if preset:
        entry = product.entry(preset)
        if entry is None:
            names = ", ".join(item.preset for item in product.entries)
            raise SystemExit(f"产品 {product.id} 没有 preset {preset!r}；可选：{names}")
        return entry
    debug = [item for item in product.entries if item.profile == "Debug"]
    return (debug or product.entries or [None])[0]


def find_product(products, product_id: str | None):
    if not products:
        raise SystemExit("products.json 里没有可用产品")
    if product_id:
        for product in products:
            if product.id == product_id:
                return product
        raise SystemExit(f"没有登记的产品 {product_id!r}")
    return products[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Botyard CMake 编译 / 烧录 / 调试工具")
    parser.add_argument("-p", "--product", help="产品 id（products.json 里的 id）")
    parser.add_argument("-t", "--preset", help="configure preset 名称")
    parser.add_argument("--registry", help="products.json 路径")
    parser.add_argument("--list", action="store_true", help="列出产品和构建目标")
    parser.add_argument("--env", action="store_true", help="打印工具链解析结果")
    parser.add_argument("--smoke", action="store_true", help="真实跑一次 configure + build")
    parser.add_argument("--ui-selftest", action="store_true", help="只创建界面然后退出")
    parser.add_argument("--tab", choices=("build", "env", "vscode", "cmake"), default="build",
                        help="启动时显示哪个页签")
    args = parser.parse_args(argv)

    registry_path = resolve_registry(args.registry)
    if not registry_path.is_file():
        show_error("缺少产品清单",
                   f"找不到 products.json：\n{registry_path}\n\n"
                   "把它放在程序所在目录（exe 旁边 / 工具根目录）。")
        return 2
    registry = Registry(registry_path)

    if args.list:
        products, problems = registry.load()
        for problem in problems:
            print(f"[清单] {problem}")
        for product in products:
            branch = f"{product.git_branch}@{product.git_commit}" if product.git_commit else "-"
            print(f"\n{product.id}  ({product.kind}, {branch})  {product.root}")
            for entry in product.entries:
                elfs = list_elfs(entry.binary_dir)
                stamp = elfs[0].name if elfs else "未编译"
                print(f"  {entry.preset:<34} {entry.profile:<6} {entry.variant:<24} {stamp}")
        return 0

    products, problems = registry.load()
    product = find_product(products, args.product)
    if args.env:
        toolchain = resolve(product.root)
        print(f"工具链根目录 {toolchain.root}")
        print(f"进程完整性 {integrity_name(integrity_level())}"
              "（Low 说明 exe 放在被降权的目录里，编译会失败）")
        lock_path = toolchain_install.bundled_lock()
        print(f"工具链锁表 {lock_path}（存在={'是' if lock_path.is_file() else '否'}）")
        for tool in toolchain.all_tools():
            print(f"  {tool.key:<18} 期望 {tool.expected:<14} "
                  f"{'OK' if tool.ok else '失败'}  {tool.path}")
        for problem in toolchain.problems:
            print(f"  ! {problem}")
        return 0 if toolchain.ok() else 1

    if args.smoke:
        entry = pick_entry(product, args.preset)
        def emit(text: str, tag: str = "out") -> None:
            print(text)
        return ops.smoke(product, entry, emit)

    if args.ui_selftest:
        from buildgui.ui import App
        app = App(registry_path, initial_tab=args.tab)
        app.update_idletasks()
        app.update()
        app.destroy()
        print("界面自检通过")
        return 0

    try:
        from buildgui.ui import App
        app = App(registry_path, initial_tab=args.tab)
        app.mainloop()
    except Exception as error:  # noqa: BLE001 - exe 没有控制台，必须弹窗
        show_error("启动失败", f"{error!r}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
