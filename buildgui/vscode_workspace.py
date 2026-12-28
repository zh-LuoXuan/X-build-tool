"""把产品的 VS Code 任务 / 调试配置镜像到外层工作区 .vscode。

用户经常用 VS Code 打开整个仓库（如 Botyard-hand4）而不是产品子目录。
VS Code 只读取工作区根目录的 .vscode/launch.json / tasks.json；这里把本工具
为产品生成的条目改写成 `${workspaceFolder}/<product>` 路径后合并进外层工作区，
并在重新生成 / 恢复 / 清理时先移除旧镜像条目。
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import time
from pathlib import Path

from . import vscode_gen, vscode_settings


def _strip_jsonc(text: str) -> str:
    """去掉 // 与 /* */ 注释以及尾随逗号（字符串内部不动）。"""
    out: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False
    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "/":
            while index < length and text[index] not in "\r\n":
                index += 1
            continue
        if char == "/" and index + 1 < length and text[index + 1] == "*":
            index += 2
            while index + 1 < length and not (text[index] == "*" and text[index + 1] == "/"):
                index += 1
            index += 2
            continue
        out.append(char)
        index += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_jsonc(path: Path, default: dict) -> dict:
    path = Path(path)
    if not path.is_file():
        return copy.deepcopy(default)
    text = path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = json.loads(_strip_jsonc(text))
    if not isinstance(data, dict):
        raise ValueError(f"{path} 不是 JSON 对象")
    return data


def enclosing_workspace(product_root: Path) -> Path | None:
    """产品目录的上一层如果本身是 VS Code 工作区（有 .vscode），就镜像到那里。"""
    root = Path(product_root).resolve()
    parent = root.parent
    if parent == root or parent.parent == parent:
        return None
    if (parent / ".vscode").is_dir():
        return parent.resolve()
    return None


def _convert(value, rel: str):
    if isinstance(value, str):
        return value.replace("${workspaceFolder}", "${workspaceFolder}/" + rel)
    if isinstance(value, list):
        return [_convert(item, rel) for item in value]
    if isinstance(value, dict):
        return {key: _convert(item, rel) for key, item in value.items()}
    return value


def _backup_dir(product_id: str) -> Path:
    from .state import cache_dir
    return cache_dir() / "backups" / "workspace" / product_id


def _write_doc(path: Path, doc: dict, backup_dir: Path) -> bool:
    content = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if path.is_file():
        try:
            old = path.read_text(encoding="utf-8-sig")
        except OSError:
            old = ""
        if old == content:
            return False
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"{path.name}.{stamp}.bak"
        counter = 1
        while target.exists():
            target = backup_dir / f"{path.name}.{stamp}-{counter}.bak"
            counter += 1
        try:
            shutil.copy2(path, target)
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def _ensure_settings(root: Path, product_root: Path, backup_dir: Path, emit, tc=None) -> None:
    settings_path = root / ".vscode" / "settings.json"
    try:
        data = load_jsonc(settings_path, {})
    except (OSError, ValueError, json.JSONDecodeError) as error:
        emit(f"外层工作区 settings.json 读取失败：{error}", "warn")
        return
    missing = [key for key in vscode_settings.REQUIRED_KEYS if not data.get(key)]
    if not missing:
        return
    if tc is None:
        from .toolchain import resolve
        tc = resolve(product_root)
    desired = vscode_settings.desired(tc)
    changes = {key: desired[key] for key in missing if key in desired}
    if not changes:
        return
    data.update(changes)
    if _write_doc(settings_path, data, backup_dir):
        emit(f"外层工作区 settings.json 已补齐：{', '.join(changes)}", "info")


