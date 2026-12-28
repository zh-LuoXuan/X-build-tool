"""操作编排：编译 / 烧录 / 调试。UI 和命令行共用这一层。"""
from __future__ import annotations

import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import commands, firmware_packet
from .model import Entry, ElfInfo, Product, DebugConfig, list_elfs
from .runner import Runner, open_console, port_open, wait_port
from .state import cache_dir, load_state
from .toolchain import Toolchain


@dataclass
class Context:
    tc: Toolchain
    product: Product
    entry: Entry
    debug: DebugConfig
    env: dict
    elf: Path | None = None
    verify: bool = True
    erase: bool = False
    port: int = 3333
    packet_enabled: bool = True
    packet_root: Path | None = None

    @property
    def workdir(self) -> Path:
        return self.product.root


def emit_line(emit, text: str, kind: str = "info") -> None:
    emit(text, kind)


def _run(runner: Runner, argv: list[str], ctx: Context, emit, kind: str = "cmd") -> int:
    emit(commands.display(argv), kind)
    rc = runner.run_blocking(argv, ctx.workdir, ctx.env, lambda line: emit(line, "out"))
    emit(f"[返回码 {rc}]", "ok" if rc == 0 else "err")
    return rc


# ---------------------------------------------------------------- 编译

def configure(ctx: Context, runner: Runner, emit) -> int:
    return _run(runner, commands.configure_argv(ctx.tc.cmake.path, ctx.entry.preset), ctx, emit)


def build(ctx: Context, runner: Runner, emit) -> int:
    return _run(runner, commands.build_argv(ctx.tc.cmake.path, ctx.entry.preset), ctx, emit)


def compile_only(ctx: Context, runner: Runner, emit) -> int:
    rc = configure(ctx, runner, emit)
    if rc:
        return rc
    rc = build(ctx, runner, emit)
    if rc:
        return rc
    firmware_packet.sync_after_build(
        ctx.entry, emit, enabled=ctx.packet_enabled, root=ctx.packet_root)
    return rc


def clean(ctx: Context, runner: Runner, emit) -> int:
    folder = ctx.entry.binary_dir
    emit(f"删除构建目录 {folder}", "warn")
    if not folder.exists():
        emit("目录不存在，无需清理", "ok")
        return 0
    try:
        shutil.rmtree(folder)
    except OSError as error:
        emit(f"清理失败：{error}", "err")
        return 1
    emit("清理完成", "ok")
    return 0


# ---------------------------------------------------------------- 产物

def newest_elf(entry: Entry) -> ElfInfo | None:
    elfs = list_elfs(entry.binary_dir)
    return elfs[0] if elfs else None


def artifact_signature(entry: Entry) -> tuple[tuple[str, float, int], ...]:
    """编译前后的 ELF 快照：完全相等就说明没有产物被重新链接。"""
    return tuple((str(info.path), info.mtime, info.size)
                 for info in list_elfs(entry.binary_dir))


def pick_elf(ctx: Context, emit) -> Path | None:
    if ctx.elf and Path(ctx.elf).is_file():
        return Path(ctx.elf)
    info = newest_elf(ctx.entry)
    if info is None:
        emit(f"没有找到 ELF：{ctx.entry.binary_dir / 'bin'}", "err")
        emit("先执行「编译」，或确认所选目标确实产出 ELF", "warn")
        return None
    emit(f"使用产物 {info.path.name}（{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(info.mtime))}）", "info")
    return info.path


# ---------------------------------------------------------------- 烧录

def flash(ctx: Context, runner: Runner, emit) -> int:
    elf = pick_elf(ctx, emit)
    if elf is None:
        return 2
    cfg, generated = commands.ensure_openocd_cfg(
        ctx.debug, cache_dir(), f"{ctx.product.id}-{ctx.entry.preset}")
    emit(f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}", "info")
    if ctx.erase:
        rc = _run(runner, commands.erase_argv(ctx.tc.openocd.path, cfg), ctx, emit)
        if rc:
            return rc
    rc = _run(runner, commands.flash_argv(ctx.tc.openocd.path, cfg, elf, ctx.verify), ctx, emit)
    if rc == 0:
        emit(f"烧录完成：{elf.name}", "ok")
    return rc


# ---------------------------------------------------------------- 调试

SESSION_READY = "Listening on port"


