"""CMake 页文件逻辑：可编辑白名单、读取/保存（BOM/CRLF/备份/外部修改检测）、文件树列举。

为什么单独抽出来：Web 版（Phase 2）需要在不 import tkinter 的前提下复用 Tk
`cmake_ui.py` 里的文件逻辑；旧 Tk 实现保持不变（等价逻辑副本，零回归风险）。

与 `cmake_ui.py` 的对应关系：
- `SKIP_DIRS` / `MAX_EDIT_SIZE`            ← `cmake_ui.py:18-19`
- `editable`（别名 `is_editable`）          ← `CmakeTab.editable`（`cmake_ui.py:270-287`）
- `collect_meta` / `read_text_file`        ← `CmakeTab.open_file`（`cmake_ui.py:299-331`）
- `save_text`                              ← `CmakeTab.save_file`（`cmake_ui.py:336-378`）
- `list_tree`                              ← `CmakeTab._populate`（`cmake_ui.py:229-242`）

边界条件（与 Tk 版一致）：
- 读取时按 UTF-8-sig 解码并把换行统一成 `\\n`（等价 `Path.read_text` 的通用换行），
  因此保存时再按 `meta["crlf"]` 把 `\\n` 换回 `\\r\\n` 不会出现 `\\r\\r\\n`；
- 读取上限 `MAX_EDIT_SIZE`（1 MB）；保存不额外限制大小（与原实现一致）；
- 备份目录是 `cache_dir()/backups/<product_id>/`（原 `cmake_ui.py:359` 的
  `self.product.id if self.product else "unknown"`），不是进程 PID；
- 外部修改检测只在调用方传入 `meta` 且文件当前仍存在时进行（原 `if stat is not None
  and self.file_meta`），`meta` 为空时跳过，调用方（Web 后端）可按契约要求强制 base_meta。
"""
from __future__ import annotations

import time
from pathlib import Path

from . import cmake_config
from .state import cache_dir

# 与 cmake_ui.py:18-19 保持一致。
SKIP_DIRS = {".git", "build", "__pycache__", ".venv", ".venv-exe", "node_modules"}
MAX_EDIT_SIZE = 1024 * 1024
SKIP_FILES = {".DS_Store"}

# UTF-8 BOM 字节序（原实现用 read_bytes().startswith(b"\xef\xbb\xbf") 判断）。
BOM = b"\xef\xbb\xbf"


class FileTooLarge(Exception):
    """文件超过 MAX_EDIT_SIZE（对应 Tk `cmake_ui.py:306-308`）。"""

    def __init__(self, path: Path, size: int):
        self.path = Path(path)
        self.size = int(size)
        super().__init__(f"{self.path.name} 太大（{self.size // 1024} KB），不打开")


