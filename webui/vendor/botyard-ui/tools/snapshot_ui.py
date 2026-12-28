#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Botyard UI Common - UI 目录快照工具（Python 3 标准库，可跨工具复用）。

功能：
    把目标 UI 目录快照到 <backup-root>/<name>-<时间戳>/（默认 backup-root 为目标 ui 同级的
    backups/），复制后逐文件校验「文件数 / 大小 / SHA256」一致，并在备份目录保留 manifest.json 清单。

用法示例：
    python tools/snapshot_ui.py --ui-dir webui --reason "调整前"
    python tools/snapshot_ui.py --ui-dir preview --backup-root E:/temp/backups --reason "改样式前"
    python tools/snapshot_ui.py --self-test
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

TOOL_VERSION = "0.1.0"
DEFAULT_EXCLUDES = (".git", "__pycache__", "node_modules")
CHUNK_SIZE = 1024 * 1024


class SnapshotError(Exception):
    pass


@dataclass
class SnapshotResult:
    source: Path
    backup_dir: Path
    manifest_path: Path
    timestamp: str
    reason: str
    file_count: int
    total_bytes: int
    files: List[Dict[str, object]] = field(default_factory=list)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def _sanitize_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip())
    cleaned = cleaned.strip("._")
    return cleaned or "ui"


def collect_source_files(
    source: Path,
    backup_root: Optional[Path],
    excludes: Set[str],
) -> List[Tuple[str, Path]]:
    """收集源目录下需要快照的文件，返回 (相对 posix 路径, 绝对路径) 列表（按路径排序）。"""
    entries: List[Tuple[str, Path]] = []
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(source)
        except ValueError:
            continue
        if any(part in excludes for part in rel.parts[:-1]):
            continue
        if backup_root is not None and _is_within(path, backup_root):
            continue
        entries.append((rel.as_posix(), path))
    entries.sort(key=lambda item: item[0])
    return entries


def snapshot_ui(
    ui_dir: str,
    backup_root: Optional[str] = None,
    reason: str = "",
    name: Optional[str] = None,
    excludes: Optional[Sequence[str]] = None,
    timestamp: Optional[str] = None,
) -> SnapshotResult:
    source = Path(ui_dir).expanduser()
    if not source.is_absolute():
        source = (Path.cwd() / source)
    source = source.resolve()
    if not source.exists():
        raise SnapshotError(f"目标 UI 目录不存在: {source}")
    if not source.is_dir():
        raise SnapshotError(f"目标 UI 路径不是目录: {source}")

    if backup_root:
        root = Path(backup_root).expanduser()
        if not root.is_absolute():
            root = (Path.cwd() / root)
        root = root.resolve()
    else:
        # 默认备份根在目标 ui 同级的 backups/
        root = (source.parent / "backups").resolve()

    exclude_set: Set[str] = set(DEFAULT_EXCLUDES)
    exclude_set.update(excludes or [])
    entries = collect_source_files(source, root, exclude_set)
    if not entries:
        raise SnapshotError(
            f"目标 UI 目录中没有可快照的文件（排除 {', '.join(sorted(exclude_set))} 后为空）: {source}"
        )

    snap_name = _sanitize_name(name if name else source.name)
    if timestamp:
        if not re.match(r"^\d{8}-\d{6}$", timestamp):
            raise SnapshotError(f"timestamp 参数格式应为 YYYYMMDD-HHMMSS: {timestamp}")
        stamp = timestamp
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SnapshotError(f"无法创建备份根目录 {root}: {exc}") from exc

    backup_dir = root / f"{snap_name}-{stamp}"
    suffix = 2
    while backup_dir.exists():
        backup_dir = root / f"{snap_name}-{stamp}-{suffix}"
        suffix += 1

    created = False
    try:
        backup_dir.mkdir(parents=False, exist_ok=False)
        created = True
        source_records: List[Dict[str, object]] = []
        total_bytes = 0
        for rel, path in entries:
            target = backup_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            size = path.stat().st_size
            digest = sha256_file(path)
            total_bytes += size
            source_records.append({"path": rel, "size": size, "sha256": digest})

        # 复制后校验：文件数、总大小、逐文件大小与 SHA256 与源目录一致
        copied_files = [p for p in backup_dir.rglob("*") if p.is_file()]
        if len(copied_files) != len(source_records):
            raise SnapshotError(
                f"校验失败：文件数不一致（源 {len(source_records)}，备份 {len(copied_files)}）"
            )
        copied_bytes = sum(p.stat().st_size for p in copied_files)
        if copied_bytes != total_bytes:
            raise SnapshotError(
                f"校验失败：总大小不一致（源 {total_bytes} 字节，备份 {copied_bytes} 字节）"
            )
        for record in source_records:
            rel = str(record["path"])
            target = backup_dir / rel
            if not target.exists():
                raise SnapshotError(f"校验失败：备份缺少文件 {rel}")
            size = target.stat().st_size
            if size != record["size"]:
                raise SnapshotError(
                    f"校验失败：文件大小不一致 {rel}（源 {record['size']}，备份 {size}）"
                )
            digest = sha256_file(target)
            if digest != record["sha256"]:
                raise SnapshotError(f"校验失败：文件 SHA256 不一致 {rel}")

        manifest = {
            "schemaVersion": 1,
            "tool": f"snapshot_ui.py {TOOL_VERSION}",
            "name": snap_name,
            "reason": reason or "",
            "source": str(source),
            "backup": str(backup_dir),
            "timestamp": stamp,
            "fileCount": len(source_records),
            "totalBytes": total_bytes,
            "excludes": sorted(exclude_set),
            "files": source_records,
        }
        manifest_path = backup_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except Exception as exc:
        if created:
            shutil.rmtree(backup_dir, ignore_errors=True)
        if isinstance(exc, SnapshotError):
            raise
        raise SnapshotError(f"快照失败: {exc}") from exc

    return SnapshotResult(
        source=source,
        backup_dir=backup_dir,
        manifest_path=manifest_path,
        timestamp=stamp,
        reason=reason or "",
        file_count=len(source_records),
        total_bytes=total_bytes,
        files=source_records,
    )


