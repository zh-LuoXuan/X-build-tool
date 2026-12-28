"""同步 botyard-skills：定位仓库、git 更新、同步产品配置/AGENTS、
更新 GUI 内置工具锁表、安装 agent skills。"""
from __future__ import annotations

import os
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

