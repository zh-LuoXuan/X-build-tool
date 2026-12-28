"""git 相关窗口：切换分支、拉取、提交、历史、工作树管理。"""
from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import gitops


def _repo_ok(parent, product) -> bool:
    if not gitops.is_repo(Path(product.root)):
        messagebox.showerror(
            "git", f"{product.display_name} 不是有效的 git 仓库（如果是工作树，链接可能已损坏）。",
            parent=parent)
        return False
    return True


class BranchDialog(tk.Toplevel):
    def __init__(self, app, product, on_changed=None):
        super().__init__(app)
        self.app = app
        self.product = product
        self.root = Path(product.root)
        self.on_changed = on_changed
        self.title(f"切换分支 - {product.display_name}")
        self.geometry("560x430")
        self.minsize(480, 360)
        self.transient(app)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        self.info = ttk.Label(outer, text="", foreground="#555")
        self.info.pack(fill="x")
        self.tree = ttk.Treeview(outer, columns=("branch", "kind"), show="headings",
                                 selectmode="browse", height=12)
        self.tree.heading("branch", text="分支")
        self.tree.heading("kind", text="类型")
        self.tree.column("branch", width=320, anchor="w")
        self.tree.column("kind", width=90, anchor="w")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))
        self.tree.bind("<Double-1>", lambda _e: self._switch())
        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="切换", command=self._switch).pack(side="left")
        ttk.Button(buttons, text="刷新", command=self._refresh).pack(side="left", padx=6)
        ttk.Button(buttons, text="关闭", command=self.destroy).pack(side="right")
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))
        self._refresh()

    def _refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        locals_, remotes = gitops.branches(self.root)
        current = gitops.current_branch(self.root)
        self.info.configure(text=f"当前分支：{current or '未知'}")
        for name in locals_:
            self.tree.insert("", "end", iid=f"local::{name}",
                             values=(name + ("   （当前）" if name == current else ""),
                                     "本地"))
        for name in remotes:
            self.tree.insert("", "end", iid=f"remote::{name}", values=(name, "远端"))

    def _switch(self) -> None:
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("先选分支", "在列表里选一个分支。", parent=self)
            return
        kind, name = selection[0].split("::", 1)
        remote = kind == "remote"
        if not remote and name == gitops.current_branch(self.root):
            messagebox.showinfo("切换分支", "已经是当前分支。", parent=self)
            return
        if gitops.is_dirty(self.root):
            if not messagebox.askyesno(
                    "有未提交修改",
                    "工作区有未提交修改。\n\n是 = 先 stash（含未跟踪文件）再切换\n否 = 取消",
                    parent=self):
                return
            try:
                gitops.stash_push(self.root, f"botyard-gui: before switch to {name}")
            except gitops.GitError as error:
                messagebox.showerror("暂存失败", str(error), parent=self)
                return
        try:
            gitops.switch_branch(self.root, name, remote=remote)
        except gitops.GitError as error:
            messagebox.showerror("切换失败", str(error), parent=self)
            return
        self.app._append_log(f"{self.product.id}: 已切换到 {name}", "ok")
        if self.on_changed:
            self.on_changed()
        self.app._load_products()
        self.destroy()