def format_report(result: SnapshotResult) -> str:
    lines = [
        "=== snapshot_ui.py 快照报告 ===",
        f"源目录: {result.source}",
        f"备份目录: {result.backup_dir}",
        f"原因: {result.reason or '（未填写）'}",
        f"时间戳: {result.timestamp}",
        f"文件数: {result.file_count} 个（与源目录一致）",
        f"总大小: {result.total_bytes} 字节（与源目录一致）",
        "校验: 通过（文件数 / 大小 / SHA256 逐文件一致）",
        f"清单: {result.manifest_path}",
        "结果: 成功",
    ]
    return "\n".join(lines)


def run_self_test(stream=None) -> bool:
    out = stream if stream is not None else sys.stdout
    passed = 0
    total = 0

    def check(name: str, fn) -> None:
        nonlocal passed, total
        total += 1
        try:
            fn()
            passed += 1
            out.write(f"[通过] {name}\n")
        except Exception as exc:
            out.write(f"[失败] {name}: {exc}\n")

    def expect(cond: bool, message: str) -> None:
        if not cond:
            raise AssertionError(message)

    def test_basic() -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot_ui_selftest_") as tmp:
            root = Path(tmp)
            ui = root / "webui"
            (ui / "styles").mkdir(parents=True)
            (ui / "index.html").write_text("<html>demo</html>\n", encoding="utf-8")
            (ui / "styles" / "theme.css").write_text(":root { --x: 1; }\n", encoding="utf-8")
            (ui / "__pycache__").mkdir()
            (ui / "__pycache__" / "skip.pyc").write_bytes(b"skip")
            result = snapshot_ui(str(ui), reason="自测")
            expect(result.backup_dir.parent == (ui.parent / "backups").resolve(), "默认备份根应为同级 backups/")
            expect(result.backup_dir.name.startswith("webui-"), f"备份目录名异常: {result.backup_dir.name}")
            expect(result.file_count == 2, f"应快照 2 个文件，实际 {result.file_count}")
            expect((result.backup_dir / "index.html").exists(), "应复制 index.html")
            expect((result.backup_dir / "styles" / "theme.css").exists(), "应保留子目录结构")
            expect(not (result.backup_dir / "__pycache__").exists(), "应排除 __pycache__")
            manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
            expect(manifest["reason"] == "自测", "manifest 应保留原因")
            expect(manifest["fileCount"] == 2, "manifest 文件数应为 2")
            expect(len(manifest["files"]) == 2, "manifest 文件清单应有 2 项")
            expect(
                any(f["path"] == "styles/theme.css" and len(f["sha256"]) == 64 for f in manifest["files"]),
                "manifest 应包含文件 sha256",
            )

    def test_custom_root_inside_ui() -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot_ui_selftest_") as tmp:
            root = Path(tmp)
            ui = root / "ui"
            ui.mkdir()
            (ui / "a.txt").write_text("a\n", encoding="utf-8")
            backup_root = ui / "snapshots"
            first = snapshot_ui(
                str(ui), backup_root=str(backup_root), reason="第一次", name="自定义名"
            )
            expect(first.backup_dir.parent == backup_root.resolve(), "应使用自定义备份根")
            expect(first.backup_dir.name.startswith("自定义名-"), "应使用 --name")
            # 第二次快照时排除嵌套备份根，避免把上一次备份再备份进去
            second = snapshot_ui(str(ui), backup_root=str(backup_root), reason="第二次", name="自定义名")
            expect(second.file_count == 1, f"嵌套备份根应被排除，实际文件数 {second.file_count}")

    def test_collision_suffix() -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot_ui_selftest_") as tmp:
            root = Path(tmp)
            ui = root / "ui"
            ui.mkdir()
            (ui / "a.txt").write_text("a\n", encoding="utf-8")
            backup_root = root / "backups"
            backup_root.mkdir()
            first = snapshot_ui(
                str(ui), backup_root=str(backup_root), name="ui", timestamp="20260101-000000"
            )
            second = snapshot_ui(
                str(ui), backup_root=str(backup_root), name="ui", timestamp="20260101-000000"
            )
            expect(first.backup_dir.name == "ui-20260101-000000", f"首个目录名异常: {first.backup_dir.name}")
            expect(
                second.backup_dir.name == "ui-20260101-000000-2",
                f"同时间戳碰撞应追加 -2 后缀，实际: {second.backup_dir.name}",
            )
            expect(first.backup_dir.exists() and second.backup_dir.exists(), "两次快照目录都应保留")

    def test_empty_dir_fails() -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot_ui_selftest_") as tmp:
            root = Path(tmp)
            ui = root / "empty"
            ui.mkdir()
            try:
                snapshot_ui(str(ui), reason="空目录")
            except SnapshotError:
                return
            raise AssertionError("空目录应报错")

    check("基本快照 + 默认备份根 + 清单 + 排除", test_basic)
    check("自定义备份根 + 嵌套排除", test_custom_root_inside_ui)
    check("名称清洗与碰撞不覆盖", test_collision_suffix)
    check("空目录报错", test_empty_dir_fails)
    out.write(f"自测结果: {passed}/{total} 通过\n")
    return passed == total


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="snapshot_ui.py",
        description="Botyard UI Common - UI 目录快照与校验工具（Python 3 标准库）",
        epilog=(
            "示例:\n"
            "  python tools/snapshot_ui.py --ui-dir preview --reason \"调整前\"\n"
            "  python tools/snapshot_ui.py --ui-dir preview --backup-root backups/preview --reason \"改样式\"\n"
            "  python tools/snapshot_ui.py --self-test"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ui-dir", default=None, help="要快照的 UI 目录（如 webui 或 preview）")
    parser.add_argument(
        "--backup-root",
        default=None,
        help="备份根目录（缺省为目标 ui 同级的 backups/）",
    )
    parser.add_argument("--reason", default="", help="快照原因（写入 manifest.json）")
    parser.add_argument("--name", default=None, help="快照名称前缀（缺省为目标目录名）")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="DIR",
        help="额外排除的目录名（可重复；默认已排除 .git/__pycache__/node_modules）",
    )
    parser.add_argument("--self-test", action="store_true", help="运行内置自测")
    parser.add_argument("--version", action="version", version=f"snapshot_ui.py {TOOL_VERSION}")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return 0 if run_self_test() else 1
    if not args.ui_dir:
        parser.print_usage(sys.stderr)
        print("[错误] 缺少 --ui-dir 参数；可用 --help 查看用法", file=sys.stderr)
        return 2
    try:
        result = snapshot_ui(
            ui_dir=args.ui_dir,
            backup_root=args.backup_root,
            reason=args.reason,
            name=args.name,
            excludes=list(args.exclude or []),
        )
    except SnapshotError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    print(format_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
