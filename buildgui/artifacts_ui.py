"""产物管理窗口：目录树 + bin/hex 列表 + 复制/剪切/拖动/预览。"""
from __future__ import annotations

import os
import subprocess
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from . import artifacts
from .widgets import Check

try:
    from tkinterdnd2 import COPY, DND_FILES, MOVE
except Exception:  # pragma: no cover - 没有拖放库时仍可用按钮
    COPY, DND_FILES, MOVE = "copy", "DND_Files", "move"


def _alt_down() -> bool:
    """真实 Alt 键状态（Windows）；用来区分框选与拖出。"""
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x12) & 0x8000)
    except Exception:
        return False


class ArtifactManager(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.products = app.products
        self.registry = app.registry
        self.title("管理产物（bin / hex）")
        self.geometry("1080x680")
        self.minsize(900, 560)
        self._scope = "auto"
        self._browse_root: Path | None = None
        self._items: list[artifacts.Artifact] = []
        self._node_dirs: dict[str, Path] = {}
        self._node_recursive: dict[str, bool] = {}
        self._current_dir: Path | None = None
        self._clip: tuple[str, list[Path]] | None = None
        self._resizing: tuple[str, int, int] | None = None
        self._selected_paths: set[Path] = set()
        self._anchor: str | None = None
        self._drag_pending: dict | None = None
        self._band_active = False
        self._band_origin: tuple[int, int] | None = None
        self._band_window: tk.Toplevel | None = None
        self._sort = "mtime"
        self._sort_reverse = True
        self._build()
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _close(self) -> None:
        self.app.artifact_manager = None
        self.destroy()

    # ------------------------------------------------------------ 布局

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        top = ttk.Frame(outer)
        top.pack(fill="x")
        ttk.Label(top, text="范围").pack(side="left")
        self.scope_var = tk.StringVar(value="扫描范围（自动）")
        self.scope_box = ttk.Combobox(
            top, textvariable=self.scope_var, state="readonly", width=20,
            values=("扫描范围（自动）", "当前产品", "全部产品", "浏览目录…"))
        self.scope_box.pack(side="left", padx=6)
        self.scope_box.bind("<<ComboboxSelected>>", lambda _e: self._on_scope())
        ttk.Button(top, text="刷新", width=6, command=self.refresh).pack(side="left", padx=4)
        ttk.Label(top, text="类型").pack(side="left", padx=(8, 0))
        self.kind_var = tk.StringVar(value="bin")
        kind_box = ttk.Combobox(top, textvariable=self.kind_var, state="readonly", width=6,
                                values=("bin", "hex", "全部"))
        kind_box.pack(side="left", padx=4)
        kind_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.include_metadata = tk.BooleanVar(value=False)
        Check(top, text="显示 metadata", variable=self.include_metadata,
              command=self.refresh).pack(side="left", padx=(10, 0))
        self.all_dirs = tk.BooleanVar(value=False)
        Check(top, text="包含非 bin 目录", variable=self.all_dirs,
              command=self.refresh).pack(side="left", padx=(10, 0))
        self.checkbox_mode = tk.BooleanVar(value=False)
        Check(top, text="复选框", variable=self.checkbox_mode,
              command=self._on_checkbox_mode).pack(side="left", padx=(10, 0))
        self.count_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.count_var, foreground="#555").pack(side="right")
        self.chosen_var = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.chosen_var, foreground="#1d4ed8").pack(
            side="right", padx=8)

        paned = ttk.Panedwindow(outer, orient="horizontal")
        paned.pack(fill="both", expand=True, pady=(8, 0))

        left = ttk.LabelFrame(paned, text="目录", padding=4)
        paned.add(left, weight=1)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        yscroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=yscroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._on_tree_select())

        right = ttk.Frame(paned)
        paned.add(right, weight=3)
        self._columns = (
            ("check", "选", 30, "center"),
            ("name", "名称", 230, "w"),
            ("sep1", "│", 20, "center"),
            ("size", "大小", 80, "w"),
            ("sep2", "│", 20, "center"),
            ("mtime", "修改时间", 140, "w"),
            ("sep3", "│", 20, "center"),
            ("variant", "变体", 170, "w"),
            ("sep4", "│", 20, "center"),
            ("profile", "档位", 80, "w"),
        )
        self.list = ttk.Treeview(right, columns=[item[0] for item in self._columns],
                                 show="headings", selectmode="none")
        self.list.tag_configure("alt", background="#f3f6fb")
        self.list.tag_configure("picked", background="#cfe0ff")
        for key, text, width, anchor in self._columns:
            if key.startswith("sep"):
                self.list.heading(key, text="│")
                self.list.column(key, width=width, anchor="center", stretch=False)
                continue
            if key == "check":
                self.list.heading(key, text=text, anchor=anchor)
                self.list.column(key, width=width, anchor=anchor, stretch=False)
                continue
            self.list.heading(key, text=text, anchor=anchor,
                              command=lambda k=key: self._sort_by(k))
            self.list.column(key, width=width, anchor=anchor,
                             stretch=(key == "profile"))
        list_y = ttk.Scrollbar(right, orient="vertical", command=self.list.yview)
        list_x = ttk.Scrollbar(right, orient="horizontal", command=self.list.xview)
        self.list.configure(yscrollcommand=list_y.set, xscrollcommand=list_x.set)
        self.list.grid(row=0, column=0, sticky="nsew")
        list_y.grid(row=0, column=1, sticky="ns")
        list_x.grid(row=1, column=0, sticky="ew")
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        self.list.bind("<Double-1>", lambda _e: self._open())
        self.list.bind("<ButtonPress-1>", self._on_list_press)
        self.list.bind("<B1-Motion>", self._on_list_motion)
        self.list.bind("<Motion>", self._on_list_hover)
        self.list.bind("<Leave>", self._on_list_leave)
        self.list.bind("<ButtonRelease-1>", self._on_list_release)
        self.list.bind("<<TreeviewSelect>>", lambda _e: self._update_buttons())
        self.list.bind("<Control-c>", lambda _e: self._copy())
        self.list.bind("<Control-x>", lambda _e: self._cut())
        self.list.bind("<Control-v>", lambda _e: self._paste())
        self.list.bind("<Delete>", lambda _e: self._delete())
        self.list.bind("<F2>", lambda _e: self._rename())
        self.list.bind("<Control-a>", lambda _e: self._select_all_current())
        self.list.bind("<Escape>", lambda _e: self._clear_selection())

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(8, 0))
        row1 = ttk.Frame(buttons)
        row1.pack(fill="x")
        for text, command in (("查看", self._preview), ("打开", self._open),
                              ("打开所在目录", self._open_folder),
                              ("复制", self._copy), ("剪切", self._cut),
                              ("粘贴", self._paste), ("删除", self._delete),
                              ("重命名", self._rename)):
            ttk.Button(row1, text=text, command=command).pack(side="left", padx=2)
        row2 = ttk.Frame(buttons)
        row2.pack(fill="x", pady=(4, 0))
        for text, command in (("系统复制", self._system_copy),
                              ("系统粘贴", self._system_paste),
                              ("粘贴到…", self._paste_to),
                              ("导出到…", self._export),
                              ("复制路径", self._copy_path),
                              ("全选当前", self._select_all_current),
                              ("清空选择", self._clear_selection)):
            ttk.Button(row2, text=text, command=command).pack(side="left", padx=2)

        self.status = ttk.Label(outer, text="", foreground="#555")
        self.status.pack(fill="x", pady=(6, 0))
        self._update_buttons()

        # 拖动：拖入（列表/目录树），拖出（列表 -> 资源管理器）
        try:
            self.list.drop_target_register(DND_FILES)
            self.list.dnd_bind("<<Drop>>", self._on_drop_list)
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", self._on_drop_tree)
            self.list.drag_source_register(1, DND_FILES)
            self.list.dnd_bind("<<DragInitCmd>>", self._on_drag_init)
        except Exception:
            pass

    # ------------------------------------------------------------ 扫描 / 树

    def _scan_roots(self) -> list[Path]:
        if self._scope == "current" and self.app.current is not None:
            return [Path(self.app.current.root) / "build"]
        if self._scope == "all":
            return [Path(product.root) / "build" for product in self.products]
        if self._scope == "browse" and self._browse_root is not None:
            return [self._browse_root]
        return self.registry.scan_roots()

    def _on_scope(self) -> None:
        label = self.scope_var.get()
        if label.startswith("当前产品"):
            self._scope = "current"
        elif label.startswith("全部产品"):
            self._scope = "all"
        elif label.startswith("浏览目录"):
            from tkinter import filedialog
            folder = filedialog.askdirectory(parent=self, title="选择要管理的目录",
                                             mustexist=True)
            if not folder:
                self.scope_var.set("扫描范围（自动）")
                self._scope = "auto"
                return
            self._browse_root = Path(folder)
            self._scope = "browse"
        else:
            self._scope = "auto"
        self.refresh()

    def refresh(self) -> None:
        roots = self._scan_roots()
        scanned = artifacts.scan_artifacts(
            roots, include_metadata=self.include_metadata.get(),
            all_dirs=self.all_dirs.get())
        self._items = artifacts.filter_kind(scanned, self.kind_var.get())
        self._selected_paths &= {item.path for item in self._items}
        self._fill_tree()
        self._update_chosen_label()
        kind = self.kind_var.get()
        label = "bin/hex" if kind == "全部" else kind
        self.count_var.set(f"{len(self._items)} 个 {label}")
        self._set_status("扫描完成（左键拖动框选；Alt+拖动拖出文件；选中不会自动复制）"
                         if self._items else "没有找到 bin/hex 产物（先编译一次）")

    def _owner(self, path: Path):
        best = None
        for product in self.products:
            try:
                path.resolve().relative_to(Path(product.root).resolve())
            except ValueError:
                continue
            if best is None or len(str(product.root)) > len(str(best.root)):
                best = product
        return best

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._node_dirs.clear()
        self._node_recursive.clear()
        groups: dict[str, tuple[str, Path, list[artifacts.Artifact]]] = {}
        for item in self._items:
            owner = self._owner(item.path)
            if owner is not None:
                key = owner.id
                label = owner.display_name
                base = Path(owner.root)
            else:
                base = Path(self._scan_roots()[0]) if self._scan_roots() else item.path.parent
                key = f"other:{base}"
                label = f"其他（{base.name}）"
            entry = groups.get(key)
            if entry is None:
                groups[key] = (label, base, [item])
            else:
                entry[2].append(item)
        for key, (label, base, items) in groups.items():
            node = self.tree.insert("", "end", iid=f"owner:{key}", text=label, open=True)
            self._node_dirs[node] = base
            self._node_recursive[node] = True
            dir_nodes: dict[str, str] = {}
            for item in items:
                try:
                    rel = item.path.parent.resolve().relative_to(base.resolve())
                except ValueError:
                    rel = Path(item.path.parent.name)
                parent = node
                prefix = base
                for part in rel.parts:
                    prefix = prefix / part
                    marker = f"{key}:{prefix}"
                    if marker not in dir_nodes:
                        dir_nodes[marker] = self.tree.insert(parent, "end",
                                                             text=part, open=False)
                    parent = dir_nodes[marker]
                    self._node_dirs[parent] = item.path.parent
                    self._node_recursive[parent] = False
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
        else:
            self._refresh_list()

    def _on_tree_select(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        node = selection[0]
        self._current_dir = self._node_dirs.get(node)
        self._anchor = None
        self._drag_pending = None
        self._band_active = False
        self._refresh_list()

    # ------------------------------------------------------------ 列表

    def _list_items(self) -> list[artifacts.Artifact]:
        folder = self._current_dir
        if folder is None:
            return []
        selection = self.tree.selection()
        recursive = bool(selection and self._node_recursive.get(selection[0]))
        folder = Path(folder)
        if recursive:
            items = [item for item in self._items
                     if str(item.path).startswith(str(folder) + os.sep)]
        else:
            items = [item for item in self._items
                     if item.path.parent == folder]
        key = self._sort
        if key == "size":
            items.sort(key=lambda item: item.size, reverse=self._sort_reverse)
        elif key == "name":
            items.sort(key=lambda item: item.name.lower(), reverse=self._sort_reverse)
        elif key in ("variant", "profile"):
            items.sort(key=lambda item: self._labels(item.path)[0 if key == "variant" else 1].lower(),
                       reverse=self._sort_reverse)
        else:
            items.sort(key=lambda item: item.mtime, reverse=self._sort_reverse)
        return items

    def _refresh_list(self) -> None:
        self.list.delete(*self.list.get_children())
        for index, item in enumerate(self._list_items()):
            moment = time.strftime("%Y-%m-%d %H:%M", time.localtime(item.mtime))
            variant, profile = self._labels(item.path)
            chosen = item.path in self._selected_paths
            mark = ("☑" if chosen else "☐") if self.checkbox_mode.get() else ""
            tags = ("picked",) if chosen else (("alt",) if index % 2 else ())
            self.list.insert("", "end", iid=str(item.path),
                             tags=tags,
                             values=(mark, item.name, "│",
                                     artifacts.human_size(item.size), "│",
                                     moment, "│", variant, "│", profile))
        self._update_chosen_label()
        self._update_buttons()

    def _sync_selection_marks(self) -> None:
        for index, iid in enumerate(self.list.get_children()):
            chosen = Path(iid) in self._selected_paths
            if self.checkbox_mode.get():
                self.list.set(iid, "check", "☑" if chosen else "☐")
            else:
                self.list.set(iid, "check", "")
            self.list.item(iid, tags=("picked",) if chosen else (("alt",) if index % 2 else ()))
        self._update_chosen_label()

    def _update_chosen_label(self) -> None:
        count = len(self._selected_paths)
        dirs = len({path.parent for path in self._selected_paths})
        self.chosen_var.set(f"已选 {count} 个" + (f"（{dirs} 个目录）" if count else ""))

    def _on_checkbox_mode(self) -> None:
        self._refresh_list()
        if self.checkbox_mode.get():
            self._set_status("复选框已启用：点击第一列 ☐ 勾选文件（可跨目录保留选择）")
        else:
            self._set_status("复选框已关闭（已选文件仍保留）")

    def _preset_of(self, path: Path) -> str | None:
        owner = self._owner(path)
        if owner is None:
            return None
        try:
            rel = path.parent.relative_to(Path(owner.root) / "build")
        except ValueError:
            return None
        parts = rel.parts
        if not parts:
            return None
        if parts[0] in ("Windows", "Linux", "Darwin"):
            return parts[1] if len(parts) > 1 else None
        return parts[0]

    def _labels(self, path: Path) -> tuple[str, str]:
        owner = self._owner(path)
        preset = self._preset_of(path)
        if owner is not None and preset is not None:
            entry = owner.entry(preset)
            if entry is not None:
                return entry.variant, entry.profile
            return preset, "-"
        return path.parent.name, "-"

    def _sort_by(self, key: str) -> None:
        if key.startswith("sep"):
            return
        if self._sort == key:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort = key
            self._sort_reverse = False
        self._refresh_list()

    def _column_boundaries(self) -> list[tuple[str, int]]:
        position = 0
        result: list[tuple[str, int]] = []
        for key, _text, _width, _anchor in self._columns:
            position += self.list.column(key, "width")
            result.append((key, position))
        return result

    def _column_handles(self) -> list[tuple[str, int]]:
        """每个可视竖线的 x 及其左侧要调整的列（分隔列中线就是抓手）。"""
        position = 0
        last_real: str | None = None
        handles: list[tuple[str, int]] = []
        for key, _text, _width, _anchor in self._columns:
            width = self.list.column(key, "width")
            if key.startswith("sep"):
                if last_real is not None:
                    handles.append((last_real, position + width // 2))
            else:
                last_real = key
            position += width
        return handles

    def _on_list_press(self, event):
        region = self.list.identify_region(event.x, event.y)
        if region in ("heading", "separator"):
            for target, handle in self._column_handles():
                if abs(event.x - handle) <= 8:
                    self._resizing = (target, event.x, self.list.column(target, "width"))
                    self.list.configure(cursor="sb_h_double_arrow")
                    return "break"
            return None
        row = self.list.identify_row(event.y)
        if (row and self.checkbox_mode.get() and region == "cell"
                and self.list.identify_column(event.x) == "#1"):
            self._toggle_path(Path(row))
            return "break"
        if _alt_down():
            # Alt + 拖动 = 拖出到资源管理器 / 拖到左侧目录树（交给 TkDND）
            self._drag_pending = None
            return None
        self._drag_pending = {
            "x": event.x, "y": event.y,
            "x_root": event.x_root, "y_root": event.y_root,
            "path": row or None,
            "ctrl": bool(event.state & 0x0004) if row else False,
            "shift": bool(event.state & 0x0001) if row else False,
        }
        self._band_active = False
        return None

    def _on_list_hover(self, event):
        if self._resizing is not None:
            return None
        near = False
        if self.list.identify_region(event.x, event.y) == "heading":
            near = any(abs(event.x - handle) <= 8
                       for _target, handle in self._column_handles())
        # 不在表头竖线附近时恢复普通指针
        self.list.configure(cursor="sb_h_double_arrow" if near else "")
        return None

    def _on_list_leave(self, _event):
        if self._resizing is None:
            self.list.configure(cursor="")
        return None

    def _on_list_motion(self, event):
        if self._resizing is not None:
            key, start_x, start_width = self._resizing
            self.list.column(key, width=max(30, start_width + event.x - start_x))
            return "break"
        pending = self._drag_pending
        if pending is None:
            return None
        if not self._band_active:
            if (abs(event.x_root - pending["x_root"]) < 4
                    and abs(event.y_root - pending["y_root"]) < 4):
                return None
            self._band_active = True
            self._show_band_window(event)
        if self._band_active and self._band_window is not None:
            x0, y0 = pending["x_root"], pending["y_root"]
            x1, y1 = event.x_root, event.y_root
            left, top = min(x0, x1), min(y0, y1)
            width = max(1, abs(x1 - x0))
            height = max(1, abs(y1 - y0))
            try:
                self._band_window.geometry(f"{width}x{height}+{left}+{top}")
            except tk.TclError:
                pass
        return "break"

    def _show_band_window(self, event) -> None:
        """屏幕级半透明浅蓝框：可以拖到列表/窗口之外继续框选。"""
        self._band_origin = (event.x, event.y)
        window = tk.Toplevel(self)
        window.withdraw()
        window.overrideredirect(True)
        window.configure(background="#60a5fa",
                         highlightthickness=1, highlightbackground="#1d4ed8",
                         highlightcolor="#1d4ed8")
        try:
            window.attributes("-alpha", 0.30)
            window.attributes("-topmost", True)
        except tk.TclError:
            pass
        window.geometry(f"1x1+{event.x_root}+{event.y_root}")
        window.deiconify()
        window.lift()
        self._band_window = window

    def _on_list_release(self, event):
        if self._resizing is not None:
            self._resizing = None
            self.list.configure(cursor="")
            return "break"
        pending = self._drag_pending
        if pending is None:
            return None
        self._drag_pending = None
        if self._band_active:
            self._band_active = False
            if self._band_window is not None:
                try:
                    self._band_window.destroy()
                except tk.TclError:
                    pass
                self._band_window = None
            lx, ly = self.list.winfo_rootx(), self.list.winfo_rooty()
            x0 = pending["x_root"] - lx
            y0 = pending["y_root"] - ly
            x1 = event.x_root - lx
            y1 = event.y_root - ly
            self._finish_band(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            return "break"
        self._apply_click(pending)
        return "break"

    def _selected(self) -> list[Path]:
        return sorted((path for path in self._selected_paths if path.exists()), key=str)

    def _toggle_path(self, path: Path) -> None:
        if path in self._selected_paths:
            self._selected_paths.discard(path)
        else:
            self._selected_paths.add(path)
        self._anchor = str(path)
        self._sync_selection_marks()

    def _set_current_dir_selection(self, chosen: set[Path]) -> None:
        view = {Path(iid) for iid in self.list.get_children()}
        self._selected_paths -= view
        self._selected_paths |= (chosen & view)
        self._sync_selection_marks()

    def _select_all_current(self) -> None:
        self._set_current_dir_selection({Path(iid) for iid in self.list.get_children()})
        self._set_status(f"已选中当前列表全部 {len(self.list.get_children())} 个")

    def _clear_selection(self) -> None:
        self._selected_paths.clear()
        self._anchor = None
        self._sync_selection_marks()
        self._set_status("已清空选择")

    def _apply_click(self, pending: dict) -> None:
        iid = pending["path"]
        if iid is None:
            self._clear_selection()
            return
        path = Path(iid)
        children = list(self.list.get_children())
        if pending["ctrl"]:
            self._toggle_path(path)
        elif pending["shift"] and self._anchor in children:
            start = children.index(self._anchor)
            end = children.index(iid)
            lo, hi = (start, end) if start <= end else (end, start)
            self._set_current_dir_selection({Path(item) for item in children[lo:hi + 1]})
        else:
            self._set_current_dir_selection({path})
            self._anchor = iid

    def _finish_band(self, x0: int, y0: int, x1: int, y1: int) -> None:
        chosen: set[Path] = set()
        for iid in self.list.get_children():
            bbox = self.list.bbox(iid)
            if not bbox:
                continue
            bx, by, bw, bh = bbox
            if bx < x1 and bx + bw > x0 and by < y1 and by + bh > y0:
                chosen.add(Path(iid))
        self._set_current_dir_selection(chosen)
        self._set_status(f"框选当前目录 {len(chosen)} 个（总计已选 {len(self._selected_paths)} 个）")

    def _target_dir(self) -> Path | None:
        if self._current_dir is not None:
            return Path(self._current_dir)
        roots = self._scan_roots()
        return roots[0] if roots else None

    def _update_buttons(self) -> None:
        pass

    # ------------------------------------------------------------ 操作

    def _open(self) -> None:
        for path in self._selected():
            try:
                os.startfile(str(path))
            except OSError as error:
                messagebox.showerror("打开失败", str(error), parent=self)

    def _open_folder(self) -> None:
        selected = self._selected()
        folder = selected[0].parent if selected else self._target_dir()
        if folder is None:
            return
        try:
            subprocess.Popen(["explorer", str(folder)])
        except OSError as error:
            messagebox.showerror("打开目录失败", str(error), parent=self)

    def _preview(self) -> None:
        selected = self._selected()
        if not selected:
            return
        path = selected[0]
        try:
            text = artifacts.preview_text(path)
        except OSError as error:
            messagebox.showerror("读取失败", str(error), parent=self)
            return
        window = tk.Toplevel(self)
        window.title(f"查看 {path.name}")
        window.geometry("860x600")
        widget = tk.Text(window, wrap="none", font=("Consolas", 9),
                         background="#111", foreground="#ddd")
        yscroll = ttk.Scrollbar(window, orient="vertical", command=widget.yview)
        widget.configure(yscrollcommand=yscroll.set)
        widget.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _copy(self) -> None:
        selected = self._selected()
        if selected:
            self._clip = ("copy", selected)
            self._set_status(f"已复制 {len(selected)} 个文件，选目录后点「粘贴」")

    def _cut(self) -> None:
        selected = self._selected()
        if selected:
            self._clip = ("cut", selected)
            self._set_status(f"已剪切 {len(selected)} 个文件，选目录后点「粘贴」")

    def _paste(self) -> None:
        if not self._clip:
            self._set_status("剪贴板是空的")
            return
        target = self._target_dir()
        if target is None:
            return
        self._paste_into(target)

    def _paste_to(self) -> None:
        if not self._clip:
            self._set_status("剪贴板是空的")
            return
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=self, title="粘贴到目录（可在对话框里新建文件夹）",
                                         mustexist=True)
        if folder:
            self._paste_into(Path(folder))

    def _paste_into(self, target: Path) -> None:
        if not self._clip:
            return
        mode, paths = self._clip
        paths = [path for path in paths if path.exists()]
        if not paths:
            self._set_status("剪贴板里的文件已不存在")
            self._clip = None
            return
        overwrite, rename = self._resolve_conflicts(paths, target)
        if overwrite is None:
            return
        done, errors = artifacts.copy_items(
            paths, target, move=(mode == "cut"), overwrite=overwrite, rename=rename)
        if mode == "cut" and not errors:
            self._clip = None
        self._after_change(f"粘贴完成 {len(done)} 个到 {target}", errors)

    def _resolve_conflicts(self, paths: list[Path], target: Path):
        conflicts = [path for path in paths if (target / path.name).exists()]
        if not conflicts:
            return False, False
        answer = messagebox.askyesnocancel(
            "目标已存在",
            f"{len(conflicts)} 个文件在目标目录已存在。\n\n"
            "是 = 覆盖\n否 = 自动改名\n取消 = 不粘贴", parent=self)
        if answer is None:
            return None, None
        return (True, False) if answer else (False, True)

    def _delete(self) -> None:
        selected = self._selected()
        if not selected:
            return
        if not messagebox.askyesno("删除产物",
                                   f"删除选中的 {len(selected)} 个文件？\n"
                                   "只删 build 里的产物，源码不受影响。", parent=self):
            return
        errors = []
        for path in selected:
            try:
                path.unlink()
            except OSError as error:
                errors.append(f"{path.name}：{error}")
        self._after_change(f"已删除 {len(selected) - len(errors)} 个文件", errors)

    def _rename(self) -> None:
        selected = self._selected()
        if len(selected) != 1:
            self._set_status("重命名只支持单个文件")
            return
        path = selected[0]
        name = simpledialog.askstring("重命名", "新文件名", initialvalue=path.name,
                                      parent=self)
        if not name or name == path.name:
            return
        target = path.parent / name
        if target.exists():
            messagebox.showerror("重命名失败", "同名文件已存在", parent=self)
            return
        try:
            path.rename(target)
        except OSError as error:
            messagebox.showerror("重命名失败", str(error), parent=self)
            return
        self._after_change("已重命名", [])

    def _copy_path(self) -> None:
        selected = self._selected()
        if not selected:
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(str(path) for path in selected))
        self._set_status("路径已复制到剪贴板")

    def _export(self) -> None:
        selected = self._selected()
        if not selected:
            return
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=self, title="导出到目录")
        if not folder:
            return
        target = Path(folder)
        overwrite, rename = self._resolve_conflicts(selected, target)
        if overwrite is None:
            return
        done, errors = artifacts.copy_items(selected, target,
                                            overwrite=overwrite, rename=rename)
        self._after_change(f"已导出 {len(done)} 个文件到 {target}", errors)

    def _system_copy(self) -> None:
        selected = self._selected()
        if not selected:
            return
        try:
            artifacts.system_copy_files(selected)
        except OSError as error:
            messagebox.showerror("系统剪贴板", str(error), parent=self)
            return
        self._set_status("已放进系统剪贴板，可在资源管理器里 Ctrl+V")

    def _system_paste(self) -> None:
        target = self._target_dir()
        if target is None:
            return
        paths = artifacts.system_paste_files()
        if not paths:
            self._set_status("系统剪贴板里没有文件")
            return
        overwrite, rename = self._resolve_conflicts(paths, target)
        if overwrite is None:
            return
        done, errors = artifacts.copy_items(paths, target,
                                            overwrite=overwrite, rename=rename)
        self._after_change(f"从系统剪贴板粘贴 {len(done)} 个", errors)

    # ------------------------------------------------------------ 拖动

    def _drop_paths(self, event) -> list[Path]:
        try:
            raw = self.tk.splitlist(event.data)
        except tk.TclError:
            raw = [event.data]
        return [Path(item) for item in raw if Path(item).exists()]

    def _on_drop_list(self, event):
        target = self._target_dir()
        if target is None:
            return COPY
        self._drop_into(self._drop_paths(event), target, event.action)
        return COPY

    def _on_drop_tree(self, event):
        row = self.tree.identify_row(event.y_root - self.tree.winfo_rooty())
        folder = self._node_dirs.get(row) if row else self._target_dir()
        if folder is None:
            return COPY
        self._drop_into(self._drop_paths(event), Path(folder), event.action)
        return COPY

    def _drop_into(self, paths: list[Path], target: Path, action: str) -> None:
        if not paths:
            return
        paths = [path for path in paths if path.resolve().parent != target.resolve()]
        if not paths:
            return
        move = action == MOVE
        overwrite, rename = self._resolve_conflicts(paths, target)
        if overwrite is None:
            return
        done, errors = artifacts.copy_items(paths, target, move=move,
                                            overwrite=overwrite, rename=rename)
        self._after_change(("移动" if move else "复制") + f" {len(done)} 个到 {target}",
                           errors)

    def _on_drag_init(self, _event):
        # 普通左键拖动留给框选；只有按住 Alt 拖动选中的文件才是拖出/拖到目录树
        if not _alt_down():
            return ((), (), "")
        selected = self._selected()
        if not selected:
            return ((), (), "")
        data = self.tk.call("list", *[str(path) for path in selected])
        return ((COPY, MOVE), (DND_FILES,), data)

    # ------------------------------------------------------------ 状态

    def _after_change(self, message: str, errors: list[str]) -> None:
        if errors:
            messagebox.showwarning("部分未完成", "\n".join(errors[:10]), parent=self)
        self.refresh()
        if self._current_dir is not None:
            self._refresh_list()
        self._set_status(message + ("；有错误" if errors else ""))

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)