class NotTextFile(Exception):
    """文件不是 UTF-8 文本（对应 Tk `cmake_ui.py:310-313`）。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        super().__init__(f"{self.path.name} 不是文本文件")


def editable(path: Path, product_root: Path | str | None) -> bool:
    """可编辑白名单（等价 `CmakeTab.editable`，`cmake_ui.py:270-287`）。

    `product_root` 是当前产品根目录（Tk 里的 `self.product.root`）；None 表示
    未选择产品，一律不可编辑。规则：
    - 产品根下的 `CMakeLists.txt`；
    - `CMakePresets.json` / `CMakeUserPresets.json`；
    - `cmake/` 下的 `.cmake` 文件，排除工具生成的 `cmake/botyard-gui.cmake`；
    - `tools/debug/` 下的 `.cfg` 文件；
    - 其余只读（含产品根之外的任何路径）。
    """
    if product_root is None:
        return False
    root = Path(product_root)
    path = Path(path)
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return False
    if rel == "CMakeLists.txt":
        return True
    if rel in ("CMakePresets.json", "CMakeUserPresets.json"):
        return True
    if rel.startswith("cmake/") and path.suffix == ".cmake" \
            and rel != cmake_config.GEN_REL:
        return True
    if rel.startswith("tools/debug/") and path.suffix == ".cfg":
        return True
    return False


# 契约文档（phase1-bridge-contract.md §3.10.2）把这个判定写作 `cmake_file.is_editable`，
# 这里保留别名方便 2b 后端按契约名调用；实际逻辑只有 `editable` 一份。
is_editable = editable


def _meta_from_bytes(path: Path, data: bytes) -> dict:
    """由文件字节 + stat 生成编辑器 meta（等价 `cmake_ui.py:318-323`）。"""
    stat = Path(path).stat()
    return {
        "mtime": stat.st_mtime,
        "size": stat.st_size,
        "bom": data.startswith(BOM),
        "crlf": b"\r\n" in data,
    }


def collect_meta(path: Path) -> dict:
    """采集文件 meta：`mtime`/`size`/`bom`/`crlf`（`cmake_ui.py:318-323`）。

    文件不存在或不可读时抛 `OSError`（调用方负责映射 404/500）。
    """
    path = Path(path)
    return _meta_from_bytes(path, path.read_bytes())


def read_text_file(path: Path) -> dict:
    """读取 CMake 文本文件，返回 `{"text": str, "meta": dict}`。

    等价 `CmakeTab.open_file`（`cmake_ui.py:299-331`）：
    - 先看 `stat().st_size`，超过 `MAX_EDIT_SIZE` 抛 `FileTooLarge`；
    - 按 `utf-8-sig` 解码，失败抛 `NotTextFile`；换行统一为 `\\n`（与
      `Path.read_text` 的通用换行一致）；
    - `meta` 含 `mtime`/`size`/`bom`/`crlf`，供保存时保持编码与检测外部修改。
    `OSError`（不存在/无权限）原样抛出。
    """
    path = Path(path)
    stat = path.stat()
    if stat.st_size > MAX_EDIT_SIZE:
        raise FileTooLarge(path, stat.st_size)
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise NotTextFile(path) from error
    # Path.read_text 会把 \r\n 与单独的 \r 都翻译成 \n；这里显式做同样的事。
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return {"text": text, "meta": _meta_from_bytes(path, data)}


def save_text(path: Path, text: str, meta: dict | None = None, *,
              product_root: Path | str | None = None,
              product_id: str | None = None,
              confirm_presets: bool = False,
              confirm_external: bool = False) -> dict:
    """保存 CMake 页编辑内容（等价 `CmakeTab.save_file`，`cmake_ui.py:336-378`）。

    参数：
    - `path`：目标文件；`text`：编辑器里的文本（换行应为 `\\n`，与
      `read_text_file` 返回一致）；
    - `meta`：`read_text_file`/`collect_meta` 得到的 meta（至少含 `bom`/`crlf`；
      含 `mtime`/`size` 时用于外部修改检测）。传 None 时跳过外部修改检测，编码按
      当前磁盘文件（存在时）推断，否则 UTF-8 + LF；
    - `product_root`：当前产品根，用于白名单检查；`product_id`：备份子目录名
      （None 用 `"unknown"`，对应 Tk `self.product.id if self.product else "unknown"`）；
    - `confirm_presets`：对应 Tk `CMakePresets.json` 覆盖确认（`cmake_ui.py:343-347`）；
    - `confirm_external`：对应 Tk 外部修改覆盖确认（`cmake_ui.py:352-357`）。

    返回 dict：
    - 失败：`{"ok": False, "code": ..., "message": ...}`，`code` 为契约错误码
      `readonly` / `confirm_presets` / `external_change`（附 `details.current`）/
      `write_failed`；
    - 成功：`{"ok": True, "saved": True, "meta": {...}, "backup": 备份路径或 None}`。

    注意：Tk 版的 messagebox 确认流程由调用方（Web API 的 confirm 字段）替代；
    确认顺序与 Tk 一致：白名单 → CMakePresets 确认 → 外部修改确认 → 备份 → 写盘。
    """
    path = Path(path)

    # 1) 白名单（对应 cmake_ui.py:340-342）。
    if not editable(path, product_root):
        return {
            "ok": False,
            "code": "readonly",
            "message": "这个文件不在可编辑白名单里。",
        }

    # 2) CMakePresets.json 托管确认（对应 cmake_ui.py:343-347）。
    if path.name == "CMakePresets.json" and not confirm_presets:
        return {
            "ok": False,
            "code": "confirm_presets",
            "message": ("CMakePresets.json 由 team-dev-config 生成，"
                        "重跑 sync-project.py 会覆盖。继续保存？"),
        }

    # 3) 外部修改检测（对应 cmake_ui.py:349-357）。
    try:
        stat = path.stat()
    except OSError:
        stat = None
    if stat is not None and meta:
        if (stat.st_mtime != meta.get("mtime")
                or stat.st_size != meta.get("size")):
            if not confirm_external:
                return {
                    "ok": False,
                    "code": "external_change",
                    "message": "文件在外部被改过（或已重新生成），要用编辑器里的内容覆盖吗？",
                    "details": {
                        "current": {"mtime": stat.st_mtime, "size": stat.st_size},
                    },
                }

    # 4) 备份到 cache_dir()/backups/<product_id>/（对应 cmake_ui.py:359-365）。
    # 原实现只忽略 write_bytes 的 OSError；这里把 mkdir 也一起忽略，避免缓存目录
    # 不可写时挡住保存（备份失败不阻塞保存，写盘语义不变）。
    backup_path: Path | None = None
    existing: bytes | None = None
    backup_dir = cache_dir() / "backups" / (product_id or "unknown")
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir.joinpath(
            f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.bak")
        existing = path.read_bytes()
        backup_path.write_bytes(existing)
    except OSError:
        backup_path = None
    if existing is None:
        try:
            existing = path.read_bytes()
        except OSError:
            existing = None

    # 编码/换行保持（对应 cmake_ui.py:366-367）。meta 缺少 bom/crlf 键时按现有
    # 磁盘字节推断（等价于 Tk 打开文件时已采集到 file_meta 的情况）。
    if meta and "bom" in meta:
        bom = bool(meta.get("bom"))
    else:
        bom = bool(existing and existing.startswith(BOM))
    if meta and "crlf" in meta:
        crlf = bool(meta.get("crlf"))
    else:
        crlf = bool(existing and b"\r\n" in existing)
    data = text.replace("\n", "\r\n") if crlf else text
    encoded = data.encode("utf-8-sig" if bom else "utf-8")

    # 5) 写盘（对应 cmake_ui.py:368-373）。
    try:
        path.write_bytes(encoded)
    except OSError as error:
        return {"ok": False, "code": "write_failed", "message": str(error)}

    # 6) 更新并返回 meta（对应 cmake_ui.py:373-374 的 file_meta.update）。
    new_meta = dict(meta or {})
    try:
        stat2 = path.stat()
        new_meta.update({"mtime": stat2.st_mtime, "size": stat2.st_size})
    except OSError:
        pass
    new_meta["bom"] = bom
    new_meta["crlf"] = crlf
    return {
        "ok": True,
        "saved": True,
        "meta": new_meta,
        "backup": str(backup_path) if backup_path is not None else None,
    }


def list_tree(folder: Path, product_root: Path | str | None = None) -> list[dict]:
    """单层目录列举，供文件树懒加载（等价 `CmakeTab._populate`，`cmake_ui.py:229-242`）。

    返回每项 `{"name", "path", "is_dir", "editable"}`：
    - 目录在前、文件在后，同类按名称小写排序（与原排序 key 一致）；
    - 跳过 `SKIP_DIRS` 里的目录与 `.DS_Store` 文件；
    - 目录不展开（懒加载：前端展开时再对本目录调用一次）；`editable` 仅对文件
      按 `editable(path, product_root)` 判定（对应契约 `/api/cmake/tree` 示例字段）；
    - 目录不存在/不可读返回 `[]`（等价原 `except OSError: return`）。
    """
    folder = Path(folder)
    try:
        entries = sorted(folder.iterdir(),
                         key=lambda item: (not item.is_dir(), item.name.lower()))
    except OSError:
        return []
    result: list[dict] = []
    for item in entries:
        is_dir = item.is_dir()
        if is_dir and item.name in SKIP_DIRS:
            continue
        if not is_dir and item.name in SKIP_FILES:
            continue
        result.append({
            "name": item.name,
            "path": str(item),
            "is_dir": is_dir,
            "editable": False if is_dir else editable(item, product_root),
        })
    return result
