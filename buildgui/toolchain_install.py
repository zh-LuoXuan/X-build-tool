"""工具链自动安装：按锁表下载 / 校验 SHA256 / 解压 / 验证。

不依赖 PowerShell，也不依赖各工程里的 install-toolchain.ps1——
这样 exe 发到别的机器上，缺工具链时能自己装齐。
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import model
from .toolchain import bundled_lock, default_root

REQUIRED = ("cmake", "ninja", "arm-none-eabi-gcc", "openocd", "host-gcc")
ARCHIVE_ENV = "BOTYARD_TOOLCHAIN_ARCHIVE"


class InstallCancelled(Exception):
    pass


def lock_for(product_root: Path | None) -> tuple[dict, Path]:
    """优先用工程的锁；没有就用工具自带的。"""
    if product_root:
        candidate = Path(product_root) / "tools" / "setup" / "toolchain.lock.json"
        data = model.load_json(candidate)
        if data:
            return data, candidate
    data = model.load_json(bundled_lock())
    if not data:
        raise FileNotFoundError(f"找不到工具链锁表：{bundled_lock()}")
    return data, bundled_lock()


def component_dir(root: Path, name: str, version: str) -> Path:
    return Path(root) / name / version


def _exe_path(component: dict, folder: Path) -> Path:
    relative = component.get("verify", {}).get("relativeExe", "")
    relative = relative.replace("/", os.sep)
    suffix = ".exe" if platform.system() == "Windows" else ""
    return folder / (relative + suffix)


def check_component(root: Path, name: str, component: dict) -> str | None:
    """返回 None 表示已就绪，否则返回原因。"""
    folder = component_dir(root, name, component.get("version", ""))
    exe = _exe_path(component, folder)
    if not exe.is_file():
        return f"缺少 {exe}"
    expect = component.get("verify", {}).get("expectContains", "")
    try:
        result = subprocess_version(exe)
    except OSError:
        return f"无法执行 {exe}"
    if expect and expect not in result:
        return f"版本不匹配（期望含 {expect}）：{result.splitlines()[0] if result else '无输出'}"
    return None


def subprocess_version(exe: Path) -> str:
    import subprocess
    creation = 0x08000000 if platform.system() == "Windows" else 0
    out = subprocess.run([str(exe), "--version"], capture_output=True, text=True,
                         timeout=15, creationflags=creation,
                         encoding="utf-8", errors="replace")
    return (out.stdout or "") + (out.stderr or "")


def _artifact_url(component: dict, plat: str) -> str | None:
    return component.get("artifacts", {}).get(plat)


def _artifact_sha(component: dict, plat: str) -> str | None:
    return component.get("sha256", {}).get(plat)


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fmt_speed(value: float) -> str:
    if value < 1024:
        return f"{value:.0f} B/s"
    if value < 1024 * 1024:
        return f"{value / 1024:.0f} KB/s"
    return f"{value / 1048576:.1f} MB/s"


def _download_threads() -> int:
    try:
        value = int(os.environ.get("BOTYARD_DOWNLOAD_THREADS", "4"))
    except ValueError:
        value = 4
    return max(1, min(value, 8))


def _mirror_url(url: str) -> str:
    mirror = os.environ.get("BOTYARD_TOOLCHAIN_MIRROR", "").strip()
    if not mirror:
        return url
    if "{url}" in mirror:
        return mirror.replace("{url}", urllib.parse.quote(url, safe=""))
    return mirror.rstrip("/") + "/" + url


def _open_url(url: str, headers: dict | None = None):
    request = urllib.request.Request(
        url, headers={"User-Agent": "BotyardBuildTool/1.0", **(headers or {})})
    return urllib.request.urlopen(request, timeout=30)


def _probe_size(url: str) -> int | None:
    """用 Range: bytes=0-0 探测总大小和是否支持分段。"""
    try:
        with _open_url(url, {"Range": "bytes=0-0"}) as response:
            status = getattr(response, "status", None) or response.getcode()
            if status != 206:
                return None
            content_range = response.headers.get("Content-Range", "")
            if "/" not in content_range:
                return None
            total = content_range.rsplit("/", 1)[-1].strip()
            return int(total) if total.isdigit() else None
    except Exception:  # noqa: BLE001
        return None


def _download_single(url: str, target: Path, emit, stop, on_progress=None) -> None:
    last_error = ""
    for attempt in range(4):
        try:
            with _open_url(url) as response, open(target, "wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                last_log = -1
                started = time.monotonic()
                last_time = started
                last_bytes = 0
                while True:
                    if stop is not None and stop.is_set():
                        raise InstallCancelled()
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if now - last_time >= 0.5:
                        speed = (done - last_bytes) / max(now - last_time, 0.001)
                        last_bytes, last_time = done, now
                        if on_progress is not None:
                            if total:
                                on_progress(int(done * 100 / total), _fmt_speed(speed))
                            else:
                                on_progress(None, _fmt_speed(speed))
                    if total:
                        percent = int(done * 100 / total)
                        if percent >= last_log + 10:
                            last_log = percent
                            emit(f"    {percent}%（{done / 1048576:.1f} MB / "
                                 f"{total / 1048576:.1f} MB）", "info")
                if total and done < total:
                    raise OSError(f"连接提前结束：{done}/{total}")
                return
        except InstallCancelled:
            raise
        except Exception as error:  # noqa: BLE001
            last_error = str(error)
            if stop is not None and stop.is_set():
                raise InstallCancelled()
            emit(f"  [重试] 下载中断：{last_error}（第 {attempt + 1}/4 次）", "warn")
            time.sleep(min(2 * (attempt + 1), 8))
    raise OSError(last_error or "下载失败")


def _download_parallel(url: str, target: Path, total: int, threads: int, emit, stop,
                       on_progress=None) -> None:
    min_chunk = 2 * 1024 * 1024
    count = max(1, min(threads, total // min_chunk or 1))
    chunk = total // count
    ranges = [(i, i * chunk, (total - 1 if i == count - 1 else (i + 1) * chunk - 1))
              for i in range(count)]
    parts = [target.with_name(target.name + f".part{i}") for i in range(count)]
    done = {i: 0 for i in range(count)}
    lock = threading.Lock()
    errors: list[str] = []

    def worker(index: int, start: int, end: int, part: Path) -> None:
        pos = start
        attempts = 0
        while pos <= end and not (stop is not None and stop.is_set()):
            mode = "ab" if pos > start else "wb"
            try:
                with _open_url(url, {"Range": f"bytes={pos}-{end}"}) as response, \
                        open(part, mode) as handle:
                    while pos <= end:
                        if stop is not None and stop.is_set():
                            return
                        data = response.read(1024 * 1024)
                        if not data:
                            break
                        handle.write(data)
                        pos += len(data)
                        with lock:
                            done[index] += len(data)
                if pos <= end:
                    raise OSError(f"连接提前结束：{pos}/{end + 1}")
            except Exception as error:  # noqa: BLE001
                if stop is not None and stop.is_set():
                    return
                attempts += 1
                if attempts > 5:
                    with lock:
                        errors.append(str(error))
                    return
                emit(f"  [重试] 分段 {index + 1}/{count} 中断：{error}", "warn")
                time.sleep(min(2 * attempts, 8))

    started = time.monotonic()
    last_report = 0.0
    workers = [threading.Thread(target=worker, args=(index, first, last, part), daemon=True)
               for (index, first, last), part in zip(ranges, parts)]
    for item in workers:
        item.start()
    while any(item.is_alive() for item in workers):
        if stop is not None and stop.is_set():
            break
        time.sleep(0.2)
        if on_progress is not None:
            now = time.monotonic()
            if now - last_report >= 0.5:
                last_report = now
                with lock:
                    current = sum(done.values())
                percent = int(current * 100 / total)
                on_progress(percent, _fmt_speed(current / max(now - started, 0.001)))
    for item in workers:
        item.join(timeout=2)
    if stop is not None and stop.is_set():
        raise InstallCancelled()
    if errors:
        raise OSError(errors[0])
    with open(target, "wb") as out:
        for (index, first, last), part in zip(ranges, parts):
            expected = last - first + 1
            if not part.is_file() or part.stat().st_size != expected:
                raise OSError(f"分段 {index + 1}/{count} 不完整")
            with open(part, "rb") as source:
                shutil.copyfileobj(source, out, 1024 * 1024)
    for part in parts:
        try:
            part.unlink()
        except OSError:
            pass


def _download(url: str, target: Path, emit, stop, on_progress=None) -> None:
    url = _mirror_url(url)
    emit(f"  [下载] {url}（{_download_threads()} 线程分段）", "info")
    if on_progress is not None:
        on_progress(None, "")
    threads = _download_threads()
    total = _probe_size(url) if threads > 1 else None
    if total and total >= 8 * 1024 * 1024:
        _download_parallel(url, target, total, threads, emit, stop, on_progress)
        return
    _download_single(url, target, emit, stop, on_progress)


def _extract_zip(archive: Path, target: Path, emit) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="botyard-toolchain-"))
    try:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(staging)
        entries = [item for item in staging.iterdir()]
        source = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def install(root: Path | None = None, product_root: Path | None = None, emit=None,
            offline_dir: Path | None = None, stop=None, progress=None) -> int:
    """安装缺失组件。返回 0 表示全部就绪。progress(percent|None, text) 可选。"""
    emit = emit or (lambda text, tag="out": None)

    def report(percent, text=""):
        if progress is None:
            return
        try:
            progress(percent, text)
        except Exception:  # noqa: BLE001 - 进度回调失败不影响安装
            pass

    root = Path(root) if root else default_root()
    lock, lock_path = lock_for(product_root)
    plat = "windows" if platform.system() == "Windows" else (
        "macos" if platform.system() == "Darwin" else "linux")
    emit(f"工具链根目录：{root}", "info")
    emit(f"版本锁：{lock_path}", "info")

    offline = offline_dir or (Path(os.environ[ARCHIVE_ENV]) if os.environ.get(ARCHIVE_ENV) else None)
    if offline:
        emit(f"离线归档目录：{offline}", "info")

    components = lock.get("components", {})
    plan: list[tuple[str, dict, str]] = []
    for name in REQUIRED:
        component = components.get(name)
        if not component:
            emit(f"[跳过] 锁表里没有 {name}", "warn")
            continue
        reason = check_component(root, name, component)
        if reason is None:
            emit(f"[就绪] {name} {component.get('version')}", "info")
            continue
        plan.append((name, component, reason))

    if not plan:
        report(100, "工具链全部就绪")
        emit("工具链全部就绪", "ok")
        return 0

    total = len(plan)
    for index, (name, component, reason) in enumerate(plan):
        base = index * 100.0 / total
        span = 100.0 / total
        emit(f"[安装] {name} {component.get('version')}（{reason}）", "warn")
        url = _artifact_url(component, plat)
        if not url:
            emit(f"  {name} 没有 {plat} 的下载地址", "err")
            return 1
        leaf = Path(url).name
        expected = _artifact_sha(component, plat)
        staging = Path(tempfile.mkdtemp(prefix="botyard-dl-"))
        archive = staging / leaf
        try:
            if offline:
                local = offline / leaf
                if not local.is_file():
                    emit(f"  离线目录缺少 {leaf}（可从 {url} 下载后放进去）", "err")
                    return 1
                emit(f"  [归档] {local}", "info")
                shutil.copy2(local, archive)
                report(int(base + span * 0.85), f"离线文件 {name}")
            else:
                def on_download(percent, detail="", _name=name, _base=base, _span=span):
                    label = f"下载 {_name}" + (f" {detail}" if detail else "")
                    if percent is None:
                        report(None, label)
                    else:
                        report(int(_base + _span * 0.85 * percent / 100.0), label)
                _download(url, archive, emit, stop, on_download)
                report(int(base + span * 0.85), f"下载 {name} 完成")
            if stop is not None and stop.is_set():
                raise InstallCancelled()
            report(int(base + span * 0.90), f"校验 {name}")
            if expected:
                actual = _hash_file(archive)
                if actual != expected:
                    emit(f"  SHA256 不匹配：期望 {expected[:16]}… 实际 {actual[:16]}…", "err")
                    return 1
                emit("  SHA256 校验通过", "info")
            report(int(base + span * 0.93), f"解压 {name}")
            _extract_zip(archive, component_dir(root, name, component.get("version", "")), emit)
        except InstallCancelled:
            emit("安装已取消", "warn")
            return 3
        except (OSError, urllib.error.URLError) as error:
            emit(f"  下载/解压失败：{error}", "err")
            return 1
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        report(int(base + span * 0.96), f"验证 {name}")
        reason = check_component(root, name, component)
        if reason is not None:
            emit(f"  安装后仍不可用：{reason}", "err")
            return 1
        emit(f"  完成：{name} {component.get('version')}", "ok")
        report(int(base + span), f"{name} 完成")

    report(100, "工具链全部就绪")
    emit("工具链全部就绪", "ok")
    return 0
