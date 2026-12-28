"""自绘勾选框：clam 主题自带的勾是叉号，这里换成 HTML 风格的方块勾。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

ACCENT = "#1d4ed8"
ACCENT_SOFT = "#93b4f2"
BORDER = "#7d8698"

# 15x15，4 倍超采样后阈值化的勾（. 底、+ 抗锯齿边、# 白）
CHECK_ROWS = (
    "...............",
    "...............",
    "...............",
    "...............",
    ".........+#+...",
    "........+##....",
    "........##+....",
    "...##..##+.....",
    "...#####+......",
    "....####.......",
    ".....+#........",
    "...............",
    "...............",
    "...............",
    "...............",
)


def _icons(root: tk.Misc):
    cached = getattr(root, "_botyard_check_icons", None)
    if cached:
        return cached

    def base(fill: str, border: str) -> tk.PhotoImage:
        image = tk.PhotoImage(master=root, width=15, height=15)
        image.put(fill, to=(1, 1, 14, 14))
        image.put(border, to=(0, 0, 15, 1))
        image.put(border, to=(0, 14, 15, 15))
        image.put(border, to=(0, 1, 1, 14))
        image.put(border, to=(14, 1, 15, 14))
        return image

    off = base("#ffffff", BORDER)
    on = base(ACCENT, ACCENT)
    for y, row in enumerate(CHECK_ROWS):
        for x, char in enumerate(row):
            if char == "#":
                on.put("#ffffff", (x, y))
            elif char == "+":
                on.put(ACCENT_SOFT, (x, y))
    root._botyard_check_icons = (off, on)
    return off, on


class Check(ttk.Checkbutton):
    """ttk.Checkbutton 的替代品：方块勾 + 抗锯齿边，勾选中是蓝色。"""

    def __init__(self, master, text: str = "", variable=None, command=None, **kwargs):
        self._var = variable if variable is not None else tk.BooleanVar()
        off, on = _icons(master.winfo_toplevel())
        self._off, self._on = off, on
        super().__init__(master, text=text, variable=self._var, command=command,
                         image=off, compound="left", style="Card.TCheckbutton", **kwargs)
        self._var.trace_add("write", lambda *_: self._sync())
        self._sync()

    def _sync(self) -> None:
        self.configure(image=self._on if self._var.get() else self._off)
