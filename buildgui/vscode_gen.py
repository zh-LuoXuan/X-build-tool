"""生成 VS Code 配置：CMakePresets.json / .vscode/tasks.json / .vscode/launch.json。

设计（2026-12 共识）：
- 优化等级写进**新追加**的 `<variant>-debug-<tag>` preset（继承 base，独立构建目录），
  团队默认的 `<variant>-debug` 不动；
- launch / tasks 采用**合并**：保留现有条目，只替换本工具生成过的名字；
- 每次写盘前备份，生成过的名字记在 .gui-state.json 里，支持「恢复备份」和「清理本工具生成项」。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import model

VALID_LEVELS = ("-O0", "-O1", "-O2", "-O3", "-Og", "-Os", "-Ofast")
VALID_PROFILES = ("Debug", "Release")
LEVEL_RE = re.compile(r"^-O(?:[0-3]|g|s|fast)$")
TAG = "[botyard-gui]"

PRESETS_FILE = "CMakePresets.json"
TASKS_FILE = ".vscode/tasks.json"
LAUNCH_FILE = ".vscode/launch.json"
MANAGED = (PRESETS_FILE, TASKS_FILE, LAUNCH_FILE)


def normalize_level(text: str) -> str | None:
    value = (text or "").strip()
    if not value:
        return None
    if not value.startswith("-"):
        value = "-" + value
    return value if LEVEL_RE.match(value) else None


def level_tag(level: str) -> str:
    return level.lstrip("-")


@dataclass
class VariantOption:
    variant: str
    level: str
    lto: bool = False
    printf_float: bool = True
    attach: bool = True
    run_to_entry: str = "main"
    profile: str = "Debug"


@dataclass
class Plan:
    files: dict[Path, str] = field(default_factory=dict)
    cfg_files: dict[Path, str] = field(default_factory=dict)
    presets: list[str] = field(default_factory=list)
    tasks: list[str] = field(default_factory=list)
    launches: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.files


# ---------------------------------------------------------------- 产品上下文

@dataclass
class ProductContext:
    root: Path
    presets_doc: dict
    team_dev: dict | None
    variant_variable: str
    project: str
    opt_variable: str | None
    default_level: str
    variants: list[str]
    base_preset_of: dict[str, str]
    artifact_of: dict[str, str]
    binary_template: str


def _read_cmake_opt(root: Path) -> tuple[str | None, str | None]:
    """从 CMakeLists.txt 里找 `set(<VAR> "-O..." CACHE STRING)` 的变量名与默认值。"""
    path = root / "CMakeLists.txt"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    match = re.search(r"set\(\s*(\w*OPT\w*)\s+\"(-O[\w]+)\"[^)]*CACHE", text, re.IGNORECASE)
    if not match:
        return None, None
    return match.group(1), match.group(2)


def _opt_from_cache_vars(cache_vars: dict) -> str | None:
    for key, value in cache_vars.items():
        if isinstance(value, str) and value.startswith("-O") and "OPT" in key.upper():
            return key
    return None


def load_context(product) -> ProductContext:
    root = Path(product.root)
    presets_doc = model.load_json(root / PRESETS_FILE) or {"configurePresets": []}
    team_dev = model.load_json(root / "team-dev.json")

    registry_var = product.registry.get("optimizationVariable") if product.registry else None
    cmake_var, cmake_default = _read_cmake_opt(root)

    opt_variable = registry_var or None
    if opt_variable is None and team_dev:
        for profile in team_dev.get("profiles", []):
            opt_variable = _opt_from_cache_vars(profile.get("cacheVariables", {}))
            if opt_variable:
                break
    if opt_variable is None:
        for preset in presets_doc.get("configurePresets", []):
            found = _opt_from_cache_vars(preset.get("cacheVariables", {}))
            if found:
                opt_variable = found
                break
    if opt_variable is None:
        opt_variable = cmake_var

    variant_variable = (team_dev or {}).get("variantVariable", "BOTYARD_VARIANT")
    project = (team_dev or {}).get("project") or root.name

    base_preset_of: dict[str, str] = {}
    artifact_of: dict[str, str] = {}
    variants: list[str] = []
    if team_dev:
        for variant in team_dev.get("variants", []):
            name = variant["name"]
            variants.append(name)
            base_preset_of[name] = name + "-debug"
            artifact_of[name] = variant.get("artifactName") or f"{project}-{name}"
    else:
        for preset in presets_doc.get("configurePresets", []):
            if preset.get("hidden"):
                continue
            name = preset["name"]
            if name == "all":
                continue
            variants.append(name)
            base_preset_of[name] = name
            artifact_of[name] = name

    default_level = "-O0"
    found = False
    if opt_variable:
        index = model.preset_index(presets_doc)
        for variant in variants:
            base = base_preset_of.get(variant, "")
            cache = model.cache_variables_of(index, base) if base in index else {}
            value = cache.get(opt_variable)
            if isinstance(value, str) and LEVEL_RE.match(value):
                default_level = value
                found = True
                break
    if not found and cmake_default and LEVEL_RE.match(cmake_default):
        default_level = cmake_default

    template = model.binary_template_of(presets_doc, "base") or \
        "${sourceDir}/build/${hostSystemName}/${presetName}"

    return ProductContext(
        root=root,
        presets_doc=presets_doc,
        team_dev=team_dev,
        variant_variable=variant_variable,
        project=project,
        opt_variable=opt_variable,
        default_level=default_level,
        variants=variants,
        base_preset_of=base_preset_of,
        artifact_of=artifact_of,
        binary_template=template,
    )


# ---------------------------------------------------------------- 命名

def _profile_key(profile: str) -> str:
    key = (profile or "Debug").strip().lower().replace(" ", "-")
    return key or "debug"


def preset_name(variant: str, level: str, profile: str = "Debug") -> str:
    tag = level_tag(level)
    key = _profile_key(profile)
    if key == "debug":
        return f"{variant}-debug-{tag}"
    return f"{variant}-{key}-{tag}"


def launch_name(variant: str, level: str, attach: bool = False,
                profile: str = "Debug") -> str:
    suffix = "连接现有固件" if attach else "烧写并调试"
    return f"{variant} [{(profile or 'Debug').strip()} {level_tag(level)}] — {suffix}"


def boot_launch_name(preset: str, attach: bool = False) -> str:
    suffix = "连接现有固件" if attach else "烧写并调试"
    return f"{preset} — {suffix}"


def elf_name_for(ctx: ProductContext, variant: str, preset: str, base: str) -> str:
    folder = model.expand_binary_template(ctx.binary_template, ctx.root, base) / "bin"
    if folder.is_dir():
        for candidate in sorted(folder.glob("*.elf")):
            return candidate.name
    artifact = ctx.artifact_of.get(variant, preset)
    return f"{artifact}.debug.elf"


# ---------------------------------------------------------------- 生成内容

def _configure_preset(ctx: ProductContext, option: VariantOption) -> dict:
    preset = preset_name(option.variant, option.level, option.profile)
    profile = (option.profile or "Debug").strip()
    cache = {
        ctx.variant_variable: option.variant,
        "CMAKE_BUILD_TYPE": profile,
        "BOTYARD_ENABLE_LTO": "ON" if option.lto else "OFF",
        "BOTYARD_PRINTF_FLOAT": "ON" if option.printf_float else "OFF",
    }
    if ctx.opt_variable:
        cache[ctx.opt_variable] = option.level
    return {
        "name": preset,
        "inherits": "base",
        "displayName": f"{option.variant} [{profile} {level_tag(option.level)}]",
        "description": (f"{TAG} {profile} 档，优化 {option.level}，"
                        f"LTO {'开' if option.lto else '关'}，"
                        f"printf 浮点 {'开' if option.printf_float else '关'}"),
        "cacheVariables": cache,
        "vendor": {"botyard": {"generated": True, "level": option.level,
                               "variant": option.variant, "profile": profile}},
    }


def _tasks(ctx: ProductContext, preset: str) -> list[dict]:
    env = {"BOTYARD_TOOLCHAIN_ROOT": "${config:botyard.toolchainRoot}"}
    return [
        {
            "label": f"configure {preset}",
            "type": "process",
            "command": "${config:cmake.cmakePath}",
            "args": ["--preset", preset],
            "options": {"cwd": "${workspaceFolder}", "env": env},
            "problemMatcher": [],
        },
        {
            "label": f"build {preset}",
            "type": "process",
            "command": "${config:cmake.cmakePath}",
            "args": ["--build", "--preset", preset],
            "options": {"cwd": "${workspaceFolder}", "env": env},
            "dependsOn": f"configure {preset}",
            "problemMatcher": ["$gcc"],
            "group": "build",
        },
    ]


def _launch_entries(ctx: ProductContext, option: VariantOption, preset: str, elf: str,
                    cfg_ref: str) -> list[dict]:
    windows = {"executable": f"${{workspaceFolder}}/build/Windows/{preset}/bin/{elf}"}
    common = {
        "type": "cortex-debug",
        "servertype": "openocd",
        "cwd": "${workspaceFolder}",
        "executable": f"${{workspaceFolder}}/build/Linux/{preset}/bin/{elf}",
        "windows": windows,
        "configFiles": [cfg_ref],
    }
    launch = {
        "name": launch_name(option.variant, option.level, attach=False,
                            profile=option.profile),
        **common,
        "request": "launch",
        "preLaunchTask": f"build {preset}",
        "runToEntryPoint": option.run_to_entry or "main",
    }
    entries = [launch]
    if option.attach:
        entries.append({
            "name": launch_name(option.variant, option.level, attach=True,
                                profile=option.profile),
            **common,
            "request": "attach",
        })
    return entries


def _cfg_ref(product, ctx: ProductContext, preset: str, cache_dir: Path,
             plan: Plan) -> str:
    """工程自带 cfg 用相对路径；没有就生成到缓存目录并用绝对路径。"""
    debug = product.debug
    if debug.cfg_path and Path(debug.cfg_path).is_file():
        rel = Path(debug.cfg_path).resolve().relative_to(ctx.root.resolve())
        return "${workspaceFolder}/" + rel.as_posix()
    target = (cache_dir / "openocd" / f"{product.id}-{preset}.cfg").resolve()
    from .commands import openocd_cfg_text
    plan.cfg_files[target] = openocd_cfg_text(debug)
    return target.as_posix()


# ---------------------------------------------------------------- 计划构建

def _load_json_or(path: Path, default: dict) -> dict:
    data = model.load_json(path)
    return data if isinstance(data, dict) else json.loads(json.dumps(default))


def _dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _strip(names: list[str], items: list[dict], key: str) -> list[dict]:
    wanted = set(names)
    return [item for item in items if item.get(key) not in wanted]


def _settings_warning(root: Path, need_tasks: bool) -> str | None:
    """F5 构建依赖 .vscode/settings.json 里的 cmake / toolchain 设置。"""
    if not need_tasks:
        return None
    path = root / ".vscode" / "settings.json"
    if not path.is_file():
        return ("缺少 .vscode/settings.json：工具会在生成时尝试自动补写；"
                "若仍失败，去「环境」页确认工具链已装好")
    data = model.load_json(path) or {}
    missing = [key for key in ("cmake.cmakePath", "botyard.toolchainRoot")
               if not (data.get(key) if isinstance(data, dict) else None)]
    if missing:
        return (f".vscode/settings.json 缺少 {', '.join(missing)}："
                "工具会在生成时尝试自动补写；若仍失败，去「环境」页检查工具链")
    return None


def build_plan(product, options: list[VariantOption], state: dict,
               cache_dir: Path) -> Plan:
    ctx = load_context(product)
    plan = Plan()
    record = state.get("vscode", {}).get(product.id, {})

    presets_doc = json.loads(json.dumps(ctx.presets_doc))
    presets_doc.setdefault("configurePresets", [])
    presets_doc.setdefault("buildPresets", [])

    if ctx.team_dev is None or not ctx.opt_variable:
        # 不支持自定义优化等级的产品：只生成 launch（复用现有 preset）
        plan.warnings.append("该工程没有可编辑的优化变量，只生成 launch.json（不新增 preset/task）")
        return _boot_plan(product, ctx, plan, state, cache_dir)

    old_presets = record.get("presets", [])
    presets_doc["configurePresets"] = _strip(old_presets, presets_doc["configurePresets"], "name")
    presets_doc["buildPresets"] = _strip(old_presets, presets_doc["buildPresets"], "name")
    presets_doc.setdefault("testPresets", [])
    presets_doc["testPresets"] = _strip(old_presets, presets_doc["testPresets"], "name")

    tasks_doc = _load_json_or(ctx.root / TASKS_FILE, {"version": "2.0.0", "tasks": []})
    tasks_doc.setdefault("tasks", [])
    tasks_doc["tasks"] = _strip(record.get("tasks", []), tasks_doc["tasks"], "label")

    launch_doc = _load_json_or(ctx.root / LAUNCH_FILE, {"version": "0.2.0", "configurations": []})
    launch_doc.setdefault("configurations", [])
    launch_doc["configurations"] = _strip(record.get("launches", []),
                                          launch_doc["configurations"], "name")

    for option in options:
        level = normalize_level(option.level)
        if level is None:
            plan.warnings.append(f"{option.variant}：优化等级 {option.level!r} 不合法，已跳过")
            continue
        base = ctx.base_preset_of.get(option.variant)
        if base is None:
            plan.warnings.append(f"{option.variant}：没有对应的 -debug preset，已跳过")
            continue
        preset = preset_name(option.variant, level, option.profile)
        elf = elf_name_for(ctx, option.variant, preset, base)
        cfg = _cfg_ref(product, ctx, preset, cache_dir, plan)
        presets_doc["configurePresets"].append(_configure_preset(ctx, option))
        presets_doc["buildPresets"].append({"name": preset, "configurePreset": preset,
                                            "vendor": {"botyard": {"generated": True}}})
        tasks_doc["tasks"].extend(_tasks(ctx, preset))
        entries = _launch_entries(ctx, option, preset, elf, cfg)
        launch_doc["configurations"].extend(entries)
        plan.presets.append(preset)
        plan.tasks.extend([f"configure {preset}", f"build {preset}"])
        plan.launches.extend(entry["name"] for entry in entries)

    plan.files[ctx.root / PRESETS_FILE] = _dump(presets_doc)
    plan.files[ctx.root / TASKS_FILE] = _dump(tasks_doc)
    plan.files[ctx.root / LAUNCH_FILE] = _dump(launch_doc)

    changed = _team_dev_modified(ctx.root)
    if changed:
        plan.warnings.append("CMakePresets.json 与 team-dev 记录不一致（可能被手改过），生成前请先备份")
    settings_warning = _settings_warning(ctx.root, need_tasks=bool(plan.tasks))
    if settings_warning:
        plan.warnings.append(settings_warning)
    return plan


def _boot_plan(product, ctx: ProductContext, plan: Plan, state: dict,
               cache_dir: Path) -> Plan:
    """没有优化变量的工程：复用现有 preset 生成 task/launch，不新增 preset。"""
    launch_doc = _load_json_or(ctx.root / LAUNCH_FILE, {"version": "0.2.0", "configurations": []})
    launch_doc.setdefault("configurations", [])
    tasks_doc = _load_json_or(ctx.root / TASKS_FILE, {"version": "2.0.0", "tasks": []})
    tasks_doc.setdefault("tasks", [])
    record = state.get("vscode", {}).get(product.id, {})
    launch_doc["configurations"] = _strip(record.get("launches", []),
                                          launch_doc["configurations"], "name")
    tasks_doc["tasks"] = _strip(record.get("tasks", []), tasks_doc["tasks"], "label")
    existing = {item.get("name") for item in ctx.presets_doc.get("configurePresets", [])}
    for variant in ctx.variants:
        entry = product.entry(variant)
        if entry is None:
            continue
        preset = ctx.base_preset_of.get(variant, variant)
        if preset not in existing:
            plan.warnings.append(f"{variant}：CMakePresets.json 里没有 {preset}，跳过")
            continue
        elfs = model.list_elfs(entry.binary_dir)
        elf = elfs[0].name if elfs else f"{preset}.debug.elf"
        cfg = _cfg_ref(product, ctx, preset, cache_dir, plan)
        # 这类工程的 binaryDir 没有 hostSystemName 这一层
        binary_rel = Path(entry.binary_dir).resolve().relative_to(ctx.root.resolve()).as_posix()
        tasks_doc["tasks"].extend(_tasks(ctx, preset))
        plan.tasks.extend([f"configure {preset}", f"build {preset}"])
        for attach in (False, True):
            configuration = {
                "name": boot_launch_name(preset, attach),
                "type": "cortex-debug",
                "servertype": "openocd",
                "cwd": "${workspaceFolder}",
                "executable": f"${{workspaceFolder}}/{binary_rel}/bin/{elf}",
                "configFiles": [cfg],
                "request": "attach" if attach else "launch",
            }
            if not attach:
                configuration["runToEntryPoint"] = "main"
                configuration["preLaunchTask"] = f"build {preset}"
            launch_doc["configurations"].append(configuration)
            plan.launches.append(configuration["name"])
    plan.files[ctx.root / TASKS_FILE] = _dump(tasks_doc)
    settings_path = ctx.root / ".vscode" / "settings.json"
    settings = model.load_json(settings_path) if settings_path.is_file() else {}
    missing = [key for key in ("cortex-debug.openocdPath", "cortex-debug.gdbPath")
               if not (settings.get(key) if isinstance(settings, dict) else None)]
    if missing:
        plan.warnings.append(
            "缺少 .vscode/settings.json 里的 " + "、".join(missing) +
            "：工具会尝试自动补写；若仍失败，去「环境」页确认工具链已装好")
    plan.files[ctx.root / LAUNCH_FILE] = _dump(launch_doc)
    return plan


def _team_dev_modified(root: Path) -> bool:
    state = model.load_json(root / ".team-dev-version.json") or {}
    expected = (state.get("sha256") or {}).get(PRESETS_FILE)
    if not expected:
        return False
    try:
        data = (root / PRESETS_FILE).read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return False
    return hashlib.sha256(data).hexdigest() != expected


# ---------------------------------------------------------------- 写盘 / 恢复

def _backup_path(path: Path, backup_dir: Path, stamp: str) -> Path:
    return backup_dir / f"{path.name}.{stamp}.bak"


def _gui_cfg_ref(product, cache_dir: Path, stem: str) -> str:
    from .commands import openocd_cfg_text
    debug = product.debug
    root = Path(product.root).resolve()
    if debug.cfg_path and Path(debug.cfg_path).is_file():
        rel = Path(debug.cfg_path).resolve().relative_to(root)
        return "${workspaceFolder}/" + rel.as_posix()
    target = (cache_dir / "openocd" / f"{product.id}-{stem}.cfg").resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(openocd_cfg_text(debug), encoding="utf-8")
    return target.as_posix()


def ensure_debug_config(product, entry, cache_dir: Path,
                        state: dict) -> tuple[str | None, str | None]:
    """给「GUI 调试」写一条 launch 配置：直接烧当前 ELF，带源码调试。

    不生成 build 任务（编译和烧录由 GUI 负责），所以没有 preLaunchTask。
    返回 (配置名, 错误说明)。
    """
    elfs = model.list_elfs(entry.binary_dir)
    if not elfs:
        return None, f"没有可调试的 ELF：{entry.binary_dir} /bin，先编译一次"
    elf = elfs[0].name
    launch_path = Path(product.root) / LAUNCH_FILE
    launch_doc = _load_json_or(launch_path, {"version": "0.2.0", "configurations": []})
    launch_doc.setdefault("configurations", [])

    record = state.setdefault("vscode_debug", {}).setdefault(product.id, {"launches": []})
    launch_doc["configurations"] = _strip(record.get("launches", []),
                                          launch_doc["configurations"], "name")
    name = f"[Botyard] {entry.variant} — 烧写并调试"
    cfg = _gui_cfg_ref(product, cache_dir, entry.preset)
    preset = entry.preset
    # 用 preset 实际的 binary_dir（相对产品根目录）；bootloader 等的 binaryDir 是
    # build/<preset>，没有 Windows/Linux 这一层，不能写死 build/Windows/<preset>。
    try:
        binary_rel = Path(entry.binary_dir).resolve().relative_to(
            Path(product.root).resolve()).as_posix()
    except ValueError:
        binary_rel = f"build/Windows/{preset}"
    executable_rel = f"{binary_rel}/bin/{elf}"
    configuration = {
        "name": name,
        "type": "cortex-debug",
        "request": "launch",
        "servertype": "openocd",
        "cwd": "${workspaceFolder}",
        "executable": f"${{workspaceFolder}}/{executable_rel}",
    }
    if "/Windows/" in f"/{executable_rel}":
        win_rel = executable_rel
        linux_rel = executable_rel.replace("/Windows/", "/Linux/", 1)
        configuration["executable"] = f"${{workspaceFolder}}/{linux_rel}"
        configuration["windows"] = {"executable": f"${{workspaceFolder}}/{win_rel}"}
    configuration.update({
        "configFiles": [cfg],
        "runToEntryPoint": "main",
    })
    launch_doc["configurations"].append(configuration)
    record["launches"] = [name]

    launch_path.parent.mkdir(parents=True, exist_ok=True)
    if launch_path.is_file():
        previous = record.get("backup")
        if not (previous and Path(previous).is_file()):
            backup_dir = cache_dir / "backups" / product.id
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f"launch.json.gui-{time.strftime('%Y%m%d-%H%M%S')}.bak"
            shutil.copy2(launch_path, backup)
            record["backup"] = str(backup)
    launch_path.write_text(_dump(launch_doc), encoding="utf-8")
    return name, None


def remove_debug_configs(product, state: dict) -> int:
    record = state.get("vscode_debug", {}).get(product.id)
    if not record or not record.get("launches"):
        return 0
    launch_path = Path(product.root) / LAUNCH_FILE
    if not launch_path.is_file():
        return 0
    launch_doc = _load_json_or(launch_path, {"version": "0.2.0", "configurations": []})
    before = len(launch_doc.get("configurations", []))
    launch_doc["configurations"] = _strip(record["launches"],
                                          launch_doc["configurations"], "name")
    removed = before - len(launch_doc["configurations"])
    if removed:
        launch_path.write_text(_dump(launch_doc), encoding="utf-8")
    record["launches"] = []
    return removed


PRESET_NAME = re.compile(r"-[A-Za-z0-9_-]+-(O0|O1|O2|O3|Og|Os|Ofast)$")


def is_tool_preset(name: str) -> bool:
    """本工具追加的 preset 命名：<变体>-debug-<优化等级>；团队只有 <变体> 和 <变体>-debug。"""
    return bool(PRESET_NAME.search(name or ""))


TAG_VENDOR = "botyard"


def _has_tag(item: dict) -> bool:
    vendor = item.get("vendor")
    if not isinstance(vendor, dict):
        return False
    payload = vendor.get(TAG_VENDOR)
    return bool(payload.get("generated")) if isinstance(payload, dict) else False


def _tag_item(item: dict) -> None:
    vendor = item.setdefault("vendor", {})
    payload = vendor.setdefault(TAG_VENDOR, {})
    payload["generated"] = True


def generated_presets(product, state: dict | None = None, backup_dir: Path | None = None) -> set[str]:
    """返回带「追加」标签（vendor.botyard.generated）的 preset 名。

    只认标签；名字像 <变体>-debug-<等级> 但还没标签的旧条目，第一次遇到时补标签
    （写前备份），团队 preset 永远不带这个标签。
    """
    path = Path(product.root) / PRESETS_FILE
    doc = _load_json_or(path, {"configurePresets": []})
    tagged: set[str] = set()
    legacy: list[dict] = []
    record = ((state or {}).get("vscode", {}).get(product.id) or {}).get("presets", [])
    record_names = {name for name in record if isinstance(name, str)}
    for item in doc.get("configurePresets", []):
        name = item.get("name") or ""
        if _has_tag(item):
            tagged.add(name)
        elif name in record_names or is_tool_preset(name):
            legacy.append(item)
    if legacy and backup_dir:
        _backup_file(path, backup_dir)
        legacy_names = {item.get("name") for item in legacy}
        for item in legacy:
            _tag_item(item)
        for item in doc.get("buildPresets", []) or []:
            if item.get("name") in legacy_names:
                _tag_item(item)
        path.write_text(_dump(doc), encoding="utf-8")
        tagged.update(legacy_names)
    return tagged


def _backup_file(path: Path, backup_dir: Path) -> None:
    if not path.is_file():
        return
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup_dir / f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak")


def remove_preset(product, preset: str, state: dict, backup_dir: Path,
                  emit=None) -> int:
    """删除本工具追加的某一个 preset（连同 buildPreset、对应 task 和 launch 配置）。

    只删名字对得上的条目；工程原有配置、其他追加项都不动。
    返回删除的条目数。
    """
    emit = emit or (lambda text, tag="out": None)
    root = Path(product.root)
    removed = 0
    removed_launches: list[str] = []

    presets_path = root / PRESETS_FILE
    if presets_path.is_file():
        doc = _load_json_or(presets_path, {"configurePresets": []})
        changed = False
        for key in ("configurePresets", "buildPresets", "testPresets"):
            items = doc.get(key, [])
            kept = [item for item in items if item.get("name") != preset]
            if len(kept) != len(items):
                doc[key] = kept
                removed += len(items) - len(kept)
                changed = True
        if changed:
            _backup_file(presets_path, backup_dir)
            presets_path.write_text(_dump(doc), encoding="utf-8")
            emit(f"已从 {PRESETS_FILE} 删除 {preset}", "info")

    tasks_path = root / TASKS_FILE
    if tasks_path.is_file():
        doc = _load_json_or(tasks_path, {"version": "2.0.0", "tasks": []})
        labels = {f"configure {preset}", f"build {preset}"}
        items = doc.get("tasks", [])
        kept = [item for item in items if item.get("label") not in labels]
        if len(kept) != len(items):
            doc["tasks"] = kept
            removed += len(items) - len(kept)
            _backup_file(tasks_path, backup_dir)
            tasks_path.write_text(_dump(doc), encoding="utf-8")
            emit(f"已从 tasks.json 删除对应任务", "info")

    launch_path = root / LAUNCH_FILE
    if launch_path.is_file():
        doc = _load_json_or(launch_path, {"version": "0.2.0", "configurations": []})

        def belongs(item: dict) -> bool:
            if item.get("preLaunchTask") == f"build {preset}":
                return True
            windows = (item.get("windows") or {}).get("executable", "")
            return f"/{preset}/" in item.get("executable", "") or f"/{preset}/" in windows

        items = doc.get("configurations", [])
        kept = [item for item in items if not belongs(item)]
        if len(kept) != len(items):
            removed_launches = [item.get("name", "") for item in items if belongs(item)]
            doc["configurations"] = kept
            removed += len(items) - len(kept)
            _backup_file(launch_path, backup_dir)
            launch_path.write_text(_dump(doc), encoding="utf-8")
            emit(f"已从 launch.json 删除 {len(removed_launches)} 条配置", "info")

    record = state.get("vscode", {}).get(product.id)
    if record:
        record["presets"] = [name for name in record.get("presets", []) if name != preset]
        record["tasks"] = [name for name in record.get("tasks", [])
                           if name not in (f"configure {preset}", f"build {preset}")]
        record["launches"] = [name for name in record.get("launches", [])
                              if name not in removed_launches]
    debug_record = state.get("vscode_debug", {}).get(product.id)
    if debug_record and removed_launches:
        debug_record["launches"] = [name for name in debug_record.get("launches", [])
                                    if name not in removed_launches]
    return removed


def apply_plan(product, plan: Plan, state: dict, emit, backup_dir: Path | None = None) -> dict:
    """写盘并把生成记录合并进 state（返回该产品的记录）。

    备份默认放到 <工具缓存>/backups/<产品>/，不往产品工程里丢 .bak 文件。
    """
    record = state.setdefault("vscode", {}).setdefault(product.id, {})
    record["presets"] = plan.presets
    record["tasks"] = plan.tasks
    record["launches"] = plan.launches
    record.setdefault("backups", {})

    if backup_dir is None:
        from .state import cache_dir
        backup_dir = cache_dir() / "backups" / product.id
    backup_dir = Path(backup_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    for path in plan.cfg_files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(plan.cfg_files[path], encoding="utf-8")

    for path, content in plan.files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            try:
                relative = path.resolve().relative_to(product.root.resolve()).as_posix()
            except ValueError:
                relative = path.name
            # 只保留“第一次生成之前”的备份：反复生成不会把自己的输出当成原始文件
            previous = record["backups"].get(relative)
            if not (previous and Path(previous).is_file()):
                backup_dir.mkdir(parents=True, exist_ok=True)
                backup = _backup_path(path, backup_dir, stamp)
                shutil.copy2(path, backup)
                record["backups"][relative] = str(backup)
                emit(f"已备份 {relative} -> {backup}", "info")
        path.write_text(content, encoding="utf-8")
        emit(f"已写入 {path}", "ok")
    return record


def restore_backups(product, state: dict, emit) -> int:
    record = state.get("vscode", {}).get(product.id)
    if not record or not record.get("backups"):
        emit("没有可恢复的备份", "warn")
        return 1
    root = Path(product.root)
    restored = 0
    for relative, backup in list(record["backups"].items()):
        target = root / relative
        source = Path(backup)
        if not source.is_file():
            emit(f"备份不存在：{backup}", "warn")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        emit(f"已恢复 {relative}（来自 {source.name}）", "ok")
        restored += 1
    record["backups"] = {}
    record["presets"] = []
    record["tasks"] = []
    record["launches"] = []
    return 0 if restored else 1


def cleanup_generated(product, state: dict, emit) -> int:
    """按记录删掉本工具加进去的 preset/task/launch（不动备份，也不动别人的条目）。"""
    record = state.get("vscode", {}).get(product.id)
    if not record or not any(record.get(key) for key in ("presets", "tasks", "launches")):
        emit("没有本工具生成的条目", "info")
        return 1
    root = Path(product.root)
    removed = 0

    presets_path = root / PRESETS_FILE
    presets_doc = _load_json_or(presets_path, {"configurePresets": []})
    for key in ("configurePresets", "buildPresets", "testPresets"):
        items = presets_doc.get(key, [])
        before = len(items)
        presets_doc[key] = _strip(record.get("presets", []), items, "name")
        removed += before - len(presets_doc[key])
    if removed:
        presets_path.write_text(_dump(presets_doc), encoding="utf-8")

    tasks_path = root / TASKS_FILE
    if tasks_path.is_file():
        tasks_doc = _load_json_or(tasks_path, {"version": "2.0.0", "tasks": []})
        before = len(tasks_doc.get("tasks", []))
        tasks_doc["tasks"] = _strip(record.get("tasks", []), tasks_doc["tasks"], "label")
        if len(tasks_doc["tasks"]) != before:
            removed += before - len(tasks_doc["tasks"])
            tasks_path.write_text(_dump(tasks_doc), encoding="utf-8")

    launch_path = root / LAUNCH_FILE
    if launch_path.is_file():
        launch_doc = _load_json_or(launch_path, {"version": "0.2.0", "configurations": []})
        before = len(launch_doc.get("configurations", []))
        launch_doc["configurations"] = _strip(record.get("launches", []),
                                              launch_doc["configurations"], "name")
        if len(launch_doc["configurations"]) != before:
            removed += before - len(launch_doc["configurations"])
            launch_path.write_text(_dump(launch_doc), encoding="utf-8")

    record["presets"] = []
    record["tasks"] = []
    record["launches"] = []
    removed += remove_debug_configs(product, state)
    emit(f"已清理本工具生成的 {removed} 个条目", "ok")
    return 0



