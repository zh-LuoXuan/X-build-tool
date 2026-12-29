"""无界面控制逻辑：Web 版与未来可能的 Tk 薄委托共用。

本模块只依赖非 tkinter 逻辑模块（model/state/firmware_packet/vscode_gen/
vscode_settings/toolchain/shortcuts/cmake_config），不 import ui.py 或 tkinter。
抽取来源与行为对齐 `buildgui/ui.py` 的对应方法（括号里是原行号），
差异只在“把消息弹窗/日志输出改由调用方处理”。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable

from . import firmware_packet, model, shortcuts, vscode_gen, vscode_settings, vscode_workspace
from .model import Product, Registry, discover_in, list_elfs
from .state import app_dir


# ---------------------------------------------------------------- 统一错误


class WebError(Exception):
    """带 HTTP 状态与错误信封字段的业务异常（契约 0.2）。"""

    def __init__(self, status: int, code: str, message: str,
                 details: dict | list | None = None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = details

    def envelope(self) -> dict:
        error: dict = {"code": self.code, "message": self.message}
        if self.details is not None:
            error["details"] = self.details
        return {"ok": False, "error": error}


# ---------------------------------------------------------------- 序列化


def elf_to_dict(info) -> dict:
    return {"path": str(info.path), "name": info.name,
            "size": int(info.size), "mtime": float(info.mtime)}


def entry_to_dict(entry, with_elfs: bool = False) -> dict:
    data = {
        "preset": entry.preset,
        "variant": entry.variant,
        "profile": entry.profile,
        "description": entry.description,
        "binary_dir": str(Path(entry.binary_dir).resolve())
        if Path(entry.binary_dir).is_absolute() else str(entry.binary_dir),
        "flashable": bool(entry.flashable),
        "is_all": bool(entry.is_all),
        "kind": entry.kind,
    }
    if with_elfs:
        data["elfs"] = [elf_to_dict(info) for info in list_elfs(entry.binary_dir)]
    return data


def debug_config_to_dict(debug) -> dict:
    return {
        "interface": debug.interface,
        "transport": debug.transport,
        "target": debug.target,
        "speed_khz": int(debug.speed_khz),
        "cfg_path": str(debug.cfg_path) if debug.cfg_path else None,
        "note": debug.note,
    }


def product_to_dict(product: Product, with_elfs: bool = True) -> dict:
    return {
        "id": product.id,
        "display_name": product.display_name,
        "root": str(product.root),
        "kind": product.kind,
        "git_branch": product.git_branch,
        "git_commit": product.git_commit,
        "warnings": list(product.warnings),
        "auto_targets": dict(product.auto_targets),
        "debug": debug_config_to_dict(product.debug),
        "entries": [entry_to_dict(entry, with_elfs) for entry in product.entries],
    }


def debug_key(product_id: str, preset: str) -> str:
    return f"{product_id}:{preset}"


def selection_debug(product: Product, entry, state: dict) -> dict:
    """等价 ui.py:934-944 `_load_debug_vars` 的组合结果（蛇形字段）。"""
    base = product.debug_for(entry)
    saved = (state.get("debug") or {}).get(debug_key(product.id, entry.preset), {})
    if not isinstance(saved, dict):
        saved = {}
    return {
        "interface": saved.get("interface", base.interface),
        "transport": saved.get("transport", base.transport),
        "target": saved.get("target", base.target),
        "speed_khz": int(saved.get("speedKHz", base.speed_khz)),
        "verify": bool(saved.get("verify", True)),
        "erase": bool(saved.get("erase", False)),
        "cfg_path": str(base.cfg_path) if base.cfg_path else None,
        "note": base.note,
    }


def normalize_debug_payload(payload, base: dict | None = None) -> dict:
    """把 /api/selection 或 /api/jobs 的 debug/options 校验成状态里的驼峰结构。

    `base` 为已有默认值（蛇形 dict，如 selection_debug 结果）；只覆盖请求中
    明确出现的字段，字段类型不合法抛 400 `invalid_field`。
    """
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise WebError(400, "invalid_field", "debug 必须是对象", {"field": "debug"})
    base = base or {}
    result = {
        "interface": base.get("interface", "interface/cmsis-dap.cfg"),
        "transport": base.get("transport", "swd"),
        "target": base.get("target", "target/stm32h7x.cfg"),
        "speedKHz": int(base.get("speed_khz", 1000)),
        "verify": bool(base.get("verify", True)),
        "erase": bool(base.get("erase", False)),
    }
    for field in ("interface", "transport", "target"):
        if field in payload:
            value = payload[field]
            if not isinstance(value, str):
                raise WebError(400, "invalid_field", f"{field} 必须是字符串",
                               {"field": field})
            result[field] = value.strip()
    speed = None
    if "speed_khz" in payload:
        speed = payload["speed_khz"]
    elif "speedKHz" in payload:
        speed = payload["speedKHz"]
    if speed is not None:
        if isinstance(speed, bool):
            raise WebError(400, "invalid_field", "speed_khz 必须是正整数",
                           {"field": "speed_khz"})
        try:
            speed_int = int(speed)
        except (TypeError, ValueError):
            raise WebError(400, "invalid_field", "speed_khz 必须是正整数",
                           {"field": "speed_khz"}) from None
        if speed_int <= 0:
            raise WebError(400, "invalid_field", "speed_khz 必须是正整数",
                           {"field": "speed_khz"})
        result["speedKHz"] = speed_int
    for field in ("verify", "erase"):
        if field in payload:
            value = payload[field]
            if not isinstance(value, bool):
                raise WebError(400, "invalid_field", f"{field} 必须是布尔值",
                               {"field": field})
            result[field] = value
    return result


# ---------------------------------------------------------------- registry / 产品加载


def refresh_registry_data(registry: Registry) -> list[str]:
    """从磁盘重读 products.json（纯读）；返回问题列表而不抛异常。

    Registry 构造时只读一次；Web 的 reload/watcher 需要看到外部修改，因此
    每次重载前刷新内存 `data`。损坏/缺失时按契约返回空清单 + 问题说明。
    """
    try:
        data = model.load_json(registry.path)
    except (OSError, ValueError) as error:
        registry.data = {"products": []}
        return [f"products.json 读取失败：{error}"]
    if not isinstance(data, dict):
        if data is None:
            registry.data = {"products": []}
            return [f"products.json 不存在：{registry.path}"]
        registry.data = {"products": []}
        return ["products.json 格式不是对象，按空清单处理"]
    registry.data = data
    return []


def load_products_readonly(registry: Registry) -> tuple[list[Product], list[str], list[Path]]:
    """bootstrap 用：只读加载产品 + 问题 + 未登记发现（不写盘，冻结决定 #6）。"""
    problems = refresh_registry_data(registry)
    try:
        products, load_problems = registry.load()
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [], problems + [f"加载产品失败：{error}"], []
    problems = problems + list(load_problems)
    try:
        discovered = registry.discover_unregistered()
    except OSError as error:
        problems.append(f"发现未登记工程失败：{error}")
        discovered = []
    return products, problems, discovered


