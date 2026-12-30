"""同步 botyard-skills：定位仓库、git 更新、同步产品配置/AGENTS、
更新 GUI 内置工具锁表、安装 agent skills。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import gitops, model
from .state import app_dir, cache_dir

SYNC_REL = Path("skills/active/keil-to-cmake/scripts/sync-project.py")
AGENT_REL = Path("skills/active/agent-rules/scripts/sync-agent-rules.py")
LOCK_REL = Path("skills/active/keil-to-cmake/assets/tools/setup/toolchain.lock.json")
INSTALL_REL = Path("scripts/install-skills.py")

SCAN_SKIP = {"build", "node_modules", ".git", ".venv", "venv", "__pycache__",
             ".idea", ".vscode"}
# sync-project.py 以退出码 2 拒绝覆盖本地修改/未托管文件时的错误格式
# （它要求人工复核后再显式加 --adopt）；工具检测到后会自动备份、--adopt 更新模板，
# 再把本地定制合并回来（见 _resolve_conflict），不跳过也不丢弃本地修改。
_CONFLICT_RE = re.compile(r"Locally modified or unmanaged file:\s*([^;\r\n]+)")


def is_skills_repo(path: Path) -> bool:
    try:
        return (Path(path) / SYNC_REL).is_file()
    except OSError:
        return False


def find_repo(roots: list[Path], override: str | None = None,
              max_depth: int = 4, limit: int = 3000) -> Path | None:
    """按内容找 botyard-skills 仓库；跳过旧名 team-dev-config 目录。"""
    if override:
        candidate = Path(override)
        if is_skills_repo(candidate):
            return candidate.resolve()
    found: list[Path] = []
    visited = 0
    for root in roots:
        try:
            base = Path(root).resolve()
        except OSError:
            continue
        if not base.is_dir():
            continue
        for current, dirs, _files in os.walk(base):
            current_path = Path(current)
            try:
                depth = len(current_path.relative_to(base).parts)
            except ValueError:
                continue
            if depth > max_depth:
                dirs[:] = []
                continue
            visited += 1
            if visited > limit:
                break
            if is_skills_repo(current_path):
                if current_path.name != "team-dev-config":
                    found.append(current_path)
                dirs[:] = []
                continue
            dirs[:] = [item for item in dirs
                       if item not in SCAN_SKIP and not item.startswith(".")
                       and item != "team-dev-config"]
        if visited > limit:
            break
    if not found:
        return None
    found.sort(key=lambda item: (item.name != "botyard-skills", len(str(item))))
    return found[0]


def find_old_dir(roots: list[Path]) -> Path | None:
    for root in roots:
        candidate = Path(root) / "team-dev-config"
        if is_skills_repo(candidate) and not is_skills_repo(Path(root) / "botyard-skills"):
            return candidate
    return None


def find_python() -> list[str] | None:
    candidates: list[list[str]] = []
    for name in ("python", "python3"):
        exe = shutil.which(name)
        if exe:
            candidates.append([exe])
    exe = shutil.which("py")
    if exe:
        candidates.append([exe, "-3"])
    for argv in candidates:
        try:
            out = subprocess.run([*argv, "--version"], capture_output=True, text=True,
                                 timeout=8, creationflags=model.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            continue
        text = (out.stdout or "") + (out.stderr or "")
        if out.returncode == 0 and "Python 3" in text:
            return argv
    return None


def run_python(python: list[str], script: Path, args: list[str], cwd: Path,
               timeout: int = 240) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([*python, "-B", str(script), *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout,
                          creationflags=model.CREATE_NO_WINDOW, env=env)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _emit_output(emit, out: str, err: str, code: int) -> None:
    for line in (out or "").splitlines():
        if line.strip():
            emit(line, "out" if code == 0 else "err")
    for line in (err or "").splitlines():
        if line.strip():
            emit(line, "err")


def _conflict_files(out: str, err: str) -> list[str]:
    """提取 sync-project.py 报出的本地修改/未托管文件列表（去重保序）。"""
    text = (out or "") + "\n" + (err or "")
    found: list[str] = []
    for match in _CONFLICT_RE.finditer(text):
        name = match.group(1).strip()
        if name and name not in found:
            found.append(name)
    return found


# ---------------------------------------------------------------- 冲突解决（保留本地定制）

def _normalized_digest(data: bytes) -> str:
    """与 sync-project.py 的 digest() 对齐：CRLF 归一化后算 sha256。"""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _load_json_doc(data: bytes) -> dict:
    """读取 JSON/JSONC（手改的 tasks/launch 可能带 // 注释或尾随逗号）。"""
    text = data.decode("utf-8-sig")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        from .vscode_workspace import _strip_jsonc
        doc = json.loads(_strip_jsonc(text))
    if not isinstance(doc, dict):
        raise ValueError("JSON 顶层不是对象")
    return doc


