"""Web 入口复用的进程环境/清单探测辅助（不依赖 tkinter）。

`main.py` 顶层 `import tkinter`，Web 版入口不能直接 import 它；这里把
`main.py:44-53`（resolve_registry）、`main.py:56-109`（integrity_level/name）
以及 `main.py:112-131`（pick_entry/find_product）等价抽出来，供 `web_main.py`
复用。`main.py` 保持原样不动，两边行为逐字对齐。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .model import Entry, Product
from .state import app_dir


def frozen() -> bool:
    """是否运行在 PyInstaller 打包后的 exe 中。"""
    return bool(getattr(sys, "frozen", False))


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


def pick_entry(product: Product, preset: str | None) -> Entry | None:
    """与 main.py 相同的目标挑选：显式 preset 优先，否则 Debug / 首个。"""
    if preset:
        entry = product.entry(preset)
        if entry is None:
            names = ", ".join(item.preset for item in product.entries)
            raise SystemExit(f"产品 {product.id} 没有 preset {preset!r}；可选：{names}")
        return entry
    debug = [item for item in product.entries if item.profile == "Debug"]
    return (debug or product.entries or [None])[0]


def find_product(products: list[Product], product_id: str | None) -> Product:
    if not products:
        raise SystemExit("products.json 里没有可用产品")
    if product_id:
        for product in products:
            if product.id == product_id:
                return product
        raise SystemExit(f"没有登记的产品 {product_id!r}")
    return products[0]