def reload_products_data(registry: Registry, state: dict,
                         old_products: list[Product], *,
                         write_kinds: bool = True,
                         emit: Callable[[str, str], None] | None = None) -> dict:
    """重载产品数据（调用方持 products_lock）。

    `write_kinds=True` 时执行 `sync_loaded_kinds`（仅 kind 变化时原子写
    products.json，冻结决定 #6）；`--web-smoke`/bootstrap 不走这里写盘。
    返回值供 `/api/products/reload` 直接组装响应。
    """
    problems = refresh_registry_data(registry)
    products, load_problems = registry.load()
    problems.extend(load_problems)
    changed_kinds: list[str] = []
    if write_kinds:
        try:
            changed_kinds = registry.sync_loaded_kinds(products)
        except OSError as error:
            problems.append(f"同步 products.json 工程类型失败：{error}")
            if emit:
                emit(f"同步 products.json 工程类型失败：{error}", "warn")
        if changed_kinds and emit:
            emit(f"已自动同步 products.json 工程类型：{'、'.join(changed_kinds)}", "info")
    try:
        discovered = registry.discover_unregistered()
    except OSError as error:
        problems.append(f"发现未登记工程失败：{error}")
        discovered = []
    if emit:
        for root in discovered:
            emit(f"[发现未登记工程] {root}（可在 products.json 里登记）", "info")
    migrated = migrate_debug_settings(state, old_products, products)
    return {
        "products": products,
        "problems": problems,
        "changed_kinds": changed_kinds,
        "discovered": discovered,
        "migrated": migrated,
    }