def _encode_json_doc(doc: dict, newline: str = "\n") -> bytes:
    """输出 JSON；newline 沿用本地文件原有换行风格，避免无意义的 CRLF/LF 差异。"""
    text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if newline != "\n":
        text = text.replace("\n", newline)
    return text.encode("utf-8")


def _merge_dict(base, override):
    """递归合并：override（本地）优先，base（新模板）补上本地没有的新字段。"""
    if isinstance(base, dict) and isinstance(override, dict):
        result = dict(base)
        for key, value in override.items():
            if key in result:
                result[key] = _merge_dict(result[key], value)
            else:
                result[key] = value
        return result
    return override


def _merge_tasks(gen: dict, local: dict) -> dict:
    """tasks.json：本地任务顺序与定制字段保留；新模板任务按 label 合并/补齐。"""
    gen_tasks = [item for item in gen.get("tasks", []) if isinstance(item, dict)]
    local_tasks = [item for item in local.get("tasks", []) if isinstance(item, dict)]
    gen_by_label = {item.get("label"): item for item in gen_tasks if item.get("label")}
    result: list = []
    seen: set = set()
    for item in local_tasks:
        label = item.get("label")
        if label in gen_by_label:
            result.append(_merge_dict(gen_by_label[label], item))
            seen.add(label)
        else:
            result.append(item)
    for item in gen_tasks:
        if item.get("label") not in seen:
            result.append(item)
    doc = _merge_dict(gen, local)
    doc["tasks"] = result
    return doc


def _launch_identity(item: dict) -> tuple:
    """launch.json 配置身份：request + 各平台 executable（忽略本地改名/加后缀）。"""
    exes = [str(item.get("executable", ""))]
    for key in ("windows", "linux", "osx"):
        sub = item.get(key)
        if isinstance(sub, dict) and sub.get("executable"):
            exes.append(str(sub["executable"]))
    return (str(item.get("request", "")),
            tuple(exe.replace("\\", "/").lower() for exe in exes))


def _merge_launches(gen: dict, local: dict) -> dict:
    """launch.json：同 request+executable 的本地配置覆盖新模板（保留名称/liveWatch 等），
    本地额外配置（如 ST-Link）全部保留，新模板新增的配置（如 attach）补在末尾。"""
    gen_items = [item for item in gen.get("configurations", []) if isinstance(item, dict)]
    local_items = [item for item in local.get("configurations", []) if isinstance(item, dict)]
    gen_by_key = {_launch_identity(item): item for item in gen_items}
    local_keys = {_launch_identity(item) for item in local_items}
    result: list = []
    for item in local_items:
        key = _launch_identity(item)
        if key in gen_by_key:
            result.append(_merge_dict(gen_by_key[key], item))
        else:
            result.append(item)
    for item in gen_items:
        if _launch_identity(item) not in local_keys:
            result.append(item)
    doc = _merge_dict(gen, local)
    doc["configurations"] = result
    return doc


def _merge_named_items(gen_items: list, local_items: list) -> list:
    """按 name 合并列表：同名的用新模板（拿到模板更新），本地独有的追加保留。"""
    generated = [item for item in gen_items if isinstance(item, dict)]
    names = {item.get("name") for item in generated if item.get("name")}
    result = list(generated)
    for item in local_items:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if name and name not in names:
            result.append(item)
    return result