class PullDialog(tk.Toplevel):
    def __init__(self, app, product):
        super().__init__(app)
        self.app = app
        self.product = product
        self.root = Path(product.root)
        self.title(f"拉取 - {product.display_name}")
        self.geometry("460x240")
        self.transient(app)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        branch = gitops.current_branch(self.root) or "未知"
        upstream = gitops.upstream(self.root) or "（没有上游）"
        ttk.Label(outer, text=f"当前分支：{branch}    上游：{upstream}",
                  foreground="#555").pack(fill="x")
        self.mode = tk.StringVar(value="ff")
        ttk.Label(outer, text="策略").pack(anchor="w", pady=(10, 2))
        for value, text in (("ff", "仅快进（--ff-only，默认，分叉时报错）"),
                            ("merge", "合并（--no-rebase）"),
                            ("rebase", "变基（--rebase）")):
            ttk.Radiobutton(outer, text=text, value=value,
                            variable=self.mode).pack(anchor="w", pady=1)
        self.pull_button = ttk.Button(outer, text="拉取", command=self._pull)
        self.pull_button.pack(side="left", pady=(12, 0))
        ttk.Button(outer, text="关闭", command=self.destroy).pack(side="right", pady=(12, 0))
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(8, 0))

    def _pull(self) -> None:
        if gitops.is_dirty(self.root):
            messagebox.showerror("有未提交修改", "先提交或 stash 再拉取。", parent=self)
            return
        mode = self.mode.get()
        self.pull_button.state(["disabled"])
        self.status.configure(text="正在拉取…")
        self.app._start_git_task(f"拉取 {self.product.id}",
                                 lambda: gitops.pull(self.root, mode), self._done)

    def _done(self, rc: int, error: str) -> None:
        if not self.winfo_exists():
            return
        self.pull_button.state(["!disabled"])
        if rc == 0:
            self.status.configure(text="拉取完成")
            messagebox.showinfo("拉取", "拉取完成。", parent=self)
            self.destroy()
        else:
            self.status.configure(text="拉取失败")
            messagebox.showerror("拉取失败", error or "git pull 失败", parent=self)


class CommitDialog(tk.Toplevel):
    def __init__(self, app, product):
        super().__init__(app)
        self.app = app
        self.product = product
        self.root = Path(product.root)
        self.title(f"提交 - {product.display_name}")
        self.geometry("720x480")
        self.minsize(600, 400)
        self.transient(app)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        self.info = ttk.Label(outer, text="", foreground="#555")
        self.info.pack(fill="x")
        self.tree = ttk.Treeview(outer, columns=("status", "path"), show="headings",
                                 selectmode="extended", height=12)
        self.tree.heading("status", text="状态")
        self.tree.heading("path", text="文件")
        self.tree.column("status", width=60, anchor="w")
        self.tree.column("path", width=560, anchor="w")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))
        panel = ttk.Frame(outer)
        panel.pack(fill="x", pady=(6, 0))
        ttk.Button(panel, text="全选", command=self._select_all).pack(side="left")
        ttk.Button(panel, text="全不选", command=self._select_none).pack(side="left", padx=6)
        self.message_var = tk.StringVar()
        row = ttk.Frame(outer)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="提交信息").pack(side="left")
        self.message_entry = ttk.Entry(row, textvariable=self.message_var)
        self.message_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.commit_button = ttk.Button(outer, text="提交", command=self._commit)
        self.commit_button.pack(side="left", pady=(10, 0))
        ttk.Button(outer, text="关闭", command=self.destroy).pack(side="right", pady=(10, 0))
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))
        self._refresh()

    def _refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        entries = gitops.status_entries(self.root)
        for status, path in entries:
            self.tree.insert("", "end", iid=path, values=(status, path))
        self.info.configure(
            text=f"当前分支：{gitops.current_branch(self.root) or '未知'}；"
                 f"{len(entries)} 个改动（默认全选，Ctrl/Shift 可改）")
        self._select_all()

    def _select_all(self) -> None:
        self.tree.selection_set(self.tree.get_children())

    def _select_none(self) -> None:
        self.tree.selection_remove(self.tree.get_children())

    def _commit(self) -> None:
        files = [str(path) for path in self.tree.selection()]
        message = self.message_var.get().strip()
        if not files:
            messagebox.showinfo("提交", "至少勾选一个文件。", parent=self)
            return
        if not message:
            messagebox.showinfo("提交", "提交信息不能为空。", parent=self)
            return
        self.commit_button.state(["disabled"])
        self.status.configure(text="正在提交…")
        self.app._start_git_task(
            f"提交 {self.product.id}",
            lambda: gitops.commit_selected(self.root, files, message), self._done)

    def _done(self, rc: int, error: str) -> None:
        if not self.winfo_exists():
            return
        self.commit_button.state(["!disabled"])
        if rc == 0:
            messagebox.showinfo("提交", "提交完成。", parent=self)
            self.destroy()
        else:
            self.status.configure(text="提交失败")
            messagebox.showerror("提交失败", error or "git commit 失败", parent=self)