def migrate_debug_settings(state: dict, old_products: list[Product],
                           new_products: list[Product]) -> int:
    """工程默认值变化时，未被用户改过的已存探针设置跟着更新（ui.py:821-852）。"""
    old_by_id = {product.id: product for product in old_products}
    saved_all = state.get("debug", {})
    if not isinstance(saved_all, dict):
        return 0
    changed = 0
    for product in new_products:
        old = old_by_id.get(product.id)
        if old is None:
            continue
        for entry in product.entries:
            old_entry = old.entry(entry.preset)
            if old_entry is None:
                continue
            before = old.debug_for(old_entry)
            after = product.debug_for(entry)
            saved = saved_all.get(debug_key(product.id, entry.preset))
            if not isinstance(saved, dict):
                continue
            fields = (
                ("interface", before.interface, after.interface),
                ("transport", before.transport, after.transport),
                ("target", before.target, after.target),
                ("speedKHz", before.speed_khz, after.speed_khz),
            )
            for field, old_value, new_value in fields:
                if old_value != new_value and saved.get(field) == old_value:
                    saved[field] = new_value
                    changed += 1
    return changed


# ---------------------------------------------------------------- 探针 / 选择


def select_preset_product(products: list[Product], product_id: str | None,
                          preset: str | None) -> tuple[Product | None, object | None]:
    """按 id/preset 找产品与目标；调用方决定错误码（这里只返回 None）。"""
    if not product_id:
        return None, None
    product = next((item for item in products if item.id == product_id), None)
    if product is None:
        return None, None
    if preset is None:
        return product, None
    return product, product.entry(preset)


def save_debug_state(state: dict, product_id: str, preset: str,
                     values: dict) -> str:
    """把规范化后的探针设置写回 state.debug（驼峰 speedKHz，ui.py:954-961）。"""
    key = debug_key(product_id, preset)
    state.setdefault("debug", {})[key] = {
        "interface": values.get("interface", "interface/cmsis-dap.cfg"),
        "transport": values.get("transport", "swd"),
        "target": values.get("target", "target/stm32h7x.cfg"),
        "speedKHz": int(values.get("speedKHz", 1000)),
        "verify": bool(values.get("verify", True)),
        "erase": bool(values.get("erase", False)),
    }
    return key


# ---------------------------------------------------------------- 设置分片


SETTINGS_KEYS = ("firmware_packet", "shortcuts", "cmake_inject", "vscode_options",
                 "merge", "web_ui", "skills_root", "skills_last")

SHORTCUTS_RESERVED = ["F2", "F3", "<Control-s>", "<Control-c>", "<Control-x>",
                      "<Control-v>", "<Control-f>", "<Control-a>", "<Control-z>",
                      "<Control-y>"]


