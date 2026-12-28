"""快捷键设置窗口：列出动作、按键捕获、清除/全部清除。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from . import shortcuts


class ShortcutDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.mapping: dict = app.state.setdefault("shortcuts", {})
        self.title("快捷键设置")
        self.geometry("600x560")
        self.minsize(540, 500)
        self.transient(app)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        style = ttk.Style(self)
        style.configure("Border.TButton", relief="solid", borderwidth=1,
                        bordercolor="#8a93a6", padding=(10, 3))
        self._key_labels: dict[str, ttk.Label] = {}
        self._build()
        self._refresh()

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="点「设置…」后按下 F1–F12 或 Ctrl/Alt 组合键；"
                             "F2/F3 与编辑器常用 Ctrl 键已保留。",
                  foreground="#555", wraplength=540, justify="left").pack(fill="x")

        rows = ttk.Frame(outer)
        rows.pack(fill="x", pady=(10, 0))
        for index, (action, label) in enumerate(shortcuts.ACTIONS):
            row = ttk.Frame(rows)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label, width=17, anchor="w").pack(side="left")
            key_label = ttk.Label(row, text="", width=14, anchor="center")
            key_label.pack(side="left", padx=10)
            ttk.Button(row, text="设置…", width=7, style="Border.TButton",
                       command=lambda item=action: self._assign(item)).pack(side="left")
            ttk.Button(row, text="清除", width=5, style="Border.TButton",
                       command=lambda item=action: self._clear(item)).pack(
                side="left", padx=6)
            self._key_labels[action] = key_label

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="全部清除", style="Border.TButton",
                   command=self._clear_all).pack(side="left")
        ttk.Button(buttons, text="关闭", style="Border.TButton",
                   command=self.destroy).pack(side="right")
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))

    def _refresh(self) -> None:
        for action, label in self._key_labels.items():
            label.configure(text=shortcuts.display(self.mapping.get(action)))

    def _assign(self, action: str) -> None:
        capture = _Capture(self)
        self.wait_window(capture)
        sequence = capture.result
        if not sequence:
            return
        other = next((key for key, value in self.mapping.items()
                      if value == sequence and key != action), None)
        if other is not None:
            if not messagebox.askyesno(
                    "快捷键重复",
                    f"{shortcuts.display(sequence)} 已分配给「{shortcuts.ACTION_LABELS.get(other, other)}」，"
                    "改给当前动作吗？", parent=self):
                return
            self.mapping.pop(other, None)
        self.mapping[action] = sequence
        self.app.save_state_quietly()
        self._refresh()
        self.status.configure(text=f"已设置：{shortcuts.display(sequence)} → "
                                   f"{shortcuts.ACTION_LABELS.get(action, action)}")

    def _clear(self, action: str) -> None:
        self.mapping.pop(action, None)
        self.app.save_state_quietly()
        self._refresh()
        self.status.configure(text="已清除")

    def _clear_all(self) -> None:
        if self.mapping and not messagebox.askyesno("全部清除", "清除所有快捷键？", parent=self):
            return
        self.mapping.clear()
        self.app.save_state_quietly()
        self._refresh()
        self.status.configure(text="已全部清除")


class _Capture(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("按下快捷键")
        self.geometry("360x130")
        self.transient(parent)
        self.grab_set()
        self.result: str | None = None
        self.resizable(False, False)
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="请按下新的快捷键（F1–F12 或 Ctrl/Alt 组合）",
                  wraplength=320, justify="left").pack(fill="x")
        self.hint = ttk.Label(frame, text="Esc 取消", foreground="#555")
        self.hint.pack(fill="x", pady=(10, 0))
        self.bind("<KeyPress>", self._on_key)
        self.after(80, self.focus_force)

    def _on_key(self, event):
        if event.keysym == "Escape":
            self.destroy()
            return "break"
        sequence = shortcuts.sequence_from_event(event)
        if not sequence:
            return "break"
        error = shortcuts.allowed(sequence)
        if error:
            self.hint.configure(text=error, foreground="#b00020")
            return "break"
        self.result = sequence
        self.destroy()
        return "break"

