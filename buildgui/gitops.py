"""git 操作封装：状态、分支、切换、拉取/获取/提交、worktree、历史。"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class GitError(Exception):
    pass


def find_git() -> str:
    path = shutil.which("git")
    if not path:
        raise GitError("找不到 git，可执行文件不在 PATH 里")
    return path


def run(root: Path, *args: str, timeout: int = 60, check: bool = False,
        strip: bool = True) -> tuple[int, str, str]:
    argv = [find_git(), "-c", "core.quotepath=false", "-C", str(root), *args]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout,
                              creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        raise GitError(str(error)) from error
    output = proc.stdout or ""
    error_text = proc.stderr or ""
    if strip:
        output = output.strip()
        error_text = error_text.strip()
    if check and proc.returncode != 0:
        raise GitError(error_text or output or f"git {' '.join(args)} 失败")
    return proc.returncode, output, error_text


def is_repo(root: Path) -> bool:
    try:
        code, out, _ = run(root, "rev-parse", "--is-inside-work-tree")
    except GitError:
        return False
    return code == 0 and out.strip() == "true"


def current_branch(root: Path) -> str:
    code, out, _ = run(root, "rev-parse", "--abbrev-ref", "HEAD")
    return out.strip() if code == 0 else ""


def current_commit(root: Path) -> str:
    code, out, _ = run(root, "rev-parse", "--short", "HEAD")
    return out.strip() if code == 0 else ""


def status_entries(root: Path) -> list[tuple[str, str]]:
    """git status --porcelain -z 的 (状态码, 路径) 列表。"""
    code, out, _ = run(root, "status", "--porcelain=v1", "-z", strip=False)
    if code != 0:
        return []
    parts = out.split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index < len(parts):
        item = parts[index]
        index += 1
        if len(item) < 4:
            continue
        status = item[:2].strip() or "?"
        path = item[3:]
        if status[:1] in ("R", "C") and index < len(parts):
            index += 1          # 跳过被改名的旧路径
        entries.append((status, path))
    return entries


def is_dirty(root: Path) -> bool:
    return bool(status_entries(root))


def branches(root: Path) -> tuple[list[str], list[str]]:
    """(本地分支, 远端跟踪分支)。"""
    code, out, _ = run(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    locals_ = [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else []
    code, out, _ = run(root, "for-each-ref", "--format=%(refname:short)", "refs/remotes")
    remotes = [line.strip() for line in out.splitlines()
               if line.strip() and not line.endswith("/HEAD")] if code == 0 else []
    return sorted(locals_), sorted(remotes)


def upstream(root: Path) -> str:
    code, out, _ = run(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    return out.strip() if code == 0 else ""


def stash_push(root: Path, message: str) -> None:
    run(root, "stash", "push", "-u", "-m", message, check=True)


def switch_branch(root: Path, branch: str, remote: bool = False) -> None:
    if remote:
        run(root, "switch", "--track", branch, check=True)
    else:
        run(root, "switch", branch, check=True)


def fetch(root: Path) -> tuple[int, str, str]:
    return run(root, "fetch", "--all", "--prune", timeout=240)


def pull(root: Path, mode: str) -> tuple[int, str, str]:
    args = {"ff": ["pull", "--ff-only"],
            "merge": ["pull", "--no-rebase"],
            "rebase": ["pull", "--rebase"]}.get(mode)
    if args is None:
        raise GitError(f"未知拉取策略：{mode}")
    return run(root, *args, timeout=240)


def commit_selected(root: Path, files: list[str], message: str) -> tuple[int, str, str]:
    if not files:
        raise GitError("没有勾选要提交的文件")
    if not message.strip():
        raise GitError("提交信息不能为空")
    run(root, "reset", check=True)
    run(root, "add", "--", *files, check=True)
    return run(root, "commit", "-m", message.strip(), timeout=120)


# ---------------------------------------------------------------- worktree

@dataclass
class Worktree:
    path: Path
    head: str = ""
    branch: str = ""
    detached: bool = False
    bare: bool = False
    prunable: bool = False
    locked: bool = False

    @property
    def branch_label(self) -> str:
        if self.detached:
            return "(detached)"
        if self.branch.startswith("refs/heads/"):
            return self.branch[len("refs/heads/"):]
        return self.branch or "-"


def worktrees(root: Path) -> list[Worktree]:
    code, out, err = run(root, "worktree", "list", "--porcelain")
    if code != 0:
        raise GitError(err or "git worktree list 失败")
    result: list[Worktree] = []
    current: Worktree | None = None
    for line in out.splitlines():
        if not line.strip():
            if current is not None:
                result.append(current)
                current = None
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            if current is not None:
                result.append(current)
            current = Worktree(path=Path(value))
        elif current is None:
            continue
        elif key == "HEAD":
            current.head = value[:10]
        elif key == "branch":
            current.branch = value
        elif key == "detached":
            current.detached = True
        elif key == "bare":
            current.bare = True
        elif key == "prunable":
            current.prunable = True
        elif key == "locked":
            current.locked = True
    if current is not None:
        result.append(current)
    return result


def add_worktree(root: Path, path: Path, branch: str, new_branch: bool = False,
                 base: str | None = None) -> None:
    path = Path(path)
    if new_branch:
        args = ["worktree", "add", "-b", branch, str(path)]
        if base:
            args.append(base)
    else:
        args = ["worktree", "add", str(path), branch]
    run(root, *args, check=True, timeout=120)


def remove_worktree(root: Path, path: Path, force: bool = False) -> None:
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(path))
    run(root, *args, check=True, timeout=120)


def prune_worktrees(root: Path) -> None:
    run(root, "worktree", "prune", check=True)


def repair_worktree(root: Path, path: Path) -> None:
    run(root, "worktree", "repair", str(path), check=True)


def log_graph(root: Path, limit: int = 300) -> str:
    code, out, err = run(root, "log", "--graph", "--decorate", "--oneline", "--all",
                         "-n", str(limit))
    if code != 0:
        if "does not have any commits" in (err or out) or "unknown revision" in (err or ""):
            return "（还没有提交）"
        raise GitError(err or "git log 失败")
    return out


