#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Botyard UI Common - 静态检查工具（Python 3 标准库，可跨工具复用）。

用途：
    在「改 HTML/CSS/文案/配置 -> 预览 -> 打包」流程中作为提交前检查，校验：
      1. HTML 可被 html.parser 解析；id 在整个 UI 目录唯一；
         data-action 均在 action 注册清单内；data-i18n 键均存在于 labels；
         JS 引用的 id 存在于 HTML（尽力静态检查）；
      2. HTML 片段禁止 <script>（完整页面的 inline <script> 也禁止，仅允许本地 src 外链脚本）；
         禁止内联 on*= 事件与内联 style=（白名单：仅 CSS 自定义属性 --* 且不含颜色字面量）；
         禁止 HTML / 非 tokens CSS 出现硬编码颜色（#hex / rgb() / hsl() 等）；
         禁止外链 CDN（http/https 或 // 资源引用；<a href> 文档链接与注释允许）；
      3. labels / ui.config.json JSON 合法；config 引用列与 data-column 一致；
         config 中的 labelKey 存在于 labels；config.shortcuts 的动作名已在 actions 注册；
      4. 输出中文报告与统计；退出码 0=通过，1=存在错误，2=用法/目标目录错误。

用法示例：
    python tools/check_ui.py --ui-dir preview
    python tools/check_ui.py --ui-dir webui --config webui/config/ui.config.json \
        --labels webui/i18n/labels.zh-CN.json --actions webui/js/actions.js
    python tools/check_ui.py --self-test
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

TOOL_VERSION = "0.1.0"

DEFAULT_EXCLUDES = ("vendor", "node_modules", ".git", "backups", "dist", "__pycache__", ".venv")
HTML_SUFFIXES = {".html", ".htm"}
CSS_SUFFIXES = {".css"}
JS_SUFFIXES = {".js"}

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
RESOURCE_URL_ATTRS = {
    "src", "href", "poster", "data", "action", "background", "srcset",
}
EVENT_ATTR_RE = re.compile(r"^on[a-z]+$")
DATA_UI_RE = re.compile(
    r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?:\.[a-z][a-z0-9]*(?:-[a-z0-9]+)*){0,2}$"
)
COLOR_HEX_RE = re.compile(
    r"(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{4}|[0-9a-fA-F]{3})\b"
)
COLOR_FUNC_RE = re.compile(
    r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\s*\(", re.IGNORECASE
)
CSS_EXTERNAL_RE = re.compile(
    r"(?:url\s*\(\s*['\"]?\s*(?:https?:)?//|@import\s+(?:url\s*\(\s*)?['\"]?\s*(?:https?:)?//)",
    re.IGNORECASE,
)
EXTERNAL_START_RE = re.compile(r"^\s*(?:https?:)?//", re.IGNORECASE)
EXTERNAL_ANY_RE = re.compile(r"https?://", re.IGNORECASE)
RESERVED_COMBOS = {"F5", "F11", "F12", "CTRL+W", "CTRL+T", "CTRL+N", "CTRL+L", "ALT+F4"}


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class Issue:
    level: str          # "error" | "warning"
    rule: str
    message: str
    file: str = ""
    line: int = 0

    def format(self, root: Path) -> str:
        loc = ""
        if self.file:
            try:
                loc = str(Path(self.file).resolve().relative_to(root.resolve()))
            except (ValueError, OSError):
                loc = self.file
            if self.line:
                loc = f"{loc}:{self.line}"
        label = "[错误]" if self.level == "error" else "[警告]"
        prefix = f"{label} ({self.rule})"
        if loc:
            return f"{prefix} {loc}: {self.message}"
        return f"{prefix} {self.message}"


@dataclass
class Report:
    root: Path
    issues: List[Issue] = field(default_factory=list)
    info: List[str] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)

    def error(self, rule: str, message: str, file: object = "", line: int = 0) -> None:
        self.issues.append(Issue("error", rule, message, str(file) if file else "", int(line or 0)))

    def warn(self, rule: str, message: str, file: object = "", line: int = 0) -> None:
        self.issues.append(Issue("warning", rule, message, str(file) if file else "", int(line or 0)))

    @property
    def errors(self) -> int:
        return sum(1 for i in self.issues if i.level == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for i in self.issues if i.level == "warning")

    def bump(self, key: str, amount: int = 1) -> None:
        self.stats[key] = self.stats.get(key, 0) + amount


@dataclass
class CheckOptions:
    ui_dir: str = "."
    config: Optional[str] = None
    labels: Optional[str] = None
    actions: Optional[str] = None
    tokens: Optional[str] = None
    excludes: Sequence[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))


# ---------------------------------------------------------------------------
# 通用文本工具
# ---------------------------------------------------------------------------
def read_text(path: Path, report: Report) -> Optional[str]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        report.error("io", f"无法读取文件: {exc}", path)
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        report.error("encoding", f"文件不是合法 UTF-8 文本: {exc}", path)
        return None
    if "\x00" in text:
        report.error("encoding", "文件包含 NUL 字节，可能是二进制文件", path)
        return None
    return text


def strip_block_comments(text: str, open_tok: str, close_tok: str) -> str:
    """去掉块注释但保留换行数量，保证行号不偏移。"""
    pattern = re.compile(re.escape(open_tok) + r".*?" + re.escape(close_tok), re.S)

    def repl(match: "re.Match[str]") -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    return pattern.sub(repl, text)


def strip_js_comments(text: str) -> str:
    """简单 JS 注释剥离：识别单/双/模板字符串与 //、/* */，保留换行与字符串内容。"""
    out: List[str] = []
    i = 0
    n = len(text)
    state: Optional[str] = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state is None:
            if ch == "/" and nxt == "/":
                state = "//"
                out.append("  ")
                i += 2
                continue
            if ch == "/" and nxt == "*":
                state = "/*"
                out.append("  ")
                i += 2
                continue
            if ch in ("'", '"', "`"):
                state = ch
                out.append(ch)
                i += 1
                continue
            out.append(ch)
            i += 1
            continue
        if state in ("'", '"', "`"):
            out.append(ch)
            i += 1
            if ch == "\\" and i < n:
                out.append(text[i])
                i += 1
                continue
            if ch == state:
                state = None
            continue
        if state == "//":
            if ch == "\n":
                state = None
                out.append("\n")
            else:
                out.append(" ")
            i += 1
            continue
        if state == "/*":
            if ch == "*" and nxt == "/":
                state = None
                out.append("  ")
                i += 2
                continue
            out.append("\n" if ch == "\n" else " ")
            i += 1
            continue
    return "".join(out)


def find_color_literals(text: str) -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    for regex in (COLOR_HEX_RE, COLOR_FUNC_RE):
        for match in regex.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            found.append((line, match.group(0)))
    found.sort(key=lambda item: (item[0], item[1]))
    return found


def has_external_url(value: str) -> bool:
    if not value:
        return False
    if EXTERNAL_START_RE.match(value):
        return True
    return bool(EXTERNAL_ANY_RE.search(value))


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