class HistoryWindow(tk.Toplevel):
    def __init__(self, app, product):
        super().__init__(app)
        self.app = app
        self.product = product
        self.root = Path(product.root)
        self.title(f"历史 - {product.display_name}")
        self.geometry("900x600")
        self.minsize(700, 400)
        outer = ttk.Frame(self, padding=8)
        outer.pack(fill="both", expand=True)
        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        ttk.Button(bar, text="刷新", command=self._refresh).pack(side="left")
        ttk.Button(bar, text="复制", command=self._copy).pack(side="left", padx=6)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(6, 0))
        self.text = tk.Text(body, wrap="none", font=("Consolas", 9),
                            background="#111", foreground="#ddd")
        yscroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        xscroll = ttk.Scrollbar(body, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(4, 0))
        self._refresh()

    def _refresh(self) -> None:
        try:
            text = gitops.log_graph(self.root)
        except gitops.GitError as error:
            self.status.configure(text=str(error))
            text = ""
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")
        self.status.configure(text=f"{len(text.splitlines())} 行")

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end-1c"))
        self.status.configure(text="已复制")


class WorktreeDialog(tk.Toplevel):
    def __init__(self, app, product):
        super().__init__(app)
        self.app = app
        self.product = product
        self.root = Path(product.root)
        self.title(f"工作树管理 - {product.display_name}")
        self.geometry("900x460")
        self.minsize(760, 380)
        self.transient(app)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text=f"仓库：{self.root}", foreground="#555").pack(fill="x")
        self.tree = ttk.Treeview(outer, columns=("branch", "head", "status"),
                                 show="headings", selectmode="browse", height=12)
        for key, text, width in (("branch", "分支", 220), ("head", "HEAD", 90),
                                 ("status", "状态", 200)):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True, pady=(6, 0))
        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(8, 0))
        for text, command in (("新建…", self._create), ("移除", self._remove),
                              ("清理 (prune)", self._prune), ("修复", self._repair),
                              ("登记为产品", self._register_product)):
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=2)
        ttk.Button(buttons, text="刷新", command=self._refresh).pack(side="left", padx=8)
        ttk.Button(buttons, text="关闭", command=self.destroy).pack(side="right")
        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))
        self._worktrees: list[gitops.Worktree] = []
        self._refresh()

    def _registered_roots(self) -> set[Path]:
        roots: set[Path] = set()
        for rec in self.app.registry.records():
            try:
                roots.add((self.app.registry.base_dir / rec.get("path", "")).resolve())
            except OSError:
                continue
        return roots

    def _refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        try:
            self._worktrees = gitops.worktrees(self.root)
        except gitops.GitError as error:
            self._worktrees = []
            self.status.configure(text=str(error))
            return
        registered = self._registered_roots()
        for index, item in enumerate(self._worktrees):
            notes: list[str] = []
            if item.path.resolve() == self.root.resolve():
                notes.append("主仓库")
            if not item.path.is_dir():
                notes.append("损坏（目录不存在）")
            if item.prunable:
                notes.append("可清理")
            notes.append("已登记产品" if item.path.resolve() in registered else "未登记")
            self.tree.insert("", "end", iid=str(item.path), tags=("alt",) if index % 2 else (),
                             values=(item.branch_label, item.head, "；".join(notes)))
        self.status.configure(text=f"{len(self._worktrees)} 个工作树")

    def _selected(self) -> gitops.Worktree | None:
        selection = self.tree.selection()
        if not selection:
            return None
        return next((item for item in self._worktrees
                     if str(item.path) == selection[0]), None)

    def _create(self) -> None:
        dialog = _WorktreeCreate(self, self.root, self.app)
        self.wait_window(dialog)
        self._refresh()

    def _remove(self) -> None:
        item = self._selected()
        if item is None:
            return
        if item.path.resolve() == self.root.resolve():
            messagebox.showinfo("移除工作树", "主仓库不能移除。", parent=self)
            return
        if not messagebox.askyesno("移除工作树", f"移除工作树？\n{item.path}", parent=self):
            return
        try:
            gitops.remove_worktree(self.root, item.path)
        except gitops.GitError as error:
            if messagebox.askyesno("移除失败", f"{error}\n\n强制移除（--force）？未提交修改会丢失。",
                                   parent=self):
                try:
                    gitops.remove_worktree(self.root, item.path, force=True)
                except gitops.GitError as force_error:
                    messagebox.showerror("移除失败", str(force_error), parent=self)
                    return
            else:
                return
        self._refresh()
        self.app._load_products()

    def _prune(self) -> None:
        try:
            gitops.prune_worktrees(self.root)
        except gitops.GitError as error:
            messagebox.showerror("清理失败", str(error), parent=self)
            return
        self._refresh()

    def _repair(self) -> None:
        item = self._selected()
        if item is None:
            return
        try:
            gitops.repair_worktree(self.root, item.path)
        except gitops.GitError as error:
            messagebox.showerror("修复失败", str(error), parent=self)
            return
        self._refresh()

    def _register_product(self) -> None:
        item = self._selected()
        if item is None:
            return
        self.app.add_product_directory(item.path)


