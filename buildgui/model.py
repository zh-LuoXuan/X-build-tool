"""产品 / 预设 / 产物模型。

只读取产品工程里的 team-dev.json、CMakePresets.json 与 build 目录，绝不写入。
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DISCOVERY_SKIP = {
    "build", ".git", "__pycache__", "node_modules", ".venv", ".venv-exe",
    "dist", ".tmp", "CMakeFiles", ".vscode", "out", "obj", "Debug", "Release",
    ".idea", ".cache", "logs", "log", "backup", "backups",
}

CREATE_NO_WINDOW = 0x08000000 if platform.system() == "Windows" else 0

_VARIANT_FAMILY_RE = re.compile(
    r"set\s*\(\s*BOTYARD_VARIANT_FAMILY_([A-Za-z0-9_]+)\s+[\"']?([A-Za-z0-9_]+)[\"']?\s*\)",
    re.IGNORECASE)
_TARGET_BY_FAMILY = {
    "g0": "target/stm32g0x.cfg",
    "g4": "target/stm32g4x.cfg",
    "h7": "target/stm32h7x.cfg",
}


def host_system_name() -> str:
    """CMake 的 ${hostSystemName}：Windows / Linux / Darwin。"""
    return platform.system()


def load_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None


def variant_targets(root: Path) -> dict[str, str]:
    """从工程的 BOTYARD_VARIANT_FAMILY_* 表推断各变体的 OpenOCD target。

    例如 botyard-hand-boot 的 cmake/botyard-firmware.cmake 用 g0/g4/h7 标记
    每个变体；工程更新这个表后，下次加载产品会自动跟着变，不用手工维护
    products.json 的 targetRules。
    """
    root = Path(root)
    files: list[Path] = []
    top = root / "CMakeLists.txt"
    if top.is_file():
        files.append(top)
    cmake_dir = root / "cmake"
    if cmake_dir.is_dir():
        files.extend(sorted(cmake_dir.rglob("*.cmake")))
    found: dict[str, str] = {}
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = re.sub(r"(?m)^\s*#.*$", "", text)
        for match in _VARIANT_FAMILY_RE.finditer(text):
            target = _TARGET_BY_FAMILY.get(match.group(2).lower())
            if target:
                found[match.group(1).upper()] = target
    return found


# ---------------------------------------------------------------- 预设展开

def preset_index(presets_doc: dict) -> dict[str, dict]:
    return {p["name"]: p for p in presets_doc.get("configurePresets", []) if "name" in p}


def _inheritance_chain(index: dict[str, dict], name: str) -> list[dict]:
    """从自身到最底层父预设；带环保护。"""
    chain: list[dict] = []
    guard: set[str] = set()
    current = name
    while current and current in index and current not in guard:
        guard.add(current)
        entry = index[current]
        chain.append(entry)
        parents = entry.get("inherits")
        if isinstance(parents, str):
            current = parents
        elif isinstance(parents, list) and parents:
            current = parents[0]
        else:
            current = ""
    return chain


def _expand_dir(template: str, source_dir: Path, preset_name: str) -> Path:
    text = (template
            .replace("${sourceDir}", str(source_dir))
            .replace("${sourceParentDir}", str(source_dir.parent))
            .replace("${sourceDirName}", source_dir.name)
            .replace("${presetName}", preset_name)
            .replace("${hostSystemName}", host_system_name()))
    return Path(text.replace("/", "\\") if platform.system() == "Windows" else text)


def expand_binary_template(template: str, source_dir: Path, preset_name: str) -> Path:
    """把 CMakePresets 里的 binaryDir 模板展开成具体目录（供生成器在写盘前预览）。"""
    return _expand_dir(template, source_dir, preset_name)


def binary_template_of(presets_doc: dict, name: str) -> str | None:
    """沿 inherits 链找 preset 的 binaryDir 模板。"""
    index = preset_index(presets_doc)
    for entry in _inheritance_chain(index, name):
        if "binaryDir" in entry:
            return entry["binaryDir"]
    return None


def binary_dir_of(index: dict[str, dict], name: str, source_dir: Path) -> Path:
    for entry in _inheritance_chain(index, name):
        if "binaryDir" in entry:
            return _expand_dir(entry["binaryDir"], source_dir, name).resolve()
    return (source_dir / "build" / name).resolve()


def cache_variables_of(index: dict[str, dict], name: str) -> dict:
    merged: dict = {}
    for entry in reversed(_inheritance_chain(index, name)):
        merged.update(entry.get("cacheVariables", {}))
    return merged


def visible_presets(presets_doc: dict, index: dict[str, dict]) -> list[dict]:
    return [p for p in presets_doc.get("configurePresets", []) if not p.get("hidden")]


# ---------------------------------------------------------------- 数据模型

@dataclass
class Entry:
    """一条「可操作的构建目标」= 一个 configure preset。"""
    preset: str
    variant: str
    profile: str            # Release / Debug / 唯一档 / 全部 / 其他
    description: str
    binary_dir: Path
    flashable: bool = True
    is_all: bool = False
    kind: str = "normal"    # normal / all / other

    @property
    def key(self) -> str:
        return self.preset


@dataclass
class ElfInfo:
    path: Path
    mtime: float
    size: int

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class DebugConfig:
    interface: str = "interface/cmsis-dap.cfg"
    transport: str = "swd"
    target: str = "target/stm32h7x.cfg"
    speed_khz: int = 1000
    cfg_path: Path | None = None
    note: str = ""


@dataclass
class Product:
    id: str
    display_name: str
    root: Path
    kind: str                       # team-dev / presets-only
    entries: list[Entry]
    debug: DebugConfig
    git_branch: str = ""
    git_commit: str = ""
    warnings: list[str] = field(default_factory=list)
    registry: dict = field(default_factory=dict)
    auto_targets: dict[str, str] = field(default_factory=dict)

    def entry(self, preset: str) -> Entry | None:
        for item in self.entries:
            if item.preset == preset:
                return item
        return None

    def debug_for(self, entry: Entry) -> DebugConfig:
        """按变体套用 targetRules，返回该目标实际使用的调试配置。"""
        rules = self.registry.get("debug", {}).get("targetRules", []) if self.registry else []
        chosen = self.debug.target
        matched = False
        for rule in rules:
            match = rule.get("match", "")
            if match and (match in entry.variant or match in entry.preset):
                chosen = rule.get("target", chosen)
                matched = True
                break
        if not matched:
            auto = self.auto_targets.get(entry.variant.upper().replace("-", "_"))
            if auto:
                chosen = auto
        return DebugConfig(
            interface=self.debug.interface,
            transport=self.debug.transport,
            target=chosen,
            speed_khz=self.debug.speed_khz,
            cfg_path=self.debug.cfg_path,
            note=self.debug.note,
        )


# ---------------------------------------------------------------- 产物

def list_elfs(binary_dir: Path) -> list[ElfInfo]:
    if not binary_dir or not binary_dir.is_dir():
        return []
    folders = [binary_dir / "bin"] if (binary_dir / "bin").is_dir() else [binary_dir]
    items: list[ElfInfo] = []
    for folder in folders:
        for path in folder.glob("*.elf"):
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(ElfInfo(path=path, mtime=stat.st_mtime, size=stat.st_size))
    items.sort(key=lambda item: item.mtime, reverse=True)
    return items


# ---------------------------------------------------------------- 工程加载

def _read_git(root: Path) -> tuple[str, str]:
    git = shutil.which("git")
    if not git:
        return "", ""
    def run(*args: str) -> str:
        try:
            out = subprocess.run([git, "-C", str(root), *args], capture_output=True,
                                 text=True, timeout=4, creationflags=CREATE_NO_WINDOW)
            return out.stdout.strip() if out.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    return run("rev-parse", "--abbrev-ref", "HEAD"), run("rev-parse", "--short", "HEAD")


def _entries_team_dev(team_dev: dict, presets_doc: dict, index: dict[str, dict],
                      root: Path) -> list[Entry]:
    names = {name for name in index if not index[name].get("hidden")}
    # all / 其他 preset 按 CMakePresets.json 里的原始顺序追加
    ordered = [p["name"] for p in presets_doc.get("configurePresets", [])
               if "name" in p and not p.get("hidden")]
    entries: list[Entry] = []
    used: set[str] = set()
    for variant in team_dev.get("variants", []):
        variant_name = variant["name"]
        found_any = False
        for profile, suffix in (("Release", ""), ("Debug", "-debug")):
            preset_name = variant_name + suffix
            if preset_name not in names:
                continue
            found_any = True
            used.add(preset_name)
            entries.append(Entry(
                preset=preset_name,
                variant=variant_name,
                profile=profile,
                description=variant.get("description", ""),
                binary_dir=binary_dir_of(index, preset_name, root),
            ))
        if not found_any:
            continue
    # all / 其他 preset（host-tests 等）
    for name in [n for n in ordered if n not in used]:
        entry_index = index[name]
        cache = cache_variables_of(index, name)
        is_all = (name == "all" or cache.get("BOTYARD_BUILD_ALL_VARIANTS") == "ON"
                  or cache.get("BOTYARD_VARIANT") == "all")
        flashable = cache.get("BOTYARD_HOST_TESTS_ONLY") != "ON"
        entries.append(Entry(
            preset=name,
            variant=name,
            profile="全部" if is_all else "其他",
            description=entry_index.get("displayName", ""),
            binary_dir=binary_dir_of(index, name, root),
            flashable=flashable,
            is_all=is_all,
            kind="all" if is_all else "other",
        ))
    return entries


def _entries_presets_only(presets_doc: dict, index: dict[str, dict], root: Path) -> list[Entry]:
    names = {name for name in index if not index[name].get("hidden")}
    ordered = [p["name"] for p in presets_doc.get("configurePresets", [])
               if "name" in p and not p.get("hidden")]
    entries: list[Entry] = []
    for name in ordered:
        cache = cache_variables_of(index, name)
        is_all = (name == "all" or cache.get("BOTYARD_BUILD_ALL_VARIANTS") == "ON"
                  or cache.get("BOTYARD_VARIANT") == "all")
        has_debug = (name + "-debug") in names
        entries.append(Entry(
            preset=name,
            variant=name,
            profile="全部" if is_all else ("Debug" if has_debug else "唯一档"),
            description=index[name].get("displayName", ""),
            binary_dir=binary_dir_of(index, name, root),
            flashable=cache.get("BOTYARD_HOST_TESTS_ONLY") != "ON",
            is_all=is_all,
            kind="all" if is_all else "normal",
        ))
    return entries


def _debug_of(team_dev: dict | None, registry: dict, root: Path) -> DebugConfig:
    override = (registry.get("debug") or {})
    base: dict = {}
    note = ""
    if team_dev and "debug" in team_dev:
        base = team_dev["debug"]
        note = "team-dev.json"
    cfg_path = None
    cfg_rel = override.get("configFile", base.get("configFile"))
    if isinstance(cfg_rel, str) and cfg_rel:
        candidate = (root / cfg_rel).resolve()
        if candidate.is_file():
            cfg_path = candidate
        else:
            note = f"{note}（cfg 缺失: {cfg_rel}）".strip()
    interface = override.get("interface") or base.get("interface") or "interface/cmsis-dap.cfg"
    transport = override.get("transport") or base.get("transport") or "swd"
    target = override.get("target") or base.get("target") or "target/stm32h7x.cfg"
    speed = override.get("speedKHz") or base.get("speedKHz") or 1000
    if not note:
        note = "products.json"
    return DebugConfig(interface=interface, transport=transport, target=target,
                       speed_khz=int(speed), cfg_path=cfg_path, note=note)


def load_product(root: Path, registry: dict) -> Product:
    """按 registry 里的一条记录加载产品；缺文件时返回带 warnings 的产品。"""
    root = Path(root).resolve()
    kind = registry.get("kind", "team-dev")
    warnings: list[str] = []
    team_dev = load_json(root / "team-dev.json")
    presets_doc = load_json(root / "CMakePresets.json")
    if team_dev is None and kind == "team-dev":
        warnings.append("缺少 team-dev.json，按 CMakePresets.json 处理")
    if presets_doc is None:
        branch, commit = _read_git(root)
        return Product(
            id=registry.get("id", root.name),
            display_name=registry.get("displayName", root.name),
            root=root,
            kind="git-only",
            entries=[],
            debug=_debug_of(team_dev, registry, root),
            git_branch=branch,
            git_commit=commit,
            warnings=warnings + ["缺少 CMakePresets.json（当前分支可能没有 CMake 工程）"],
            registry=registry,
        )
    index = preset_index(presets_doc)
    if team_dev is not None:
        entries = _entries_team_dev(team_dev, presets_doc, index, root)
    else:
        entries = _entries_presets_only(presets_doc, index, root)
    if not entries:
        warnings.append("没有可用的 configure preset")
    branch, commit = _read_git(root)
    return Product(
        id=registry.get("id", root.name),
        display_name=registry.get("displayName", root.name),
        root=root,
        kind="team-dev" if team_dev is not None else "presets-only",
        entries=entries,
        debug=_debug_of(team_dev, registry, root),
        git_branch=branch,
        git_commit=commit,
        warnings=warnings,
        registry=registry,
        auto_targets=variant_targets(root),
    )


def broken_worktree(root: Path) -> bool:
    """工作树链接是否失效：.git 文件里的 gitdir 指向的目录不存在。"""
    marker = Path(root) / ".git"
    if not marker.is_file():
        return False
    try:
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False
    if not text.lower().startswith("gitdir:"):
        return False
    target = text.split(":", 1)[1].strip()
    path = Path(target)
    if not path.is_absolute():
        path = (Path(root) / path).resolve()
    return not path.exists()


def discover_in(root: Path, max_depth: int = 4, limit: int = 2000) -> list[Path]:
    """递归找 root 下带 team-dev.json / CMakePresets.json 的工程目录。"""
    root = Path(root)
    if not root.is_dir():
        return []
    found: list[Path] = []
    visited = 0
    for current, dirs, files in os.walk(root):
        rel = Path(current).relative_to(root)
        if len(rel.parts) > max_depth:
            dirs[:] = []
            continue
        dirs[:] = [item for item in dirs
                   if item not in DISCOVERY_SKIP and not item.startswith(".")]
        visited += 1
        if visited > limit:
            break
        if "team-dev.json" in files or "CMakePresets.json" in files:
            found.append(Path(current).resolve())
            dirs[:] = []      # 工程目录内部不再往下找
    return sorted(found)


class Registry:
    """products.json 的加载器；同时负责对账（扫盘发现未登记工程）。"""

    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.base_dir = self.path.parent
        self.data = load_json(self.path) or {"products": []}

    def records(self) -> list[dict]:
        return list(self.data.get("products", []))

    def product_roots(self) -> list[Path]:
        return [(self.base_dir / rec["path"]).resolve() for rec in self.records()]

    def load(self) -> tuple[list[Product], list[str]]:
        products: list[Product] = []
        problems: list[str] = []
        discovered = self.discover_unregistered()
        by_name: dict[str, list[Path]] = {}
        for path in discovered:
            by_name.setdefault(path.name.casefold(), []).append(path)
        for rec in self.records():
            root = (self.base_dir / rec.get("path", "")).resolve()
            if not root.is_dir():
                name = Path(rec.get("path", "")).name.casefold()
                candidates = by_name.get(name) or []
                if len(candidates) == 1:
                    root = candidates[0]
                    problems.append(
                        f"{rec.get('id')}：原路径不存在，已按目录名定位到 {root}")
                else:
                    problems.append(f"{rec.get('id', root.name)}：目录不存在 {root}")
                    for candidate in candidates:
                        problems.append(f"  同名候选：{candidate}")
                    continue
            if broken_worktree(root):
                problems.append(f"{rec.get('id', root.name)}：工作树链接失效，已跳过"
                                f"（{root / '.git'} 指向的仓库不存在）")
                continue
            try:
                products.append(load_product(root, rec))
            except (OSError, ValueError, KeyError, TypeError) as error:
                problems.append(f"{rec.get('id', root.name)}：加载失败 {error}")
        return products, problems

    def save(self, records: list[dict]) -> None:
        """写回 products.json（原子写；保留 schemaVersion 与说明）。"""
        data = {
            "schemaVersion": 1,
            "_comment": self.data.get("_comment", ""),
            "products": records,
        }
        temp = self.path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.path)
        self.data = data

    def sync_loaded_kinds(self, products: list[Product]) -> list[str]:
        """把工程实际类型写回 products.json（例如分支更新后 git-only → team-dev）。"""
        by_id = {product.id: product for product in products}
        records = self.records()
        changed: list[str] = []
        for record in records:
            product = by_id.get(record.get("id"))
            if product is None or record.get("kind") == product.kind:
                continue
            record["kind"] = product.kind
            changed.append(product.id)
            if record.get("note") == "当前没有 CMake 配置" and product.kind != "git-only":
                record["note"] = ""
        if changed:
            self.save(records)
        return changed

    def relative_path(self, root: Path) -> str:
        root = Path(root).resolve()
        try:
            return root.relative_to(self.base_dir).as_posix()
        except ValueError:
            return root.as_posix()

    def infer_record(self, root: Path) -> dict:
        """按目录内容猜一条登记记录：有 team-dev.json 就是 team-dev，否则 presets-only。"""
        root = Path(root).resolve()
        kind = "team-dev" if (root / "team-dev.json").is_file() else "presets-only"
        return {
            "id": root.name,
            "displayName": root.name,
            "path": self.relative_path(root),
            "kind": kind,
            "note": "",
        }

    def scan_roots(self) -> list[Path]:
        """产物扫描复用的根目录（工具自身 + 上两层，跳过盘符根/主目录）。"""
        return self._scan_roots()

    def _scan_roots(self) -> list[Path]:
        """工具的上一层、上两层 + 自身，逐层放宽；跳过盘符根和用户主目录。"""
        home = Path.home().resolve()
        blocked = {Path(home.anchor), home, home.parent}
        roots: list[Path] = []
        seen: set[Path] = set()
        for base in (self.base_dir, self.base_dir.parent, self.base_dir.parent.parent):
            base = base.resolve()
            if base in seen or base in blocked or base == Path(base.anchor):
                continue
            seen.add(base)
            roots.append(base)
        return roots

    def discover_unregistered(self, max_depth: int = 4) -> list[Path]:
        """在工具附近的几层目录里递归找未登记的 CMake 工程。"""
        known = {str(path) for path in self.product_roots()}
        found: list[Path] = []
        seen: set[str] = set()
        for root in self._scan_roots():
            for path in discover_in(root, max_depth=max_depth):
                key = str(path)
                if key in known or key in seen or path == self.base_dir.resolve():
                    continue
                if broken_worktree(path):
                    continue
                seen.add(key)
                found.append(path)
        return found


def source_signature(registry: Registry) -> tuple:
    """工程里会改变产品/目标/合并结果的源文件快照，用来发现外部更新。"""
    stamps: list[tuple] = []
    def add(path: Path) -> None:
        try:
            stat = path.stat()
        except OSError:
            return
        stamps.append((str(path), stat.st_mtime_ns, stat.st_size))
    add(registry.path)
    for record in registry.records():
        root = (registry.base_dir / record.get("path", "")).resolve()
        if not root.is_dir():
            continue
        for relative in ("team-dev.json", "CMakePresets.json", "CMakeLists.txt",
                         "tools/setup/toolchain.lock.json"):
            add(root / relative)
        cmake_dir = root / "cmake"
        if cmake_dir.is_dir():
            for path in sorted(cmake_dir.rglob("*.cmake")):
                add(path)
        for current, dirs, files in os.walk(root):
            dirs[:] = [name for name in dirs
                       if name not in DISCOVERY_SKIP and not name.startswith(".")]
            for name in files:
                if name.lower().endswith(".ld"):
                    add(Path(current) / name)
    return tuple(stamps)