# ---------------------------------------------------------------------------
# HTML 解析
# ---------------------------------------------------------------------------
@dataclass
class HtmlParseResult:
    path: Path
    is_full_page: bool = False
    ids: List[Tuple[str, int]] = field(default_factory=list)
    actions: List[Tuple[str, int, str]] = field(default_factory=list)
    i18n: List[Tuple[str, str, int]] = field(default_factory=list)
    columns: Dict[str, List[str]] = field(default_factory=dict)
    table_lines: Dict[str, int] = field(default_factory=dict)
    local_resources: List[Tuple[str, int, str]] = field(default_factory=list)


class UiHtmlParser(HTMLParser):
    def __init__(self, path: Path, text: str, report: Report) -> None:
        super().__init__(convert_charrefs=True)
        self.path = path
        self.report = report
        self.result = HtmlParseResult(path=path)
        # 栈元素：(tag, 当前继承的 data-list 名称, 起始行)
        self.stack: List[Tuple[str, Optional[str], int]] = []
        self.current_script: Optional[Dict[str, object]] = None
        self.in_style = False
        self.style_reported = False

    # -- 基础 --
    def _current_list(self) -> Optional[str]:
        if not self.stack:
            return None
        return self.stack[-1][1]

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower().startswith("doctype"):
            self.result.is_full_page = True

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        self._process_start(tag, attrs)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        self._process_start(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def _process_start(self, tag: str, raw_attrs: List[Tuple[str, Optional[str]]]) -> None:
        line = self.getpos()[0]
        attrs: Dict[str, str] = {}
        for name, value in raw_attrs:
            attrs[name.lower()] = "" if value is None else value

        if tag == "html":
            self.result.is_full_page = True

        # <script> / <style> 规则
        if tag == "script":
            if not self.result.is_full_page:
                self.report.error(
                    "fragment-script",
                    "HTML 片段禁止 <script>；页面脚本请放在完整页面并通过本地外部 JS 文件加载",
                    self.path,
                    line,
                )
                self.current_script = {"line": line, "src": attrs.get("src", ""), "reported": True}
            elif "src" not in attrs or not attrs.get("src", "").strip():
                self.report.error(
                    "inline-script",
                    "禁止内联 <script>（缺少 src）；请把脚本放到本地外部 JS 文件并用 <script src=...> 引入",
                    self.path,
                    line,
                )
                self.current_script = {"line": line, "src": "", "reported": True}
            else:
                self.current_script = {"line": line, "src": attrs.get("src", ""), "reported": False}
        elif tag == "style":
            self.in_style = True
            self.style_reported = False
            self.report.error(
                "inline-style-block",
                "禁止内联 <style> 块；样式请放到外部 CSS 文件（颜色只能引用 tokens 变量）",
                self.path,
                line,
            )
            self.style_reported = True

        parent_list = self._current_list()
        declared_list = attrs.get("data-list")
        if "data-list" in attrs:
            if not declared_list or not declared_list.strip():
                self.report.error("empty-list", "data-list 的值不能为空", self.path, line)
                child_list = parent_list
            else:
                child_list = declared_list.strip()
                if child_list not in self.result.table_lines:
                    self.result.table_lines[child_list] = line
                    self.result.columns.setdefault(child_list, [])
        else:
            child_list = parent_list

        # id 唯一性在汇总阶段校验
        if "id" in attrs:
            id_val = attrs["id"]
            if not id_val.strip():
                self.report.error("empty-id", "id 属性不能为空", self.path, line)
            else:
                self.result.ids.append((id_val, line))

        # data-action
        if "data-action" in attrs:
            action = attrs["data-action"].strip()
            if not action:
                self.report.error("empty-action", "data-action 的值不能为空", self.path, line)
            elif re.search(r"\s", action):
                self.report.error(
                    "invalid-action-format", f"data-action 值不能包含空白字符: \"{action}\"", self.path, line
                )
            else:
                self.result.actions.append((action, line, tag))

        # data-i18n 系列
        for attr_name in ("data-i18n", "data-i18n-placeholder", "data-i18n-title", "data-i18n-aria-label"):
            if attr_name in attrs:
                key = attrs[attr_name].strip()
                if not key:
                    self.report.error("empty-i18n", f"{attr_name} 的文案键不能为空", self.path, line)
                else:
                    self.result.i18n.append((attr_name, key, line))

        # data-column 归属最近的 data-list 容器
        if "data-column" in attrs:
            col = attrs["data-column"].strip()
            if not col:
                self.report.error("empty-column", "data-column 的值不能为空", self.path, line)
            elif child_list is None and parent_list is None and declared_list is None:
                self.report.warn(
                    "column-outside-list",
                    f"data-column=\"{col}\" 不在 data-list 容器内，无法对照 ui.config.json",
                    self.path,
                    line,
                )
            else:
                target_list = declared_list.strip() if declared_list else (parent_list or self._current_list())
                if target_list is None:
                    self.report.warn(
                        "column-outside-list",
                        f"data-column=\"{col}\" 不在 data-list 容器内，无法对照 ui.config.json",
                        self.path,
                        line,
                    )
                else:
                    cols = self.result.columns.setdefault(target_list, [])
                    if col not in cols:
                        cols.append(col)

        # data-ui 命名格式
        if "data-ui" in attrs:
            ui_name = attrs["data-ui"].strip()
            if not ui_name:
                self.report.error("data-ui-format", "data-ui 的值不能为空", self.path, line)
            elif not DATA_UI_RE.match(ui_name):
                self.report.error(
                    "data-ui-format",
                    f"data-ui 值不符合命名约定: \"{ui_name}\"（推荐 <area>.<component>[.<variant>]，"
                    "同时兼容 kebab 命名）",
                    self.path,
                    line,
                )
            elif "." not in ui_name:
                self.report.warn(
                    "data-ui-legacy",
                    f"data-ui=\"{ui_name}\" 为旧式 kebab 命名，建议使用 <area>.<component>[.<variant>]",
                    self.path,
                    line,
                )

        # 内联事件属性 on*
        for attr_name in attrs:
            if EVENT_ATTR_RE.match(attr_name):
                self.report.error(
                    "inline-event",
                    f"禁止内联事件属性 {attr_name}=；请改用 data-action 并在 actions 注册",
                    self.path,
                    line,
                )

        # 内联 style=：白名单仅允许 CSS 自定义属性 --* 且不得含颜色字面量
        if "style" in attrs:
            style_val = attrs["style"]
            decls = [d.strip() for d in style_val.split(";") if d.strip()]
            bad: List[str] = []
            if not decls:
                bad.append("(空 style)")
            for decl in decls:
                if not decl.startswith("--"):
                    bad.append(decl)
                    continue
                if COLOR_HEX_RE.search(decl) or COLOR_FUNC_RE.search(decl):
                    bad.append(decl)
            if bad:
                self.report.error(
                    "inline-style",
                    "禁止内联 style= 属性（白名单仅限 --* CSS 自定义属性且不含颜色字面量）: "
                    + "; ".join(bad[:3]),
                    self.path,
                    line,
                )

        # HTML 颜色相关属性
        for color_attr in ("bgcolor", "color"):
            if color_attr in attrs:
                self.report.error(
                    "html-color-attr",
                    f"禁止使用 HTML 颜色属性 {color_attr}=；请使用 CSS 类与 var(--color-*)",
                    self.path,
                    line,
                )

        # 外链资源与本地资源引用
        for attr_name in RESOURCE_URL_ATTRS:
            if attr_name not in attrs:
                continue
            value = attrs[attr_name].strip()
            if not value:
                continue
            if has_external_url(value):
                if tag == "a" and attr_name == "href":
                    # 文档/说明链接允许
                    continue
                self.report.error(
                    "external-cdn",
                    f"禁止外链资源 <{tag} {attr_name}=\"{value}\">；只允许本地相对路径（注释/文档链接除外）",
                    self.path,
                    line,
                )
                continue
            if tag == "script" and attr_name == "src":
                self.result.local_resources.append((value, line, "script"))
            elif tag == "link" and attr_name == "href" and "stylesheet" in attrs.get("rel", "").lower():
                self.result.local_resources.append((value, line, "stylesheet"))

        if tag not in VOID_TAGS:
            self.stack.append((tag, child_list, line))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script":
            self.current_script = None
        elif tag == "style":
            self.in_style = False
        # 找到最近的同名开始标签并弹栈
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if not data or not data.strip():
            return
        if self.current_script is not None:
            info = self.current_script
            if self.result.is_full_page and not info.get("reported"):
                self.report.error(
                    "inline-script",
                    "禁止内联 <script> 内容；请使用本地外部 JS 文件",
                    self.path,
                    int(info.get("line", 0)),
                )
                info["reported"] = True
            elif not self.result.is_full_page and not info.get("reported"):
                self.report.error(
                    "fragment-script",
                    "HTML 片段禁止 <script>",
                    self.path,
                    int(info.get("line", 0)),
                )
                info["reported"] = True
        # <style> 块本身已报错，内容不再重复检查


def parse_html_file(path: Path, report: Report) -> Optional[HtmlParseResult]:
    text = read_text(path, report)
    if text is None:
        return None
    parser = UiHtmlParser(path, text, report)
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:  # HTMLParser 对严重畸形输入可能抛异常
        report.error("html-parse", f"HTML 解析失败: {exc}", path)
        return parser.result

    result = parser.result

    # 本地资源存在性（容错：缺失只警告，路径以 / 开头或 data: 等跳过）
    for ref, line, kind in result.local_resources:
        if ref.startswith(("/", "data:", "javascript:", "mailto:", "#")):
            continue
        clean = ref.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            continue
        target = (path.parent / clean).resolve()
        if not target.exists():
            report.warn(
                "missing-local-resource",
                f"本地 {kind} 资源不存在: {ref}（解析为 {target}）",
                path,
                line,
            )

    # HTML 中的硬编码颜色（去注释后扫描原始文本）
    stripped = strip_block_comments(text, "<!--", "-->")
    for line, literal in find_color_literals(stripped):
        report.error(
            "hardcoded-color",
            f"HTML 中出现硬编码颜色字面量 \"{literal}\"；请改用 CSS 类与 var(--color-*)",
            path,
            line,
        )
    return result


# ---------------------------------------------------------------------------
# JSON / actions 解析
# ---------------------------------------------------------------------------
def load_json_file(path: Path, report: Report, kind: str) -> Optional[object]:
    text = read_text(path, report)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        report.error(
            "invalid-json",
            f"{kind} 不是合法 JSON: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）",
            path,
            exc.lineno,
        )
        return None


def extract_object_top_keys(text: str, open_index: int) -> List[str]:
    """从 text[open_index] == '{' 开始提取顶层对象键（忽略嵌套对象/数组/字符串内容）。"""
    n = len(text)
    i = open_index + 1
    depth = 1
    keys: List[str] = []
    while i < n and depth > 0:
        ch = text[i]
        if ch in ("'", '"', "`"):
            quote = ch
            j = i + 1
            buf: List[str] = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    buf.append(text[j:j + 2])
                    j += 2
                    continue
                if c == quote:
                    break
                buf.append(c)
                j += 1
            if depth == 1:
                k = j + 1
                while k < n and text[k].isspace():
                    k += 1
                if k < n and text[k] == ":":
                    keys.append("".join(buf))
                    i = k + 1
                    continue
            i = j + 1
            continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            i += 1
            continue
        if depth == 1 and (ch.isalpha() or ch in "_$"):
            match = re.match(r"[A-Za-z_$][\w$.-]*\s*:", text[i:])
            if match:
                key = match.group(0).split(":", 1)[0].strip()
                keys.append(key)
                i += match.end()
                continue
        i += 1
    return keys


def extract_actions_from_js(text: str) -> Tuple[Set[str], bool]:
    clean = strip_js_comments(text)
    names: Set[str] = set()
    found = False
    # BotyardUI.registerActions({ 'a.b': fn, ... })
    for match in re.finditer(r"registerActions\s*\(\s*\{", clean):
        found = True
        brace = clean.find("{", match.end() - 1)
        if brace != -1:
            names.update(extract_object_top_keys(clean, brace))
    # BotyardUI.registerAction('a.b', fn)
    for match in re.finditer(r"registerAction\s*\(\s*(['\"])((?:\\.|(?!\1).)*)\1", clean, re.S):
        found = True
        names.add(match.group(2))
    # window.BotyardActions = { ... } / var ACTIONS = { ... } / actions = { ... }
    for match in re.finditer(
        r"(?<![\w.$])(?:BotyardActions|ACTIONS|actions)\s*=\s*\{|\bwindow\.(?:BotyardActions|ACTIONS|actions)\s*=\s*\{",
        clean,
    ):
        found = True
        brace = clean.find("{", match.end() - 1)
        if brace != -1:
            names.update(extract_object_top_keys(clean, brace))
    return names, found


def extract_actions_from_json(data: object) -> Tuple[Optional[Set[str]], Optional[str]]:
    if isinstance(data, list):
        items: Iterable[object] = data
    elif isinstance(data, dict):
        if "actions" in data and isinstance(data["actions"], (list, dict)):
            inner = data["actions"]
            items = list(inner.keys()) if isinstance(inner, dict) else inner
        else:
            items = list(data.keys())
    else:
        return None, "actions JSON 必须为数组或对象（键为动作名，或 {\"actions\": [...]}）"
    names: Set[str] = set()
    for item in items:
        if isinstance(item, str) and item.strip():
            names.add(item.strip())
        elif isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
            names.add(item["name"].strip())
        else:
            return None, f"actions 清单包含无效项: {item!r}"
    return names, None


def resolve_input(
    explicit: Optional[str],
    candidates: Sequence[Path],
    label: str,
    report: Report,
) -> Optional[Path]:
    """解析显式或自动发现的输入文件；显式缺失报错误，自动缺失给警告并跳过（容错缺省）。"""
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_absolute():
            path = (Path.cwd() / path).resolve()
        if not path.exists():
            report.error(f"missing-{label}", f"{label} 文件不存在: {path}", path)
            return None
        if not path.is_file():
            report.error(f"missing-{label}", f"{label} 路径不是文件: {path}", path)
            return None
        return path
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    cand_text = "、".join(str(c) for c in candidates)
    report.warn(
        f"auto-{label}",
        f"未自动发现 {label}（尝试: {cand_text}），已跳过相关校验；可用 --{label} 指定",
    )
    return None


def resolve_actions_file(path: Optional[Path], explicit: bool, report: Report) -> Optional[Set[str]]:
    if path is None:
        return None
    if path.suffix.lower() == ".json":
        data = load_json_file(path, report, "actions")
        if data is None:
            return None
        names, err = extract_actions_from_json(data)
        if err:
            report.error("invalid-actions", err, path)
            return None
        report.info.append(f"actions 清单(JSON): {path}（{len(names)} 个动作）")
        return names
    text = read_text(path, report)
    if text is None:
        return None
    names, found = extract_actions_from_js(text)
    if not found:
        if explicit:
            report.error(
                "unparsed-actions",
                "无法从 actions 文件解析动作名；支持 BotyardUI.registerActions({...})、"
                "BotyardUI.registerAction('name', fn)、window.BotyardActions = {...} 或 JSON 清单",
                path,
            )
            return None
        report.warn(
            "unparsed-actions",
            "无法从自动发现的 actions 文件解析动作名，已跳过 data-action 校验；支持 registerActions({...}) 等约定",
            path,
        )
        return None
    report.info.append(f"actions 清单(JS): {path}（{len(names)} 个动作）")
    return names


# ---------------------------------------------------------------------------
# JS id 引用静态检查
# ---------------------------------------------------------------------------
JS_ID_PATTERNS = (
    ("getElementById", re.compile(r"getElementById\s*\(\s*(['\"])([^'\"\n]+)\1\s*\)")),
    ("byId", re.compile(r"\bbyId\s*\(\s*(['\"])([^'\"\n]+)\1\s*\)")),
    ("querySelector", re.compile(r"querySelector(?:All)?\s*\(\s*(['\"])#([A-Za-z][\w:-]*)\1\s*\)")),
)


def extract_js_id_refs(text: str) -> List[Tuple[int, str, str]]:
    clean = strip_js_comments(text)
    refs: List[Tuple[int, str, str]] = []
    for func_name, regex in JS_ID_PATTERNS:
        for match in regex.finditer(clean):
            refs.append((line_of(clean, match.start()), match.group(2), func_name))
    refs.sort(key=lambda item: item[0])
    return refs


# ---------------------------------------------------------------------------
# 配置校验
# ---------------------------------------------------------------------------
def validate_labels(data: object, path: Path, report: Report) -> Optional[Dict[str, str]]:
    if not isinstance(data, dict):
        report.error("labels-format", "labels 必须为扁平 JSON 对象（键 -> 文案字符串）", path)
        return None
    labels: Dict[str, str] = {}
    ok = True
    for key, value in data.items():
        if not isinstance(key, str) or not key:
            report.error("labels-format", "labels 存在空键或非字符串键", path)
            ok = False
            continue
        if not isinstance(value, str):
            report.error("labels-format", f"labels 键 \"{key}\" 的值必须是字符串", path)
            ok = False
            continue
        labels[key] = value
    if not ok:
        return None
    return labels


def column_key_of(col: object) -> Optional[str]:
    if isinstance(col, str):
        return col.strip() or None
    if isinstance(col, dict):
        key = col.get("key")
        if isinstance(key, str) and key.strip():
            return key.strip()
    return None


def validate_config(
    data: object,
    path: Path,
    report: Report,
    labels: Optional[Dict[str, str]],
    action_names: Optional[Set[str]],
) -> Optional[Dict[str, Dict[str, object]]]:
    if not isinstance(data, dict):
        report.error("config-format", "ui.config.json 顶层必须为 JSON 对象", path)
        return None
    result: Dict[str, Dict[str, object]] = {}
    ok = True

    tables = data.get("tables")
    if tables is not None:
        if not isinstance(tables, dict):
            report.error("config-format", "ui.config.json 的 tables 必须为对象", path)
            ok = False
        else:
            for list_name, table_def in tables.items():
                if not isinstance(list_name, str) or not list_name.strip():
                    report.error("config-format", "tables 的表名必须为非空字符串", path)
                    ok = False
                    continue
                if not isinstance(table_def, dict):
                    report.error("config-format", f"tables[\"{list_name}\"] 必须为对象", path)
                    ok = False
                    continue
                table_label_key = table_def.get("labelKey")
                if isinstance(table_label_key, str) and labels is not None and table_label_key not in labels:
                    report.error(
                        "missing-config-label",
                        f"tables[\"{list_name}\"].labelKey = \"{table_label_key}\" 不存在于 labels",
                        path,
                    )
                    ok = False
                columns = table_def.get("columns")
                if not isinstance(columns, list):
                    report.error("config-format", f"tables[\"{list_name}\"].columns 必须为数组", path)
                    ok = False
                    continue
                keys: List[str] = []
                for idx, col in enumerate(columns):
                    key = column_key_of(col)
                    if key is None:
                        report.error(
                            "config-format",
                            f"tables[\"{list_name}\"].columns[{idx}] 缺少有效 key（字符串或对象 key）",
                            path,
                        )
                        ok = False
                        continue
                    if key in keys:
                        report.error(
                            "config-format",
                            f"tables[\"{list_name}\"].columns 中列 key 重复: \"{key}\"",
                            path,
                        )
                        ok = False
                        continue
                    keys.append(key)
                    if isinstance(col, dict):
                        label_key = col.get("labelKey")
                        if isinstance(label_key, str) and labels is not None and label_key not in labels:
                            report.error(
                                "missing-config-label",
                                f"tables[\"{list_name}\"].columns[\"{key}\"].labelKey = \"{label_key}\" "
                                "不存在于 labels",
                                path,
                            )
                            ok = False
                result[list_name] = {"keys": keys}

    shortcuts = data.get("shortcuts")
    if shortcuts is not None:
        if not isinstance(shortcuts, dict):
            report.error("config-format", "ui.config.json 的 shortcuts 必须为对象", path)
            ok = False
        else:
            for combo, action_name in shortcuts.items():
                if not isinstance(combo, str) or not combo.strip():
                    report.error("config-format", "shortcuts 的组合键必须为非空字符串", path)
                    ok = False
                    continue
                if not isinstance(action_name, str) or not action_name.strip():
                    report.error(
                        "config-format",
                        f"shortcuts[\"{combo}\"] 必须为已注册动作名字符串",
                        path,
                    )
                    ok = False
                    continue
                if action_names is not None and action_name not in action_names:
                    report.error(
                        "unknown-shortcut-action",
                        f"shortcuts[\"{combo}\"] = \"{action_name}\" 未在 actions 注册表中",
                        path,
                    )
                    ok = False
                normalized = combo.upper().replace(" ", "")
                if normalized in RESERVED_COMBOS:
                    report.warn(
                        "reserved-shortcut",
                        f"快捷键 \"{combo}\" 可能被浏览器保留，无法可靠拦截",
                        path,
                    )

    return result if ok or result else ({} if ok else None)


# ---------------------------------------------------------------------------
# 主检查流程
# ---------------------------------------------------------------------------
def _resolve_root(ui_dir: str) -> Path:
    root = Path(ui_dir).expanduser()
    if not root.is_absolute():
        root = (Path.cwd() / root)
    return root.resolve()


def run_checks(options: CheckOptions) -> Report:
    root = _resolve_root(options.ui_dir)
    report = Report(root=root)
    if not root.exists() or not root.is_dir():
        report.error("missing-ui-dir", f"UI 目录不存在或不是目录: {root}", root)
        return report

    excludes = set(DEFAULT_EXCLUDES)
    excludes.update(options.excludes or [])
    report.info.append(f"check_ui.py 版本 {TOOL_VERSION}")
    report.info.append(f"排除目录: {', '.join(sorted(excludes))}")

    # ---- 解析可选输入 ----
    config_path = resolve_input(
        options.config,
        [root / "ui.config.json", root / "config" / "ui.config.json"],
        "config",
        report,
    )
    labels_path = resolve_input(
        options.labels,
        [root / "labels.zh-CN.json", root / "i18n" / "labels.zh-CN.json"],
        "labels",
        report,
    )
    actions_path = resolve_input(
        options.actions,
        [root / "actions.js", root / "actions.json", root / "js" / "actions.js", root / "mock.js"],
        "actions",
        report,
    )

    # tokens 文件：唯一允许颜色字面量的 CSS
    token_paths: Set[Path] = set()
    if options.tokens:
        token_path = Path(options.tokens).expanduser()
        if not token_path.is_absolute():
            token_path = (Path.cwd() / token_path).resolve()
        if not token_path.exists():
            report.error("missing-tokens", f"tokens 文件不存在: {token_path}", token_path)
        else:
            token_paths.add(token_path.resolve())
    else:
        for cand in (root / "tokens" / "theme.css", root / "styles" / "theme.css", root / "theme.css"):
            if cand.exists():
                token_paths.add(cand.resolve())
                break
    if token_paths:
        report.info.append("tokens 文件（允许颜色字面量）: " + ", ".join(str(p) for p in sorted(token_paths)))
    else:
        report.info.append("未发现 tokens 文件（theme.css）；所有 CSS 均按非 tokens CSS 检查颜色")

    labels = None
    if labels_path:
        data = load_json_file(labels_path, report, "labels")
        if data is not None:
            labels = validate_labels(data, labels_path, report)
            if labels is not None:
                report.info.append(f"labels: {labels_path}（{len(labels)} 个文案键）")
                report.stats["labels"] = len(labels)

    action_names = resolve_actions_file(actions_path, bool(options.actions), report)
    if action_names is not None:
        report.stats["actions"] = len(action_names)

    config_tables: Optional[Dict[str, Dict[str, object]]] = None
    if config_path:
        data = load_json_file(config_path, report, "config")
        if data is not None:
            config_tables = validate_config(data, config_path, report, labels, action_names)
            if config_tables is not None:
                report.info.append(f"config: {config_path}（{len(config_tables)} 个表格配置）")

    # ---- 收集文件 ----
    html_files: List[Path] = []
    css_files: List[Path] = []
    js_files: List[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            rel_parts = path.relative_to(root).parts[:-1]
        except ValueError:
            continue
        if any(part in excludes for part in rel_parts):
            continue
        suffix = path.suffix.lower()
        if suffix in HTML_SUFFIXES:
            html_files.append(path)
        elif suffix in CSS_SUFFIXES:
            css_files.append(path)
        elif suffix in JS_SUFFIXES:
            js_files.append(path)

    report.stats["html_files"] = len(html_files)
    report.stats["css_files"] = len(css_files)
    report.stats["js_files"] = len(js_files)

    # ---- HTML ----
    all_ids: Dict[str, Tuple[Path, int]] = {}
    html_actions: List[Tuple[Path, int, str]] = []
    html_i18n: List[Tuple[Path, int, str, str]] = []
    html_tables: Dict[str, Dict[str, object]] = {}

    for path in html_files:
        result = parse_html_file(path, report)
        if result is None:
            continue
        for id_val, line in result.ids:
            report.stats["ids"] = report.stats.get("ids", 0) + 1
            if id_val in all_ids:
                prev_path, prev_line = all_ids[id_val]
                try:
                    prev_rel = prev_path.resolve().relative_to(root)
                except ValueError:
                    prev_rel = prev_path
                report.error(
                    "duplicate-id",
                    f"id 重复: \"{id_val}\"（首次出现于 {prev_rel}:{prev_line}）",
                    path,
                    line,
                )
            else:
                all_ids[id_val] = (path, line)
        for action, line, _tag in result.actions:
            report.stats["data_actions"] = report.stats.get("data_actions", 0) + 1
            html_actions.append((path, line, action))
        for attr_name, key, line in result.i18n:
            report.stats["i18n_attrs"] = report.stats.get("i18n_attrs", 0) + 1
            html_i18n.append((path, line, attr_name, key))
        for list_name, cols in result.columns.items():
            table = html_tables.setdefault(
                list_name,
                {"columns": [], "first": (path, result.table_lines.get(list_name, 1))},
            )
            for col in cols:
                if col not in table["columns"]:
                    table["columns"].append(col)
            if list_name not in result.table_lines and "first" not in table:
                table["first"] = (path, 1)

    report.stats["tables"] = len(html_tables)

    # ---- data-action 对照 actions 注册表 ----
    if action_names is not None:
        html_actions_sorted = sorted(html_actions, key=lambda item: (str(item[0]), item[1], item[2]))
        for path, line, action in html_actions_sorted:
            if action not in action_names:
                report.error(
                    "unknown-action",
                    f"data-action=\"{action}\" 未在 actions 注册表中（支持 registerActions/registerAction/"
                    "BotyardActions 或 JSON 清单）",
                    path,
                    line,
                )

    # ---- data-i18n 对照 labels ----
    if labels is not None:
        for path, line, attr_name, key in html_i18n:
            if key not in labels:
                report.error(
                    "missing-i18n",
                    f"{attr_name} 的文案键 \"{key}\" 不存在于 labels",
                    path,
                    line,
                )

    # ---- config 表格列 vs HTML data-column ----
    if config_tables is not None:
        for list_name, cfg in config_tables.items():
            expected = list(cfg.get("keys", []))
            if list_name not in html_tables:
                report.warn(
                    "table-not-in-html",
                    f"ui.config.json 的 tables[\"{list_name}\"] 未在 HTML 中找到 data-list 容器"
                    "（可能由 JS 动态生成，无法校验 data-column）",
                    config_path,
                )
                continue
            table = html_tables[list_name]
            actual = list(table.get("columns", []))
            first_path, first_line = table.get("first", (None, 1))
            missing = [k for k in expected if k not in actual]
            unknown = [k for k in actual if k not in expected]
            if missing:
                report.error(
                    "missing-column",
                    f"data-list=\"{list_name}\" 缺少 config 定义的列 data-column: {', '.join(missing)}",
                    first_path,
                    first_line,
                )
            if unknown:
                report.error(
                    "unknown-column",
                    f"data-list=\"{list_name}\" 出现 config 未定义的列 data-column: {', '.join(unknown)}",
                    first_path,
                    first_line,
                )
            if not missing and not unknown and expected != actual:
                report.warn(
                    "column-order",
                    f"data-list=\"{list_name}\" 的 data-column 顺序与 config.tables 不一致（列顺序由 config 决定，建议同步）",
                    first_path,
                    first_line,
                )
        for list_name, table in html_tables.items():
            if list_name not in config_tables:
                first_path, first_line = table.get("first", (None, 1))
                report.warn(
                    "table-not-in-config",
                    f"HTML 中的 data-list=\"{list_name}\" 未在 ui.config.json 的 tables 中定义",
                    first_path,
                    first_line,
                )

    # ---- CSS ----
    for path in css_files:
        text = read_text(path, report)
        if text is None:
            continue
        stripped = strip_block_comments(text, "/*", "*/")
        for match in CSS_EXTERNAL_RE.finditer(stripped):
            report.error(
                "external-cdn",
                f"CSS 中禁止外链资源: {match.group(0).strip()}",
                path,
                line_of(stripped, match.start()),
            )
        resolved = path.resolve()
        if resolved in token_paths:
            report.stats["token_css_files"] = report.stats.get("token_css_files", 0) + 1
            continue
        report.stats["checked_css_files"] = report.stats.get("checked_css_files", 0) + 1
        for line, literal in find_color_literals(stripped):
            report.error(
                "hardcoded-color",
                f"非 tokens CSS 中出现硬编码颜色 \"{literal}\"；请改用 var(--color-*)（颜色字面量只能放在 tokens/theme.css）",
                path,
                line,
            )

    # ---- JS：引用的 id 是否存在 ----
    for path in js_files:
        text = read_text(path, report)
        if text is None:
            continue
        for line, id_val, func_name in extract_js_id_refs(text):
            report.stats["js_id_refs"] = report.stats.get("js_id_refs", 0) + 1
            if id_val not in all_ids:
                report.error(
                    "unknown-js-id",
                    f"JS 通过 {func_name} 引用的 id \"{id_val}\" 在 HTML 中不存在",
                    path,
                    line,
                )

    return report


def format_report(report: Report) -> str:
    lines: List[str] = []
    lines.append("=== check_ui.py 静态检查报告 ===")
    lines.append(f"目标目录: {report.root}")
    for info in report.info:
        lines.append(f"[信息] {info}")
    if report.issues:
        lines.append("--- 问题列表 ---")
        for issue in report.issues:
            lines.append(issue.format(report.root))
    lines.append("--- 统计 ---")
    stat_labels = [
        ("html_files", "HTML 文件"),
        ("css_files", "CSS 文件"),
        ("checked_css_files", "已查颜色 CSS 文件"),
        ("token_css_files", "tokens CSS 文件"),
        ("js_files", "JS 文件"),
        ("ids", "HTML id 数量"),
        ("data_actions", "data-action 引用"),
        ("actions", "已注册动作"),
        ("i18n_attrs", "data-i18n 引用"),
        ("labels", "labels 文案键"),
        ("tables", "data-list 表格"),
        ("js_id_refs", "JS 引用 id"),
    ]
    for key, label in stat_labels:
        if key in report.stats:
            lines.append(f"  {label}: {report.stats[key]}")
    lines.append(f"错误: {report.errors}  警告: {report.warnings}")
    if report.errors == 0:
        lines.append("结果: 通过")
    else:
        lines.append("结果: 失败（存在错误，请按上方 [错误] 修正）")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------
class SelfTestFailure(Exception):
    pass


def _write_fixture(root: Path, files: Dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def _check_fixture(
    files: Dict[str, str],
    config: Optional[str] = None,
    labels: Optional[str] = None,
    actions: Optional[str] = None,
    tokens: Optional[str] = None,
) -> Report:
    with tempfile.TemporaryDirectory(prefix="check_ui_fixture_") as tmp:
        root = Path(tmp)
        _write_fixture(root, files)
        opts = CheckOptions(
            ui_dir=str(root),
            config=str(root / config) if config else None,
            labels=str(root / labels) if labels else None,
            actions=str(root / actions) if actions else None,
            tokens=str(root / tokens) if tokens else None,
        )
        return run_checks(opts)


def _rules(report: Report) -> List[str]:
    return [issue.rule for issue in report.issues if issue.level == "error"]


def run_self_test(stream=None) -> bool:
    out = stream if stream is not None else sys.stdout
    results: List[Tuple[str, bool, str]] = []

    def check(name: str, fn) -> None:
        try:
            fn()
            results.append((name, True, ""))
            out.write(f"[通过] {name}\n")
        except SelfTestFailure as exc:
            results.append((name, False, str(exc)))
            out.write(f"[失败] {name}: {exc}\n")
        except Exception as exc:  # 自测自身异常也视为失败
            results.append((name, False, f"自测异常: {exc!r}"))
            out.write(f"[失败] {name}: 自测异常 {exc!r}\n")

    def expect(cond: bool, message: str) -> None:
        if not cond:
            raise SelfTestFailure(message)

    clean_files = {
        "index.html": (
            "<!DOCTYPE html><html><head><link rel=\"stylesheet\" href=\"style.css\"></head><body>"
            "<button id=\"ui-demo-btn\" type=\"button\" data-action=\"demo.run\" data-ui=\"common.header\" "
            "data-i18n=\"demo.run\" data-i18n-title=\"demo.run\" title=\"x\"></button>"
            "<table data-list=\"items\"><thead><tr><th data-column=\"name\"><span data-i18n=\"demo.run\"></span>"
            "</th></tr></thead><tbody><tr><td data-column=\"name\"></td></tr></tbody></table>"
            "<div id=\"ui-demo-box\"></div><a href=\"https://example.com/doc\">文档</a>"
            "<script src=\"actions.js\"></script></body></html>"
        ),
        "style.css": ".demo { color: var(--color-text); background: var(--color-card); }\n",
        "actions.js": (
            "window.BotyardUI.registerActions({\n"
            "  'demo.run': function () { document.getElementById('ui-demo-box'); }\n"
            "});\n"
        ),
        "labels.zh-CN.json": json.dumps({"demo.run": "运行"}, ensure_ascii=False),
        "ui.config.json": json.dumps(
            {"tables": {"items": {"columns": [{"key": "name", "labelKey": "demo.run"}]}}},
            ensure_ascii=False,
        ),
    }

    def test_clean() -> None:
        report = _check_fixture(
            clean_files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js"
        )
        errs = [i.format(report.root) for i in report.issues if i.level == "error"]
        expect(report.errors == 0, "干净样例应通过，实际错误: " + " | ".join(errs))

    def test_auto_discover() -> None:
        report = _check_fixture(clean_files)
        expect(report.errors == 0, f"自动发现配置应通过，实际错误: {report.errors}")
        expect(report.stats.get("actions") == 1, "自动发现的 actions.js 应解析到 1 个动作")

    def test_inline_onclick() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "data-action=\"demo.run\"", "data-action=\"demo.run\" onclick=\"alert(1)\""
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        expect("inline-event" in _rules(report), f"应报 inline-event，实际: {_rules(report)}")

    def test_hardcoded_colors() -> None:
        files = dict(clean_files)
        files["style.css"] = ".bad { color: #ffffff; background: rgb(0, 0, 0); border-color: hsl(0, 0%, 0%); }\n"
        files["index.html"] = files["index.html"].replace(
            "<div id=\"ui-demo-box\"></div>",
            "<div id=\"ui-demo-box\" title=\"#123456\"></div><!-- #abcdef 注释里的颜色允许 -->",
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        color_errors = [i for i in report.issues if i.level == "error" and i.rule == "hardcoded-color"]
        expect(len(color_errors) >= 4, f"应报至少 4 处硬编码颜色（3 CSS + 1 HTML），实际 {len(color_errors)}")
        expect(all("#abcdef" not in i.message for i in color_errors), "注释中的颜色不应被报错")

    def test_tokens_colors_allowed() -> None:
        files = dict(clean_files)
        files["tokens/theme.css"] = ":root { --color-text: #123456; --color-bg: rgb(1, 2, 3); }\n"
        files["index.html"] = files["index.html"].replace(
            "<link rel=\"stylesheet\" href=\"style.css\">",
            "<link rel=\"stylesheet\" href=\"tokens/theme.css\"><link rel=\"stylesheet\" href=\"style.css\">",
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        expect(report.errors == 0, f"tokens 文件中的颜色应允许，实际错误: {report.errors}")
        expect(report.stats.get("token_css_files") == 1, "应识别 1 个 tokens CSS 文件")

    def test_unknown_action() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "data-action=\"demo.run\"", "data-action=\"demo.unknown\""
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        expect("unknown-action" in _rules(report), f"应报 unknown-action，实际: {_rules(report)}")

    def test_missing_i18n() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "data-i18n=\"demo.run\"", "data-i18n=\"demo.missing\""
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        expect("missing-i18n" in _rules(report), f"应报 missing-i18n，实际: {_rules(report)}")

    def test_duplicate_id() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "<div id=\"ui-demo-box\"></div>", "<div id=\"ui-demo-box\"></div><div id=\"ui-demo-box\"></div>"
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        expect("duplicate-id" in _rules(report), f"应报 duplicate-id，实际: {_rules(report)}")

    def test_external_cdn() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "<link rel=\"stylesheet\" href=\"style.css\">",
            "<link rel=\"stylesheet\" href=\"https://cdn.example.com/a.css\">"
            "<link rel=\"stylesheet\" href=\"style.css\">"
            "<script src=\"//cdn.example.com/b.js\"></script>"
            "<img src=\"https://cdn.example.com/c.png\" alt=\"\">",
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        cdn_errors = [i for i in report.issues if i.level == "error" and i.rule == "external-cdn"]
        expect(len(cdn_errors) == 3, f"应报 3 处外链资源，实际 {len(cdn_errors)}")
        expect(not any("example.com/doc" in i.message for i in report.issues), "a href 文档链接不应报错")

    def test_fragment_script_and_inline_script() -> None:
        frag = {"frag.html": "<button type=\"button\">hi</button><script>alert(1)</script>"}
        report = _check_fixture(frag)
        expect("fragment-script" in _rules(report), f"片段应报 fragment-script，实际: {_rules(report)}")
        inline = {"index.html": "<!DOCTYPE html><html><body><script>alert(1)</script></body></html>"}
        report2 = _check_fixture(inline)
        expect("inline-script" in _rules(report2), f"完整页面内联脚本应报 inline-script，实际: {_rules(report2)}")
        ext = {
            "index.html": "<!DOCTYPE html><html><body><script src=\"ok.js\"></script></body></html>",
            "ok.js": "window.x = 1;\n",
        }
        report3 = _check_fixture(ext)
        expect(report3.errors == 0, f"完整页面本地外链脚本应通过，实际错误: {_rules(report3)}")

    def test_inline_style() -> None:
        bad = {"index.html": "<!DOCTYPE html><html><body><div id=\"ui-x\" style=\"color: red\"></div></body></html>"}
        report = _check_fixture(bad)
        expect("inline-style" in _rules(report), f"应报 inline-style，实际: {_rules(report)}")
        ok = {"index.html": "<!DOCTYPE html><html><body><div id=\"ui-y\" style=\"--progress: 60%\"></div></body></html>"}
        report2 = _check_fixture(ok)
        expect(report2.errors == 0, f"自定义属性 style 白名单应通过，实际错误: {_rules(report2)}")

    def test_js_unknown_id() -> None:
        files = dict(clean_files)
        files["actions.js"] = (
            "window.BotyardUI.registerActions({\n"
            "  'demo.run': function () {\n"
            "    document.getElementById('ui-missing-id');\n"
            "    window.BotyardUI.byId('ui-also-missing');\n"
            "    document.querySelector('#ui-demo-box');\n"
            "  }\n"
            "});\n"
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        unknown_ids = [i for i in report.issues if i.level == "error" and i.rule == "unknown-js-id"]
        expect(len(unknown_ids) == 2, f"应报 2 个未知 JS id（ui-demo-box 存在不应报），实际 {len(unknown_ids)}")

    def test_config_columns() -> None:
        files = dict(clean_files)
        files["index.html"] = files["index.html"].replace(
            "<th data-column=\"name\"><span data-i18n=\"demo.run\"></span></th>",
            "<th data-column=\"name\"><span data-i18n=\"demo.run\"></span></th><th data-column=\"detail\"></th>",
        ).replace(
            "<td data-column=\"name\"></td>",
            "<td data-column=\"name\"></td><td data-column=\"detail\"></td>",
        )
        files["ui.config.json"] = json.dumps(
            {
                "tables": {
                    "items": {
                        "columns": [
                            {"key": "name", "labelKey": "demo.run"},
                            {"key": "status", "labelKey": "demo.run"},
                        ]
                    }
                }
            },
            ensure_ascii=False,
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        rules = _rules(report)
        expect("missing-column" in rules and "unknown-column" in rules, f"应报列不一致，实际: {rules}")

    def test_invalid_json() -> None:
        files = dict(clean_files)
        files["labels.zh-CN.json"] = "{bad"
        files["ui.config.json"] = "[1, 2"
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        invalid = [i for i in report.issues if i.level == "error" and i.rule == "invalid-json"]
        expect(len(invalid) >= 2, f"应报 2 个非法 JSON，实际 {len(invalid)}")

    def test_shortcut_action_and_reserved() -> None:
        files = dict(clean_files)
        files["ui.config.json"] = json.dumps(
            {
                "tables": {"items": {"columns": [{"key": "name", "labelKey": "demo.run"}]}},
                "shortcuts": {"F2": "demo.missing", "F5": "demo.run"},
            },
            ensure_ascii=False,
        )
        report = _check_fixture(files, config="ui.config.json", labels="labels.zh-CN.json", actions="actions.js")
        rules = _rules(report)
        expect("unknown-shortcut-action" in rules, f"应报 unknown-shortcut-action，实际: {rules}")
        expect(
            any(i.level == "warning" and i.rule == "reserved-shortcut" for i in report.issues),
            "F5 应给浏览器保留键警告",
        )

    def test_tolerant_missing_inputs() -> None:
        files = {"index.html": "<!DOCTYPE html><html><body><p>hello</p></body></html>"}
        report = _check_fixture(files)
        expect(report.errors == 0, f"缺省 config/labels/actions 应容错通过，实际错误: {report.errors}")
        warn_rules = [i.rule for i in report.issues if i.level == "warning"]
        expect(
            all(rule in warn_rules for rule in ("auto-config", "auto-labels", "auto-actions")),
            f"应给出缺省自动发现警告，实际警告: {warn_rules}",
        )

    def test_fragment_clean_and_windowing_actions() -> None:
        fragment_files = {
            "frag.html": (
                "<button type=\"button\" id=\"ui-frag-btn\" data-action=\"demo.a\">按钮</button>"
                "<div data-ui=\"common.tabs.panels\"></div>"
                "<button type=\"button\" id=\"ui-frag-btn2\" data-action=\"demo.b\">按钮2</button>"
            ),
            "actions.js": (
                "window.BotyardActions = {\n"
                "  'demo.a': function () {},\n"
                "  'demo.b': function () {}\n"
                "};\n"
            ),
        }
        report = _check_fixture(fragment_files, actions="actions.js")
        expect(report.errors == 0, f"干净片段与 BotyardActions 清单应通过，实际错误: {_rules(report)}")

    def test_dynamic_actions_manifest() -> None:
        files = {
            "index.html": (
                "<!DOCTYPE html><html><body>"
                "<button id=\"ui-a\" data-action=\"demo.a\">A</button>"
                "<button id=\"ui-b\" data-action=\"demo.b\">B</button>"
                "</body></html>"
            ),
            "actions.json": json.dumps(["demo.a", "demo.b"]),
        }
        report = _check_fixture(files, actions="actions.json")
        expect(report.errors == 0, f"JSON actions 清单应通过，实际错误: {_rules(report)}")

    cases = [
        ("干净样例通过", test_clean),
        ("自动发现 config/labels/actions", test_auto_discover),
        ("内联 onclick 违规", test_inline_onclick),
        ("硬编码颜色（HTML/CSS）违规", test_hardcoded_colors),
        ("tokens 文件颜色白名单", test_tokens_colors_allowed),
        ("未知 data-action 违规", test_unknown_action),
        ("缺失 i18n 键违规", test_missing_i18n),
        ("重复 id 违规", test_duplicate_id),
        ("外链 CDN 违规", test_external_cdn),
        ("HTML 片段 script / 内联 script", test_fragment_script_and_inline_script),
        ("内联 style 与自定义属性白名单", test_inline_style),
        ("JS 引用不存在 id", test_js_unknown_id),
        ("config 列与 data-column 不一致", test_config_columns),
        ("非法 JSON", test_invalid_json),
        ("快捷键动作与保留键", test_shortcut_action_and_reserved),
        ("缺省输入容错", test_tolerant_missing_inputs),
        ("干净片段与 BotyardActions", test_fragment_clean_and_windowing_actions),
        ("JSON actions 清单", test_dynamic_actions_manifest),
    ]
    out.write("=== check_ui.py 自测 ===\n")
    for name, fn in cases:
        check(name, fn)
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    out.write(f"自测结果: {passed}/{total} 通过\n")
    if passed != total:
        out.write("自测失败项:\n")
        for name, ok, detail in results:
            if not ok:
                out.write(f"  - {name}: {detail}\n")
    return passed == total


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_ui.py",
        description="Botyard UI Common 静态检查工具（Python 3 标准库）",
        epilog=(
            "示例:\n"
            "  python tools/check_ui.py --ui-dir preview\n"
            "  python tools/check_ui.py --ui-dir webui --config webui/config/ui.config.json "
            "--labels webui/i18n/labels.zh-CN.json --actions webui/js/actions.js\n"
            "  python tools/check_ui.py --self-test"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ui-dir", default=".", help="要检查的 UI 目录（默认当前目录）")
    parser.add_argument("--config", default=None, help="ui.config.json 路径（缺省自动查找 <ui-dir>/ui.config.json 或 config/ui.config.json）")
    parser.add_argument("--labels", default=None, help="labels JSON 路径（缺省自动查找 <ui-dir>/labels.zh-CN.json 或 i18n/labels.zh-CN.json）")
    parser.add_argument("--actions", default=None, help="actions.js / actions.json 路径（缺省自动查找 actions.js、actions.json、js/actions.js、mock.js）")
    parser.add_argument("--tokens", default=None, help="允许颜色字面量的 tokens CSS 路径（缺省自动查找 tokens/theme.css 等）")
    parser.add_argument("--exclude", action="append", default=[], metavar="DIR", help="额外排除的目录名（可重复；默认已排除 vendor/node_modules/.git/backups/dist 等）")
    parser.add_argument("--self-test", action="store_true", help="运行内置自测（覆盖违规用例与正常用例）")
    parser.add_argument("--version", action="version", version=f"check_ui.py {TOOL_VERSION}")
    return parser


def _configure_stdio() -> None:
    """Windows 下通过管道/重定向输出时统一用 UTF-8，避免中文报告乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        return 0 if run_self_test() else 1

    root = _resolve_root(args.ui_dir)
    if not root.exists() or not root.is_dir():
        print(f"[错误] UI 目录不存在或不是目录: {root}")
        return 2
    options = CheckOptions(
        ui_dir=str(root),
        config=args.config,
        labels=args.labels,
        actions=args.actions,
        tokens=args.tokens,
        excludes=list(DEFAULT_EXCLUDES) + list(args.exclude or []),
    )
    report = run_checks(options)
    print(format_report(report))
    return 0 if report.errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