def normalize_packet_root_text(text: str) -> str:
    """投递根目录文本规范化（ui.py:977-996）。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    folder = Path(raw).expanduser()
    if folder.is_absolute():
        try:
            relative = os.path.relpath(folder, start=app_dir())
        except ValueError:
            relative = None
        if relative is not None:
            folder = Path(relative)
    normalized = str(folder)
    try:
        if firmware_packet.resolve_root(normalized) == firmware_packet.resolve_root(None):
            return ""
    except OSError:
        pass
    return normalized


def _copy_jsonable(value):
    """浅拷贝结构，避免 GET settings 返回值被外部修改污染 state。"""
    if isinstance(value, dict):
        return {key: _copy_jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_jsonable(item) for item in value]
    return value


def cmake_inject_snapshot(state: dict) -> dict:
    raw = state.get("cmake_inject")
    if not isinstance(raw, dict):
        return {}
    result: dict = {}
    for product_id, cfg in raw.items():
        if not isinstance(cfg, dict):
            continue
        paths = cfg.get("paths")
        if paths is None:
            paths = cfg.get("includeDirs", [])
        defines = cfg.get("defines", [])
        result[product_id] = {
            "paths": [str(item) for item in paths] if isinstance(paths, list) else [],
            "defines": [str(item) for item in defines] if isinstance(defines, list) else [],
        }
    return result


def settings_snapshot(state: dict) -> dict:
    """GET/POST /api/settings 的 settings 分片（契约 3.1.3）。"""
    packet = state.get("firmware_packet")
    packet = packet if isinstance(packet, dict) else {}
    effective = firmware_packet.resolve_root(
        firmware_packet.root_text_from_state(state))
    shortcuts_state = state.get("shortcuts")
    vscode_options = state.get("vscode_options")
    merge_state = state.get("merge")
    web_ui = state.get("web_ui")
    return {
        "firmware_packet": {
            "enabled": bool(packet.get("enabled", True)),
            "root": str(packet.get("root") or ""),
            "effective_root": str(effective),
        },
        "shortcuts": _copy_jsonable(shortcuts_state)
        if isinstance(shortcuts_state, dict) else {},
        "cmake_inject": cmake_inject_snapshot(state),
        "vscode_options": _copy_jsonable(vscode_options)
        if isinstance(vscode_options, dict) else {},
        "merge": _copy_jsonable(merge_state) if isinstance(merge_state, dict) else {},
        "web_ui": _copy_jsonable(web_ui) if isinstance(web_ui, dict) else {},
        "skills_root": str(state.get("skills_root") or ""),
        "skills_last": str(state.get("skills_last") or ""),
    }


def settings_actions() -> list[dict]:
    return [{"action": key, "label": label} for key, label in shortcuts.ACTIONS]


def _validate_shortcuts_into(state: dict, payload: dict, overwrite: bool) -> None:
    if not isinstance(payload, dict):
        raise WebError(400, "invalid_field", "shortcuts 必须是对象", {"field": "shortcuts"})
    existing = state.get("shortcuts")
    mapping = dict(existing) if isinstance(existing, dict) else {}
    for action, sequence in payload.items():
        if action not in shortcuts.ACTION_LABELS:
            raise WebError(400, "invalid_field", f"未知快捷键动作：{action}",
                           {"field": "shortcuts", "action": action})
        if sequence is None:
            mapping.pop(action, None)
            continue
        if not isinstance(sequence, str) or not sequence.strip():
            raise WebError(400, "validation_error", "快捷键必须是字符串或 null",
                           {"field": "shortcuts", "action": action})
        sequence = sequence.strip()
        reason = shortcuts.allowed(sequence)
        if reason is not None:
            raise WebError(400, "validation_error", reason,
                           {"field": "shortcuts", "action": action,
                            "allowed": "F1–F12 或带 Ctrl/Alt 的组合键"})
        mapping[action] = sequence
    # 与 Tk shortcuts_ui 一致：一个序列只能绑一个动作；未显式 overwrite 时 409 让前端确认
    owners: dict[str, list[str]] = {}
    for action, sequence in mapping.items():
        owners.setdefault(sequence, []).append(action)
    conflicts = {sequence: acts for sequence, acts in owners.items()
                 if len(acts) > 1 and sequence in payload.values()}
    if conflicts and not overwrite:
        raise WebError(409, "shortcut_conflict", "快捷键已被其他动作占用，确认后可覆盖",
                       {"conflicts": conflicts})
    if conflicts:
        # overwrite：请求里新绑定的动作接管该序列，旧动作被移除（模拟 Tk 询问覆盖）
        new_owners: dict[str, str] = {}
        for action, sequence in payload.items():
            if isinstance(sequence, str) and sequence.strip():
                new_owners[sequence.strip()] = action
        for sequence, action in new_owners.items():
            for other in owners.get(sequence, []):
                if other != action:
                    mapping.pop(other, None)
    state["shortcuts"] = mapping


def _validate_cmake_inject_into(state: dict, payload: dict) -> None:
    from . import cmake_config

    if not isinstance(payload, dict):
        raise WebError(400, "invalid_field", "cmake_inject 必须是对象",
                       {"field": "cmake_inject"})
    result: dict = {}
    for product_id, cfg in payload.items():
        if not isinstance(cfg, dict):
            raise WebError(400, "invalid_field",
                           f"cmake_inject.{product_id} 必须是对象",
                           {"field": "cmake_inject", "product": product_id})
        paths = cfg.get("paths", cfg.get("includeDirs", []))
        defines = cfg.get("defines", [])
        if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
            raise WebError(400, "invalid_field",
                           f"cmake_inject.{product_id}.paths 必须是字符串数组",
                           {"field": "cmake_inject", "product": product_id})
        if not isinstance(defines, list) or not all(isinstance(item, str) for item in defines):
            raise WebError(400, "invalid_field",
                           f"cmake_inject.{product_id}.defines 必须是字符串数组",
                           {"field": "cmake_inject", "product": product_id})
        for define in defines:
            error = cmake_config.validate_define(define)
            if error:
                raise WebError(400, "validation_error",
                               f"宏定义不合法：{define}（{error}）",
                               {"field": "cmake_inject", "define": define,
                                "reason": error})
        result[str(product_id)] = {"paths": list(paths), "defines": list(defines)}
    state["cmake_inject"] = result


def _validate_vscode_options_into(state: dict, payload: dict) -> None:
    if not isinstance(payload, dict):
        raise WebError(400, "invalid_field", "vscode_options 必须是对象",
                       {"field": "vscode_options"})
    result: dict = {}
    for product_id, variants in payload.items():
        if not isinstance(variants, dict):
            raise WebError(400, "invalid_field",
                           f"vscode_options.{product_id} 必须是对象",
                           {"field": "vscode_options", "product": product_id})
        result[str(product_id)] = {}
        for variant, options in variants.items():
            if not isinstance(options, dict):
                raise WebError(400, "invalid_field",
                               f"vscode_options.{product_id}.{variant} 必须是对象",
                               {"field": "vscode_options", "product": product_id,
                                "variant": variant})
            item = dict(options)
            if "profile" in item and item["profile"] not in vscode_gen.VALID_PROFILES:
                raise WebError(400, "validation_error",
                               f"profile 只能是 {' / '.join(vscode_gen.VALID_PROFILES)}",
                               {"field": "profile", "value": item.get("profile")})
            if "level" in item and item["level"] not in vscode_gen.VALID_LEVELS:
                raise WebError(400, "validation_error",
                               f"优化等级只能是 {' / '.join(vscode_gen.VALID_LEVELS)}",
                               {"field": "level", "value": item.get("level")})
            for flag in ("lto", "printf", "attach"):
                if flag in item and not isinstance(item[flag], bool):
                    raise WebError(400, "validation_error",
                                   f"{flag} 必须是布尔值",
                                   {"field": flag, "value": item.get(flag)})
            result[str(product_id)][str(variant)] = item
    state["vscode_options"] = result


def _validate_merge_into(state: dict, payload: dict) -> None:
    if not isinstance(payload, dict):
        raise WebError(400, "invalid_field", "merge 必须是对象", {"field": "merge"})
    result: dict = {}
    for product_id, cfg in payload.items():
        if not isinstance(cfg, dict):
            raise WebError(400, "invalid_field", f"merge.{product_id} 必须是对象",
                           {"field": "merge", "product": product_id})
        item = dict(cfg)
        for key in ("bootPreset", "appBase", "linkerBase"):
            if key in item and item[key] is not None and not isinstance(item[key], str):
                raise WebError(400, "validation_error",
                               f"merge.{product_id}.{key} 必须是字符串",
                               {"field": key, "product": product_id})
        result[str(product_id)] = item
    state["merge"] = result


def apply_settings_payload(state: dict, payload: dict) -> list[str]:
    """校验并应用 POST /api/settings（全部校验通过后才写 state，避免半更新）。"""
    if not isinstance(payload, dict):
        raise WebError(400, "invalid_json", "请求体必须是 JSON 对象")
    overwrite = payload.get("conflicts") == "overwrite"
    unknown = [key for key in payload
               if key not in SETTINGS_KEYS and key != "conflicts"]
    if unknown:
        raise WebError(400, "invalid_field", f"不支持的设置字段：{', '.join(unknown)}",
                       {"field": unknown[0], "allowed": list(SETTINGS_KEYS)})
    # 先在副本上校验，全部通过后再统一提交，保证失败不部分写入
    staged = json.loads(json.dumps(state, ensure_ascii=False))
    saved_keys: list[str] = []
    for key in payload:
        if key == "conflicts":
            continue
        value = payload[key]
        if key == "firmware_packet":
            if not isinstance(value, dict):
                raise WebError(400, "invalid_field", "firmware_packet 必须是对象",
                               {"field": "firmware_packet"})
            current = staged.get("firmware_packet")
            current = dict(current) if isinstance(current, dict) else {}
            if "enabled" in value:
                if not isinstance(value["enabled"], bool):
                    raise WebError(400, "validation_error", "enabled 必须是布尔值",
                                   {"field": "firmware_packet.enabled"})
                current["enabled"] = value["enabled"]
            if "root" in value:
                if value["root"] is not None and not isinstance(value["root"], str):
                    raise WebError(400, "validation_error", "root 必须是字符串",
                                   {"field": "firmware_packet.root"})
                current["root"] = normalize_packet_root_text(value["root"] or "")
            staged["firmware_packet"] = current
        elif key == "shortcuts":
            _validate_shortcuts_into(staged, value, overwrite)
        elif key == "cmake_inject":
            _validate_cmake_inject_into(staged, value)
        elif key == "vscode_options":
            _validate_vscode_options_into(staged, value)
        elif key == "merge":
            _validate_merge_into(staged, value)
        elif key == "web_ui":
            if not isinstance(value, dict):
                raise WebError(400, "invalid_field", "web_ui 必须是对象",
                               {"field": "web_ui"})
            staged["web_ui"] = value
        elif key in ("skills_root", "skills_last"):
            if value is not None and not isinstance(value, str):
                raise WebError(400, "validation_error", f"{key} 必须是字符串",
                               {"field": key})
            staged[key] = value or ""
        saved_keys.append(key)
    # 写回原字典内容（与 staged 保持同一对象引用，避免 session 持有旧 state）
    state.clear()
    state.update(staged)
    return saved_keys


# ---------------------------------------------------------------- 产品清单管理


class ProductScanSession:
    """产品管理模态的待登记列表（相当于 Tk ProductManager._pending，会话内存）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: list[Path] = []

    def add(self, paths: list[Path]) -> list[Path]:
        added: list[Path] = []
        with self._lock:
            for raw in paths:
                path = Path(raw).resolve()
                if path not in self._pending:
                    self._pending.append(path)
                    added.append(path)
        return added

    def remove(self, paths: list[Path]) -> None:
        keys = {Path(item).resolve() for item in paths}
        with self._lock:
            self._pending = [item for item in self._pending if item not in keys]

    def clear(self) -> None:
        with self._lock:
            self._pending = []

    def list(self) -> list[Path]:
        with self._lock:
            return list(self._pending)

    def payload(self, registry: Registry) -> list[dict]:
        return [{"root": str(root), "record": registry.infer_record(root)}
                for root in self.list()]


