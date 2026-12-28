"""合并 BootLoader + App 的对话框：选 boot 变体、确认地址、合并、烧录并读回。"""
from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import commands, merge
from .state import cache_dir
from .toolchain import resolve


class MergeDialog(tk.Toplevel):
    def __init__(self, app, product, entry):
        super().__init__(app)
        self.app = app
        self.product = product
        self.entry = entry
        self.boot_product = merge.find_boot_product(app.products, self.entry.variant,
                                                    self.product.id)
        self._busy = False
        self._data: bytes | None = None
        self._plan: merge.MergePlan | None = None
        self._dump = ""
        self.title("合并 BootLoader + App")
        self.transient(app)
        self.geometry("760x500")
        self.minsize(700, 480)
        self.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self._build()
        if self.boot_product is None:
            self._set_status("products.json 里没有可用的 BootLoader 产品（如 botyard-hand-boot）",
                             error=True)
        self._refresh()

    # ------------------------------------------------------------ 布局

    def _build(self) -> None:
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="App 产品").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Label(body, text=f"{self.product.display_name}  /  {self.entry.preset}").grid(
            row=0, column=1, sticky="w", pady=3)

        ttk.Label(body, text="Boot 变体").grid(row=1, column=0, sticky="w", pady=3)
        presets = [item.preset for item in self.boot_product.entries] if self.boot_product else []
        saved = self._saved()
        saved_preset = saved.get("bootPreset")
        default = (saved_preset if saved_preset in presets
                   else merge.boot_preset_for(self.entry.variant, presets))
        self.boot_var = tk.StringVar(value=default or "")
        self.boot_box = ttk.Combobox(body, textvariable=self.boot_var, values=presets,
                                     state="readonly")
        self.boot_box.grid(row=1, column=1, sticky="ew", pady=3)
        self.boot_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh())

        ttk.Label(body, text="app 基址").grid(row=2, column=0, sticky="w", pady=3)
        base_row = ttk.Frame(body)
        base_row.grid(row=2, column=1, sticky="ew", pady=3)
        self.base_var = tk.StringVar()
        self.base_entry = ttk.Entry(base_row, textvariable=self.base_var, width=14)
        self.base_entry.pack(side="left")
        self.base_entry.bind("<FocusOut>", lambda _e: self._refresh())
        ttk.Button(base_row, text="重置为链接脚本值", command=self._reset_base).pack(
            side="left", padx=8)
        ttk.Label(base_row, text="（只改 app 基址；boot 固定 0x08000000）",
                  foreground="#666").pack(side="left")

        ttk.Label(body, text="boot 产物").grid(row=3, column=0, sticky="w", pady=3)
        self.boot_bin_var = tk.StringVar()
        ttk.Label(body, textvariable=self.boot_bin_var, foreground="#444",
                  wraplength=560, justify="left").grid(row=3, column=1, sticky="w", pady=3)

        ttk.Label(body, text="app 产物").grid(row=4, column=0, sticky="w", pady=3)
        self.app_bin_var = tk.StringVar()
        ttk.Label(body, textvariable=self.app_bin_var, foreground="#444",
                  wraplength=560, justify="left").grid(row=4, column=1, sticky="w", pady=3)

        ttk.Label(body, text="合并到").grid(row=5, column=0, sticky="w", pady=3)
        self.out_var = tk.StringVar()
        ttk.Label(body, textvariable=self.out_var, foreground="#444",
                  wraplength=560, justify="left").grid(row=5, column=1, sticky="w", pady=3)

        self.warn_var = tk.StringVar()
        ttk.Label(body, textvariable=self.warn_var, foreground="#8a6d00",
                  wraplength=700, justify="left").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(8, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self.merge_button = ttk.Button(buttons, text="合并", command=self._merge)
        self.merge_button.pack(side="left")
        self.flash_button = ttk.Button(buttons, text="合并并烧录",
                                       command=lambda: self._merge(flash=True))
        self.flash_button.pack(side="left", padx=8)
        self.close_button = ttk.Button(buttons, text="关闭", command=self.close)
        self.close_button.pack(side="right")

        self.status_label = ttk.Label(body, text="", wraplength=700, justify="left")
        self.status_label.grid(row=8, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def close(self) -> None:
        if self._busy:
            messagebox.showinfo("正在烧录", "烧录/读回还没结束，等它完成再关。", parent=self)
            return
        self.app.merge_dialog = None
        self.destroy()

    # ------------------------------------------------------------ 刷新

    def _saved(self) -> dict:
        return self.app.state.get("merge", {}).get(self.product.id) or {}

    def _reset_base(self) -> None:
        try:
            base, _length, _source = merge.app_region(self.product)
            self.base_var.set(f"0x{base:08X}")
        except ValueError as error:
            self._set_status(str(error), error=True)
        self._refresh()

    def _parse_base(self) -> int | None:
        text = self.base_var.get().strip()
        try:
            value = int(text, 0)
        except ValueError:
            self._set_status(f"app 基址格式不对：{text!r}（用 0x08003000 这种）", error=True)
            return None
        if value <= merge.BOOT_BASE:
            self._set_status("app 基址必须大于 boot 基址", error=True)
            return None
        return value

    def _refresh(self) -> None:
        if self.boot_product is None:
            return
        if not self.base_var.get().strip():
            try:
                base, _length, _source = merge.app_region(self.product)
            except ValueError:
                base = merge.BOOT_BASE + 0x4000
            saved = self._saved()
            saved_base = saved.get("appBase")
            fresh = f"0x{base:08X}"
            # 上次沿用的是链接脚本的默认值：链接脚本更新后跟着走；手动改过的值保留。
            if (saved_base and saved.get("linkerBase") == saved_base
                    and saved_base != fresh):
                self.base_var.set(fresh)
            else:
                self.base_var.set(saved_base or fresh)
        preset = self.boot_var.get().strip()
        boot_bin, version = merge.boot_bin_for(self.boot_product, preset) if preset else (None, None)
        app_bin = merge.app_bin_for(self.entry)
        self.boot_bin_var.set(self._describe(boot_bin, "boot 未编译（先在构建页选 boot 产品编译）"))
        self.app_bin_var.set(self._describe(app_bin, "app 未编译（先在构建页编译当前目标）"))
        warnings: list[str] = []
        if version:
            warnings.append(f"boot 版本 v{version}")
        try:
            linker_base, _length, source = merge.app_region(self.product)
            if source is None:
                warnings.append("没读到链接脚本，app 基址来自兜底表")
        except ValueError as error:
            linker_base = None
            warnings.append(str(error))
        base = self._parse_base()
        if linker_base is not None and base is not None and base != linker_base:
            warnings.append(f"app 基址 {base:#x} 与链接脚本 {linker_base:#x} 不一致")
        presets = [item.preset for item in self.boot_product.entries]
        if not preset:
            warnings.append("未选择 boot 变体")
        elif preset not in presets:
            warnings.append("boot 变体不在可选项里")
        self.warn_var.set("；".join(warnings))
        if app_bin is not None and boot_bin is not None and preset:
            self.out_var.set(str(merge.merged_path(self.entry, app_bin.stem, version)))
        else:
            self.out_var.set("（两边产物齐了才会算出输出路径）")

    def _describe(self, path: Path | None, missing: str) -> str:
        if path is None or not path.is_file():
            return missing
        stat = path.stat()
        moment = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
        return f"{path}  （{stat.st_size:,} 字节，{moment}）"

    # ------------------------------------------------------------ 合并 / 烧录

    def _merge(self, flash: bool = False) -> int:
        if self._busy:
            return 1
        if self.boot_product is None:
            return 1
        preset = self.boot_var.get().strip()
        if not preset:
            self._set_status("先选 boot 变体", error=True)
            return 1
        base = self._parse_base()
        if base is None:
            return 1
        try:
            plan = merge.build_plan(self.product, self.entry, self.boot_product, preset, base)
            data, _ = merge.build_merged(plan)
        except (OSError, ValueError) as error:
            self._set_status(str(error), error=True)
            return 1
        try:
            plan.merged.parent.mkdir(parents=True, exist_ok=True)
            plan.merged.write_bytes(data)
        except OSError as error:
            self._set_status(f"写入失败：{error}", error=True)
            return 1
        self._plan = plan
        self._data = data
        state = {"bootPreset": preset, "appBase": f"0x{base:08X}"}
        try:
            state["linkerBase"] = f"0x{merge.app_region(self.product)[0]:08X}"
        except ValueError:
            pass
        self.app.state.setdefault("merge", {})[self.product.id] = state
        self.app.save_state_quietly()
        self._refresh()
        self._set_status(f"已合并：{plan.merged}（{len(data):,} 字节）")
        if flash:
            return self._start_flash(plan, data)
        return 0

    def _confirm_flash(self, plan: merge.MergePlan, size: int) -> bool:
        return messagebox.askyesno(
            "合并并烧录",
            f"将把 {size:,} 字节写到 0x{merge.BOOT_BASE:08X}：\n"
            f"  boot: {plan.boot_preset}\n"
            f"  app : {plan.app_bin.name}\n"
            f"合并文件：{plan.merged}\n\n"
            "烧完会自动读回比对。继续？", parent=self)

    def _start_flash(self, plan: merge.MergePlan, data: bytes) -> int:
        if not self._confirm_flash(plan, len(data)):
            self._set_status("已取消烧录")
            return 0
        self._set_busy(True)
        self._set_status("正在烧录并读回校验…")
        threading.Thread(target=self._flash_worker, args=(plan, data), daemon=True).start()
        return 0

    def _flash_worker(self, plan: merge.MergePlan, data: bytes) -> None:
        queue = self.app.queue
        emit = lambda text, tag="out": queue.put(("line", text, tag))
        try:
            tc = resolve(Path(self.product.root))
            debug = self.app.current.debug_for(self.entry)
            cfg, _created = commands.ensure_openocd_cfg(debug, cache_dir(),
                                                        f"merge-{self.product.id}")
            env = tc.env()
            root = Path(self.product.root)
            if self.app.erase_var.get():
                argv = commands.erase_argv(tc.openocd.path, cfg)
                emit("$ " + " ".join(str(part) for part in argv), "cmd")
                if self.app.runner.run_blocking(argv, root, env, lambda line: emit(line)) != 0:
                    queue.put(("merge_flash_done", False, "全片擦除失败，已停止", ""))
                    return
            argv = commands.flash_image_argv(tc.openocd.path, cfg, plan.merged,
                                             merge.BOOT_BASE,
                                             verify=bool(self.app.verify_var.get()))
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            if self.app.runner.run_blocking(argv, root, env, lambda line: emit(line)) != 0:
                queue.put(("merge_flash_done", False, "烧录失败", ""))
                return
            dump = cache_dir() / f"merged-verify-{time.strftime('%Y%m%d-%H%M%S')}.bin"
            argv = commands.dump_image_argv(tc.openocd.path, cfg, dump, merge.BOOT_BASE,
                                            len(data))
            emit("$ " + " ".join(str(part) for part in argv), "cmd")
            if self.app.runner.run_blocking(argv, root, env, lambda line: emit(line)) != 0:
                queue.put(("merge_flash_done", False, "读回失败", ""))
                return
            actual = dump.read_bytes() if dump.is_file() else b""
            ok, count, first = merge.compare_images(data, actual)
            if ok:
                queue.put(("merge_flash_done", True,
                           f"烧录完成，读回一致（{len(data):,} 字节）", str(dump)))
            else:
                address = merge.BOOT_BASE + (first or 0)
                queue.put(("merge_flash_done", False,
                           f"读回不一致：{count} 个字节，首个在 0x{address:08X}", str(dump)))
        except (OSError, ValueError) as error:
            queue.put(("merge_flash_done", False, f"烧录失败：{error}", ""))

    def on_flash_done(self, ok: bool, message: str, dump: str) -> None:
        self._set_busy(False)
        self._dump = dump
        self._set_status(message, error=not ok)
        if ok:
            messagebox.showinfo("合并烧录", message, parent=self)
            return
        if messagebox.askyesno("合并烧录失败", message + "\n\n要重试烧录吗？", parent=self):
            if self._plan is not None and self._data is not None:
                self._start_flash(self._plan, self._data)

    # ------------------------------------------------------------ 状态

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = ["disabled"] if busy else ["!disabled"]
        for widget in (self.merge_button, self.flash_button, self.boot_box):
            widget.state(state)

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_label.configure(text=text, foreground="#b00020" if error else "#444")
