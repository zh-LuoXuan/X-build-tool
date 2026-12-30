"""编译后自动投递 Release 产物到 firmware_packet（S1 / S2）。

规则（2026-12 共识）：
- 只在本工具发起的编译成功（返回码 0）后触发，只投 Release 档；
- 只收 app-*.bin / boot-*.bin，跳过 metadata / hex / elf / map / merged；
- 每个产物家族（去掉末尾 -v<版本>）只取最新一份；
- 文件名含 s1 → S1，含 s2 → S2，common 系列同时进 S1 和 S2
  （例外：drive-common-rope_dual 只进 S1，S2 没有 dual 产品）；
- 保持原名，只有推杆一条固定别名：
  app-drive-pushrod-* → app-drive-common-pushrod-*；
- 同名文件内容相同就跳过，不同才覆盖；
- 新版本号更高时，自动删除目标目录里同家族（同前缀）的低版本旧文件；
- 根目录以及 S1 / S2 子目录按需自动创建；失败只记警告，不影响编译结果。
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .env_probe import frozen
from .state import app_dir

# 默认目标目录相对工具目录（botyard-build-gui 的上一层），整个工程树搬盘也能用
DEFAULT_RELATIVE = Path("..") / "firmware_packet"
SECTIONS = ("S1", "S2")
# 打包后的 exe 若位于源码仓库 release/ 子目录，向上找到含这两个文件的目录即仓库根；
# 默认相对路径仍以仓库根为“工具目录”，避免默认根目录落到 release/firmware_packet。
REPO_ROOT_MARKERS = ("build_exe_web.ps1", "web_main.py")

# 唯一一类构建产物名与投放区规范名不一致的情况（版本段原样保留）
ALIASES: tuple[tuple[str, str], ...] = (
    ("app-drive-pushrod-", "app-drive-common-pushrod-"),
)

# common 系列默认同时进 S1 / S2；这里列出只在某一代产品上有的
COMMON_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("drive-common-rope_dual", ("S1",)),
)

_ARTIFACT_RE = re.compile(
    r"^(?P<family>.+?)-v(?P<version>\d+(?:\.\d+)*)\.bin$", re.IGNORECASE)


@dataclass
class SyncResult:
    copied: list[Path] = field(default_factory=list)
    up_to_date: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)   # 版本升级后删掉的同家族低版本
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 配置

def root_text_from_state(state: dict | None) -> str:
    """状态里配置的根目录原文；空表示默认值（相对路径 ..\\firmware_packet）。"""
    cfg = (state or {}).get("firmware_packet")
    if not isinstance(cfg, dict):
        return str(DEFAULT_RELATIVE)
    text = str(cfg.get("root") or "").strip()
    return text or str(DEFAULT_RELATIVE)


def _default_anchor(start: Path, is_frozen: bool) -> Path:
    """默认相对根目录的锚点（“工具目录”）。

    源码运行：app_dir() 就是仓库根，直接用。
    打包后的 exe 可能在：
      - 仓库内发布目录 <仓库>/release/<product>-<version>-win-x64/（build_exe_web.ps1
        的固定布局）：exe 所在目录的上一级是 release，再上一级若同时含
        build_exe_web.ps1 与 web_main.py 即仓库根，使默认 ..\\firmware_packet 仍指向
        仓库上一级的 firmware_packet（与源码运行一致）；
      - 用户安装目录/单独解压目录：不满足上述布局时退回 exe 所在目录（与旧版行为一致），
        用户可在界面把投递根目录改成绝对路径覆盖默认值。
    """
    if not is_frozen:
        return start
    parent = start.parent
    if parent.name.lower() == "release":
        candidate = parent.parent
        if all((candidate / marker).is_file() for marker in REPO_ROOT_MARKERS):
            return candidate
    return start


def resolve_root(text: str | Path | None = None,
                 base: Path | str | None = None) -> Path:
    """把配置的根目录解析成绝对路径：绝对路径原样用，相对路径相对工具目录。"""
    raw_text = str(text).strip() if text is not None else ""
    raw = Path(raw_text).expanduser() if raw_text else DEFAULT_RELATIVE
    if raw.is_absolute():
        return raw.resolve()
    if base is not None:
        anchor = Path(base)
    else:
        anchor = _default_anchor(app_dir(), frozen())
    return (anchor / raw).resolve()


def config_from_state(state: dict | None,
                      base: Path | str | None = None) -> tuple[bool, Path]:
    """从 .gui-state.json 读 (enabled, 解析后的 root)；缺省启用 + 默认目录。"""
    cfg = (state or {}).get("firmware_packet")
    enabled = bool(cfg.get("enabled", True)) if isinstance(cfg, dict) else True
    return enabled, resolve_root(root_text_from_state(state), base)


# ---------------------------------------------------------------- 判定 / 映射 / 改名

def is_release_entry(entry) -> bool:
    """entry 是不是 Release 档（只投 Release）。"""
    profile = getattr(entry, "profile", "") or ""
    preset = (getattr(entry, "preset", "") or "").lower()
    if profile == "Debug":
        return False
    if profile in ("Release", "唯一档", "全部"):
        return True
    if getattr(entry, "is_all", False):
        return True
    # profile == "其他"：VS Code 页生成的 <variant>-release-<O> / -debug-<O> 等
    if "-debug" in preset or preset.endswith("-debug"):
        return False
    if "-release" in preset or "-release-" in preset:
        return True
    return False


def rename_artifact(name: str) -> str:
    """投放文件名：保持原名，只对固定别名做前缀替换（只替换一次）。"""
    lower = name.lower()
    for old, new in ALIASES:
        if lower.startswith(old):
            return new + name[len(old):]
    return name


def map_directories(name: str) -> list[str]:
    """产物名 → S1 / S2 子目录列表；common 两边都放；匹配不到返回空。"""
    tokens = set(re.split(r"[-_.\s]+", name.lower()))
    found: list[str] = []
    if "s1" in tokens:
        found.append("S1")
    if "s2" in tokens and "S2" not in found:
        found.append("S2")
    if found:
        return found
    if "common" in tokens:
        lower = name.lower()
        for key, sections in COMMON_SECTIONS:
            if key in lower:
                return list(sections)
        return list(SECTIONS)
    return []


# ---------------------------------------------------------------- 产物挑选

def is_deliverable_name(name: str) -> bool:
    lower = name.lower()
    if not (lower.startswith("app-") or lower.startswith("boot-")):
        return False
    if not lower.endswith(".bin"):
        return False
    if lower.endswith(".metadata.bin"):
        return False
    return True


def _family_and_version(name: str) -> tuple[str, tuple[int, ...]]:
    match = _ARTIFACT_RE.match(name)
    if match:
        version = tuple(int(part) for part in match.group("version").split("."))
        return match.group("family"), version
    return Path(name).stem, ()


def select_latest(bin_dir: Path) -> list[Path]:
    """bin 目录里每个产物家族（去掉末尾 -v<版本>）只取最新的一份。"""
    bin_dir = Path(bin_dir)
    if not bin_dir.is_dir():
        return []
    best: dict[str, tuple[tuple, Path]] = {}
    for path in bin_dir.iterdir():
        if not path.is_file() or not is_deliverable_name(path.name):
            continue
        family, version = _family_and_version(path.name)
        key = family.casefold()
        try:
            stat = path.stat()
        except OSError:
            continue
        rank = (stat.st_mtime_ns, version, stat.st_size)
        current = best.get(key)
        if current is None or rank > current[0]:
            best[key] = (rank, path)
    return sorted((item[1] for item in best.values()), key=lambda p: p.name.lower())


# ---------------------------------------------------------------- 复制

def same_content(first: Path, second: Path, chunk_size: int = 1 << 20) -> bool:
    """逐字节比较两个文件；读不了就当不同。"""
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as left, second.open("rb") as right:
            while True:
                left_data = left.read(chunk_size)
                right_data = right.read(chunk_size)
                if left_data != right_data:
                    return False
                if not left_data:
                    return True
    except OSError:
        return False


def copy_atomic(source: Path, target: Path) -> None:
    """先写临时文件再替换，避免中途失败留下半个产物。"""
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def remove_older_versions(dest_dir: Path, new_name: str) -> tuple[list[Path], list[str]]:
    """删除 dest_dir 里与新产物同家族、版本号更低的旧版本文件。

    版号按点分数字元组比较（v2.0.1 < v2.0.2）；只匹配
    <family>-v<数字...>.bin，因此同家族的更高版本、其它家族以及
    metadata/hex 等其它文件都不会动。返回 (已删除路径, 失败说明)。
    """
    match = _ARTIFACT_RE.match(new_name)
    if not match:
        return [], []
    family = match.group("family").casefold()
    new_version = tuple(int(part) for part in match.group("version").split("."))
    removed: list[Path] = []
    failures: list[str] = []
    try:
        entries = list(dest_dir.iterdir())
    except OSError as error:
        return [], [f"{dest_dir.name}：{error}"]
    for path in entries:
        if not path.is_file():
            continue
        existing = _ARTIFACT_RE.match(path.name)
        if not existing or existing.group("family").casefold() != family:
            continue
        old_version = tuple(int(part) for part in existing.group("version").split("."))
        if old_version >= new_version:
            continue
        try:
            path.unlink()
        except OSError as error:
            # 旧版本被占用/无权限时不阻塞新版本投递，只把失败交给调用方记警告
            failures.append(f"{path.name}：{error}")
            continue
        removed.append(path)
    return removed, failures


def sync_after_build(entry, emit=None, *, enabled: bool = True,
                     root: Path | str | None = None) -> SyncResult:
    """编译成功后把该 preset 的 Release 产物投递到 firmware_packet。

    绝不抛异常：所有失败都汇总到 SyncResult.errors 并通过 emit 记警告。
    """
    result = SyncResult()

    def log(text: str, tag: str = "info") -> None:
        if emit is not None:
            emit(text, tag)

    try:
        if not enabled:
            return result
        if not is_release_entry(entry):
            log("产物投递：非 Release 档，跳过", "info")
            return result
        target_root = resolve_root(root)
        binary_dir = Path(getattr(entry, "binary_dir", ""))
        bin_dir = binary_dir / "bin"
        if not bin_dir.is_dir():
            message = f"没有找到 bin 目录：{bin_dir}"
            result.errors.append(message)
            log(f"产物投递：{message}", "warn")
            return result
        latest = select_latest(bin_dir)
        if not latest:
            others = sorted(
                (path for path in bin_dir.iterdir()
                 if path.is_file() and path.suffix.lower() == ".bin"
                 and not path.name.lower().endswith(".metadata.bin")),
                key=lambda p: p.name.lower())
            if others:
                for path in others:
                    result.skipped.append(path.name)
                    log(f"产物投递：{path.name} 未匹配 S1/S2，跳过", "info")
            else:
                log(f"产物投递：{bin_dir} 里没有可投递的 app-/boot- 二进制", "warn")
            return result
        for source in latest:
            dest_name = rename_artifact(source.name)
            sections = map_directories(dest_name)
            if not sections:
                result.skipped.append(source.name)
                log(f"产物投递：{source.name} 未匹配 S1/S2，跳过", "info")
                continue
            renamed = f"（{source.name} → {dest_name}）" if dest_name != source.name else ""
            for section in sections:
                dest_dir = target_root / section
                dest = dest_dir / dest_name
                try:
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    if dest.is_file() and same_content(source, dest):
                        result.up_to_date.append(dest)
                        log(f"产物投递：{section}/{dest_name}（已是最新）", "info")
                    else:
                        copy_atomic(source, dest)
                        result.copied.append(dest)
                        log(f"产物投递 → {section}/{dest_name}{renamed}", "ok")
                except OSError as error:
                    message = f"{section}/{dest_name}：{error}"
                    result.errors.append(message)
                    log(f"产物投递失败：{message}", "warn")
                    continue
                # 新版本已经复制/确认到位后再删同家族低版本，复制失败时不会误删旧产物
                removed, failures = remove_older_versions(dest_dir, dest_name)
                for old in removed:
                    result.removed.append(old)
                    log(f"产物投递：删除旧版本 {section}/{old.name}", "info")
                for failure in failures:
                    message = f"{section}/{failure}"
                    result.errors.append(message)
                    log(f"产物投递：删除旧版本失败 {message}", "warn")
    except Exception as error:  # noqa: BLE001 - 投递失败绝不能影响编译结果
        message = f"产物投递异常：{error!r}"
        result.errors.append(message)
        log(message, "warn")
    return result