def sync(product, state: dict, emit=None, tc=None) -> bool:
    """把产品当前生成的任务/调试配置镜像到外层工作区。"""
    emit = emit or (lambda text, tag="out": None)
    root = enclosing_workspace(Path(product.root))
    if root is None:
        return False
    product_root = Path(product.root).resolve()
    try:
        rel = product_root.relative_to(root).as_posix()
    except ValueError:
        return False
    try:
        tasks_doc = load_jsonc(root / ".vscode" / "tasks.json",
                               {"version": "2.0.0", "tasks": []})
        launch_doc = load_jsonc(root / ".vscode" / "launch.json",
                                {"version": "0.2.0", "configurations": []})
        prod_tasks = load_jsonc(product_root / vscode_gen.TASKS_FILE,
                                {"version": "2.0.0", "tasks": []})
        prod_launch = load_jsonc(product_root / vscode_gen.LAUNCH_FILE,
                                 {"version": "0.2.0", "configurations": []})
    except (OSError, ValueError, json.JSONDecodeError) as error:
        emit(f"{product.id}: 外层工作区配置读取失败：{error}", "warn")
        return False

    vrec = (state.get("vscode") or {}).get(product.id, {}) or {}
    wanted_tasks = list(vrec.get("tasks") or [])
    wanted_launches = list(vrec.get("launches") or [])
    drec = (state.get("vscode_debug") or {}).get(product.id, {}) or {}
    for name in drec.get("launches") or []:
        if name not in wanted_launches:
            wanted_launches.append(name)

    old = (state.get("vscode_workspace") or {}).get(product.id, {}) or {}
    old_task_labels = set(old.get("tasks") or [])
    old_launch_names = set(old.get("launches") or [])
    task_prefix = f"{product.id} · "
    tasks_doc["tasks"] = [
        item for item in tasks_doc.get("tasks", [])
        if item.get("label") not in old_task_labels
        and not str(item.get("label", "")).startswith(task_prefix)]
    launch_doc["configurations"] = [
        item for item in launch_doc.get("configurations", [])
        if item.get("name") not in old_launch_names
        and not str(item.get("name", "")).startswith(task_prefix)]

    label_map = {label: f"{product.id} · {label}" for label in wanted_tasks}
    name_map = {name: f"{product.id} · {name}" for name in wanted_launches}
    new_tasks: list[dict] = []
    new_launches: list[dict] = []
    for item in prod_tasks.get("tasks", []):
        old_label = item.get("label")
        if old_label not in label_map:
            continue
        new = _convert(copy.deepcopy(item), rel)
        new["label"] = label_map[old_label]
        dep = new.get("dependsOn")
        if isinstance(dep, str):
            new["dependsOn"] = label_map.get(dep, dep)
        elif isinstance(dep, list):
            new["dependsOn"] = [label_map.get(x, x) if isinstance(x, str) else x for x in dep]
        new_tasks.append(new)
    for item in prod_launch.get("configurations", []):
        old_name = item.get("name")
        if old_name not in name_map:
            continue
        new = _convert(copy.deepcopy(item), rel)
        new["name"] = name_map[old_name]
        pre = new.get("preLaunchTask")
        if pre in label_map:
            new["preLaunchTask"] = label_map[pre]
        new_launches.append(new)
    tasks_doc.setdefault("tasks", []).extend(new_tasks)
    launch_doc.setdefault("configurations", []).extend(new_launches)

    backup_dir = _backup_dir(product.id)
    changed = False
    if new_tasks or old_task_labels:
        changed |= _write_doc(root / ".vscode" / "tasks.json", tasks_doc, backup_dir)
    if new_launches or old_launch_names:
        changed |= _write_doc(root / ".vscode" / "launch.json", launch_doc, backup_dir)

    try:
        _ensure_settings(root, product_root, backup_dir, emit, tc)
    except Exception as error:  # noqa: BLE001
        emit(f"外层工作区 settings.json 补齐失败：{error}", "warn")

    state.setdefault("vscode_workspace", {})[product.id] = {
        "root": str(root),
        "tasks": [item["label"] for item in new_tasks],
        "launches": [item["name"] for item in new_launches],
    }
    if changed:
        emit(f"已同步到外层工作区 {root}：任务 {len(new_tasks)} 个、调试配置 {len(new_launches)} 个"
             "（VS Code 打开的是整个仓库时直接出现在运行和调试里）", "ok")
    return True


def remove(product, state: dict, emit=None) -> int:
    """从外层工作区去掉本产品镜像生成的条目。"""
    emit = emit or (lambda text, tag="out": None)
    workspace = state.get("vscode_workspace") or {}
    record = workspace.pop(product.id, None)
    if not record:
        return 0
    root = Path(record.get("root", ""))
    if not root.is_dir():
        return 0
    labels = set(record.get("tasks") or [])
    names = set(record.get("launches") or [])
    task_prefix = f"{product.id} · "
    removed = 0
    backup_dir = _backup_dir(product.id)
    try:
        tasks_path = root / ".vscode" / "tasks.json"
        if tasks_path.is_file():
            doc = load_jsonc(tasks_path, {"version": "2.0.0", "tasks": []})
            before = len(doc.get("tasks", []))
            doc["tasks"] = [item for item in doc.get("tasks", [])
                            if item.get("label") not in labels
                            and not str(item.get("label", "")).startswith(task_prefix)]
            removed += before - len(doc["tasks"])
            if before != len(doc["tasks"]):
                _write_doc(tasks_path, doc, backup_dir)
        launch_path = root / ".vscode" / "launch.json"
        if launch_path.is_file():
            doc = load_jsonc(launch_path, {"version": "0.2.0", "configurations": []})
            before = len(doc.get("configurations", []))
            doc["configurations"] = [item for item in doc.get("configurations", [])
                                     if item.get("name") not in names
                                     and not str(item.get("name", "")).startswith(task_prefix)]
            removed += before - len(doc["configurations"])
            if before != len(doc["configurations"]):
                _write_doc(launch_path, doc, backup_dir)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        emit(f"清理外层工作区配置失败：{error}", "warn")
    if removed:
        emit(f"已从外层工作区移除 {product.id} 的 {removed} 个旧条目", "info")
    return removed


def sync_all(products: list, state: dict, emit=None, tc=None) -> list[str]:
    emit = emit or (lambda text, tag="out": None)
    synced: list[str] = []
    for product in products:
        try:
            if sync(product, state, emit, tc=tc):
                synced.append(product.id)
        except Exception as error:  # noqa: BLE001
            emit(f"{product.id}: 外层工作区同步失败：{error}", "warn")
    return synced