def record_paths(registry: Registry, records: list[dict]) -> dict[Path, dict]:
    known: dict[Path, dict] = {}
    for record in records:
        try:
            known[(registry.base_dir / record.get("path", "")).resolve()] = record
        except OSError:
            continue
    return known


def pending_payload(registry: Registry, pending: list[Path]) -> list[dict]:
    return [{"root": str(root), "record": registry.infer_record(root)} for root in pending]


def scan_products_into_pending(registry: Registry, scan_session: ProductScanSession,
                               folder: Path) -> dict:
    """POST /api/products/scan：递归找工程加入会话待登记列表（不写盘）。"""
    folder = Path(folder)
    if not folder.is_absolute():
        folder = registry.base_dir / folder
    try:
        folder = folder.resolve()
    except OSError as error:
        raise WebError(403, "permission_denied", f"无法访问目录：{error}") from None
    if not folder.is_dir():
        raise WebError(400, "invalid_field", f"目录不存在：{folder}",
                       {"field": "path"})
    try:
        found = discover_in(folder, max_depth=8, limit=5000)
    except OSError as error:
        raise WebError(403, "permission_denied", f"无法扫描目录：{error}") from None
    known = {str(path) for path in registry.product_roots()}
    candidates = [path for path in found if str(path) not in known]
    added = scan_session.add(candidates)
    return {
        "path": folder,
        "found": len(found),
        "added": added,
        "pending": scan_session.payload(registry),
        "message": f"扫描到 {len(found)} 个工程，新增 {len(added)} 个待登记",
    }


