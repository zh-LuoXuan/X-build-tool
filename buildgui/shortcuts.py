"""快捷键：动作表、按键规范化、合法性校验。"""
from __future__ import annotations

import re

ACTIONS: list[tuple[str, str]] = [
    ("configure", "仅配置"),
    ("compile", "编译"),
    ("flash", "烧录"),
    ("debug", "调试"),
    ("compile_flash", "编译+烧录"),
    ("debug_all", "编译+烧录+调试"),
    ("test", "测试连接"),
    ("stop", "停止 / 取消"),
]

ACTION_LABELS = dict(ACTIONS)

_FKEY = re.compile(r"^F([1-9]|1[0-2])$")

MODIFIER_KEYS = {
    "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
    "Super_L", "Super_R", "Meta_L", "Meta_R", "Caps_Lock", "Num_Lock",
}

RESERVED = {
    "F2", "F3",
    "<Control-s>", "<Control-c>", "<Control-x>", "<Control-v>",
    "<Control-f>", "<Control-a>", "<Control-z>", "<Control-y>",
}


def _alt_really_down() -> bool | None:
    """Windows：state 里的 0x20000 有时会误报 Alt，查一下真实按键状态。"""
    import os
    if os.name != "nt":
        return None
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x12) & 0x8000)
    except Exception:
        return None


def sequence_from_event(event) -> str:
    """把 Tk KeyPress 事件变成规范化的按键序列；只按修饰键时返回空串。"""
    keysym = getattr(event, "keysym", "")
    if not keysym or keysym in MODIFIER_KEYS:
        return ""
    state = int(getattr(event, "state", 0) or 0)
    parts: list[str] = []
    if state & 0x0004:
        parts.append("Control")
    if state & 0x0001:
        parts.append("Shift")
    alt = bool(state & 0x0008 or state & 0x20000)
    if alt and _alt_really_down() is False:
        alt = False
    if alt:
        parts.append("Alt")
    key = keysym
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    if parts:
        return "<" + "-".join(parts + [key]) + ">"
    return key


def core_key(sequence: str) -> str:
    if sequence.startswith("<") and sequence.endswith(">"):
        return sequence[1:-1].split("-")[-1]
    return sequence


def has_modifier(sequence: str) -> bool:
    return sequence.startswith("<") and "-" in sequence


def allowed(sequence: str) -> str | None:
    """合法返回 None；否则返回提示。只接受 F1–F12 或带 Ctrl/Alt 的组合键。"""
    if not sequence:
        return "请按 F1–F12 或带 Ctrl/Alt 的键"
    if sequence in RESERVED:
        return f"{sequence} 已被编辑器 / 产物管理占用"
    key = core_key(sequence)
    modifier = has_modifier(sequence)
    if _FKEY.match(key):
        return None
    if modifier:
        return None
    return "为了避免打字误触，只支持 F1–F12 或带 Ctrl/Alt 的组合键"


def display(sequence: str | None) -> str:
    if not sequence:
        return "未设置"
    if sequence.startswith("<") and sequence.endswith(">"):
        parts = sequence[1:-1].split("-")
        parts = ["Ctrl" if part == "Control" else part for part in parts]
        return " + ".join(parts)
    return sequence

