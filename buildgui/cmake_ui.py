"""「CMake」页签：文件树 + 编辑器 + 注入配置 + 缓存变量表。"""
from __future__ import annotations

import os
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import cmake_cache, cmake_config
from .editor import CodeEditor
from .widgets import Check
from .state import cache_dir
from .toolchain import resolve

SKIP_DIRS = {".git", "build", "__pycache__", ".venv", ".venv-exe", "node_modules"}
MAX_EDIT_SIZE = 1024 * 1024


class CmakeTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.product = None
        self.entry = None
        self.current_file: Path | None = None
        self.file_meta: dict = {}
        self.cache_vars: list[cmake_cache.CacheVar] = []
        self.cache_changes: dict[str, str] = {}
        self._build()
        self._restore_subtab()

    # ------------------------------------------------------------ 布局

    def _build(self) -> None:
        top = ttk.Frame(self)
        top.pack(fill="x")
        self.title_var = tk.StringVar(value="未选择产品")
        ttk.Label(top, textvariable=self.title_var,
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        ttk.Button(top, text="刷新", width=6, command=self.reload).pack(side="right")
        self.hint = ttk.Label(top, text="", foreground="#8a6d00")
        self.hint.pack(side="left", padx=12)

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, pady=(6, 0))

        left = ttk.LabelFrame(paned, text="文件（双击打开）", padding=4)
        paned.add(left, weight=1)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        yscroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewOpen>>", self._on_tree_open)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        right = ttk.Frame(paned)
        paned.add(right, weight=3)
        self.notebook = ttk.Notebook(right)
        self.notebook.pack(fill="both", expand=True)

        self.editor_page = ttk.Frame(self.notebook, padding=4)
        self.notebook.add(self.editor_page, text=" 编辑 ")
        self._build_editor_page(self.editor_page)

        self.inject_page = ttk.Frame(self.notebook, padding=4)
        self.notebook.add(self.inject_page, text=" 注入配置 ")
        self._build_inject_page(self.inject_page)

        self.cache_page = ttk.Frame(self.notebook, padding=4)
        self.notebook.add(self.cache_page, text=" 缓存变量 ")
        self._build_cache_page(self.cache_page)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_subtab_changed)

        self.status = ttk.Label(self, text="", foreground="#555")
        self.status.pack(fill="x", pady=(4, 0))

    def _build_editor_page(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(4, 0))
        ttk.Button(bar, text="保存", command=self.save_file).pack(side="left")
        ttk.Button(bar, text="保存并配置",
                   command=lambda: self.save_file(configure=True)).pack(side="left", padx=6)
        self.dirty_label = ttk.Label(bar, text="", foreground="#b00020")
        self.dirty_label.pack(side="left", padx=6)
        ttk.Button(bar, text="在 VS Code 打开", command=self.open_in_vscode).pack(side="right")

        self.file_label = ttk.Label(parent, text="", foreground="#555")
        self.file_label.pack(fill="x", pady=(4, 0))

        self.editor = CodeEditor(parent, on_dirty=self._on_dirty, on_save=self.save_file)
        self.editor.pack(fill="both", expand=True, pady=(4, 0))

    def _build_inject_page(self, parent: ttk.Frame) -> None:
        hint = ttk.Label(
            parent, wraplength=760, justify="left", foreground="#555",
            text="选目录加入 include 路径；选文件则取其所在目录。已在已添加目录下的文件/目录、"
                 "或覆盖已添加项的目录会判为重复并跳过。生成会写 cmake/botyard-gui.cmake，"
                 "并在 CMakeLists.txt 插一行 include（带标记）。")
        hint.pack(fill="x")

        lists = ttk.Frame(parent)
        lists.pack(fill="both", expand=True, pady=(6, 0))

        include_box = ttk.LabelFrame(lists, text="include 目录", padding=4)
        include_box.pack(side="left", fill="both", expand=True)
        self.include_tree = ttk.Treeview(include_box, show="headings",
                                         columns=("path",), selectmode="browse")
        self.include_tree.heading("path", text="路径")
        self.include_tree.column("path", width=360, anchor="w")
        self.include_tree.pack(fill="both", expand=True)
        include_buttons = ttk.Frame(include_box)
        include_buttons.pack(fill="x", pady=(4, 0))
        ttk.Button(include_buttons, text="添加目录…",
                   command=self.add_include).pack(side="left")
        ttk.Button(include_buttons, text="添加文件…",
                   command=self.add_include_files).pack(side="left", padx=3)
        for text, action in (("上移", lambda: self.move_include(-1)),
                             ("下移", lambda: self.move_include(1)),
                             ("删除", self.remove_include)):
            ttk.Button(include_buttons, text=text, width=5,
                       command=action).pack(side="left", padx=3)

        define_box = ttk.LabelFrame(lists, text="宏定义", padding=4)
        define_box.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.define_tree = ttk.Treeview(define_box, show="headings",
                                        columns=("define",), selectmode="browse")
        self.define_tree.heading("define", text="定义")
        self.define_tree.column("define", width=220, anchor="w")
        self.define_tree.pack(fill="both", expand=True)
        define_buttons = ttk.Frame(define_box)
        define_buttons.pack(fill="x", pady=(4, 0))
        ttk.Button(define_buttons, text="添加定义…",
                   command=self.add_define).pack(side="left")
        for text, action in (("上移", lambda: self.move_define(-1)),
                             ("下移", lambda: self.move_define(1)),
                             ("删除", self.remove_define)):
            ttk.Button(define_buttons, text=text, width=5,
                       command=action).pack(side="left", padx=3)

        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=8)
        ttk.Button(actions, text="预览", command=self.preview_inject).pack(side="left")
        ttk.Button(actions, text="生成", command=self.generate_inject).pack(side="left", padx=6)
        ttk.Button(actions, text="生成并配置", command=lambda: self.generate_inject(True)).pack(
            side="left", padx=6)
        ttk.Button(actions, text="移除工具配置",
                   command=self.remove_inject).pack(side="left", padx=6)

    def _build_cache_page(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        ttk.Button(bar, text="重新读取", command=self.reload_cache).pack(side="left")
        ttk.Button(bar, text="应用并配置",
                   command=self.apply_cache).pack(side="left", padx=6)
        self.show_all = tk.BooleanVar(value=False)
        Check(bar, text="显示内部/CMAKE_ 变量", variable=self.show_all,
                        command=self._fill_cache).pack(side="left", padx=8)
        self.cache_hint = ttk.Label(bar, text="", foreground="#8a6d00")
        self.cache_hint.pack(side="left", padx=6)

        self.cache_tree = ttk.Treeview(parent, show="headings",
                                       columns=("name", "type", "value", "doc"))
        for column, text, width in (("name", "变量", 220), ("type", "类型", 70),
                                    ("value", "值", 220), ("doc", "说明", 300)):
            self.cache_tree.heading(column, text=text)
            self.cache_tree.column(column, width=width, anchor="w")
        self.cache_tree.pack(fill="both", expand=True, pady=(6, 0))
        self.cache_tree.bind("<Double-1>", lambda _e: self.edit_cache_var())

    # ------------------------------------------------------------ 上下文

    def _on_subtab_changed(self, _event=None) -> None:
        try:
            index = self.notebook.index("current")
        except tk.TclError:
            return
        self.app.state["cmake_subtab"] = index
        self.app.save_state_quietly()

    def _restore_subtab(self) -> None:
        index = self.app.state.get("cmake_subtab")
        if isinstance(index, int) and 0 <= index < len(self.notebook.tabs()):
            self.notebook.select(index)

    def set_context(self, product, entry) -> None:
        changed_product = self.product is not product
        changed_entry = self.entry is not entry
        self.product = product
        self.entry = entry
        if changed_product:
            self.current_file = None
            self.file_meta = {}
            self._load_inject_state()
            self._fill_tree()
            self._open_default_file()
            self.title_var.set(f"{product.display_name if product else '-'} / "
                               f"{entry.preset if entry else '-'}")
        elif changed_entry:
            self.title_var.set(f"{product.display_name if product else '-'} / "
                               f"{entry.preset if entry else '-'}")
            self.reload_cache()

    def reload(self) -> None:
        self.set_context(self.app.current, self.app.selected_entry)
        if self.product is not None:
            self._fill_tree()
            self._open_default_file()
            self.reload_cache()

    def _open_default_file(self) -> None:
        if self.product is None:
            return
        target = Path(self.product.root) / "CMakeLists.txt"
        if target.is_file():
            self.open_file(target)

    # ------------------------------------------------------------ 文件树

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if self.product is None:
            return
        self._populate(self.tree, "", Path(self.product.root))

    def _populate(self, tree, parent: str, folder: Path) -> None:
        try:
            entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError:
            return
        for item in entries:
            if item.is_dir() and item.name in SKIP_DIRS:
                continue
            if not item.is_dir() and item.name in {".DS_Store"}:
                continue
            node = tree.insert(parent, "end", text=item.name, open=False,
                               values=(str(item),))
            if item.is_dir():
                tree.insert(node, "end", text="…", values=("",))

    def _on_tree_open(self, _event=None) -> None:
        node = self.tree.focus()
        if not node:
            return
        values = self.tree.item(node, "values")
        path = Path(values[0]) if values and values[0] else None
        if path is None or not path.is_dir():
            return
        children = self.tree.get_children(node)
        if len(children) == 1 and self.tree.item(children[0], "text") == "…":
            self.tree.delete(children[0])
            self._populate(self.tree, node, path)

    def _on_tree_select(self, _event=None) -> None:
        node = self.tree.focus()
        if not node:
            return
        values = self.tree.item(node, "values")
        if not values or not values[0]:
            return
        path = Path(values[0])
        if path.is_file():
            self.open_file(path)

    # ------------------------------------------------------------ 编辑

    def editable(self, path: Path) -> bool:
        if self.product is None:
            return False
        root = Path(self.product.root)
        try:
            rel = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return False
        if rel == "CMakeLists.txt":
            return True
        if rel in ("CMakePresets.json", "CMakeUserPresets.json"):
            return True
        if rel.startswith("cmake/") and path.suffix == ".cmake" \
                and rel != cmake_config.GEN_REL:
            return True
        if rel.startswith("tools/debug/") and path.suffix == ".cfg":
            return True
        return False

    def _confirm_discard(self) -> bool:
        if not self.editor.dirty:
            return True
        answer = messagebox.askyesnocancel("未保存", "当前文件有未保存的改动，先保存吗？")
        if answer is None:
            return False
        if answer:
            return self.save_file() == 0
        return True

    def open_file(self, path: Path) -> None:
        if not self._confirm_discard():
            return
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size > MAX_EDIT_SIZE:
            self.status.configure(text=f"{path.name} 太大（{size // 1024} KB），不打开")
            return
        try:
            data = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            self.status.configure(text=f"{path.name} 不是文本文件")
            return
        except OSError as error:
            self.status.configure(text=f"读取失败：{error}")
            return
        self.current_file = path
        self.file_meta = {
            "mtime": path.stat().st_mtime,
            "size": size,
            "bom": path.read_bytes().startswith(b"\xef\xbb\xbf"),
            "crlf": b"\r\n" in path.read_bytes(),
        }
        self.editor.set_readonly(False)
        self.editor.load_file(path)
        editable = self.editable(path)
        self.editor.set_readonly(not editable)
        note = "" if editable else "（只读）"
        self.file_label.configure(text=f"{path} {note}")
        self.dirty_label.configure(text="")
        self.status.configure(text=f"已打开 {path.name}")

    def _on_dirty(self, dirty: bool) -> None:
        self.dirty_label.configure(text="未保存" if dirty else "")

    def save_file(self, configure: bool = False) -> int:
        if self.current_file is None:
            return 1
        path = self.current_file
        if not self.editable(path):
            messagebox.showinfo("只读", "这个文件不在可编辑白名单里。")
            return 1
        if path.name == "CMakePresets.json":
            if not messagebox.askyesno(
                    "托管文件",
                    "CMakePresets.json 由 team-dev-config 生成，重跑 sync-project.py 会覆盖。继续保存？"):
                return 1
        try:
            stat = path.stat()
        except OSError:
            stat = None
        if stat is not None and self.file_meta:
            if (stat.st_mtime != self.file_meta.get("mtime")
                    or stat.st_size != self.file_meta.get("size")):
                if not messagebox.askyesno(
                        "文件已变化", "文件在外部被改过（或已重新生成），要用编辑器里的内容覆盖吗？"):
                    return 1
        text = self.editor.get_text()
        backup_dir = cache_dir() / "backups" / (self.product.id if self.product else "unknown")
        backup_dir.mkdir(parents=True, exist_ok=True)
        try:
            backup_dir.joinpath(
                f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak").write_bytes(path.read_bytes())
        except OSError:
            pass
        data = text.replace("\n", "\r\n") if self.file_meta.get("crlf") else text
        encoded = data.encode("utf-8-sig" if self.file_meta.get("bom") else "utf-8")
        try:
            path.write_bytes(encoded)
        except OSError as error:
            messagebox.showerror("保存失败", str(error))
            return 1
        self.file_meta.update({"mtime": path.stat().st_mtime, "size": path.stat().st_size})
        self.editor.mark_saved()
        self.status.configure(text=f"已保存 {path.name}")
        if configure:
            self.app.start_job("configure")
        return 0

    def open_in_vscode(self) -> None:
        if self.current_file is None:
            return
        from .runner import open_vscode
        open_vscode(self.current_file.parent, self.current_file)

    # ------------------------------------------------------------ 注入配置

    def _inject_state(self) -> dict:
        pid = self.product.id if self.product else "default"
        return self.app.state.setdefault("cmake_inject", {}).setdefault(
            pid, {"paths": [], "defines": []})

    def _load_inject_state(self) -> None:
        state = self._inject_state()
        rows = state.get("paths")
        if rows is None:
            rows = state.get("includeDirs", [])
        self._set_include_rows(rows)
        self._set_define_rows(state.get("defines", []))

    def _set_include_rows(self, rows: list[str]) -> None:
        self.include_tree.delete(*self.include_tree.get_children())
        for row in rows:
            self.include_tree.insert("", "end", values=(row,))

    def _set_define_rows(self, rows: list[str]) -> None:
        self.define_tree.delete(*self.define_tree.get_children())
        for row in rows:
            self.define_tree.insert("", "end", values=(row,))

    def _include_rows(self) -> list[str]:
        return [self.include_tree.item(item, "values")[0]
                for item in self.include_tree.get_children()]

    def _define_rows(self) -> list[str]:
        return [self.define_tree.item(item, "values")[0]
                for item in self.define_tree.get_children()]

    def _persist_inject(self) -> None:
        state = self._inject_state()
        state["paths"] = self._include_rows()
        state.pop("includeDirs", None)
        state["defines"] = self._define_rows()
        self.app.save_state_quietly()

    def _entry_abs(self, row: str) -> Path:
        path = Path(row)
        return path if path.is_absolute() else Path(self.product.root) / path

    def _add_paths(self, paths) -> None:
        rows = self._include_rows()
        added: list[str] = []
        skipped: list[str] = []
        for path in paths:
            if not path.exists():
                skipped.append(f"{path.name or path}：路径不存在")
                continue
            reason = cmake_config.conflict_reason(Path(self.product.root), rows, path)
            if reason:
                skipped.append(f"{path.name if path.is_file() else path}：{reason}")
                continue
            item = cmake_config.normalize_path(Path(self.product.root), path)
            rows.append(item)
            added.append(item)
        if added:
            self._set_include_rows(rows)
            self._persist_inject()
            self.status.configure(text=f"已添加 {len(added)} 项")
        if skipped:
            messagebox.showinfo("未添加（重复）", "\n".join(skipped))

    def add_include(self) -> None:
        from tkinter import filedialog
        if self.product is None:
            return
        folder = filedialog.askdirectory(title="选择 include 目录", mustexist=True)
        if not folder:
            return
        self._add_paths([Path(folder)])

    def add_include_files(self) -> None:
        from tkinter import filedialog
        if self.product is None:
            return
        files = filedialog.askopenfilenames(title="选择要加入 include 的文件",
                                            filetypes=[("所有文件", "*.*")])
        if not files:
            return
        self._add_paths([Path(item) for item in files])

    def remove_include(self) -> None:
        selection = self.include_tree.selection()
        if not selection:
            return
        rows = [row for row in self._include_rows()
                if self.include_tree.item(selection[0], "values")[0] != row]
        self._set_include_rows(rows)
        self._persist_inject()

    def move_include(self, delta: int) -> None:
        self._move(self.include_tree, delta, self._include_rows, self._set_include_rows)

    def add_define(self) -> None:
        dialog = _DefineDialog(self)
        self.wait_window(dialog)
        if not dialog.result:
            return
        rows = self._define_rows()
        if dialog.result in rows:
            return
        rows.append(dialog.result)
        self._set_define_rows(rows)
        self._persist_inject()

    def remove_define(self) -> None:
        selection = self.define_tree.selection()
        if not selection:
            return
        value = self.define_tree.item(selection[0], "values")[0]
        rows = [row for row in self._define_rows() if row != value]
        self._set_define_rows(rows)
        self._persist_inject()

    def move_define(self, delta: int) -> None:
        self._move(self.define_tree, delta, self._define_rows, self._set_define_rows)

    def _move(self, tree, delta: int, read, write) -> None:
        selection = tree.selection()
        if not selection:
            return
        rows = read()
        current = tree.item(selection[0], "values")[0]
        index = rows.index(current)
        target = index + delta
        if not 0 <= target < len(rows):
            return
        rows[index], rows[target] = rows[target], rows[index]
        write(rows)
        self._persist_inject()
        new = tree.get_children()[target]
        tree.selection_set(new)
        tree.see(new)

    def _inject_config(self) -> cmake_config.InjectConfig:
        root = Path(self.product.root) if self.product else Path(".")
        dirs: list[str] = []
        files: list[str] = []
        for row in self._include_rows():
            path = Path(row)
            target = path if path.is_absolute() else root / path
            (dirs if target.is_dir() else files).append(row)
        return cmake_config.InjectConfig(
            include_dirs=dirs, defines=self._define_rows(), include_files=files).clean()

    def preview_inject(self) -> None:
        if self.product is None:
            return
        config = self._inject_config()
        text = cmake_config.generated_text(config)
        root = Path(self.product.root)
        hook = cmake_config.hook_present((root / "CMakeLists.txt").read_text(encoding="utf-8"))
        header = (f"将写入 {root / cmake_config.GEN_REL}\n"
                  f"{'CMakeLists.txt 已包含 hook' if hook else 'CMakeLists.txt 会插入一行 include'}\n"
                  f"{'-' * 60}\n")
        window = tk.Toplevel(self)
        window.title("预览生成结果")
        window.geometry("820x560")
        text_widget = tk.Text(window, wrap="none", font=("Consolas", 9),
                              background="#1e1e1e", foreground="#d4d4d4")
        text_widget.pack(fill="both", expand=True)
        text_widget.insert("1.0", header + text)
        text_widget.configure(state="disabled")

    def generate_inject(self, configure: bool = False) -> None:
        if self.product is None:
            return
        root = Path(self.product.root)
        config = self._inject_config()
        missing = [item for item in config.include_dirs if not self._entry_abs(item).is_dir()]
        missing += [item for item in config.include_files if not self._entry_abs(item).is_file()]
        if missing:
            messagebox.showerror("路径不存在", "这些路径不存在：\n" + "\n".join(missing))
            return
        backup_dir = cache_dir() / "backups" / self.product.id
        try:
            generated = cmake_config.write_generated(root, config, backup_dir)
            cmake_config.apply_hook(root, backup_dir)
        except OSError as error:
            messagebox.showerror("生成失败", str(error))
            return
        self.status.configure(text=f"已生成 {generated.name} 并在 CMakeLists.txt 插入 hook")
        self._fill_tree()
        if self.current_file and self.current_file.name == "CMakeLists.txt":
            self.open_file(self.current_file)
        if configure:
            self.app.start_job("configure")

    def remove_inject(self) -> None:
        if self.product is None:
            return
        if not messagebox.askyesno(
                "移除工具配置",
                "删除 cmake/botyard-gui.cmake，并从 CMakeLists.txt 删除工具插入的 include 行？"):
            return
        root = Path(self.product.root)
        try:
            cmake_config.remove_hook(root)
            cmake_config.remove_generated(root)
        except OSError as error:
            messagebox.showerror("移除失败", str(error))
            return
        self._fill_tree()
        if self.current_file and self.current_file.name == "CMakeLists.txt":
            self.open_file(self.current_file)
        self.status.configure(text="已移除工具生成的配置")

    # ------------------------------------------------------------ 缓存变量

    def reload_cache(self) -> None:
        self.cache_changes.clear()
        self.cache_vars = []
        self.cache_hint.configure(text="")
        if self.product is None or self.entry is None:
            self._fill_cache()
            return
        path = Path(self.entry.binary_dir) / "CMakeCache.txt"
        if not path.is_file():
            self.cache_hint.configure(
                text="这个构建目录还没有 CMakeCache.txt，先在构建页点「编译/仅配置」")
            self._fill_cache()
            return
        self.cache_vars = cmake_cache.parse_cache(path)
        self._fill_cache()
        self.cache_hint.configure(
            text=f"{len(self.cache_vars)} 个变量（双击编辑，改完点「应用并配置」）")

    def _fill_cache(self) -> None:
        self.cache_tree.delete(*self.cache_tree.get_children())
        for variable in cmake_cache.visible(self.cache_vars, self.show_all.get()):
            value = self.cache_changes.get(variable.name, variable.value)
            self.cache_tree.insert("", "end", iid=variable.name,
                                   values=(variable.name, variable.type, value, variable.doc))
        hidden = cmake_cache.hidden_count(self.cache_vars, self.show_all.get())
        if hidden and not self.show_all.get():
            self.cache_hint.configure(text=f"另有 {hidden} 个内部/CMAKE_ 变量已隐藏")

    def edit_cache_var(self) -> None:
        selection = self.cache_tree.selection()
        if not selection:
            return
        name = selection[0]
        variable = next((item for item in self.cache_vars if item.name == name), None)
        if variable is None or not variable.editable:
            self.status.configure(text=f"{name} 是 {variable.type if variable else '?'}，不可编辑")
            return
        dialog = _ValueDialog(self, variable, self.cache_changes.get(name, variable.value))
        self.wait_window(dialog)
        if dialog.result is None:
            return
        if dialog.result == variable.value:
            self.cache_changes.pop(name, None)
        else:
            self.cache_changes[name] = dialog.result
        self._fill_cache()

    def apply_cache(self) -> None:
        if self.entry is None or not self.cache_changes:
            self.status.configure(text="没有要应用的改动")
            return
        try:
            tc = resolve(Path(self.product.root))
        except (OSError, ValueError) as error:
            messagebox.showerror("工具链", str(error))
            return
        argv = cmake_cache.apply_argv(tc.cmake.path, Path(self.product.root),
                                      Path(self.entry.binary_dir), self.cache_changes)
        self.status.configure(text="正在应用缓存变量并重新配置…")
        changes = dict(self.cache_changes)

        def work() -> None:
            emit = lambda text, tag="out": self.app.queue.put(("line", text, tag))
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            rc = self.app.runner.run_blocking(argv, Path(self.product.root), tc.env(),
                                              lambda line: emit(line, "out"))
            self.app.queue.put(("cmake_cache_done", rc, changes))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 供 App 调用

    def on_cache_done(self, rc: int, changes: dict) -> None:
        if rc == 0:
            self.cache_changes.clear()
            self.reload_cache()
            self.status.configure(text=f"已应用 {len(changes)} 个缓存变量并重新配置")
        else:
            self.status.configure(text="应用失败，看日志")


class _DefineDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("添加宏定义")
        self.geometry("420x170")
        self.transient(parent)
        self.grab_set()
        self.result: str | None = None
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="名称").grid(row=0, column=0, sticky="w", pady=4)
        self.name = ttk.Entry(frame, width=32)
        self.name.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(frame, text="值（可空）").grid(row=1, column=0, sticky="w", pady=4)
        self.value = ttk.Entry(frame, width=32)
        self.value.grid(row=1, column=1, sticky="ew", pady=4)
        frame.columnconfigure(1, weight=1)
        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="确定", command=self._ok).pack(side="left")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")
        self.name.focus_set()

    def _ok(self) -> None:
        name = self.name.get().strip()
        value = self.value.get().strip()
        text = f"{name}={value}" if value else name
        error = cmake_config.validate_define(text)
        if error:
            messagebox.showerror("格式不对", error, parent=self)
            return
        self.result = text
        self.destroy()


class _ValueDialog(tk.Toplevel):
    def __init__(self, parent, variable: cmake_cache.CacheVar, current: str):
        super().__init__(parent)
        self.title(f"编辑 {variable.name}")
        self.geometry("520x150")
        self.transient(parent)
        self.grab_set()
        self.result: str | None = None
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=variable.type).grid(row=0, column=0, sticky="w")
        if variable.is_bool:
            self.var = tk.StringVar(value="ON" if current.upper() in ("ON", "TRUE", "1") else "OFF")
            widget = ttk.Combobox(frame, textvariable=self.var, values=("ON", "OFF"),
                                  state="readonly")
        else:
            self.var = tk.StringVar(value=current)
            widget = ttk.Entry(frame, textvariable=self.var, width=60)
        widget.grid(row=0, column=1, sticky="ew", padx=8)
        frame.columnconfigure(1, weight=1)
        if variable.doc:
            ttk.Label(frame, text=variable.doc, wraplength=460,
                      foreground="#555").grid(row=1, column=0, columnspan=2,
                                              sticky="w", pady=(6, 0))
        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="确定", command=self._ok).pack(side="left")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")

    def _ok(self) -> None:
        self.result = self.var.get()
        self.destroy()