def add_product_directories(registry: Registry,
                            folders: list[Path]) -> tuple[list[dict], list[tuple[Path, str]]]:
    """等价 ui.py:1478-1532 add_product_directories（目录选择器添加工程）。"""
    records = list(registry.records())
    known = record_paths(registry, records)
    ids = {record.get("id") for record in records}
    added: list[dict] = []
    skipped: list[tuple[Path, str]] = []
    for raw in folders:
        folder = Path(raw).resolve()
        if not folder.is_dir():
            skipped.append((folder, "目录不存在"))
            continue
        if folder in known:
            skipped.append((folder, "已登记"))
            continue
        base = folder.name
        product_id = base
        counter = 2
        while product_id in ids:
            product_id = f"{base}-{counter}"
            counter += 1
        if (folder / "team-dev.json").is_file():
            kind = "team-dev"
        elif (folder / "CMakePresets.json").is_file():
            kind = "presets-only"
        else:
            kind = "git-only"
        record = {"id": product_id, "displayName": product_id,
                  "path": registry.relative_path(folder), "kind": kind,
                  "note": "" if kind != "git-only" else "当前没有 CMake 配置"}
        records.append(record)
        known[folder] = record
        ids.add(product_id)
        added.append({"record": record, "folder": folder, "kind": kind})
    if added:
        try:
            registry.save(records)
        except OSError as error:
            raise WebError(500, "save_failed", f"写 products.json 失败：{error}") from None
    return added, skipped


