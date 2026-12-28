"""轻量代码编辑器：行号、CMake 语法高亮、查找/替换、Ctrl+S。"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

COMMANDS = (
    "add_executable|add_library|add_subdirectory|include|project|cmake_minimum_required|"
    "target_include_directories|target_sources|target_compile_definitions|"
    "target_compile_options|target_link_libraries|target_link_options|set|list|"
    "if|elseif|else|endif|foreach|endforeach|function|endfunction|macro|endmacro|"
    "option|message|find_package|string|file|get_property|set_property|"
    "include_directories|add_compile_definitions|add_compile_options|"
    "set_target_properties|install|configure_file|add_custom_command|add_custom_target"
)

PATTERNS = (
    ("comment", re.compile(r"#[^\n]*")),
    ("string", re.compile(r'"[^"\n]*"')),
    ("variable", re.compile(r"\$\{[^}\n]*\}")),
    ("command", re.compile(rf"\b(?:{COMMANDS})\b")),
)


class CodeEditor(ttk.Frame):
    def __init__(self, master, on_dirty=None, on_save=None):
        super().__init__(master)
        self.on_dirty = on_dirty
        self.on_save = on_save
        self.path = None
        self._dirty = False
        self._highlight_job = None

        self.text = tk.Text(self, wrap="none", undo=True, font=("Consolas", 10),
                            background="#1e1e1e", foreground="#d4d4d4",
                            insertbackground="#ffffff", selectbackground="#264f78")
        self.lines = tk.Text(self, width=4, padx=2, takefocus=0, borderwidth=0,
                             background="#252526", foreground="#858585",
                             font=("Consolas", 10), state="disabled")
        self.vbar = ttk.Scrollbar(self, orient="vertical")
        self.hbar = ttk.Scrollbar(self, orient="horizontal")
        self.text.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self.hbar.set)
        self.vbar.configure(command=self.text.yview)
        self.hbar.configure(command=self.text.xview)

        self.lines.grid(row=0, column=0, sticky="ns")
        self.text.grid(row=0, column=1, sticky="nsew")
        self.vbar.grid(row=0, column=2, sticky="ns")
        self.hbar.grid(row=1, column=1, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(1, weight=1)

        self.text.tag_configure("comment", foreground="#6a9955")
        self.text.tag_configure("string", foreground="#ce9178")
        self.text.tag_configure("variable", foreground="#4fc1ff")
        self.text.tag_configure("command", foreground="#c586c0")
        self.text.tag_configure("find", background="#613214")

        self.text.bind("<<Modified>>", self._on_change)
        self.text.bind("<Control-s>", lambda _e: self._save() or "break")
        self.text.bind("<Control-f>", lambda _e: self.show_find() or "break")
        self.text.bind("<F3>", lambda _e: self.find_next(1) or "break")
        self.text.bind("<Escape>", lambda _e: self.hide_find() or "break")

        self.find_bar = ttk.Frame(self)
        self.find_bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Label(self.find_bar, text="查找").pack(side="left")
        self.find_var = tk.StringVar()
        self.find_entry = ttk.Entry(self.find_bar, textvariable=self.find_var, width=24)
        self.find_entry.pack(side="left", padx=4)
        self.find_entry.bind("<Return>", lambda _e: self.find_next(1))
        ttk.Button(self.find_bar, text="下一个", width=7,
                   command=lambda: self.find_next(1)).pack(side="left")
        ttk.Button(self.find_bar, text="上一个", width=7,
                   command=lambda: self.find_next(-1)).pack(side="left", padx=2)
        ttk.Label(self.find_bar, text="替换为").pack(side="left", padx=(10, 0))
        self.replace_var = tk.StringVar()
        ttk.Entry(self.find_bar, textvariable=self.replace_var, width=20).pack(
            side="left", padx=4)
        ttk.Button(self.find_bar, text="替换", width=6,
                   command=self.replace_one).pack(side="left")
        ttk.Button(self.find_bar, text="全部替换", width=9,
                   command=self.replace_all).pack(side="left", padx=2)
        ttk.Button(self.find_bar, text="关闭", width=6,
                   command=self.hide_find).pack(side="right")
        self.find_bar.grid_remove()

    # ------------------------------------------------------------ 内容

    def load_file(self, path) -> str:
        data = path.read_text(encoding="utf-8-sig")
        self.path = path
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", data)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self._dirty = False
        self._notify_dirty()
        self._schedule_highlight()
        self._sync_numbers()
        return data

    def load_placeholder(self, text: str) -> None:
        self.path = None
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.edit_modified(False)
        self._dirty = False
        self._notify_dirty()
        self._sync_numbers()

    def get_text(self) -> str:
        return self.text.get("1.0", "end-1c")

    @property
    def dirty(self) -> bool:
        return self._dirty

    def mark_saved(self) -> None:
        self._dirty = False
        self._notify_dirty()

    def set_readonly(self, readonly: bool) -> None:
        self.text.configure(state="disabled" if readonly else "normal")

    # ------------------------------------------------------------ 事件

    def _on_change(self, _event=None) -> None:
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        if not self._dirty:
            self._dirty = True
            self._notify_dirty()
        self._schedule_highlight()
        self._sync_numbers()

    def _notify_dirty(self) -> None:
        if self.on_dirty:
            self.on_dirty(self._dirty)

    def _save(self):
        if self.on_save:
            return self.on_save()
        return None

    def _on_yscroll(self, first, last) -> None:
        self.vbar.set(first, last)
        try:
            self.lines.yview_moveto(first)
        except tk.TclError:
            pass

    def _sync_numbers(self) -> None:
        count = int(self.text.index("end-1c").split(".")[0])
        content = "\n".join(str(number) for number in range(1, count + 1))
        self.lines.configure(state="normal")
        self.lines.delete("1.0", "end")
        self.lines.insert("1.0", content)
        self.lines.configure(state="disabled")
        self._on_yscroll(*self.text.yview())

    def _schedule_highlight(self) -> None:
        if self._highlight_job:
            self.after_cancel(self._highlight_job)
        self._highlight_job = self.after(250, self._highlight)

    def _highlight(self) -> None:
        self._highlight_job = None
        data = self.get_text()
        for tag, _pattern in PATTERNS:
            self.text.tag_remove(tag, "1.0", "end")
        for tag, pattern in PATTERNS:
            for match in pattern.finditer(data):
                start = f"1.0+{match.start()}c"
                end = f"1.0+{match.end()}c"
                self.text.tag_add(tag, start, end)

    # ------------------------------------------------------------ 查找 / 替换

    def show_find(self, prefill: str | None = None):
        self.find_bar.grid()
        if prefill:
            self.find_var.set(prefill)
        self.find_entry.focus_set()
        self.find_entry.select_range(0, "end")
        return None

    def hide_find(self):
        self.find_bar.grid_remove()
        self.text.focus_set()
        return None

    def _search(self, start: str, backwards: bool, query: str) -> str | None:
        count = tk.IntVar(self)
        if backwards:
            index = self.text.search(query, start, backwards=True, stopindex="1.0",
                                     count=count)
        else:
            index = self.text.search(query, start, stopindex="end", count=count)
        return index or None

    def find_next(self, direction: int = 1):
        query = self.find_var.get()
        if not query:
            self.show_find()
            return None
        self.text.tag_remove("find", "1.0", "end")
        if direction >= 0:
            start = self.text.index("insert")
            index = self._search(start, False, query) or self._search("1.0", False, query)
        else:
            start = self.text.index("insert")
            index = self._search(start, True, query) or self._search("end", True, query)
        if not index:
            return None
        end = f"{index}+{len(query)}c"
        self.text.tag_add("find", index, end)
        self.text.mark_set("insert", end)
        self.text.see(index)
        return None

    def replace_one(self):
        query = self.find_var.get()
        if not query:
            return None
        index = self.text.index("insert")
        if self.text.get(index, f"{index}+{len(query)}c") == query:
            self.text.delete(index, f"{index}+{len(query)}c")
            self.text.insert(index, self.replace_var.get())
        self.find_next(1)
        return None

    def replace_all(self):
        query = self.find_var.get()
        if not query:
            return None
        data = self.get_text()
        updated = data.replace(query, self.replace_var.get())
        if updated != data:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", updated)
        return None