def _merge_presets(gen: dict, local: dict) -> dict:
    """CMakePresets.json：模板管理的 preset 更新为新版；本地额外 preset（如
    X-build-tool 生成的 -Og 变体）保留。"""
    doc = _merge_dict(gen, local)
    for key in ("configurePresets", "buildPresets", "testPresets"):
        if key in gen or key in local:
            doc[key] = _merge_named_items(gen.get(key) or [], local.get(key) or [])
    return doc


def _previous_hashes(root: Path) -> dict[str, str]:
    state = root / ".team-dev-version.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    hashes = data.get("sha256") if isinstance(data, dict) else None
    if not isinstance(hashes, dict):
        return {}
    return {str(key): str(value) for key, value in hashes.items()}


def _collect_local_snapshots(python: list[str], sync_script: Path,
                             root: Path, conflicts: list[str]) -> dict[str, bytes]:
    """收集「相对上次同步被本地改过/未托管」的托管文件内容，供 adopt 后合并回去。

    先用 sync-project.py --check 列出所有待更新文件，再根据同步前的
    .team-dev-version.json 摘要判断哪些文件是本地改过的（摘要不一致或没有记录）；
    只保留这些文件的字节快照，单纯过期的模板文件不保留（让 --adopt 正常更新）。
    """
    previous = _previous_hashes(root)
    previous_lower = {key.lower(): value for key, value in previous.items()}
    candidates: list[Path] = []
    try:
        _code, out, _err = run_python(python, sync_script, [str(root), "--check"], root)
        for line in out.splitlines():
            text = line.strip()
            if text.startswith("Out of date: "):
                candidates.append(Path(text[len("Out of date: "):].strip()))
    except (OSError, subprocess.SubprocessError):
        pass
    candidates.extend(root / key for key in previous)
    candidates.extend(root / name.replace("\\", "/") for name in conflicts)
    root_resolved = root.resolve()
    snapshots: dict[str, bytes] = {}
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            path = candidate if candidate.is_absolute() else (root / candidate)
            path_resolved = path.resolve()
            if path_resolved in seen or not path_resolved.is_file():
                continue
            seen.add(path_resolved)
            rel = path_resolved.relative_to(root_resolved).as_posix()
        except (OSError, ValueError):
            continue
        if rel == ".team-dev-version.json":
            continue
        try:
            data = path_resolved.read_bytes()
        except OSError:
            continue
        expected = previous.get(rel)
        if expected is None:
            expected = previous_lower.get(rel.lower())
        if expected is None or _normalized_digest(data) != expected:
            snapshots[rel] = data
    return snapshots


def _backup_snapshots(product_id: str, snapshots: dict[str, bytes]) -> Path:
    base = cache_dir() / "backups" / "skills"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = base / f"{product_id}-{stamp}"
    suffix = 2
    while target.exists():
        target = base / f"{product_id}-{stamp}-{suffix}"
        suffix += 1
    for rel, data in snapshots.items():
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return target


def _restore_merged_snapshots(root: Path, snapshots: dict[str, bytes]) -> list[str]:
    """把本地定制合并进 --adopt 后的新模板文件；返回实际合并/保留的文件列表。"""
    merged: list[str] = []
    for rel in sorted(snapshots):
        target = root / rel
        if not target.is_file():
            # 新版本不再托管该文件：不凭空恢复，原始内容保留在备份目录
            continue
        local_bytes = snapshots[rel]
        lower = rel.lower()
        if lower.endswith(".json"):
            try:
                gen_doc = _load_json_doc(target.read_bytes())
                local_doc = _load_json_doc(local_bytes)
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                target.write_bytes(local_bytes)
                merged.append(rel)
                continue
            if lower == "cmakepresets.json":
                doc = _merge_presets(gen_doc, local_doc)
            elif lower == ".vscode/tasks.json":
                doc = _merge_tasks(gen_doc, local_doc)
            elif lower == ".vscode/launch.json":
                doc = _merge_launches(gen_doc, local_doc)
            else:
                # 其它 JSON（如 extensions.json）没有结构化合并规则时整文件保留本地
                target.write_bytes(local_bytes)
                merged.append(rel)
                continue
            if doc == local_doc:
                # 模板变化对本地文件没有新增内容（如只有注释差异）：直接保留本地原字节，
                # 连注释/缩进/换行风格都不改，git 工作区可保持干净。
                target.write_bytes(local_bytes)
            else:
                newline = "\r\n" if b"\r\n" in local_bytes else "\n"
                target.write_bytes(_encode_json_doc(doc, newline))
            merged.append(rel)
        else:
            # cfg / 安装脚本等非 JSON 文件：本地修改原样保留（模板更新不覆盖该文件）
            target.write_bytes(local_bytes)
            merged.append(rel)
    return merged