def add_discovered_products(registry: Registry,
                            roots: list[Path]) -> tuple[list[dict], list[tuple[Path, str]]]:
    """等价 ui.py:2145-2166 ProductManager.add_discovered（未登记工程推断记录）。"""
    records = list(registry.records())
    known = record_paths(registry, records)
    existing = {rec.get("id") for rec in records}
    added: list[dict] = []
    skipped: list[tuple[Path, str]] = []
    for raw in roots:
        root = Path(raw).resolve()
        if not root.is_dir():
            skipped.append((root, "目录不存在"))
            continue
        if root in known:
            skipped.append((root, "已登记"))
            continue
        record = registry.infer_record(root)
        base = record["id"]
        suffix = 2
        while record["id"] in existing:
            record["id"] = f"{base}-{suffix}"
            suffix += 1
        existing.add(record["id"])
        records.append(record)
        known[root] = record
        added.append({"record": record, "folder": root, "kind": record.get("kind", "")})
    if added:
        try:
            registry.save(records)
        except OSError as error:
            raise WebError(500, "save_failed", f"写 products.json 失败：{error}") from None
    return added, skipped


def update_product_record(registry: Registry, original_id: str,
                          record_payload: dict) -> dict:
    """等价 _RecordEditor._save（ui.py:2264-2295）并返回规范化后的记录。"""
    if not isinstance(record_payload, dict):
        raise WebError(400, "invalid_field", "record 必须是对象", {"field": "record"})
    records = list(registry.records())
    original = next((rec for rec in records if rec.get("id") == original_id), None)
    if original is None:
        raise WebError(404, "product_not_found", f"产品 {original_id!r} 不存在",
                       {"field": "original_id"})
    new_id = str(record_payload.get("id", original.get("id", ""))).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", new_id):
        raise WebError(400, "invalid_id",
                       "id 只能用字母、数字、下划线、点和连字符。",
                       {"field": "id", "value": new_id})
    if new_id != original_id and any(rec.get("id") == new_id for rec in records):
        raise WebError(400, "id_duplicate", f"{new_id} 已经登记过了。",
                       {"field": "id", "value": new_id})
    raw_path = str(record_payload.get("path", original.get("path", ""))).strip()
    if not raw_path:
        raise WebError(400, "path_required", "路径为空，填工程目录（相对或绝对）。",
                       {"field": "path"})
    path = Path(raw_path)
    resolved = path if path.is_absolute() else (registry.base_dir / path)
    try:
        is_dir = resolved.resolve().is_dir()
    except OSError:
        is_dir = False
    if not is_dir:
        raise WebError(400, "path_not_found", f"{resolved} 不是目录。",
                       {"field": "path", "path": str(resolved)})
    if "kind" in record_payload:
        kind = record_payload.get("kind")
        if kind not in ("team-dev", "presets-only"):
            raise WebError(400, "invalid_kind",
                           "类型只能是 team-dev 或 presets-only。",
                           {"field": "kind", "value": kind})
    else:
        kind = original.get("kind", "team-dev")
    result = dict(original)
    result.update({
        "id": new_id,
        "displayName": str(record_payload.get(
            "displayName", original.get("displayName", ""))).strip() or new_id,
        "path": path.as_posix() if path.is_absolute() else raw_path.replace("\\", "/"),
        "kind": kind,
        "note": str(record_payload.get("note", original.get("note", ""))).strip(),
    })
    if "optimizationVariable" in record_payload:
        option = str(record_payload.get("optimizationVariable") or "").strip()
        if option:
            result["optimizationVariable"] = option
        else:
            result.pop("optimizationVariable", None)
    records = [result if rec is original else rec for rec in records]
    try:
        registry.save(records)
    except OSError as error:
        raise WebError(500, "save_failed", f"写 products.json 失败：{error}") from None
    return result


def delete_product_record(registry: Registry, product_id: str) -> dict:
    """等价 ProductManager.delete（ui.py:2179-2187），只改清单不删目录。"""
    records = list(registry.records())
    target = next((rec for rec in records if rec.get("id") == product_id), None)
    if target is None:
        raise WebError(404, "product_not_found", f"产品 {product_id!r} 不存在",
                       {"field": "id"})
    remaining = [rec for rec in records if rec is not target]
    try:
        registry.save(remaining)
    except OSError as error:
        raise WebError(500, "save_failed", f"写 products.json 失败：{error}") from None
    return {"deleted": product_id, "records": remaining}


