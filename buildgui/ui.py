"""tkinter 主界面。"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import artifacts_ui, cmake_ui, commands, dir_chooser, firmware_packet, git_ui, gitops, merge, merge_ui, ops, shortcuts, shortcuts_ui, skills_sync, table, toolchain_install, vscode_gen, vscode_settings, vscode_workspace
from .model import DebugConfig, Entry, Product, Registry, discover_in, list_elfs, source_signature
from .widgets import Check
from .runner import Runner, kill_tree, open_editor, open_vscode, port_open
from .state import app_dir, cache_dir, load_state, log_dir, save_state
from .toolchain import Toolchain, resolve

DIAG = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*"
    r"(?P<level>fatal error|error|warning|note):\s*(?P<message>.*)$"
)
KIND_TAGS = {"err": "err", "warn": "warn", "ok": "ok", "cmd": "cmd", "info": "info", "out": "out"}


def human_size(size: int) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024 or unit == "MB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} MB"


def short_time(stamp: float) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(stamp))


try:
    from tkinterdnd2 import TkinterDnD as _TkDnD
    _RootBase = _TkDnD.Tk
except Exception:  # pragma: no cover
    _RootBase = tk.Tk


class App(_RootBase):
    def __init__(self, registry_path: Path, initial_tab: str = "build"):
        super().__init__()
        self.title("Botyard 构建工具")
        self.geometry("1400x900")
        self.minsize(1120, 720)
        self.option_add("*Font", ("Microsoft YaHei UI", 10))

        self.registry = Registry(registry_path)
        self.products: list[Product] = []
        self.problems: list[str] = []
        self.current: Product | None = None
        self.selected_entry: Entry | None = None
        self.elf_paths: list[Path] = []
        self.state = load_state()
        self.runner = Runner()
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.session_running = False
        self.session_proc = None
        self._tc_cache: dict[Path, Toolchain] = {}
        self._install_stop = threading.Event()
        self._installing = False
        self._install_indeterminate = False
        self._bootstrap_done = False
        self._last_command = ""
        self.merge_dialog = None
        self.artifact_manager = None
        self.shortcut_dialog = None
        self._skills_checked = False
        self._skills_running = False
        self._workspace_synced = False
        self._log_handle = None
        self._job_started = 0.0
        self._artifact_before = None
        self._errors = 0
        self._warnings = 0
        self._diag_seq = 0
        self._closing = False
        self._products_loading = False
        self._source_signature = None

        self._build_ui()
        self.bind_all("<KeyPress>", self._on_shortcut_key)
        self._restore_geometry()
        if initial_tab == "env":
            self.notebook.select(self.env_tab)
        elif initial_tab == "vscode":
            self.notebook.select(self.vscode_tab)
        elif initial_tab == "cmake":
            self.notebook.select(self.cmake_tab)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._poll)
        self.after(200, self._load_products)
        self.after(1800, self._watch_sources)

    # ------------------------------------------------------------ 界面搭建

    def _build_ui(self) -> None:
        palette = {
            "bg": "#eef1f6", "card": "#ffffff", "border": "#c3cad6",
            "text": "#111827", "muted": "#4b5563",
            "accent": "#1d4ed8", "accent_dark": "#1e40af", "hover": "#dfe8ff",
            "tab": "#e3e8f1",
        }
        self.palette = palette
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        font = ("Microsoft YaHei UI", 10)
        style.configure(".", background=palette["bg"], foreground=palette["text"], font=font)
        style.configure("TFrame", background=palette["bg"])
        style.configure("TLabel", background=palette["bg"], foreground=palette["text"])
        style.configure("Muted.TLabel", background=palette["bg"], foreground=palette["muted"])
        style.configure("TLabelframe", background=palette["bg"], bordercolor=palette["border"],
                        relief="solid", borderwidth=1, padding=8)
        style.configure("TLabelframe.Label", background=palette["bg"],
                        foreground=palette["muted"], font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("TButton", padding=(12, 5), background=palette["card"],
                        bordercolor=palette["border"], focuscolor=palette["bg"],
                        relief="flat")
        style.map("TButton",
                  background=[("active", palette["hover"])],
                  bordercolor=[("active", palette["accent"])])
        style.configure("Accent.TButton", background=palette["accent"], foreground="#ffffff",
                        bordercolor=palette["accent"], font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Accent.TButton",
                  background=[("active", palette["accent_dark"]), ("disabled", "#9db8ee")],
                  foreground=[("disabled", "#f1f5ff")])
        style.configure("TNotebook", background=palette["bg"], borderwidth=0, padding=0)
        style.layout("TNotebook.Tab", [
            ("Notebook.tab", {"sticky": "nswe", "children": [
                ("Notebook.padding", {"side": "top", "sticky": "nswe", "children": [
                    ("Notebook.label", {"side": "top", "sticky": ""})]})]})])
        style.configure("TNotebook.Tab", padding=(16, 7), background=palette["tab"],
                        foreground=palette["muted"], borderwidth=1,
                        lightcolor=palette["border"], darkcolor=palette["border"],
                        bordercolor=palette["border"], focuscolor=palette["bg"],
                        font=("Microsoft YaHei UI", 10))
        style.map("TNotebook.Tab",
                  padding=[("selected", (24, 10)), ("!selected", (16, 7))],
                  background=[("selected", palette["card"])],
                  foreground=[("selected", palette["accent"])],
                  lightcolor=[("selected", palette["accent"])],
                  darkcolor=[("selected", palette["accent"])],
                  bordercolor=[("selected", palette["accent"])])
        style.configure("Sash", sashthickness=6, gripcount=0,
                        background=palette["border"])
        style.configure("Treeview", background=palette["card"],
                        fieldbackground=palette["card"], rowheight=25,
                        bordercolor=palette["border"], borderwidth=1)
        style.configure("Treeview.Heading", background="#e6ebf2",
                        foreground=palette["text"], relief="flat", padding=(6, 5),
                        font=("Microsoft YaHei UI", 10, "bold"))
        style.map("Treeview",
                  background=[("selected", palette["accent"])],
                  foreground=[("selected", "#ffffff")])
        style.configure("TEntry", fieldbackground=palette["card"],
                        bordercolor=palette["border"], padding=5,
                        foreground=palette["text"])
        style.configure("TCombobox", fieldbackground=palette["card"], padding=4,
                        arrowsize=15, arrowcolor=palette["text"],
                        bordercolor=palette["border"])
        style.configure("TSpinbox", fieldbackground=palette["card"], padding=(6, 6),
                        arrowsize=15, arrowcolor=palette["text"],
                        bordercolor=palette["border"], foreground=palette["text"])
        # 让上下箭头分别贴住控件顶部/底部，中间自然留出间距，避免误触
        style.layout("TSpinbox", [
            ("Spinbox.field", {"side": "top", "sticky": "we", "children": [
                ("null", {"side": "right", "sticky": "ns", "children": [
                    ("Spinbox.uparrow", {"side": "top", "sticky": "e"}),
                    ("Spinbox.downarrow", {"side": "bottom", "sticky": "e"})]}),
                ("Spinbox.padding", {"sticky": "nswe", "children": [
                    ("Spinbox.textarea", {"sticky": "nswe"})]})]})])
        style.configure("TCheckbutton", background=palette["bg"],
                        indicatorcolor=palette["card"], indicatormargin=7,
                        focuscolor=palette["bg"], padding=(2, 3))
        style.map("TCheckbutton",
                  background=[("active", palette["bg"])],
                  indicatorcolor=[("selected", palette["accent"]),
                                  ("!selected", palette["card"])])
        style.layout("Card.TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("Checkbutton.focus", {"side": "left", "children": [
                    ("Checkbutton.label", {"sticky": "nswe"})]})]})])
        style.configure("Card.TCheckbutton", background=palette["bg"],
                        padding=(2, 3), focuscolor=palette["bg"])
        style.map("Card.TCheckbutton", background=[("active", palette["bg"])])
        style.configure("TProgressbar", troughcolor="#e7eaf0", background=palette["accent"],
                        bordercolor=palette["border"])

        self.configure(background=palette["bg"])
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        # 先占住底部状态栏，避免它被 notebook 挤到窗口外、文字被裁掉
        status = ttk.Frame(outer)
        status.pack(side="bottom", fill="x", pady=(6, 0))
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        self.progress = ttk.Progressbar(status, mode="determinate", length=140, value=0)
        self.progress.pack(side="left", padx=12)
        self.counter_var = tk.StringVar(value="")
        ttk.Label(status, textvariable=self.counter_var).pack(side="right")

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True)

        self.build_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.build_tab, text="  构建  ")
        self._build_build_tab(self.build_tab)

        self.env_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.env_tab, text="  环境  ")
        self._build_env_tab(self.env_tab)

        self.vscode_tab = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.vscode_tab, text="  VS Code  ")
        self._build_vscode_tab(self.vscode_tab)

        self.cmake_tab = cmake_ui.CmakeTab(self.notebook, self)
        self.notebook.add(self.cmake_tab, text="  CMake  ")

    def _build_build_tab(self, parent: ttk.Frame) -> None:
        grid = ttk.Frame(parent)
        grid.pack(fill="both", expand=True)
        grid.rowconfigure(0, weight=3)
        grid.rowconfigure(1, weight=2)
        grid.columnconfigure(0, weight=1)

        paned = ttk.Panedwindow(grid, orient="horizontal")
        paned.grid(row=0, column=0, sticky="nsew")

        # --- 左：产品
        left = ttk.LabelFrame(paned, text="产品", padding=6)
        paned.add(left, weight=1)
        self.product_tree = ttk.Treeview(left, columns=("branch",), show="tree headings",
                                         selectmode="browse")
        self.product_tree.heading("#0", text="工程")
        self.product_tree.heading("branch", text="分支")
        self.product_tree.column("#0", width=200, minwidth=150)
        self.product_tree.column("branch", width=190, minwidth=120, anchor="w")
        self.product_tree.pack(fill="both", expand=True)
        self.product_tree.bind("<<TreeviewSelect>>", self.on_product_select)
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="重新扫描", command=self._load_products).pack(side="left")
        ttk.Button(row, text="管理产品…", command=self.open_product_manager).pack(side="left", padx=6)
        ttk.Button(row, text="管理产物…", command=self.open_artifact_manager).pack(side="left")
        row2 = ttk.Frame(left)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Button(row2, text="添加工程…", command=self.add_project_dialog).pack(side="left")
        ttk.Button(row2, text="工作树…", command=self.open_worktree_for_current).pack(
            side="left", padx=6)
        self.product_tree.bind("<Button-3>", self._on_product_menu)

        # --- 中：构建目标
        mid = ttk.LabelFrame(paned, text="构建目标", padding=6)
        paned.add(mid, weight=2)
        self.entries_tree = ttk.Treeview(mid, show="headings", selectmode="extended")
        entry_columns = table.with_separators([
            ("variant", "变体", 190, "w"), ("profile", "档位", 70, "w"),
            ("preset", "configure preset", 200, "w"), ("elf", "最近产物", 110, "w"),
        ])
        table.setup(self.entries_tree, entry_columns)
        table.enable_resize(self.entries_tree, entry_columns)
        self.entries_tree.pack(fill="both", expand=True)
        self.entries_tree.bind("<<TreeviewSelect>>", self.on_entry_select)

        self.entry_note = ttk.Label(mid, text="", foreground="#8a6d00", wraplength=460,
                                    justify="left")
        self.entry_note.pack(fill="x", pady=(4, 0))

        elf_row = ttk.Frame(mid)
        elf_row.pack(fill="x", pady=(8, 0))
        ttk.Label(elf_row, text="烧录/调试产物").pack(side="left")
        self.elf_var = tk.StringVar()
        self.elf_combo = ttk.Combobox(elf_row, textvariable=self.elf_var, width=44,
                                      state="readonly")
        self.elf_combo.pack(side="left", padx=8)
        self.elf_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_elf_change())
        ttk.Button(elf_row, text="刷新", width=6,
                   command=self._refresh_elfs).pack(side="left")
        self.delete_variant_button = ttk.Button(
            elf_row, text="删除变体", command=self.delete_generated_variant,
            state="disabled")
        self.delete_variant_button.pack(side="right")

        packet = ttk.LabelFrame(mid, text="产物投递", padding=4)
        packet.pack(fill="x", pady=(8, 0))
        packet_enabled, _packet_root = firmware_packet.config_from_state(self.state)
        self.packet_enabled_var = tk.BooleanVar(value=packet_enabled)
        packet_row = ttk.Frame(packet)
        packet_row.pack(fill="x")
        Check(packet_row, text="编译后自动投递 Release", variable=self.packet_enabled_var,
              command=self._save_packet_state).pack(side="left")
        ttk.Button(packet_row, text="默认", command=self.reset_packet_root).pack(
            side="right", padx=(6, 0))
        ttk.Button(packet_row, text="更改…", command=self.choose_packet_root).pack(
            side="right")
        self.packet_path_var = tk.StringVar(value=firmware_packet.root_text_from_state(self.state))
        self.packet_path_entry = ttk.Entry(packet, textvariable=self.packet_path_var, width=44)
        self.packet_path_entry.pack(fill="x", pady=(2, 0))
        self.packet_path_entry.bind("<Return>", self._apply_packet_path_text)
        self.packet_path_entry.bind("<FocusOut>", self._apply_packet_path_text)

        # --- 右：探针与操作
        right = ttk.Frame(paned)
        paned.add(right, weight=0)

        probe = ttk.LabelFrame(right, text="探针 / 目标", padding=4)
        probe.pack(fill="x")
        self.interface_var = tk.StringVar(value="interface/cmsis-dap.cfg")
        self.transport_var = tk.StringVar(value="swd")
        self.target_var = tk.StringVar(value="target/stm32h7x.cfg")
        self.speed_var = tk.StringVar(value="1000")
        self.verify_var = tk.BooleanVar(value=True)
        self.erase_var = tk.BooleanVar(value=False)

        labels = (("接口", self.interface_var, ("interface/cmsis-dap.cfg", "interface/stlink.cfg",
                                               "interface/jlink.cfg")),
                  ("传输", self.transport_var, ("swd", "jtag")),
                  ("目标", self.target_var, ("target/stm32h7x.cfg", "target/stm32g4x.cfg",
                                            "target/stm32g0x.cfg")))
        for row_index, (text, var, values) in enumerate(labels):
            ttk.Label(probe, text=text).grid(row=row_index, column=0, sticky="w", pady=2)
            combo = ttk.Combobox(probe, textvariable=var, values=values, width=24)
            if text == "目标":
                combo.configure(state="normal")
            else:
                combo.configure(state="readonly")
            combo.grid(row=row_index, column=1, sticky="ew", pady=2)
            combo.bind("<<ComboboxSelected>>", lambda _e: self._save_debug_state())

        ttk.Label(probe, text="速度 kHz").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Spinbox(probe, from_=100, to=4000, increment=100, width=8,
                    textvariable=self.speed_var).grid(row=3, column=1, sticky="w", pady=2)
        Check(probe, text="烧后校验", variable=self.verify_var,
                        command=self._save_debug_state).grid(row=4, column=0, sticky="w")
        Check(probe, text="烧前全片擦除", variable=self.erase_var,
                        command=self._save_debug_state).grid(row=4, column=1, sticky="w")
        probe.columnconfigure(1, weight=1)

        actions = ttk.LabelFrame(right, text="操作", padding=4)
        actions.pack(fill="x", pady=(8, 0))
        buttons = (
            ("仅配置", "configure", 0, 0),
            ("编译", "compile", 0, 1),
            ("烧录", "flash", 1, 0),
            ("调试", "debug", 1, 1),
            ("编译+烧录", "compile_flash", 2, 0),
            ("编译+烧录+调试", "debug_all", 2, 1),
            ("测试连接", "test", 3, 0),
            ("停止 / 取消", None, 3, 1),
        )
        self.action_buttons: list[ttk.Button] = []
        self.stop_button: ttk.Button | None = None
        for text, kind, row_index, col_index in buttons:
            if kind is None:
                button = ttk.Button(actions, text=text, command=self.stop_session)
                self.stop_button = button
            else:
                button = ttk.Button(actions, text=text,
                                    command=lambda k=kind: self.start_job(k))
                self.action_buttons.append(button)
            button.grid(row=row_index, column=col_index, sticky="ew", padx=3, pady=1)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        ttk.Button(actions, text="清理构建目录", command=self.do_clean).grid(
            row=4, column=0, columnspan=2, sticky="ew", padx=3, pady=(6, 2))
        ttk.Button(actions, text="合并烧录…", command=self.open_merge_dialog).grid(
            row=5, column=0, columnspan=2, sticky="ew", padx=3, pady=(0, 2))

        self.session_var = tk.StringVar(value="调试：交给 VS Code（F5 源码调试）")
        ttk.Label(right, textvariable=self.session_var, wraplength=260,
                  justify="left", font=("Microsoft YaHei UI", 9)).pack(
            fill="x", pady=(0, 0))
        ttk.Button(right, text="配置快捷键", command=self.open_shortcut_dialog).pack(
            fill="x", pady=(2, 0))

        # --- 日志
        log_frame = ttk.LabelFrame(grid, text="日志", padding=4)
        log_frame.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        toolbar = ttk.Frame(log_frame)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="清空", width=6, command=self.clear_log).pack(side="left")
        ttk.Button(toolbar, text="复制命令", width=9,
                   command=self.copy_command).pack(side="left", padx=4)
        ttk.Button(toolbar, text="复制日志", width=9,
                   command=self.copy_log).pack(side="left")
        ttk.Button(toolbar, text="日志目录", width=9,
                   command=self.open_log_dir).pack(side="left")
        self.autoscroll = tk.BooleanVar(value=True)
        Check(toolbar, text="自动滚动", variable=self.autoscroll).pack(side="right")

        text_row = ttk.Frame(log_frame)
        text_row.pack(fill="both", expand=True)
        self.log = tk.Text(text_row, wrap="none", font=("Consolas", 9), height=12,
                           background="#111", foreground="#ddd", insertbackground="#ddd",
                           state="disabled")
        yscroll = ttk.Scrollbar(text_row, orient="vertical", command=self.log.yview)
        xscroll = ttk.Scrollbar(text_row, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        text_row.rowconfigure(0, weight=1)
        text_row.columnconfigure(0, weight=1)
        self.log.tag_configure("err", foreground="#ff6b6b")
        self.log.tag_configure("warn", foreground="#ffb454")
        self.log.tag_configure("ok", foreground="#7ee787")
        self.log.tag_configure("cmd", foreground="#79c0ff")
        self.log.tag_configure("info", foreground="#a8b3c4")
        self.log.tag_configure("out", foreground="#ddd")
        self.log.tag_configure("diag", underline=True)

    def _build_env_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill="x")
        ttk.Label(top, text="工具链按 toolchain.lock.json 解析绝对路径，不依赖 PATH。",
                  foreground="#555").pack(side="left")
        ttk.Button(top, text="重新检测", command=self.refresh_env).pack(side="right")
        ttk.Button(top, text="同步 botyard-skills", command=self.sync_skills).pack(
            side="right", padx=6)

        self.env_tree = ttk.Treeview(parent, columns=("name", "expect", "actual", "path", "state"),
                                     show="headings", height=10)
        for column, text, width in (("name", "组件", 130), ("expect", "期望版本", 100),
                                    ("actual", "实际", 300), ("path", "路径", 540),
                                    ("state", "状态", 60)):
            self.env_tree.heading(column, text=text)
            self.env_tree.column(column, width=width, anchor="w")
        self.env_tree.pack(fill="both", expand=True, pady=8)
        self.env_tree.tag_configure("bad", foreground="#b00020")
        self.env_tree.tag_configure("good", foreground="#1a7f37")

        bottom = ttk.Frame(parent)
        bottom.pack(fill="x")
        self.env_hint = ttk.Label(bottom, text="", wraplength=900, justify="left")
        self.env_hint.pack(side="left", fill="x", expand=True)
        ttk.Button(bottom, text="安装/修复工具链", command=self.install_toolchain).pack(side="right")

    def open_product_manager(self) -> None:
        ProductManager(self)

    # ------------------------------------------------------------ VS Code 页签

    def _build_vscode_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill="x")
        ttk.Label(top, text="产品").pack(side="left")
        self.vscode_product = tk.StringVar()
        self.vscode_product_box = ttk.Combobox(top, textvariable=self.vscode_product,
                                               state="readonly", width=32)
        self.vscode_product_box.pack(side="left", padx=6)
        self.vscode_product_box.bind("<<ComboboxSelected>>",
                                     lambda _e: self._populate_vscode_rows())
        ttk.Button(top, text="刷新", width=6, command=self._load_products).pack(side="left")
        self.vscode_hint = ttk.Label(top, text="", foreground="#8a6d00", wraplength=760,
                                     justify="left")
        self.vscode_hint.pack(side="left", padx=10)

        table = ttk.LabelFrame(parent, text="优化设置（每个变体一行）", padding=6)
        table.pack(fill="x", pady=(8, 0))
        self.vscode_rows_frame = ttk.Frame(table)
        self.vscode_rows_frame.pack(fill="x")
        self.vscode_rows: list[dict] = []
        self._vscode_ids: list[str] = []

        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=8)
        ttk.Button(actions, text="预览", command=self.preview_vscode).pack(side="left")
        ttk.Button(actions, text="生成到工程", command=self.apply_vscode).pack(side="left", padx=6)
        ttk.Button(actions, text="恢复备份", command=self.restore_vscode).pack(side="left", padx=6)
        ttk.Button(actions, text="清理本工具生成项",
                   command=self.cleanup_vscode).pack(side="left", padx=6)
        ttk.Button(actions, text="复制 launch.json",
                   command=self.copy_launch_json).pack(side="left", padx=6)
        self.vscode_status = ttk.Label(actions, text="")
        self.vscode_status.pack(side="right")

        self.vscode_preview = ttk.Notebook(parent)
        self.vscode_preview.pack(fill="both", expand=True)
        self.vscode_texts: dict[str, tk.Text] = {}
        for key, label in (("presets", "CMakePresets.json"), ("tasks", "tasks.json"),
                           ("launch", "launch.json")):
            frame = ttk.Frame(self.vscode_preview)
            text = tk.Text(frame, wrap="none", font=("Consolas", 9), height=10,
                           background="#111", foreground="#ddd", insertbackground="#ddd",
                           state="disabled")
            yscroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
            text.configure(yscrollcommand=yscroll.set)
            text.pack(side="left", fill="both", expand=True)
            yscroll.pack(side="right", fill="y")
            self.vscode_preview.add(frame, text=f" {label} ")
            self.vscode_texts[key] = text

    def _refresh_vscode_products(self) -> None:
        self._vscode_ids = [product.id for product in self.products]
        names = [product.display_name for product in self.products]
        self.vscode_product_box.configure(values=names)
        selected = self._vscode_selected_product()
        if selected is not None and selected.id in self._vscode_ids:
            index = self._vscode_ids.index(selected.id)
        else:
            target = self.state.get("product")
            index = self._vscode_ids.index(target) if target in self._vscode_ids else 0
        if names:
            self.vscode_product_box.current(index)
        self._populate_vscode_rows()

    def _vscode_selected_product(self):
        index = self.vscode_product_box.current()
        if 0 <= index < len(self._vscode_ids):
            return next((p for p in self.products if p.id == self._vscode_ids[index]), None)
        return None

    def _variant_note(self, product, ctx, variant: str) -> str:
        if product.id == "botyard-hand-d22-palm-v4":
            return "工程注释：-O2 会导致运行异常，谨慎选"
        if ctx.team_dev is not None and ctx.opt_variable is None:
            return "没有优化变量"
        if variant not in ctx.base_preset_of:
            return "缺少 -debug preset"
        return ""

    def _populate_vscode_rows(self) -> None:
        for child in self.vscode_rows_frame.winfo_children():
            child.destroy()
        self.vscode_rows = []
        self.vscode_hint.configure(text="")
        product = self._vscode_selected_product()
        if product is None:
            return
        try:
            ctx = vscode_gen.load_context(product)
        except (OSError, ValueError) as error:
            self.vscode_hint.configure(text=f"读取工程配置失败：{error}")
            return
        supported = ctx.team_dev is not None and ctx.opt_variable is not None
        if not supported:
            self.vscode_hint.configure(
                text="该工程没有可编辑的优化变量：按现有 preset 生成 task/launch（不新增 preset）")
        elif product.registry.get("optimizationVariable"):
            self.vscode_hint.configure(
                text=f"优化变量 {ctx.opt_variable}；生成会在 CMakePresets.json 追加 "
                     f"<variant>-<档位>-<O2> 这类 preset（Debug 档即 <variant>-debug-O2，"
                     f"不改团队默认档）")
        saved = self.state.get("vscode_options", {}).get(product.id, {})
        headers = ("变体", "档位", "优化等级", "LTO", "printf 浮点", "生成 attach", "说明")
        widths = (150, 90, 110, 60, 90, 90, 0)
        for column, width in enumerate(widths):
            self.vscode_rows_frame.columnconfigure(column, minsize=width)
        self.vscode_rows_frame.columnconfigure(6, weight=1)
        for column, text in enumerate(headers):
            anchor = "w" if column in (0, 6) else "center"
            ttk.Label(self.vscode_rows_frame, text=text, anchor=anchor,
                      font=("Microsoft YaHei UI", 9, "bold")).grid(
                row=0, column=column, sticky="w" if anchor == "w" else "ew",
                padx=8, pady=(0, 4))
        for row_index, variant in enumerate(ctx.variants, start=1):
            options = saved.get(variant, {})
            profile_var = tk.StringVar(value=options.get("profile", "Debug") or "Debug")
            level_var = tk.StringVar(value=options.get("level", ctx.default_level))
            lto_var = tk.BooleanVar(value=bool(options.get("lto", False)))
            printf_var = tk.BooleanVar(value=bool(options.get("printf", True)))
            attach_var = tk.BooleanVar(value=bool(options.get("attach", True)))
            profile_box = ttk.Combobox(
                self.vscode_rows_frame, textvariable=profile_var,
                values=list(vscode_gen.VALID_PROFILES), width=9,
                state="normal" if supported else "disabled")
            level_box = ttk.Combobox(self.vscode_rows_frame, textvariable=level_var,
                                     values=list(vscode_gen.VALID_LEVELS), width=10,
                                     state="normal" if supported else "disabled")
            ttk.Label(self.vscode_rows_frame, text=variant, anchor="w").grid(
                row=row_index, column=0, sticky="w", padx=8, pady=2)
            profile_box.grid(row=row_index, column=1, padx=8, pady=2)
            profile_box.bind("<<ComboboxSelected>>", lambda _e: self._save_vscode_options())
            profile_box.bind("<FocusOut>", lambda _e: self._save_vscode_options())
            level_box.grid(row=row_index, column=2, padx=8, pady=2)
            level_box.bind("<<ComboboxSelected>>", lambda _e: self._save_vscode_options())
            level_box.bind("<FocusOut>", lambda _e: self._save_vscode_options())
            Check(self.vscode_rows_frame, variable=lto_var,
                            command=self._save_vscode_options).grid(
                row=row_index, column=3, padx=8, pady=2)
            Check(self.vscode_rows_frame, variable=printf_var,
                            command=self._save_vscode_options).grid(
                row=row_index, column=4, padx=8, pady=2)
            Check(self.vscode_rows_frame, variable=attach_var,
                            command=self._save_vscode_options).grid(
                row=row_index, column=5, padx=8, pady=2)
            ttk.Label(self.vscode_rows_frame, text=self._variant_note(product, ctx, variant),
                      foreground="#8a6d00", anchor="w").grid(
                row=row_index, column=6, sticky="w", padx=8, pady=2)
            self.vscode_rows.append({
                "variant": variant, "profile": profile_var, "level": level_var,
                "lto": lto_var, "printf": printf_var, "attach": attach_var,
            })
        self.vscode_status.configure(text=f"{len(ctx.variants)} 个变体")
        if self.vscode_rows:
            self.after(30, self.preview_vscode)

    def _collect_vscode_options(self) -> list[vscode_gen.VariantOption]:
        options = []
        for row in self.vscode_rows:
            options.append(vscode_gen.VariantOption(
                variant=row["variant"],
                profile=row["profile"].get().strip() or "Debug",
                level=row["level"].get().strip(),
                lto=bool(row["lto"].get()),
                printf_float=bool(row["printf"].get()),
                attach=bool(row["attach"].get()),
            ))
        return options

    def _save_vscode_options(self) -> None:
        product = self._vscode_selected_product()
        if product is None:
            return
        data = self.state.setdefault("vscode_options", {}).setdefault(product.id, {})
        for row in self.vscode_rows:
            data[row["variant"]] = {
                "profile": row["profile"].get().strip() or "Debug",
                "level": row["level"].get().strip(),
                "lto": bool(row["lto"].get()),
                "printf": bool(row["printf"].get()),
                "attach": bool(row["attach"].get()),
            }
        self.save_state_quietly()

    def _build_vscode_plan(self):
        product = self._vscode_selected_product()
        if product is None:
            self.vscode_status.configure(text="先选产品")
            return None, None
        self._save_vscode_options()
        self._ensure_settings_for(product)
        try:
            plan = vscode_gen.build_plan(product, self._collect_vscode_options(),
                                         self.state, cache_dir())
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.vscode_hint.configure(text=f"生成计划失败：{error}")
            return None, None
        return product, plan

    def _render_vscode_preview(self, product, plan) -> None:
        mapping = {"presets": vscode_gen.PRESETS_FILE, "tasks": vscode_gen.TASKS_FILE,
                   "launch": vscode_gen.LAUNCH_FILE}
        for key, relative in mapping.items():
            target = (Path(product.root) / relative).resolve()
            content = next((body for path, body in plan.files.items()
                            if path.resolve() == target), None)
            if content is None:
                content = f"（不会修改 {relative}）\n"
            text = self.vscode_texts[key]
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", content)
            text.configure(state="disabled")

    def preview_vscode(self) -> None:
        product, plan = self._build_vscode_plan()
        if plan is None:
            return
        self._render_vscode_preview(product, plan)
        warning = "；".join(plan.warnings) if plan.warnings else ""
        self.vscode_status.configure(
            text=f"预设 {len(plan.presets)} · 任务 {len(plan.tasks)} · "
                 f"配置 {len(plan.launches)}" + (f" · {warning}" if warning else ""))
        if warning:
            self.vscode_hint.configure(text=warning)

    def apply_vscode(self) -> None:
        product, plan = self._build_vscode_plan()
        if plan is None:
            return
        if plan.empty:
            messagebox.showinfo("没有可写的内容", "当前设置不会产生任何文件改动。")
            return
        files = "\n".join(f"  {path}" for path in plan.files)
        if not messagebox.askyesno(
                "生成到工程",
                f"将写入以下文件（写前自动备份）：\n{files}\n\n"
                "注意：CMakePresets.json / launch.json / tasks.json 由 team-dev-config 生成，"
                "重跑 sync-project.py 会覆盖本次修改。继续？"):
            return
        try:
            vscode_gen.apply_plan(product, plan, self.state,
                                  lambda text, tag="out": self._append_log(text, tag),
                                  cache_dir() / "backups" / product.id)
            vscode_workspace.sync(product, self.state,
                                  lambda text, tag="out": self._append_log(text, tag))
            self.save_state_quietly()
        except OSError as error:
            messagebox.showerror("写入失败", str(error))
            return
        self._append_log(f"===== 已生成 VS Code 配置：{product.id} =====", "ok")
        self._load_products()

    def restore_vscode(self) -> None:
        product = self._vscode_selected_product()
        if product is None:
            return
        if not messagebox.askyesno("恢复备份", "把最近一次备份盖回三个配置文件和状态？"):
            return
        vscode_gen.restore_backups(product, self.state,
                                   lambda text, tag="out": self._append_log(text, tag))
        vscode_workspace.remove(product, self.state,
                                lambda text, tag="out": self._append_log(text, tag))
        self.save_state_quietly()
        self._load_products()

    def cleanup_vscode(self) -> None:
        product = self._vscode_selected_product()
        if product is None:
            return
        if not messagebox.askyesno(
                "清理生成项",
                "只删除本工具生成过的 preset / task / launch，不动团队条目，也不动备份。继续？"):
            return
        vscode_gen.cleanup_generated(product, self.state,
                                     lambda text, tag="out": self._append_log(text, tag))
        vscode_workspace.remove(product, self.state,
                                lambda text, tag="out": self._append_log(text, tag))
        self.save_state_quietly()
        self._load_products()

    def copy_launch_json(self) -> None:
        product = self._vscode_selected_product()
        if product is None:
            return
        path = Path(product.root) / vscode_gen.LAUNCH_FILE
        if not path.is_file():
            self.vscode_status.configure(text="还没有 launch.json")
            return
        self.clipboard_clear()
        self.clipboard_append(path.read_text(encoding="utf-8"))
        self.vscode_status.configure(text="launch.json 已复制")

    # ------------------------------------------------------------ 状态恢复

    def _restore_geometry(self) -> None:
        geometry = (self.state or {}).get("geometry") or ""
        if geometry:
            try:
                self.geometry(geometry)
            except tk.TclError:
                pass

    # ------------------------------------------------------------ 产品加载

    def _load_products(self) -> None:
        if self._products_loading:
            return
        self._products_loading = True

        def work() -> None:
            try:
                products, problems = self.registry.load()
                try:
                    changed = self.registry.sync_loaded_kinds(products)
                except OSError as error:
                    changed = []
                    self.queue.put(("line", f"同步 products.json 工程类型失败：{error}", "warn"))
                if changed:
                    self.queue.put(("line",
                                    f"已自动同步 products.json 工程类型：{'、'.join(changed)}", "info"))
                discovered = self.registry.discover_unregistered()
            except Exception as error:  # noqa: BLE001 - 后台线程出错不能让加载状态卡住
                self.queue.put(("line", f"加载产品失败：{error!r}", "err"))
                self.queue.put(("products_failed",))
                return
            self.queue.put(("products", products, problems, discovered))
        threading.Thread(target=work, daemon=True).start()

    def _apply_products(self, products: list[Product], problems: list[str],
                        discovered: list[Path]) -> None:
        self._products_loading = False
        old_products = list(self.products)
        self.products = products
        migrated = self._migrate_debug_settings(old_products, products)
        if migrated:
            self._append_log(f"工程更新：已自动刷新 {migrated} 项沿用默认值的探针设置", "info")
        self.problems = problems
        self.product_tree.delete(*self.product_tree.get_children())
        for product in products:
            label = product.display_name + ("  ⚠" if product.warnings else "")
            value = f"{product.git_branch or '-'} @ {product.git_commit or '-'}"
            self.product_tree.insert("", "end", iid=product.id, text=label, values=(value,))
        if problems:
            for item in problems:
                self._append_log(f"[清单] {item}", "warn")
        for root in discovered:
            self._append_log(f"[发现未登记工程] {root}（可在 products.json 里登记）", "info")
        target = self.state.get("product")
        if target and target in [p.id for p in products]:
            self.product_tree.selection_set(target)
        elif products:
            self.product_tree.selection_set(products[0].id)
        if problems and not products:
            self._append_log("没有可用产品，检查 products.json 里的路径", "err")
        self.status_var.set(f"就绪 · {len(products)} 个产品")
        self._refresh_vscode_products()
        self._maybe_bootstrap_toolchain()
        self._maybe_auto_skills()
        self._maybe_sync_workspace()
        self.refresh_env()
        try:
            self._source_signature = source_signature(self.registry)
        except OSError:
            self._source_signature = None

    def _migrate_debug_settings(self, old_products: list[Product],
                                new_products: list[Product]) -> int:
        """工程默认值变了（如变体换了 MCU）时，未被用户改过的已存值跟着更新。"""
        old_by_id = {product.id: product for product in old_products}
        saved_all = self.state.get("debug", {})
        changed = 0
        for product in new_products:
            old = old_by_id.get(product.id)
            if old is None:
                continue
            for entry in product.entries:
                old_entry = old.entry(entry.preset)
                if old_entry is None:
                    continue
                before = old.debug_for(old_entry)
                after = product.debug_for(entry)
                saved = saved_all.get(f"{product.id}:{entry.preset}")
                if not isinstance(saved, dict):
                    continue
                fields = (
                    ("interface", before.interface, after.interface),
                    ("transport", before.transport, after.transport),
                    ("target", before.target, after.target),
                    ("speedKHz", before.speed_khz, after.speed_khz),
                )
                for field, old_value, new_value in fields:
                    if old_value != new_value and saved.get(field) == old_value:
                        saved[field] = new_value
                        changed += 1
        if changed:
            self.save_state_quietly()
        return changed

    def _watch_sources(self) -> None:
        """工程文件（preset / team-dev / CMake 变体表 / 链接脚本）变动后自动重扫。"""
        if self._closing:
            return
        try:
            current = source_signature(self.registry)
        except OSError:
            current = None
        if current is not None and self._source_signature is None:
            self._source_signature = current
        elif (current is not None and current != self._source_signature
              and not self.busy and not self._installing and not self._products_loading):
            self._append_log("检测到工程配置变化，自动重新加载产品和构建目标…", "info")
            self._tc_cache.clear()
            self._load_products()
        self.after(2000, self._watch_sources)

    def on_product_select(self, _event=None) -> None:
        selection = self.product_tree.selection()
        if not selection:
            return
        product = next((p for p in self.products if p.id == selection[0]), None)
        if product is None:
            return
        if self.current is not None and self.current is not product:
            self._save_debug_state()
        self.current = product
        self.state["product"] = product.id
        self._populate_entries()
        self.cmake_tab.set_context(self.current, self.selected_entry)

    def _populate_entries(self) -> None:
        self.entries_tree.delete(*self.entries_tree.get_children())
        self.selected_entry = None
        if self.current is None:
            return
        for index, entry in enumerate(self.current.entries):
            elfs = list_elfs(entry.binary_dir)
            elf_text = short_time(elfs[0].mtime) if elfs else "未编译"
            table.insert(self.entries_tree, entry.preset,
                         (entry.variant, entry.profile, entry.preset, elf_text), index)
        notes = list(self.current.warnings)
        if self.current.kind == "presets-only":
            notes.append("该工程没有 team-dev.json，档位与产物按 CMakePresets.json 推断")
        elif self.current.kind == "git-only":
            notes.append("当前分支没有 CMake 配置；切到有 CMake 的分支后会自动出现构建目标")
        self.entry_note.configure(text="；".join(notes))
        wanted = self.state.get("entries", {}).get(self.current.id)
        presets = [entry.preset for entry in self.current.entries]
        if wanted in presets:
            self.entries_tree.selection_set(wanted)
            self.entries_tree.see(wanted)
        elif presets:
            self.entries_tree.selection_set(presets[0])
        self._refresh_elfs()
        self._update_delete_button()

    def on_entry_select(self, _event=None) -> None:
        selection = self.entries_tree.selection()
        if not selection or self.current is None:
            self.selected_entry = None
            return
        entry = self.current.entry(selection[0])
        if entry is None:
            return
        self.selected_entry = entry
        self.state.setdefault("entries", {})[self.current.id] = entry.preset
        self._load_debug_vars()
        self._refresh_elfs()
        self._update_delete_button()
        self.cmake_tab.set_context(self.current, entry)
        self.save_state_quietly()

    # ------------------------------------------------------------ 探针设置

    def _debug_key(self) -> str:
        if self.current is None or self.selected_entry is None:
            return ""
        return f"{self.current.id}:{self.selected_entry.preset}"

    def _load_debug_vars(self) -> None:
        if self.current is None or self.selected_entry is None:
            return
        base = self.current.debug_for(self.selected_entry)
        saved = self.state.get("debug", {}).get(self._debug_key(), {})
        self.interface_var.set(saved.get("interface", base.interface))
        self.transport_var.set(saved.get("transport", base.transport))
        self.target_var.set(saved.get("target", base.target))
        self.speed_var.set(str(saved.get("speedKHz", base.speed_khz)))
        self.verify_var.set(bool(saved.get("verify", True)))
        self.erase_var.set(bool(saved.get("erase", False)))

    def _save_debug_state(self) -> None:
        key = self._debug_key()
        if not key:
            return
        try:
            speed = int(self.speed_var.get())
        except ValueError:
            speed = 1000
        self.state.setdefault("debug", {})[key] = {
            "interface": self.interface_var.get().strip(),
            "transport": self.transport_var.get().strip(),
            "target": self.target_var.get().strip(),
            "speedKHz": speed,
            "verify": bool(self.verify_var.get()),
            "erase": bool(self.erase_var.get()),
        }
        self.save_state_quietly()

    def save_state_quietly(self) -> None:
        try:
            save_state(self.state)
        except OSError:
            pass

    # ------------------------------------------------------------ 产物投递设置

    def _save_packet_state(self) -> None:
        cfg = self.state.setdefault("firmware_packet", {})
        cfg["enabled"] = bool(self.packet_enabled_var.get())
        self.save_state_quietly()

    def _normalize_packet_root_text(self, text: str) -> str:
        """根目录文本：绝对路径尽量转成相对工具目录的路径；默认值存空串。"""
        raw = (text or "").strip()
        if not raw:
            return ""
        folder = Path(raw).expanduser()
        if folder.is_absolute():
            try:
                relative = os.path.relpath(folder, start=app_dir())
            except ValueError:
                relative = None
            if relative is not None:
                folder = Path(relative)
        normalized = str(folder)
        try:
            if firmware_packet.resolve_root(normalized) == firmware_packet.resolve_root(None):
                return ""
        except OSError:
            pass
        return normalized

    def _apply_packet_path_text(self, _event=None, save: bool = True) -> None:
        cfg = self.state.setdefault("firmware_packet", {})
        cfg["root"] = self._normalize_packet_root_text(self.packet_path_var.get())
        self.packet_path_var.set(cfg["root"] or str(firmware_packet.DEFAULT_RELATIVE))
        if save:
            self.save_state_quietly()

    def _set_packet_root(self, folder: Path | str | None) -> None:
        cfg = self.state.setdefault("firmware_packet", {})
        cfg["root"] = self._normalize_packet_root_text(
            str(folder) if folder is not None else "")
        self.packet_path_var.set(cfg["root"] or str(firmware_packet.DEFAULT_RELATIVE))
        self.save_state_quietly()

    def choose_packet_root(self) -> None:
        from tkinter import filedialog
        current = firmware_packet.resolve_root(self.packet_path_var.get())
        initial = current if current.is_dir() else (
            current.parent if current.parent.is_dir() else Path.home())
        folder = filedialog.askdirectory(
            parent=self, title="选择产物投递根目录（S1 / S2 在其下）",
            initialdir=str(initial), mustexist=False)
        if folder:
            self._set_packet_root(folder)

    def reset_packet_root(self) -> None:
        self._set_packet_root(None)

    # ------------------------------------------------------------ 产物

    def _refresh_elfs(self) -> None:
        self.elf_paths = []
        values: list[str] = []
        if self.selected_entry is not None:
            for info in list_elfs(self.selected_entry.binary_dir):
                self.elf_paths.append(info.path)
                values.append(f"{info.name}  ({short_time(info.mtime)}, {human_size(info.size)})")
        self.elf_combo.configure(values=values)
        if values:
            if self.elf_var.get() not in values:
                self.elf_var.set(values[0])
        else:
            self.elf_var.set("")

    def _on_elf_change(self) -> None:
        index = self.elf_combo.current()
        if 0 <= index < len(self.elf_paths):
            self._append_log(f"选中产物 {self.elf_paths[index]}", "info")

    def selected_elf(self) -> Path | None:
        index = self.elf_combo.current()
        if 0 <= index < len(self.elf_paths):
            return self.elf_paths[index]
        return self.elf_paths[0] if self.elf_paths else None

    def _refresh_entry_times(self) -> None:
        if self.current is None:
            return
        for entry in self.current.entries:
            if not self.entries_tree.exists(entry.preset):
                continue
            elfs = list_elfs(entry.binary_dir)
            text = short_time(elfs[0].mtime) if elfs else "未编译"
            self.entries_tree.set(entry.preset, "elf", text)

    # ------------------------------------------------------------ 任务执行

    def _guard(self) -> bool:
        if self.current is None or self.selected_entry is None:
            messagebox.showinfo("还没有选目标", "先在左边选工程，再在中间选构建目标。")
            return False
        if self.busy:
            messagebox.showinfo("忙", "当前还有操作在跑。")
            return False
        return True

    def _ensure_toolchain(self, emit) -> Toolchain | None:
        assert self.current is not None
        cached = self._tc_cache.get(self.current.root)
        if cached is None:
            emit("解析工具链…", "info")
            try:
                cached = resolve(self.current.root)
            except (OSError, ValueError) as error:
                emit(f"工具链解析失败：{error}", "err")
                return None
            self._tc_cache[self.current.root] = cached
        for tool in cached.all_tools():
            emit(f"  {tool.key:<18} {tool.expected:<14} "
                 f"{'OK' if tool.ok else '缺失/不符'}  {tool.path}", "info")
        if not cached.ok():
            emit("工具链不完整：打开「环境」页看详情，或运行安装脚本", "err")
            return None
        return cached

    def _snapshot_options(self) -> dict:
        """在主线程读一次 tk 变量，worker 线程只用这份纯数据。"""
        try:
            speed = int(self.speed_var.get())
        except ValueError:
            speed = 1000
        return {
            "elf": self.selected_elf(),
            "verify": bool(self.verify_var.get()),
            "erase": bool(self.erase_var.get()),
            "interface": self.interface_var.get().strip(),
            "transport": self.transport_var.get().strip(),
            "target": self.target_var.get().strip(),
            "speed_khz": speed,
            "packet_enabled": bool(self.packet_enabled_var.get()),
            "packet_root": str(firmware_packet.resolve_root(self.packet_path_var.get())),
        }

    def _make_ctx(self, tc: Toolchain, snapshot: dict) -> ops.Context:
        assert self.current is not None and self.selected_entry is not None
        base = self.current.debug_for(self.selected_entry)
        debug = DebugConfig(
            interface=snapshot.get("interface") or base.interface,
            transport=snapshot.get("transport") or base.transport,
            target=snapshot.get("target") or base.target,
            speed_khz=int(snapshot.get("speed_khz") or base.speed_khz),
            cfg_path=base.cfg_path,
            note=base.note,
        )
        packet_root = snapshot.get("packet_root")
        return ops.Context(
            tc=tc, product=self.current, entry=self.selected_entry, debug=debug,
            env=tc.env(), elf=snapshot.get("elf"),
            verify=bool(snapshot.get("verify", True)),
            erase=bool(snapshot.get("erase", False)),
            packet_enabled=bool(snapshot.get("packet_enabled", True)),
            packet_root=Path(packet_root) if packet_root else None,
        )

    def start_job(self, kind: str) -> None:
        if not self._guard():
            return

        self.busy = True
        self._job_started = time.monotonic()
        self._artifact_before = (
            ops.artifact_signature(self.selected_entry)
            if kind in ("compile", "compile_flash", "debug_all") else None)
        self._errors = 0
        self._warnings = 0
        self._save_debug_state()
        snapshot = self._snapshot_options()
        self._set_buttons(False)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        titles = {
            "configure": "仅配置", "compile": "编译", "flash": "烧录",
            "debug": "调试（连接现有固件）", "compile_flash": "编译 + 烧录",
            "debug_all": "编译 + 烧录 + 调试", "test": "测试连接",
            "install": "安装工具链",
        }
        self.status_var.set(f"{titles.get(kind, kind)}…")
        self._append_log(f"===== {titles.get(kind, kind)} · "
                         f"{self.current.display_name} / {self.selected_entry.preset} =====", "cmd")
        self._open_log_file(titles.get(kind, kind))
        threading.Thread(target=self._job_worker, args=(kind, snapshot), daemon=True).start()

    def _job_worker(self, kind: str, snapshot: dict) -> None:
        emit = lambda text, tag="out": self.queue.put(("line", text, tag))
        result = 1
        try:
            tc = self._ensure_toolchain(emit)
            if tc is None:
                result = 4
                return
            ctx = self._make_ctx(tc, snapshot)
            if kind == "configure":
                result = ops.configure(ctx, self.runner, emit)
            elif kind == "compile":
                result = ops.compile_only(ctx, self.runner, emit)
            elif kind == "flash":
                result = ops.flash(ctx, self.runner, emit)
            elif kind == "compile_flash":
                result = ops.compile_flash(ctx, self.runner, emit)
            elif kind == "debug":
                result = self._debug_worker(ctx, emit, flash_first=False)
            elif kind == "debug_all":
                result = self._debug_worker(ctx, emit, flash_first=True)
            elif kind == "test":
                result = self._test_connection(ctx, emit)
            else:
                emit(f"未知操作 {kind}", "err")
        except Exception as error:  # noqa: BLE001 - GUI 需要兜住一切
            emit(f"操作异常：{error!r}", "err")
            result = 1
        finally:
            self.queue.put(("job_done", result, kind))

    def _debug_worker(self, ctx: ops.Context, emit, flash_first: bool) -> int:
        if flash_first:
            rc = ops.compile_flash(ctx, self.runner, emit)
            if rc:
                return rc
        name, error = vscode_gen.ensure_debug_config(ctx.product, ctx.entry, cache_dir(),
                                                     self.state)
        if name is None:
            emit(error or "无法生成 VS Code 调试配置", "err")
            return 4
        emit(f"已写入 VS Code 调试配置：{name}", "info")
        try:
            vscode_workspace.sync(ctx.product, self.state, emit, tc=ctx.tc)
        except Exception as error:  # noqa: BLE001
            emit(f"外层工作区同步失败：{error}", "warn")
        if port_open(3333):
            emit("注意：本地 3333 端口已被占用，VS Code 启动 OpenOCD 会失败；先关掉残留的 OpenOCD", "warn")
        if not open_vscode(ctx.product.root):
            emit("没有找到 VS Code 的 code 命令；请手动打开产品目录，选择调试配置「" + name + "」", "warn")
            return 5
        emit(f"已打开 VS Code：{ctx.product.root}", "ok")
        emit(f"在 VS Code 里按 F5（或 Ctrl+Shift+D 选「{name}」）开始源码调试", "info")
        return 0

    def _test_connection(self, ctx: ops.Context, emit) -> int:
        cfg, generated = commands.ensure_openocd_cfg(
            ctx.debug, cache_dir(), f"{ctx.product.id}-{ctx.entry.preset}")
        emit(f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}", "info")
        argv = [str(ctx.tc.openocd.path), "-f", str(cfg), "-c", "init", "-c", "shutdown"]
        emit(commands.display(argv), "cmd")
        rc = self.runner.run_blocking(argv, ctx.workdir, ctx.env,
                                      lambda line: emit(line, "out"))
        if rc == 0:
            emit("探针连接正常", "ok")
        else:
            emit("探针没有连上：检查 USB 线、驱动和接口选择", "err")
        return rc

    # ------------------------------------------------------------ 工具链自动安装

    def _bootstrap_product(self):
        return self.current or (self.products[0] if self.products else None)

    def _maybe_bootstrap_toolchain(self) -> None:
        """启动时自检一次；缺工具链就自动装（后台线程，日志可见）。"""
        if self._bootstrap_done or self._installing:
            return
        self._bootstrap_done = True
        product = self._bootstrap_product()
        if product is None:
            return
        threading.Thread(target=self._bootstrap_worker, args=(product,), daemon=True).start()

    def _bootstrap_worker(self, product) -> None:
        emit = lambda text, tag="out": self.queue.put(("line", text, tag))
        try:
            tc = resolve(product.root)
        except (OSError, ValueError) as error:
            emit(f"工具链检查失败：{error}", "err")
            return
        if tc.ok():
            self.queue.put(("toolchain_ok", tc))
            return
        emit("检测到工具链缺失：" + "；".join(tc.problems), "warn")
        self.queue.put(("bootstrap_install", product))

    def _start_toolchain_install(self, product) -> None:
        if self._installing:
            return
        self._installing = True
        self._install_stop.clear()
        self._install_indeterminate = False
        self.progress.stop()
        self.progress.configure(mode="determinate", maximum=100, value=0)
        self.status_var.set("正在安装工具链… 0%")
        self._append_log("===== 工具链安装（按锁表下载 → SHA256 → 解压 → 验证）=====", "cmd")
        threading.Thread(target=self._toolchain_install_worker, args=(product,),
                         daemon=True).start()

    def _toolchain_install_worker(self, product) -> None:
        emit = lambda text, tag="out": self.queue.put(("line", text, tag))

        def on_progress(percent, text=""):
            self.queue.put(("toolchain_progress", percent, text))
        try:
            rc = toolchain_install.install(product_root=product.root, emit=emit,
                                           stop=self._install_stop, progress=on_progress)
        except Exception as error:  # noqa: BLE001 - 安装失败不能让 GUI 挂掉
            emit(f"安装异常：{error!r}", "err")
            rc = 1
        self.queue.put(("toolchain_done", rc, product))

    def _on_toolchain_done(self, rc: int, product) -> None:
        self._installing = False
        self._install_indeterminate = False
        self.progress.stop()
        self.progress.configure(mode="determinate", value=0)
        if rc == 0:
            self._append_log("工具链安装完成", "ok")
            self.status_var.set("工具链就绪")
            self._tc_cache.clear()
            self.refresh_env()
            self._sync_vscode_settings()
        elif rc == 3:
            self._append_log("工具链安装已取消", "warn")
            self.status_var.set("工具链安装已取消")
        else:
            self._append_log("工具链安装失败，检查网络或离线目录后重试", "err")
            self.status_var.set("工具链安装失败")

    def install_toolchain(self) -> None:
        if self._installing:
            messagebox.showinfo("正在安装", "工具链已经在装了，看日志。")
            return
        product = self._bootstrap_product()
        if product is None:
            messagebox.showinfo("没有产品", "先在 products.json 里登记一个工程。")
            return
        if not messagebox.askyesno(
                "安装 / 修复工具链",
                "将按 toolchain.lock.json 下载并校验 cmake / ninja / gcc / openocd"
                "（约几百 MB，需要联网）。\n\n"
                "离线：先设置环境变量 BOTYARD_TOOLCHAIN_ARCHIVE 指向压缩包目录。继续？"):
            return
        self._start_toolchain_install(product)

    def _ensure_settings_for(self, product) -> bool:
        """打开 VS Code 页/生成前，自动补齐 cortex-debug 工具路径，不用用户手填。"""
        try:
            if not vscode_settings.missing_keys(product):
                return True
            root = Path(product.root)
            tc = self._tc_cache.get(root) or resolve(root)
            if not tc.ok():
                return False
            vscode_settings.ensure(
                product, tc, cache_dir() / "backups" / product.id,
                lambda text, tag="info": self._append_log(text, tag))
            return not vscode_settings.missing_keys(product)
        except (OSError, ValueError, KeyError) as error:
            self._append_log(f"{product.id}: 自动补 .vscode/settings.json 失败：{error}", "warn")
            return False

    def _sync_vscode_settings(self) -> None:
        product = self._bootstrap_product()
        if product is None:
            return
        try:
            tc = self._tc_cache.get(product.root) or resolve(product.root)
        except (OSError, ValueError):
            return
        if not tc.ok():
            return
        total = 0
        for item in self.products:
            try:
                total += vscode_settings.ensure(
                    item, tc, cache_dir() / "backups" / item.id,
                    lambda text, tag="info": self._append_log(text, tag))
            except OSError as error:
                self._append_log(f"{item.id}: 写 .vscode/settings.json 失败：{error}", "warn")
        if total:
            self._append_log(f"VS Code 工具路径已同步（{total} 项）", "ok")

    def current_env(self) -> dict:
        return dict(os.environ)

    def stop_session(self) -> None:
        self._install_stop.set()
        killed = self.runner.cancel()
        if killed or self._installing:
            self._append_log("已中断当前操作", "warn")
        else:
            self._append_log("没有正在运行的操作", "info")

    def _generated_presets(self) -> set[str]:
        if self.current is None:
            return set()
        return vscode_gen.generated_presets(
            self.current, self.state,
            cache_dir() / "backups" / self.current.id)

    def _selected_entries(self) -> list:
        if self.current is None:
            return []
        by_preset = {entry.preset: entry for entry in self.current.entries}
        return [by_preset[preset] for preset in self.entries_tree.selection()
                if preset in by_preset]

    def _update_delete_button(self) -> None:
        entries = self._selected_entries()
        generated = self._generated_presets()
        enabled = bool(entries) and all(entry.preset in generated for entry in entries)
        self.delete_variant_button.state(["!disabled"] if enabled else ["disabled"])

    def delete_generated_variant(self) -> None:
        entries = self._selected_entries()
        generated = self._generated_presets()
        if not entries or any(entry.preset not in generated for entry in entries):
            messagebox.showinfo("不能删除",
                                "只能删除本工具追加的变体（档位列显示「追加」）；"
                                "团队变体不可删除。")
            return
        listing = "\n".join(f"  · {entry.preset}" for entry in entries)
        if not messagebox.askyesno(
                "删除变体",
                f"将删除以下 {len(entries)} 个变体对应的 preset / buildPreset / "
                f"task / launch 配置（含外层工作区里的镜像配置）：\n{listing}\n\n"
                "工程原有配置和其他追加项不动；构建目录不会删除。确认删除？"):
            return
        total = 0
        try:
            for entry in entries:
                total += vscode_gen.remove_preset(
                    self.current, entry.preset, self.state,
                    cache_dir() / "backups" / self.current.id,
                    lambda text, tag="info": self._append_log(text, tag))
        except OSError as error:
            messagebox.showerror("删除失败", str(error))
            return
        # 外层工作区镜像里的同名 launch/task 也要一起移除/重建
        try:
            vscode_workspace.sync(self.current, self.state,
                                  lambda text, tag="info": self._append_log(text, tag))
        except Exception as error:  # noqa: BLE001
            self._append_log(f"外层工作区配置清理失败：{error}", "warn")
        self.save_state_quietly()
        self._append_log(f"已删除 {len(entries)} 个变体（{total} 个条目）", "ok")
        self._load_products()

    def open_shortcut_dialog(self) -> None:
        if self.shortcut_dialog is not None:
            try:
                self.shortcut_dialog.lift()
                self.shortcut_dialog.focus_force()
                return
            except tk.TclError:
                self.shortcut_dialog = None
        self.shortcut_dialog = shortcuts_ui.ShortcutDialog(self)

    def _on_shortcut_key(self, event):
        mapping = self.state.get("shortcuts") or {}
        if not mapping:
            return None
        sequence = shortcuts.sequence_from_event(event)
        if not sequence:
            return None
        action = next((key for key, value in mapping.items() if value == sequence), None)
        if action is None:
            return None
        focus = self.focus_get()
        if focus is not None:
            try:
                if focus.winfo_toplevel() is not self:
                    return None
                widget_class = focus.winfo_class()
            except tk.TclError:
                widget_class = ""
            if widget_class in ("Entry", "TEntry", "Text", "TCombobox", "TSpinbox") \
                    and not sequence.startswith("F"):
                return None
        if action == "stop":
            self.stop_session()
            return "break"
        if self.busy:
            return None
        if action in shortcuts.ACTION_LABELS:
            self.start_job(action)
        return "break"

    def add_project_dialog(self) -> None:
        initial = self.registry.base_dir.parent
        exclude = set(self._record_paths(list(self.registry.records())).keys())
        dialog = dir_chooser.MultiDirectoryDialog(self, initial, exclude=exclude)
        self.wait_window(dialog)
        if dialog.result:
            self.add_product_directories(dialog.result)

    def _record_paths(self, records: list[dict]) -> dict[Path, dict]:
        known: dict[Path, dict] = {}
        for record in records:
            try:
                known[(self.registry.base_dir / record.get("path", "")).resolve()] = record
            except OSError:
                continue
        return known

    def add_product_directories(self, folders: list[Path]) -> int:
        records = list(self.registry.records())
        known = self._record_paths(records)
        ids = {record.get("id") for record in records}
        added: list[tuple[str, str, Path]] = []
        skipped: list[tuple[Path, str]] = []
        for raw in folders:
            folder = Path(raw).resolve()
            if not folder.is_dir():
                skipped.append((folder, "目录不存在"))
                continue
            if folder in known:
                skipped.append((folder, "已登记"))
                continue
            base = folder.name
            product_id = base
            counter = 2
            while product_id in ids:
                product_id = f"{base}-{counter}"
                counter += 1
            if (folder / "team-dev.json").is_file():
                kind = "team-dev"
            elif (folder / "CMakePresets.json").is_file():
                kind = "presets-only"
            else:
                kind = "git-only"
            records.append({"id": product_id, "displayName": product_id,
                            "path": self.registry.relative_path(folder),
                            "kind": kind,
                            "note": "" if kind != "git-only" else "当前没有 CMake 配置"})
            known[folder] = records[-1]
            ids.add(product_id)
            added.append((product_id, kind, folder))
        if added:
            try:
                self.registry.save(records)
            except OSError as error:
                messagebox.showerror("添加工程", f"写 products.json 失败：{error}")
                return 0
            names = "、".join(pid for pid, _kind, _folder in added)
            git_only = [pid for pid, kind, _folder in added if kind == "git-only"]
            note = (f"（{len(git_only)} 个没有 CMake 配置，切到有 CMake 的分支后即可构建）"
                    if git_only else "")
            self._append_log(f"已添加 {len(added)} 个工程：{names}{note}", "ok")
            self.state["product"] = added[0][0]
            self._load_products()
        if skipped:
            text = "、".join(f"{folder.name}（{reason}）" for folder, reason in skipped)
            self._append_log(f"已跳过：{text}", "warn")
        if not added and skipped:
            messagebox.showinfo("添加工程", "没有新增工程：\n" + "\n".join(
                f"{folder}（{reason}）" for folder, reason in skipped))
        elif added and skipped:
            messagebox.showinfo("添加工程", f"已添加 {len(added)} 个，跳过 {len(skipped)} 个。")
        return len(added)

    def add_product_directory(self, folder: Path) -> bool:
        folder = Path(folder).resolve()
        records = list(self.registry.records())
        if folder in self._record_paths(records):
            messagebox.showinfo("添加工程", "这个目录已经登记过了。")
            return True
        return self.add_product_directories([folder]) > 0

    def _on_product_menu(self, event) -> None:
        row = self.product_tree.identify_row(event.y)
        if not row:
            return
        self.product_tree.selection_set(row)
        product = next((item for item in self.products if item.id == row), None)
        if product is None:
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="切换分支…", command=lambda: self.open_git_dialog("branch", product))
        menu.add_command(label="获取（fetch）", command=lambda: self.git_fetch(product))
        menu.add_command(label="拉取…", command=lambda: self.open_git_dialog("pull", product))
        menu.add_command(label="提交…", command=lambda: self.open_git_dialog("commit", product))
        menu.add_command(label="查看历史…", command=lambda: self.open_git_dialog("history", product))
        menu.add_command(label="工作树管理…", command=lambda: self.open_git_dialog("worktree", product))
        menu.add_separator()
        menu.add_command(label="添加工程…", command=self.add_project_dialog)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def open_worktree_for_current(self) -> None:
        if self.current is None:
            messagebox.showinfo("工作树", "先选一个产品。")
            return
        self.open_git_dialog("worktree", self.current)

    def open_git_dialog(self, kind: str, product) -> None:
        root = Path(product.root)
        if not gitops.is_repo(root):
            messagebox.showerror("git", f"{product.display_name} 不是有效的 git 仓库"
                                        "（如果是工作树，链接可能已损坏）。")
            return
        if kind == "branch":
            git_ui.BranchDialog(self, product)
        elif kind == "pull":
            git_ui.PullDialog(self, product)
        elif kind == "commit":
            git_ui.CommitDialog(self, product)
        elif kind == "history":
            git_ui.HistoryWindow(self, product)
        elif kind == "worktree":
            git_ui.WorktreeDialog(self, product)

    def git_fetch(self, product) -> None:
        root = Path(product.root)
        if not gitops.is_repo(root):
            messagebox.showerror("git", f"{product.display_name} 不是有效的 git 仓库"
                                        "（如果是工作树，链接可能已损坏）。")
            return
        self._append_log(f"{product.id}: 正在获取远端…", "info")
        self._start_git_task(f"获取 {product.id}", lambda: gitops.fetch(root),
                             self._fetch_done)

    def _fetch_done(self, rc: int, error: str) -> None:
        if rc != 0:
            messagebox.showerror("获取失败", error or "git fetch 失败")

    def _start_git_task(self, title: str, action, callback=None) -> None:
        def worker() -> None:
            try:
                rc, out, err = action()
                text = "\n".join(part for part in (out, err) if part)
                for line in text.splitlines():
                    self.queue.put(("line", line, "out" if rc == 0 else "err"))
                self.queue.put(("git_done", rc, title, callback,
                                "" if rc == 0 else (err or out)))
            except Exception as error:  # noqa: BLE001
                self.queue.put(("git_done", 1, title, callback, str(error)))
        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------ 同步 botyard-skills

    def _skills_roots(self) -> list[Path]:
        roots = [app_dir(), self.registry.base_dir, Path(self.registry.base_dir).parent]
        for product in getattr(self, "products", []) or []:
            parent = Path(product.root).parent
            if parent not in roots:
                roots.append(parent)
        return roots

    def _maybe_auto_skills(self) -> None:
        if self._skills_checked:
            return
        self._skills_checked = True
        self.after(1000, lambda: self._start_skills_sync(auto=True))

    def _maybe_sync_workspace(self) -> None:
        """启动后把之前生成过的 VS Code 配置同步到外层工作区（只做一次）。"""
        if self._workspace_synced:
            return
        self._workspace_synced = True
        try:
            synced = vscode_workspace.sync_all(
                self.products, self.state,
                lambda text, tag="out": self._append_log(text, tag))
        except Exception as error:  # noqa: BLE001
            self._append_log(f"外层工作区同步失败：{error}", "warn")
            return
        if synced:
            self.save_state_quietly()

    def sync_skills(self) -> None:
        if self._skills_running:
            messagebox.showinfo("同步 botyard-skills", "正在同步，看日志。")
            return
        root = skills_sync.find_repo(self._skills_roots(), self.state.get("skills_root"))
        if root is None:
            from tkinter import filedialog
            folder = filedialog.askdirectory(parent=self, title="选择 botyard-skills 仓库目录",
                                             mustexist=True)
            if not folder:
                return
            if not skills_sync.is_skills_repo(Path(folder)):
                messagebox.showerror(
                    "同步 botyard-skills",
                    "这个目录不是 botyard-skills（缺少 "
                    "skills/active/keil-to-cmake/scripts/sync-project.py）。")
                return
            root = Path(folder).resolve()
            self.state["skills_root"] = str(root)
            self.save_state_quietly()
        self._start_skills_sync(auto=False, root=root)

    def _start_skills_sync(self, auto: bool = False, root: Path | None = None) -> None:
        if self._skills_running:
            if not auto:
                messagebox.showinfo("同步 botyard-skills", "正在同步，看日志。")
            return
        self._skills_running = True
        threading.Thread(target=self._skills_worker, args=(auto, root), daemon=True).start()

    def _skills_worker(self, auto: bool, root: Path | None) -> None:
        emit = lambda text, tag="out": self.queue.put(("line", text, tag))
        try:
            emit("===== 检查 botyard-skills =====", "cmd")
            if root is None:
                root = skills_sync.find_repo(self._skills_roots(),
                                             self.state.get("skills_root"))
                if root is None:
                    old = skills_sync.find_old_dir(self._skills_roots())
                    hint = f"（检测到旧目录 {old}，请改用 botyard-skills）" if old else ""
                    emit(f"未找到 botyard-skills 仓库{hint}；可手动同步时选择目录",
                         "info" if auto else "err")
                    self.queue.put(("skills_done", None, auto))
                    return
            emit(f"找到 botyard-skills：{root}", "info")
            if auto:
                if skills_sync.repo_dirty(root):
                    emit("botyard-skills 有未提交修改，跳过自动同步", "info")
                    self.queue.put(("skills_done", None, auto))
                    return
                try:
                    code, out, err = gitops.run(root, "fetch", "--all", "--prune", timeout=60)
                except gitops.GitError as error:
                    code, out, err = 1, "", str(error)
                if code != 0:
                    emit(f"检查更新失败（网络？）：{err or out}", "info")
                    behind = 0
                else:
                    behind = skills_sync.behind_count(root)
                lock_changed = skills_sync.lock_differs(root)
                if behind <= 0 and not lock_changed:
                    emit("botyard-skills 已是最新，跳过自动同步", "info")
                    self.queue.put(("skills_done", None, auto))
                    return
                locks = "，锁表有变化" if lock_changed else ""
                emit(f"发现 botyard-skills 更新（{behind} 个提交{locks}），自动同步…", "info")
            summary = skills_sync.sync(root, self.products, emit, do_pull=True)
            self.queue.put(("skills_done", summary, auto))
        except Exception as error:  # noqa: BLE001
            emit(f"同步 botyard-skills 异常：{error!r}", "err")
            self.queue.put(("skills_done", None, auto))

    def open_merge_dialog(self) -> None:
        if self.current is None or self.selected_entry is None:
            messagebox.showinfo("合并", "先选产品和构建目标")
            return
        if self.selected_entry.is_all or not self.selected_entry.flashable:
            messagebox.showinfo("合并", "「all」是汇总目标，不能合并烧录；请选具体变体")
            return
        if merge.is_boot_product(self.current):
            messagebox.showinfo(
                "合并",
                "当前选的是 BootLoader 工程。合并烧录要从 App 产品发起：\n"
                "请先在左侧选 App 产品（如 botyard-hand-daq-finger），选好对应变体，"
                "再点「合并烧录…」。Boot 变体会按 App 变体名自动配对。")
            return
        if self.merge_dialog is not None:
            try:
                self.merge_dialog.lift()
                self.merge_dialog.focus_force()
                return
            except tk.TclError:
                self.merge_dialog = None
        self.merge_dialog = merge_ui.MergeDialog(self, self.current, self.selected_entry)

    def open_artifact_manager(self) -> None:
        if self.artifact_manager is not None:
            try:
                self.artifact_manager.lift()
                self.artifact_manager.focus_force()
                return
            except tk.TclError:
                self.artifact_manager = None
        self.artifact_manager = artifacts_ui.ArtifactManager(self)

    def do_clean(self) -> None:
        if not self._guard():
            return
        assert self.current is not None and self.selected_entry is not None
        folder = self.selected_entry.binary_dir
        if not messagebox.askyesno("清理", f"删除整个构建目录？\n{folder}"):
            return
        self.busy = True
        self._set_buttons(False)
        self._append_log(f"===== 清理 {self.selected_entry.preset} =====", "cmd")
        try:
            rc = ops.clean(self._make_ctx_dummy(), self.runner,
                           lambda text, tag="out": self._append_log(text, tag))
        finally:
            self.busy = False
            self._set_buttons(True)
        self._refresh_entry_times()
        self._refresh_elfs()
        if rc == 0:
            self.status_var.set("清理完成")

    def _make_ctx_dummy(self) -> ops.Context:
        assert self.current is not None and self.selected_entry is not None
        broken_tc = self._tc_cache.get(self.current.root)
        if broken_tc is None:
            broken_tc = resolve(self.current.root, verify=False)
        return ops.Context(tc=broken_tc, product=self.current, entry=self.selected_entry,
                           debug=self.current.debug_for(self.selected_entry),
                           env=self.current_env())

    def _set_buttons(self, enabled: bool) -> None:
        for button in self.action_buttons:
            try:
                button.state(["!disabled"] if enabled else ["disabled"])
            except tk.TclError:
                pass

    # ------------------------------------------------------------ 环境页

    def refresh_env(self) -> None:
        product = self.current or (self.products[0] if self.products else None)
        if product is None:
            return
        def work() -> None:
            try:
                tc = resolve(product.root)
            except (OSError, ValueError) as error:
                self.queue.put(("env_error", str(error)))
                return
            self.queue.put(("env", tc))
        threading.Thread(target=work, daemon=True).start()

    def _apply_env(self, tc: Toolchain) -> None:
        self._tc_cache[tc.root] = tc
        self.env_tree.delete(*self.env_tree.get_children())
        for tool in tc.all_tools():
            self.env_tree.insert("", "end", values=(
                tool.key, tool.expected, tool.actual or "—", str(tool.path),
                "OK" if tool.ok else "缺失"), tags=("good" if tool.ok else "bad",))
        if tc.problems:
            self.env_hint.configure(
                text="缺失项：" + "；".join(tc.problems) +
                     "\n工具链缺失时会自动下载安装（约几百 MB）；离线可设 "
                     "BOTYARD_TOOLCHAIN_ARCHIVE 指向压缩包目录。")
        else:
            self.env_hint.configure(text=f"工具链就绪：{tc.root}")

    # ------------------------------------------------------------ 日志

    def _append_log(self, text: str, tag: str = "out") -> None:
        self.log.configure(state="normal")
        diag = DIAG.match(text)
        lowered = text.lower()
        if diag is None:
            if "error:" in lowered or " error " in lowered or "fatal" in lowered:
                tag = "err"
            elif "warning:" in lowered:
                tag = "warn"
            self.log.insert("end", text + "\n", (KIND_TAGS.get(tag, "out"),))
        else:
            line_tag = f"diag_{self._diag_seq}"
            self._diag_seq += 1
            self.log.insert("end", text + "\n", (KIND_TAGS.get(tag, "out"), "diag"))
            self.log.tag_add(line_tag, "end - 2 lines", "end - 1 chars")
            self.log.tag_configure(line_tag, underline=True)
            self.log.tag_bind(line_tag, "<Button-1>",
                              lambda _e, path=diag.group("path"), line=diag.group("line"):
                              open_editor(Path(path), int(line)))
        if "error:" in lowered or " error " in lowered or text.startswith("[失败]"):
            self._errors += 1
        if "warning:" in lowered:
            self._warnings += 1
        if self.autoscroll.get():
            self.log.see("end")
        self.log.configure(state="disabled")
        self.counter_var.set(f"错误 {self._errors} · 警告 {self._warnings}")
        if self._log_handle:
            try:
                self._log_handle.write(text + "\n")
                self._log_handle.flush()
            except OSError:
                pass

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._errors = 0
        self._warnings = 0
        self.counter_var.set("")

    def copy_command(self) -> None:
        if not self._last_command:
            self._append_log("还没有执行过命令", "info")
            return
        self.clipboard_clear()
        self.clipboard_append(self._last_command)
        self._append_log("已复制命令到剪贴板", "info")

    def copy_log(self) -> None:
        text = self.log.get("1.0", "end-1c")
        if not text.strip():
            self._append_log("日志是空的", "info")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._append_log(f"已复制全部日志（{len(text.splitlines())} 行）到剪贴板", "info")

    def open_log_dir(self) -> None:
        folder = log_dir()
        try:
            os.startfile(folder)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            self._append_log(f"日志目录：{folder}", "info")

    def _open_log_file(self, title: str) -> None:
        if self._log_handle:
            try:
                self._log_handle.close()
            except OSError:
                pass
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = re.sub(r"[^\w\-]+", "_", title)
        try:
            self._log_handle = open(log_dir() / f"{stamp}-{safe}.log", "a", encoding="utf-8")
        except OSError:
            self._log_handle = None

    # ------------------------------------------------------------ 队列泵

    def _poll(self) -> None:
        if self._closing:
            return
        while True:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "line":
                _, text, tag = item
                if tag == "cmd":
                    self._last_command = text
                self._append_log(text, tag)
            elif kind == "products":
                self._apply_products(*item[1:])
            elif kind == "products_failed":
                self._products_loading = False
            elif kind == "env":
                self._apply_env(item[1])
            elif kind == "env_error":
                self.env_hint.configure(text=f"工具链解析失败：{item[1]}")
            elif kind == "toolchain_progress":
                percent, text = item[1], (item[2] if len(item) > 2 else "")
                if percent is None:
                    if not self._install_indeterminate:
                        self._install_indeterminate = True
                        self.progress.configure(mode="indeterminate")
                        self.progress.start(12)
                    self.status_var.set("正在安装工具链… " + (text or "下载中"))
                else:
                    if self._install_indeterminate:
                        self._install_indeterminate = False
                        self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=100, value=percent)
                    suffix = f" · {text}" if text else ""
                    self.status_var.set(f"正在安装工具链… {percent}%{suffix}")
            elif kind == "toolchain_ok":
                self._apply_env(item[1])
            elif kind == "bootstrap_install":
                self._start_toolchain_install(item[1])
            elif kind == "toolchain_done":
                self._on_toolchain_done(item[1], item[2])
            elif kind == "cmake_cache_done":
                self.cmake_tab.on_cache_done(item[1], item[2])
            elif kind == "session":
                _, proc, cfg, preset = item
                self.session_proc = proc
                self.session_running = True
                self.session_var.set(f"调试会话：OpenOCD 运行中（{preset}，:3333）")
            elif kind == "git_done":
                rc, title, callback = item[1], item[2], item[3]
                error = item[4] if len(item) > 4 else ""
                self._append_log(f"{title}：{'完成' if rc == 0 else '失败'}",
                                 "ok" if rc == 0 else "err")
                if callback is not None:
                    try:
                        callback(rc, error)
                    except Exception:  # noqa: BLE001
                        pass
                if rc == 0:
                    self._load_products()
            elif kind == "skills_done":
                summary, _auto = item[1], item[2]
                self._skills_running = False
                if summary is None:
                    self._append_log("botyard-skills 同步：没有执行", "info")
                else:
                    total = len(summary["products"])
                    ok = sum(1 for _pid, good in summary["products"] if good)
                    tag = "ok" if not summary["errors"] else "warn"
                    self._append_log(
                        f"botyard-skills 同步完成：产品 {ok}/{total}；"
                        f"锁表{'已更新' if summary['lock_changed'] else '未变'}；"
                        f"skills 安装{'完成' if summary['installed'] else '未完成'}", tag)
                    self.state["skills_last"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    self.save_state_quietly()
                    self._tc_cache.clear()
                    self._bootstrap_done = False
                    self._maybe_bootstrap_toolchain()
                    if summary["products"]:
                        self._load_products()
                    self.refresh_env()
            elif kind == "merge_flash_done":
                if self.merge_dialog is not None:
                    self.merge_dialog.on_flash_done(item[1], item[2], item[3])
            elif kind == "job_done":
                self._on_job_done(item[1], item[2])
        self.after(100, self._poll)

    def _on_job_done(self, rc: int, kind: str) -> None:
        self.busy = False
        self.progress.stop()
        self.progress.configure(mode="determinate", value=0)
        self._set_buttons(True)
        elapsed = time.monotonic() - self._job_started
        unchanged = (rc == 0 and self._artifact_before is not None
                     and self.selected_entry is not None
                     and ops.artifact_signature(self.selected_entry) == self._artifact_before)
        if rc == 0:
            self.status_var.set(f"完成 · {elapsed:.1f}s" +
                                (" · 已是最新（未重新链接）" if unchanged else ""))
            self._append_log(f"===== 完成（{elapsed:.1f}s）=====", "ok")
        else:
            self.status_var.set(f"失败（返回码 {rc}）· {elapsed:.1f}s")
            self._append_log(f"===== 失败（返回码 {rc}，{elapsed:.1f}s）=====", "err")
        self._refresh_entry_times()
        self._refresh_elfs()
        if unchanged:
            elfs = list_elfs(self.selected_entry.binary_dir) if self.selected_entry else []
            stamp = f"，仍是 {short_time(elfs[0].mtime)} 的那份" if elfs else ""
            self._append_log(
                "没有重新链接：源码和 Git 状态都没有变化，现有产物已是最新" + stamp +
                "。改了源码再编译、或先「清理构建目录」再编译，才会生成新的产物时间。", "info")
        self._artifact_before = None
        if self.artifact_manager is not None:
            try:
                if self.artifact_manager.winfo_exists():
                    self.artifact_manager.refresh()
            except tk.TclError:
                self.artifact_manager = None
        self.save_state_quietly()
        if kind in ("compile", "configure", "compile_flash", "debug_all"):
            self.refresh_env()
        if self._log_handle:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    # ------------------------------------------------------------ 关闭

    def on_close(self) -> None:
        self._closing = True
        try:
            self.state["geometry"] = self.geometry()
            if self._debug_key():
                self._save_debug_state()
            self._apply_packet_path_text(save=False)
            save_state(self.state)
        except OSError:
            pass
        self.runner.cancel()
        if self.session_proc is not None and self.session_proc.poll() is None:
            kill_tree(self.session_proc)
        if self._log_handle:
            try:
                self._log_handle.close()
            except OSError:
                pass
        self.destroy()


class ProductManager(tk.Toplevel):
    """products.json 的图形化编辑：增 / 改 / 删 / 打开文件。"""

    def __init__(self, app: "App"):
        super().__init__(app)
        self.app = app
        self.registry = app.registry
        self.title("管理产品（products.json）")
        self.geometry("900x460")
        self.minsize(760, 380)
        self.transient(app)
        self._pending: list[Path] = []
        self._build()
        self._refresh()

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(outer, show="headings", selectmode="browse", height=12)
        manager_columns = table.with_separators([
            ("id", "产品 id", 200, "w"), ("kind", "类型", 100, "w"),
            ("path", "路径", 300, "w"), ("note", "说明", 200, "w"),
        ])
        table.setup(self.tree, manager_columns)
        table.enable_resize(self.tree, manager_columns)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.edit())

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="添加未登记工程…", command=self.add_discovered).pack(side="left")
        ttk.Button(buttons, text="扫描目录…", command=self.scan_folder).pack(side="left", padx=6)
        ttk.Button(buttons, text="编辑…", command=self.edit).pack(side="left", padx=6)
        ttk.Button(buttons, text="删除", command=self.delete).pack(side="left")
        ttk.Button(buttons, text="打开 products.json", command=self.open_file).pack(
            side="left", padx=6)
        ttk.Button(buttons, text="关闭", command=self.destroy).pack(side="right")

        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))

    def _refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for index, record in enumerate(self.registry.records()):
            table.insert(self.tree, record.get("id", ""),
                         (record.get("id", ""), record.get("kind", "team-dev"),
                          record.get("path", ""), record.get("note", "")), index)
        known = {str((self.registry.base_dir / rec.get("path", "")).resolve())
                 for rec in self.registry.records()}
        self._pending = [root for root in self.registry.discover_unregistered()
                         if str(root.resolve()) not in known]
        self.status.configure(
            text=f"{len(self.registry.records())} 个产品；发现 {len(self._pending)} 个未登记工程")

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo("先选一个产品", "在列表里选一行。", parent=self)
            return None
        return next((rec for rec in self.registry.records()
                     if rec.get("id") == selection[0]), None)

    def _save(self, records: list[dict]) -> None:
        try:
            self.registry.save(records)
        except OSError as error:
            messagebox.showerror("保存失败", str(error), parent=self)
            return
        self._refresh()
        self.app._load_products()

    def scan_folder(self) -> None:
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=self, title="选择要扫描工程的目录",
                                         mustexist=True)
        if not folder:
            return
        found = discover_in(Path(folder), max_depth=8, limit=5000)
        known = {str((self.registry.base_dir / rec.get("path", "")).resolve())
                 for rec in self.registry.records()}
        added = 0
        for path in found:
            if str(path) in known:
                continue
            if path not in self._pending:
                self._pending.append(path)
                added += 1
        self.status.configure(
            text=f"扫描到 {len(found)} 个工程，新增 {added} 个待登记；"
                 "点「添加未登记工程…」挑要加进来的")

    def add_discovered(self) -> None:
        self._refresh()
        if not self._pending:
            messagebox.showinfo("没有可添加的工程",
                                "workspace 里没有发现新的 CMake 工程。", parent=self)
            return
        dialog = _RootChooser(self, self._pending)
        self.wait_window(dialog)
        if not dialog.result:
            return
        records = self.registry.records()
        existing = {rec.get("id") for rec in records}
        for root in dialog.result:
            record = self.registry.infer_record(root)
            base = record["id"]
            suffix = 2
            while record["id"] in existing:
                record["id"] = f"{base}-{suffix}"
                suffix += 1
            existing.add(record["id"])
            records.append(record)
        self._save(records)

    def edit(self) -> None:
        record = self._selected()
        if record is None:
            return
        dialog = _RecordEditor(self, self.registry, record)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        self._save([dialog.result if rec is record else rec
                    for rec in self.registry.records()])

    def delete(self) -> None:
        record = self._selected()
        if record is None:
            return
        if not messagebox.askyesno(
                "删除产品",
                f"从 products.json 移除 {record.get('id')}？\n（不会删除工程目录）", parent=self):
            return
        self._save([rec for rec in self.registry.records() if rec is not record])

    def open_file(self) -> None:
        open_editor(self.registry.path)


class _RootChooser(tk.Toplevel):
    def __init__(self, parent, roots: list[Path]):
        super().__init__(parent)
        self.title("选择要添加的工程")
        self.geometry("720x320")
        self.transient(parent)
        self.grab_set()
        self.result: list[Path] = []
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Ctrl/Shift 多选；添加后仍可在列表里改 id / 路径 / 说明。").pack(
            anchor="w")
        self.listbox = tk.Listbox(frame, selectmode="extended", font=("Consolas", 9))
        self.listbox.pack(fill="both", expand=True, pady=6)
        for root in roots:
            self.listbox.insert("end", str(root))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="添加选中", command=self._ok).pack(side="left")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")

    def _ok(self) -> None:
        self.result = [Path(self.listbox.get(index)) for index in self.listbox.curselection()]
        self.destroy()


class _RecordEditor(tk.Toplevel):
    def __init__(self, parent, registry, record: dict):
        super().__init__(parent)
        self.title(f"编辑 {record.get('id')}")
        self.geometry("560x330")
        self.transient(parent)
        self.grab_set()
        self.registry = registry
        self.original = record
        self.original_id = record.get("id")
        self.records = registry.records()
        self.result: dict | None = None

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        self.id_var = tk.StringVar(value=record.get("id", ""))
        self.name_var = tk.StringVar(value=record.get("displayName", ""))
        self.path_var = tk.StringVar(value=record.get("path", ""))
        self.kind_var = tk.StringVar(value=record.get("kind", "team-dev"))
        self.note_var = tk.StringVar(value=record.get("note", ""))
        self.opt_var = tk.StringVar(value=record.get("optimizationVariable", ""))

        rows = (("id", self.id_var, None),
                ("显示名", self.name_var, None),
                ("路径", self.path_var, None),
                ("类型", self.kind_var, ("team-dev", "presets-only")),
                ("说明", self.note_var, None),
                ("优化变量", self.opt_var, None))
        for index, (label, var, values) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=index, column=0, sticky="w", pady=4)
            if values:
                widget = ttk.Combobox(frame, textvariable=var, values=values,
                                      state="readonly", width=46)
            else:
                widget = ttk.Entry(frame, textvariable=var, width=48)
            widget.grid(row=index, column=1, sticky="ew", pady=4)
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="路径可写相对本文件（如 ../my-board）或绝对路径；优化变量留空则自动推断。",
                  foreground="#555", wraplength=500).grid(row=len(rows), column=0,
                                                          columnspan=2, sticky="w", pady=(6, 0))
        buttons = ttk.Frame(frame)
        buttons.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="保存", command=self._save).pack(side="left")
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="right")

    def _save(self) -> None:
        new_id = self.id_var.get().strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", new_id):
            messagebox.showerror("id 不合法", "只能用字母、数字、下划线、点和连字符。", parent=self)
            return
        if new_id != self.original_id and any(rec.get("id") == new_id for rec in self.records):
            messagebox.showerror("id 重复", f"{new_id} 已经登记过了。", parent=self)
            return
        raw_path = self.path_var.get().strip()
        if not raw_path:
            messagebox.showerror("路径为空", "填工程目录（相对或绝对）。", parent=self)
            return
        path = Path(raw_path)
        resolved = path if path.is_absolute() else (self.registry.base_dir / path)
        if not resolved.resolve().is_dir():
            messagebox.showerror("路径不存在", f"{resolved} 不是目录。", parent=self)
            return
        result = dict(self.original)
        result.update({
            "id": new_id,
            "displayName": self.name_var.get().strip() or new_id,
            "path": path.as_posix() if path.is_absolute() else raw_path.replace("\\", "/"),
            "kind": self.kind_var.get(),
            "note": self.note_var.get().strip(),
        })
        option = self.opt_var.get().strip()
        if option:
            result["optimizationVariable"] = option
        else:
            result.pop("optimizationVariable", None)
        self.result = result
        self.destroy()