def _resolve_conflict(python: list[str], sync_script: Path, root: Path,
                      product_id: str, conflicts: list[str], emit) -> tuple[bool, list[str]]:
    """正面解决 sync-project.py 的本地修改冲突：
    1) 备份本地改过的托管文件；2) 运行 --adopt 采用 botyard-skills 新模板；
    3) 把本地定制（任务/调试配置/preset/配置文本）合并回新模板。
    """
    snapshots = _collect_local_snapshots(python, sync_script, root, conflicts)
    files_text = "、".join(sorted(snapshots)) if snapshots else "、".join(conflicts)
    emit(f"[{product_id}] 检测到本地修改/未托管文件：{files_text}", "warn")
    backup_dir: Path | None = None
    if snapshots:
        try:
            backup_dir = _backup_snapshots(product_id, snapshots)
            emit(f"[{product_id}] 本地修改已备份：{backup_dir}", "info")
        except OSError as error:
            emit(f"[{product_id}] 备份本地修改失败：{error}（放弃自动解决）", "err")
            return False, []
    try:
        code, out, err = run_python(python, sync_script, [str(root), "--adopt"], root)
    except (OSError, subprocess.SubprocessError) as error:
        code, out, err = 1, "", str(error)
    if code != 0:
        _emit_output(emit, out, err, code)
        emit(f"[{product_id}] --adopt 更新失败，未能解决冲突", "err")
        return False, []
    merged = _restore_merged_snapshots(root, snapshots)
    if merged:
        emit(f"[{product_id}] 已按 botyard-skills 新模板更新，并合并保留本地修改："
             f"{'、'.join(merged)}", "ok")
    else:
        emit(f"[{product_id}] 已按 botyard-skills 新模板更新（无本地定制需要保留）", "ok")
    return True, merged


# ---------------------------------------------------------------- 锁表

def skills_lock(skills_root: Path) -> Path:
    return Path(skills_root) / LOCK_REL


def tool_lock(tool_dir: Path | None = None) -> Path:
    return Path(tool_dir or app_dir()) / "tools" / "setup" / "toolchain.lock.json"


def lock_differs(skills_root: Path, tool_dir: Path | None = None) -> bool:
    source = skills_lock(skills_root)
    target = tool_lock(tool_dir)
    if not source.is_file():
        return False
    if not target.is_file():
        return True
    try:
        return source.read_bytes() != target.read_bytes()
    except OSError:
        return False


def update_lock(skills_root: Path, emit, tool_dir: Path | None = None) -> tuple[bool, Path | None]:
    source = skills_lock(skills_root)
    target = tool_lock(tool_dir)
    if not source.is_file() or not lock_differs(skills_root, tool_dir):
        return False, None
    backup: Path | None = None
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        backup_dir = cache_dir() / "backups" / "skills"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"toolchain.lock.{time.strftime('%Y%m%d-%H%M%S')}.json"
        shutil.copy2(target, backup)
    shutil.copy2(source, target)
    emit(f"已更新工具锁表：{target}" + (f"（旧锁备份 {backup.name}）" if backup else ""), "ok")
    return True, backup


# ---------------------------------------------------------------- git

def repo_dirty(skills_root: Path) -> bool:
    try:
        return bool(gitops.status_entries(skills_root))
    except gitops.GitError:
        return False


def behind_count(skills_root: Path) -> int:
    code, out, _ = gitops.run(skills_root, "rev-list", "--count", "HEAD..@{u}")
    if code == 0 and out.strip().isdigit():
        return int(out.strip())
    return 0