# ---------------------------------------------------------------- VS Code / skills 辅助


def ensure_vscode_settings_for(product: Product, cache_dir: Path, tc=None,
                               emit: Callable[[str, str], None] | None = None) -> bool:
    """等价 ui.py:1317-1332 _ensure_settings_for。"""
    emit = emit or (lambda text, tag="info": None)
    try:
        if not vscode_settings.missing_keys(product):
            return True
        if tc is None:
            from .toolchain import resolve as resolve_tc
            tc = resolve_tc(Path(product.root))
        if not tc.ok():
            return False
        vscode_settings.ensure(product, tc, Path(cache_dir) / "backups" / product.id, emit)
        return not vscode_settings.missing_keys(product)
    except (OSError, ValueError, KeyError) as error:
        emit(f"{product.id}: 自动补 .vscode/settings.json 失败：{error}", "warn")
        return False


def sync_vscode_settings(products: list[Product], cache_dir: Path, tc=None,
                         emit: Callable[[str, str], None] | None = None) -> int:
    """等价 ui.py:1334-1353 _sync_vscode_settings：对全部产品补齐缺失键。"""
    emit = emit or (lambda text, tag="info": None)
    if not products:
        return 0
    if tc is None:
        from .toolchain import resolve as resolve_tc
        try:
            tc = resolve_tc(Path(products[0].root))
        except (OSError, ValueError):
            return 0
    if not tc.ok():
        return 0
    total = 0
    for product in products:
        try:
            total += vscode_settings.ensure(
                product, tc, Path(cache_dir) / "backups" / product.id, emit)
        except OSError as error:
            emit(f"{product.id}: 写 .vscode/settings.json 失败：{error}", "warn")
    if total:
        emit(f"VS Code 工具路径已同步（{total} 项）", "ok")
    return total


def skills_roots(registry: Registry, products: list[Product]) -> list[Path]:
    """等价 ui.py:1616-1622 _skills_roots。"""
    roots = [app_dir(), registry.base_dir, Path(registry.base_dir).parent]
    for product in products or []:
        parent = Path(product.root).parent
        if parent not in roots:
            roots.append(parent)
    return roots


def generated_presets_for(product: Product | None, state: dict) -> list[str]:
    """bootstrap 只读判定：不传 backup_dir，避免给旧条目补标签写盘。"""
    if product is None:
        return []
    try:
        return sorted(vscode_gen.generated_presets(product, state, None))
    except (OSError, ValueError, KeyError):
        return []


def delete_generated_variants(product: Product, presets: list[str], state: dict,
                              cache_dir: Path, emit: Callable[[str, str], None]
                              ) -> dict:
    """等价 ui.py:1386-1419 delete_generated_variant（供 2b 路由复用）。"""
    if not presets:
        raise WebError(400, "invalid_field", "presets 不能为空", {"field": "presets"})
    by_preset = {entry.preset: entry for entry in product.entries}
    unknown = [name for name in presets if name not in by_preset]
    if unknown:
        raise WebError(400, "unknown_preset", f"未知 preset：{'、'.join(unknown)}",
                       {"presets": unknown})
    backup_dir = Path(cache_dir) / "backups" / product.id
    generated = vscode_gen.generated_presets(product, state, backup_dir)
    reject = [name for name in presets if name not in generated]
    if reject:
        raise WebError(400, "not_generated",
                       "只能删除本工具追加的变体（档位列显示「追加」）；团队变体不可删除。",
                       {"presets": reject})
    total = 0
    removed: list[str] = []
    for name in presets:
        total += vscode_gen.remove_preset(product, name, state, backup_dir, emit)
        removed.append(name)
    try:
        vscode_workspace.sync(product, state, emit)
    except Exception as error:  # noqa: BLE001 - 外层工作区失败只记警告（对齐 Tk）
        emit(f"外层工作区配置清理失败：{error}", "warn")
    return {"removed_presets": removed, "total_entries": total}


def merge_saved_state(state: dict, product_id: str) -> dict:
    cfg = (state.get("merge") or {}).get(product_id)
    return dict(cfg) if isinstance(cfg, dict) else {}


def save_merge_state(state: dict, product_id: str, values: dict) -> dict:
    cfg = {
        "bootPreset": values.get("bootPreset", ""),
        "appBase": values.get("appBase", ""),
    }
    if values.get("linkerBase"):
        cfg["linkerBase"] = values["linkerBase"]
    state.setdefault("merge", {})[product_id] = cfg
    return cfg