class _WorktreeCreate(tk.Toplevel):
    def __init__(self, parent, repo_root: Path, app):
        super().__init__(parent)
        self.repo_root = repo_root
        self.app = app
        self.title("新建工作树")
        self.geometry("560x260")
        self.transient(parent)
        self.grab_set()
        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)

        locals_, _remotes = gitops.branches(repo_root)
        current = gitops.current_branch(repo_root)
        ttk.Label(outer, text="基准分支").grid(row=0, column=0, sticky="w", pady=3)
        self.base = tk.StringVar(value=current if current in locals_ else (locals_[0] if locals_ else ""))
        ttk.Combobox(outer, textvariable=self.base, values=locals_,
                     state="readonly").grid(row=0, column=1, sticky="ew", pady=3)

        self.new_branch = tk.BooleanVar(value=True)
        ttk.Checkbutton(outer, text="新建分支", variable=self.new_branch).grid(
            row=1, column=0, sticky="w", pady=3)
        self.branch = tk.StringVar(value="")
        ttk.Entry(outer, textvariable=self.branch).grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(outer, text="路径").grid(row=2, column=0, sticky="w", pady=3)
        default_path = repo_root.parent / f"{repo_root.name}-{self.base.get().replace('/', '-')}"
        self.path = tk.StringVar(value=str(default_path))
        ttk.Entry(outer, textvariable=self.path).grid(row=2, column=1, sticky="ew", pady=3)

        self.register = tk.BooleanVar(value=True)
        ttk.Checkbutton(outer, text="创建后登记为产品", variable=self.register).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(outer)
        buttons.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="创建", command=self._create).pack(side="left")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")
        self.status = ttk.Label(outer, text="", foreground="#b00020")
        self.status.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def _create(self) -> None:
        base = self.base.get().strip()
        if not base:
            self.status.configure(text="先选基准分支")
            return
        branch = self.branch.get().strip() or base
        if any(char.isspace() for char in branch) or branch.startswith("-"):
            self.status.configure(text="分支名不合法")
            return
        path = Path(self.path.get().strip())
        if path.exists():
            self.status.configure(text="路径已存在")
            return
        try:
            gitops.add_worktree(self.repo_root, path, branch,
                                new_branch=bool(self.new_branch.get()), base=base)
        except gitops.GitError as error:
            self.status.configure(text=str(error))
            return
        if self.register.get():
            self.app.add_product_directory(path)
        self.destroy()