# ---------------------------------------------------------------- 同步

def sync(skills_root: Path, products: list, emit=lambda text, tag="out": None,
         do_pull: bool = True, tool_dir: Path | None = None) -> dict:
    """同步仓库→产品配置/AGENTS→锁表→skills 安装。products 是 Product 列表。"""
    skills_root = Path(skills_root)
    summary: dict = {
        "repo": str(skills_root), "pulled": False, "pull_error": "",
        "lock_changed": False, "products": [], "installed": False,
        "python": "", "errors": [],
        # 自动解决本地修改冲突（备份 + --adopt + 合并保留本地定制）的产品列表
        "resolved_products": [],
    }
    emit("===== 同步 botyard-skills =====", "cmd")
    emit(f"仓库：{skills_root}", "info")
    if do_pull:
        if repo_dirty(skills_root):
            summary["pull_error"] = "有未提交修改"
            emit("botyard-skills 有未提交修改：跳过 git pull，用本地内容继续", "warn")
        else:
            code, out, err = gitops.run(skills_root, "pull", "--ff-only", timeout=180)
            if code == 0:
                summary["pulled"] = True
                last = out.splitlines()[-1] if out.splitlines() else ""
                emit("git pull --ff-only 完成" + (f"：{last}" if last else ""), "ok")
            else:
                summary["pull_error"] = err or out
                emit(f"git pull --ff-only 失败：{err or out}（用本地内容继续）", "warn")

    changed, _backup = update_lock(skills_root, emit, tool_dir)
    summary["lock_changed"] = changed
    if not changed:
        emit("工具锁表与 botyard-skills 一致，无需更新", "info")

    python = find_python()
    if python is None:
        emit("未找到 Python 3：无法同步产品配置/AGENTS，也无法安装 skills", "err")
        summary["errors"].append("python")
        return summary
    summary["python"] = " ".join(python)

    projects = [product for product in products
                if (Path(product.root) / "team-dev.json").is_file()]
    emit(f"待同步产品：{len(projects)} 个", "info")
    for product in projects:
        root = Path(product.root).resolve()
        emit(f"[{product.id}] sync-project.py", "info")
        try:
            code, out, err = run_python(python, skills_root / SYNC_REL, [str(root)], root)
        except (OSError, subprocess.SubprocessError) as error:
            code, out, err = 1, "", str(error)
        conflicts = _conflict_files(out, err) if code != 0 else []
        if conflicts:
            # 正面解决本地修改冲突：备份 → --adopt 采用新模板 → 合并保留本地定制
            resolved, _merged = _resolve_conflict(
                python, skills_root / SYNC_REL, root, product.id, conflicts, emit)
            if not resolved:
                summary["products"].append((product.id, False))
                summary["errors"].append(product.id)
                emit(f"[{product.id}] 失败", "err")
                continue
            summary["resolved_products"].append(product.id)
            code, out, err = 0, "", ""
        _emit_output(emit, out, err, code)
        ok = code == 0
        agent_script = skills_root / AGENT_REL
        if agent_script.is_file():
            emit(f"[{product.id}] sync-agent-rules.py", "info")
            try:
                code2, out2, err2 = run_python(python, agent_script, [str(root)], root)
            except (OSError, subprocess.SubprocessError) as error:
                code2, out2, err2 = 1, "", str(error)
            _emit_output(emit, out2, err2, code2)
            ok = ok and code2 == 0
        summary["products"].append((product.id, ok))
        if not ok:
            summary["errors"].append(product.id)
        emit(f"[{product.id}] {'完成' if ok else '失败'}", "ok" if ok else "err")

    install = skills_root / INSTALL_REL
    if install.is_file():
        emit("[skills] install-skills.py install", "info")
        try:
            code, out, err = run_python(python, install, ["install"], skills_root)
        except (OSError, subprocess.SubprocessError) as error:
            code, out, err = 1, "", str(error)
        _emit_output(emit, out, err, code)
        summary["installed"] = code == 0
        if code != 0:
            summary["errors"].append("install-skills")
    else:
        emit("没有 scripts/install-skills.py，跳过 skills 安装", "warn")
    return summary