def start_openocd(ctx: Context, runner: Runner, emit):
    """启动常驻 OpenOCD；成功返回 (proc, cfg)，失败返回 (None, cfg)。"""
    if port_open(ctx.port):
        emit(f"端口 {ctx.port} 已被占用（可能是上次的 OpenOCD）；先点「停止会话」或确认后结束它", "err")
        return None, None
    cfg, generated = commands.ensure_openocd_cfg(
        ctx.debug, cache_dir(), f"{ctx.product.id}-{ctx.entry.preset}")
    emit(f"OpenOCD 配置 {cfg}{'（临时生成）' if generated else '（工程自带）'}", "info")
    argv = commands.server_argv(ctx.tc.openocd.path, cfg, ctx.port)
    emit(commands.display(argv), "cmd")
    ready = {"hit": False}

    def on_line(line: str) -> None:
        if SESSION_READY in line:
            ready["hit"] = True
        emit(line, "out")

    proc = runner.start(argv, ctx.workdir, ctx.env, on_line)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if ready["hit"] and proc.poll() is None:
            emit(f"OpenOCD 已就绪，GDB 端口 {ctx.port}", "ok")
            return proc, cfg
        if proc.poll() is not None:
            emit(f"OpenOCD 启动失败（返回码 {proc.returncode}）", "err")
            return None, cfg
        time.sleep(0.2)
    emit("等待 OpenOCD 就绪超时", "err")
    return None, cfg


def launch_gdb(ctx: Context, mode: str, emit) -> int:
    elf = pick_elf(ctx, emit)
    if elf is None:
        return 2
    script, bat = commands.write_gdb_files(
        cache_dir(), mode, elf, ctx.tc.gdb.path,
        f"{ctx.product.id} / {ctx.entry.preset}", ctx.workdir)
    emit(f"GDB 脚本 {script}", "info")
    emit(f"启动脚本 {bat}", "info")
    emit(commands.display(commands.gdb_argv(ctx.tc.gdb.path, elf, script)), "cmd")
    if not open_console(bat, f"Botyard GDB — {ctx.entry.preset}"):
        emit("无法打开控制台窗口，请手动运行上面的命令", "warn")
        return 1
    emit("已在新的控制台窗口启动 GDB；关闭窗口即结束调试", "ok")
    return 0


# ---------------------------------------------------------------- 组合

def compile_flash(ctx: Context, runner: Runner, emit) -> int:
    rc = compile_only(ctx, runner, emit)
    if rc:
        return rc
    return flash(ctx, runner, emit)


def debug_sequence(ctx: Context, runner: Runner, emit, fetcher) -> int:
    """编译 + 烧录 + 起 OpenOCD + 起 GDB（fetcher 用于把 proc/cfg 交回 UI）。"""
    rc = compile_flash(ctx, runner, emit)
    if rc:
        return rc
    proc, cfg = start_openocd(ctx, runner, emit)
    if proc is None:
        return 3
    fetcher(proc, cfg)
    return launch_gdb(ctx, "flash-debug", emit)


def smoke(product: Product, entry: Entry, emit) -> int:
    """命令行 --smoke：只接口工具链和真实编译，不烧录。"""
    from .toolchain import resolve
    tc = resolve(product.root)
    emit(f"工具链根目录 {tc.root}", "info")
    for tool in tc.all_tools():
        state = "OK" if tool.ok else f"缺失/不符（{tool.note}）"
        emit(f"  {tool.key:<18} {tool.expected:<14} {state}  {tool.path}", "info")
    if not tc.ok():
        emit("工具链不完整，先运行安装脚本：pwsh -File tools/setup/install-toolchain.ps1", "err")
        return 4
    packet_enabled, packet_root = firmware_packet.config_from_state(load_state())
    ctx = Context(tc=tc, product=product, entry=entry, debug=product.debug_for(entry),
                  env=tc.env(), verify=True, erase=False,
                  packet_enabled=packet_enabled, packet_root=packet_root)
    runner = Runner()
    started = time.monotonic()
    rc = compile_only(ctx, runner, emit)
    emit(f"耗时 {time.monotonic() - started:.1f}s", "info")
    if rc == 0:
        info = newest_elf(entry)
        emit(f"产物 {info.path}（{info.size / 1024:.1f} KB）" if info else "没有 ELF 产物", "ok")
    return rc
