"""多选目录对话框：下方文件夹列表支持 Ctrl/Shift 多选，用于批量添加工程。"""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .model import broken_worktree


def subdirectories(folder: Path, exclude: set[Path] | None = None) -> list[Path]:
    """列子文件夹，跳过隐藏目录、已登记目录和失效工作树。"""
    try:
        items = [item for item in Path(folder).iterdir()
                 if item.is_dir() and not item.name.startswith(".")]
    except OSError:
        return []
    exclude = exclude or set()
    items = [item for item in items
             if item.resolve() not in exclude and not broken_worktree(item)]
    return sorted(items, key=lambda item: item.name.casefold())


def drives() -> list[str]:
    result: list[str] = []
    for code in range(ord("A"), ord("Z") + 1):
        root = f"{chr(code)}:\\"
        if os.path.exists(root):
            result.append(root)
    return result


class MultiDirectoryDialog(tk.Toplevel):
    def __init__(self, parent, initial: Path, exclude: set[Path] | None = None):
        super().__init__(parent)
        self.result: list[Path] | None = None
        self.exclude = {Path(item).resolve() for item in (exclude or set())}
        self.current = initial.resolve() if Path(initial).is_dir() else Path.home()
        self.title("添加工程目录（可多选）")
        self.geometry("660x580")
        self.minsize(540, 480)
        self.transient(parent)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self._entries: list[Path] = []
        self._build()
        self._set_current(self.current)

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        ttk.Button(bar, text="上一级", command=self._up).pack(side="left")
        self.drive_var = tk.StringVar()
        self.drive_box = ttk.Combobox(bar, textvariable=self.drive_var, values=drives(),
                                      width=6, state="readonly")
        self.drive_box.pack(side="left", padx=6)
        self.drive_box.bind("<<ComboboxSelected>>", self._drive_selected)
        ttk.Label(bar, text="按住 Ctrl 点选多个目录，Shift 连选；双击进入文件夹",
                  foreground="#555").pack(side="left", padx=8)

        self.path_var = tk.StringVar()
        ttk.Label(outer, textvariable=self.path_var, wraplength=620,
                  justify="left").pack(fill="x", pady=(8, 4))

        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, columns=("name",), show="headings",
                                 selectmode="extended", height=14)
        self.tree.heading("name", text="文件夹")
        self.tree.column("name", width=560, anchor="w")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._enter)
        self.tree.bind("<Return>", self._enter)

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="添加选中目录", command=self._accept_selected).pack(side="left")
        ttk.Button(buttons, text="添加当前目录", command=self._accept_current).pack(
            side="left", padx=6)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")
        self.count = ttk.Label(outer, text="", foreground="#555")
        self.count.pack(fill="x", pady=(6, 0))
        self.tree.bind("<<TreeviewSelect>>", self._selection_changed)

    def _set_current(self, path: Path) -> None:
        self.current = Path(path)
        self.path_var.set(str(self.current))
        anchor = self.current.anchor
        if anchor:
            self.drive_var.set(anchor)
        self.tree.delete(*self.tree.get_children())
        self._entries = subdirectories(self.current, self.exclude)
        for item in self._entries:
            self.tree.insert("", "end", iid=str(item), values=(item.name,))
        if self._entries:
            text = f"{len(self._entries)} 个可选子文件夹"
            if self.exclude:
                text += "（已自动隐藏已登记/失效的目录）"
            self.count.configure(text=text)
        elif self.exclude:
            self.count.configure(text="这里的目录都已登记或失效（可以点「添加当前目录」）")
        else:
            self.count.configure(text="没有子文件夹（可以点「添加当前目录」）")

    def _selection_changed(self, _event=None) -> None:
        selected = self.tree.selection()
        if selected:
            self.count.configure(text=f"已选 {len(selected)} 个目录")

    def _enter(self, _event=None) -> None:
        selected = self.tree.selection()
        if selected:
            target = Path(selected[0])
            if target.is_dir():
                self._set_current(target)

    def _up(self) -> None:
        parent = self.current.parent
        if parent != self.current and parent.is_dir():
            self._set_current(parent)

    def _drive_selected(self, _event=None) -> None:
        root = self.drive_var.get()
        if root and Path(root).is_dir():
            self._set_current(Path(root))

    def _accept_selected(self) -> None:
        selected = [Path(item) for item in self.tree.selection()]
        if not selected:
            messagebox.showinfo("添加工程目录", "先在列表里选一个或多个目录"
                                "（按住 Ctrl 可多选）。", parent=self)
            return
        self.result = selected
        self.destroy()

    def _accept_current(self) -> None:
        self.result = [self.current]
        self.destroy()


