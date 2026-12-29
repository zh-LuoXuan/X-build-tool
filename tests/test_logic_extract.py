"""Phase 2 逻辑抽取测试（H2-BG-C）。

覆盖：
- `buildgui/cmake_file.py`：白名单 / 读取 BOM/CRLF/超限/非文本 / 树列举 / 保存备份与外部修改检测；
- `buildgui/artifacts.py` 新辅助：owner_of / preset_of / labels_for_path / conflict_names；
- `buildgui/shortcuts.py`：normalize_key 与 sequence_from_event 的等价性；
- `buildgui/runner.py`：非 Windows 分支与 open_path / open_folder（mock 平台与子进程，不真的启动程序）。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import artifacts, cmake_file, runner, shortcuts  # noqa: E402


def _patch_platform(name: str):
    return mock.patch.object(runner, "platform",
                             SimpleNamespace(system=lambda: name))


class _PopenRecorder:
    """记录 subprocess.Popen 调用的假实现；可设置启动时抛的异常。"""

    def __init__(self, error: Exception | None = None):
        self.calls: list[tuple[tuple, dict]] = []
        self.error = error

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return object()


class CmakeFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("logic-cmake")
        self.root = self.temp / "proj"
        self.root.mkdir()
        (self.root / "cmake").mkdir()
        (self.root / "tools" / "debug").mkdir(parents=True)
        (self.root / "src").mkdir()

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_editable_whitelist(self) -> None:
        root = self.root
        (root / "CMakeLists.txt").write_bytes(b"x\n")
        (root / "CMakePresets.json").write_bytes(b"{}\n")
        (root / "CMakeUserPresets.json").write_bytes(b"{}\n")
        (root / "cmake" / "extra.cmake").write_bytes(b"#\n")
        (root / "cmake" / "sub").mkdir()
        (root / "cmake" / "sub" / "deep.cmake").write_bytes(b"#\n")
        (root / "cmake" / "botyard-gui.cmake").write_bytes(b"#\n")
        (root / "cmake" / "notes.txt").write_bytes(b"#\n")
        (root / "tools" / "debug" / "probe.cfg").write_bytes(b"#\n")
        (root / "tools" / "debug" / "readme.txt").write_bytes(b"#\n")
        (root / "src" / "main.c").write_bytes(b"int main;\n")
        outside = self.temp / "outside.cmake"
        outside.write_bytes(b"#\n")

        self.assertTrue(cmake_file.editable(root / "CMakeLists.txt", root))
        self.assertTrue(cmake_file.editable(root / "CMakePresets.json", root))
        self.assertTrue(cmake_file.editable(root / "CMakeUserPresets.json", root))
        self.assertTrue(cmake_file.editable(root / "cmake" / "extra.cmake", root))
        self.assertTrue(cmake_file.editable(root / "cmake" / "sub" / "deep.cmake", root))
        self.assertTrue(cmake_file.editable(root / "tools" / "debug" / "probe.cfg", root))
        self.assertFalse(cmake_file.editable(root / "cmake" / "botyard-gui.cmake", root))
        self.assertFalse(cmake_file.editable(root / "cmake" / "notes.txt", root))
        self.assertFalse(cmake_file.editable(root / "tools" / "debug" / "readme.txt", root))
        self.assertFalse(cmake_file.editable(root / "src" / "main.c", root))
        self.assertFalse(cmake_file.editable(outside, root))
        self.assertFalse(cmake_file.editable(root / "CMakeLists.txt", None))
        # 契约文档里的别名与 editable 等价
        self.assertTrue(cmake_file.is_editable(root / "CMakeLists.txt", root))
        self.assertFalse(cmake_file.is_editable(root / "src" / "main.c", root))

    def test_read_bom_crlf_and_meta(self) -> None:
        path = self.root / "CMakeLists.txt"
        raw = cmake_file.BOM + b"line1\r\nline2\r\n"
        path.write_bytes(raw)
        result = cmake_file.read_text_file(path)
        self.assertEqual(result["text"], "line1\nline2\n")
        meta = result["meta"]
        self.assertEqual(set(meta), {"mtime", "size", "bom", "crlf"})
        self.assertTrue(meta["bom"])
        self.assertTrue(meta["crlf"])
        self.assertEqual(meta["size"], len(raw))
        self.assertEqual(meta["mtime"], path.stat().st_mtime)
        self.assertEqual(cmake_file.collect_meta(path), meta)

        plain = self.root / "plain.txt"
        plain.write_bytes(b"a\nb\n")
        plain_meta = cmake_file.collect_meta(plain)
        self.assertFalse(plain_meta["bom"])
        self.assertFalse(plain_meta["crlf"])

    def test_read_rejects_large_or_binary(self) -> None:
        self.assertEqual(cmake_file.MAX_EDIT_SIZE, 1024 * 1024)
        big = self.root / "CMakeLists.txt"
        big.write_bytes(b"a" * (cmake_file.MAX_EDIT_SIZE + 1))
        with self.assertRaises(cmake_file.FileTooLarge) as caught:
            cmake_file.read_text_file(big)
        self.assertEqual(caught.exception.size, cmake_file.MAX_EDIT_SIZE + 1)
        self.assertIn("太大", str(caught.exception))

        binary = self.root / "binary.cmake"
        binary.write_bytes(b"\xff\xfe\x00\x81")
        with self.assertRaises(cmake_file.NotTextFile) as caught_text:
            cmake_file.read_text_file(binary)
        self.assertIn("不是文本文件", str(caught_text.exception))

    def test_list_tree_skips_and_sorts(self) -> None:
        tree_root = self.temp / "treeproj"
        tree_root.mkdir()
        for name in ("build", ".git", "node_modules", "src", "cmake"):
            (tree_root / name).mkdir()
        (tree_root / ".DS_Store").write_bytes(b"")
        (tree_root / "CMakePresets.json").write_bytes(b"{}")
        (tree_root / "CMakeLists.txt").write_bytes(b"x")
        (tree_root / "cmake" / "botyard-gui.cmake").write_bytes(b"x")
        (tree_root / "cmake" / "extra.cmake").write_bytes(b"x")

        entries = cmake_file.list_tree(tree_root, tree_root)
        self.assertEqual([item["name"] for item in entries],
                         ["cmake", "src", "CMakeLists.txt", "CMakePresets.json"])
        by_name = {item["name"]: item for item in entries}
        self.assertTrue(by_name["cmake"]["is_dir"])
        self.assertFalse(by_name["cmake"]["editable"])
        self.assertEqual(by_name["cmake"]["path"], str(tree_root / "cmake"))
        self.assertTrue(by_name["CMakeLists.txt"]["editable"])
        self.assertTrue(by_name["CMakePresets.json"]["editable"])

        children = cmake_file.list_tree(tree_root / "cmake", tree_root)
        self.assertEqual([item["name"] for item in children],
                         ["botyard-gui.cmake", "extra.cmake"])
        child_by_name = {item["name"]: item for item in children}
        self.assertFalse(child_by_name["botyard-gui.cmake"]["editable"])
        self.assertTrue(child_by_name["extra.cmake"]["editable"])
        self.assertEqual(cmake_file.list_tree(self.temp / "missing", tree_root), [])

    def test_save_text_preserves_bom_crlf_and_backs_up(self) -> None:
        path = self.root / "CMakeLists.txt"
        original = cmake_file.BOM + b"line1\r\nline2\r\n"
        path.write_bytes(original)
        loaded = cmake_file.read_text_file(path)
        cache = self.temp / "cache"
        fake_time = SimpleNamespace(strftime=lambda fmt: "20261228-120000")
        with mock.patch.dict(os.environ, {"BOTYARD_BUILD_GUI_CACHE": str(cache)}), \
                mock.patch.object(cmake_file, "time", fake_time):
            result = cmake_file.save_text(
                path, "line1\nline2\nline3\n", loaded["meta"],
                product_root=self.root, product_id="prod-a")
        self.assertTrue(result["ok"])
        self.assertTrue(result["saved"])
        expected = cmake_file.BOM + b"line1\r\nline2\r\nline3\r\n"
        self.assertEqual(path.read_bytes(), expected)
        backup = cache / "backups" / "prod-a" / "CMakeLists.txt.20261228-120000.bak"
        self.assertEqual(result["backup"], str(backup))
        self.assertEqual(backup.read_bytes(), original)
        self.assertTrue(result["meta"]["bom"])
        self.assertTrue(result["meta"]["crlf"])
        self.assertEqual(result["meta"]["size"], len(expected))
        self.assertEqual(result["meta"]["mtime"], path.stat().st_mtime)

    def test_save_text_rejects_readonly(self) -> None:
        cache = self.temp / "cache"
        path = self.root / "src" / "main.c"
        path.write_bytes(b"int main;\n")
        outside = self.temp / "outside.txt"
        outside.write_bytes(b"outside\n")
        with mock.patch.dict(os.environ, {"BOTYARD_BUILD_GUI_CACHE": str(cache)}):
            result = cmake_file.save_text(path, "changed\n", None,
                                          product_root=self.root)
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], "readonly")
            self.assertEqual(path.read_bytes(), b"int main;\n")

            result2 = cmake_file.save_text(outside, "changed\n", None,
                                           product_root=self.root)
            self.assertFalse(result2["ok"])
            self.assertEqual(result2["code"], "readonly")

            result3 = cmake_file.save_text(self.root / "CMakeLists.txt", "x\n",
                                           None, product_root=None)
            self.assertFalse(result3["ok"])
            self.assertEqual(result3["code"], "readonly")
        self.assertFalse((cache / "backups").exists())

    def test_save_text_requires_presets_confirmation(self) -> None:
        path = self.root / "CMakePresets.json"
        path.write_bytes(b"{}\n")
        meta = cmake_file.collect_meta(path)
        cache = self.temp / "cache"
        with mock.patch.dict(os.environ, {"BOTYARD_BUILD_GUI_CACHE": str(cache)}):
            blocked = cmake_file.save_text(path, "{\"v\": 1}\n", meta,
                                           product_root=self.root,
                                           product_id="prod-a")
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["code"], "confirm_presets")
            self.assertEqual(path.read_bytes(), b"{}\n")

            saved = cmake_file.save_text(path, "{\"v\": 1}\n", meta,
                                         product_root=self.root,
                                         product_id="prod-a",
                                         confirm_presets=True)
        self.assertTrue(saved["ok"])
        self.assertEqual(path.read_bytes(), b'{"v": 1}\n')

    def test_save_text_detects_external_change(self) -> None:
        path = self.root / "CMakeLists.txt"
        path.write_bytes(b"one\n")
        meta = cmake_file.collect_meta(path)
        # 文件在外部被改动（内容/大小变化）
        path.write_bytes(b"one\ntwo\n")
        cache = self.temp / "cache"
        with mock.patch.dict(os.environ, {"BOTYARD_BUILD_GUI_CACHE": str(cache)}):
            blocked = cmake_file.save_text(path, "mine\n", meta,
                                           product_root=self.root,
                                           product_id="prod-a")
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["code"], "external_change")
            self.assertEqual(blocked["details"]["current"]["size"],
                             len(b"one\ntwo\n"))
            self.assertEqual(path.read_bytes(), b"one\ntwo\n")

            saved = cmake_file.save_text(path, "mine\n", meta,
                                         product_root=self.root,
                                         product_id="prod-a",
                                         confirm_external=True)
        self.assertTrue(saved["ok"])
        self.assertEqual(path.read_bytes(), b"mine\n")


class _Entry:
    def __init__(self, variant: str, profile: str):
        self.variant = variant
        self.profile = profile


class _Product:
    def __init__(self, pid: str, root: Path, entries: dict | None = None):
        self.id = pid
        self.display_name = pid
        self.root = root
        self.entries = entries or {}

    def entry(self, preset: str):
        return self.entries.get(preset)


class ArtifactsExtractTests(unittest.TestCase):
    def test_owner_preset_labels(self) -> None:
        temp = tempdirs.temp_dir("logic-artifacts")
        try:
            outer = temp / "outer"
            inner = outer / "inner"
            (inner / "build" / "Windows" / "palm-debug" / "bin").mkdir(parents=True)
            (outer / "build" / "Debug" / "bin").mkdir(parents=True)
            product_outer = _Product("outer", outer,
                                     {"Debug": _Entry("dbg", "Debug")})
            product_inner = _Product("inner", inner,
                                     {"palm-debug": _Entry("palm", "Debug")})
            products = [product_outer, product_inner]
            path_inner = inner / "build" / "Windows" / "palm-debug" / "bin" / "app.bin"
            path_outer = outer / "build" / "Debug" / "bin" / "app.bin"
            outside = temp / "elsewhere.bin"

            # 嵌套产品根取最长（最具体）的那个
            self.assertIs(artifacts.owner_of(path_inner, products), product_inner)
            self.assertIs(artifacts.owner_of(path_outer, products), product_outer)
            self.assertIsNone(artifacts.owner_of(outside, products))

            self.assertEqual(artifacts.preset_of(path_inner, product_inner),
                             "palm-debug")
            self.assertEqual(artifacts.preset_of(path_outer, product_outer),
                             "Debug")
            direct = outer / "build" / "custom-preset" / "bin" / "app.bin"
            self.assertEqual(artifacts.preset_of(direct, product_outer),
                             "custom-preset")
            linux_layout = outer / "build" / "Linux" / "rel" / "bin" / "app.bin"
            self.assertEqual(artifacts.preset_of(linux_layout, product_outer),
                             "rel")
            self.assertIsNone(artifacts.preset_of(outer / "build" / "app.bin",
                                                  product_outer))
            self.assertIsNone(artifacts.preset_of(outside, product_outer))
            self.assertIsNone(artifacts.preset_of(path_inner, None))

            self.assertEqual(artifacts.labels_for_path(path_inner, products),
                             ("palm", "Debug"))
            self.assertEqual(artifacts.labels_for_path(path_outer, products),
                             ("dbg", "Debug"))
            unknown = inner / "build" / "Windows" / "ghost" / "bin" / "app.bin"
            self.assertEqual(artifacts.labels_for_path(unknown, products),
                             ("ghost", "-"))
            self.assertEqual(artifacts.labels_for_path(outside, products),
                             (outside.parent.name, "-"))
        finally:
            tempdirs.cleanup(temp)

    def test_conflict_names(self) -> None:
        temp = tempdirs.temp_dir("logic-conflict")
        try:
            src = temp / "src"
            target = temp / "target"
            (src / "sub").mkdir(parents=True)
            target.mkdir()
            (target / "a.bin").write_bytes(b"old")
            (src / "a.bin").write_bytes(b"new")
            (src / "b.bin").write_bytes(b"new")
            (src / "sub" / "a.bin").write_bytes(b"new")

            self.assertEqual(
                artifacts.conflict_names([src / "a.bin", src / "b.bin"], target),
                ["a.bin"])
            self.assertEqual(
                artifacts.conflict_names([src / "a.bin", src / "sub" / "a.bin"],
                                         target),
                ["a.bin", "a.bin"])
            self.assertEqual(artifacts.conflict_names([src / "b.bin"], target), [])
        finally:
            tempdirs.cleanup(temp)


class ShortcutsExtractTests(unittest.TestCase):
    def test_normalize_key_combinations(self) -> None:
        self.assertEqual(shortcuts.normalize_key("F5", False, False, False), "F5")
        self.assertEqual(shortcuts.normalize_key("F12", False, False, False), "F12")
        self.assertEqual(shortcuts.normalize_key("F8", True, False, False),
                         "<Control-F8>")
        self.assertEqual(shortcuts.normalize_key("F8", False, False, True),
                         "<Shift-F8>")
        self.assertEqual(shortcuts.normalize_key("F8", False, True, False),
                         "<Alt-F8>")
        self.assertEqual(shortcuts.normalize_key("k", True, False, False),
                         "<Control-K>")
        self.assertEqual(shortcuts.normalize_key("k", False, False, False), "K")
        # 修饰键顺序固定 Control → Shift → Alt
        self.assertEqual(shortcuts.normalize_key("F7", True, True, True),
                         "<Control-Shift-Alt-F7>")
        self.assertEqual(shortcuts.normalize_key("1", False, True, False),
                         "<Alt-1>")
        self.assertEqual(shortcuts.normalize_key("", True, False, False), "")
        self.assertEqual(shortcuts.normalize_key("Control_L", True, False, False), "")
        self.assertEqual(shortcuts.normalize_key("Alt_R", False, True, False), "")

    def test_sequence_from_event_equivalence(self) -> None:
        def event(keysym: str, state: int = 0):
            return SimpleNamespace(keysym=keysym, state=state)

        # Windows 上 _alt_really_down() 查真实按键状态；测试里固定为 None（不否决 Alt）
        with mock.patch.object(shortcuts, "_alt_really_down", return_value=None):
            cases = [
                ("F5", 0, False, False, False),
                ("F8", 0x4, True, False, False),
                ("F8", 0x1, False, False, True),
                ("F8", 0x8, False, True, False),
                ("F7", 0x20000, False, True, False),
                ("k", 0x4, True, False, False),
                ("k", 0, False, False, False),
                ("F7", 0x4 | 0x1 | 0x8, True, True, True),
                ("Control_L", 0x4, True, False, False),
            ]
            for keysym, state, ctrl, alt, shift in cases:
                with self.subTest(keysym=keysym, state=state):
                    expected = shortcuts.normalize_key(keysym, ctrl, alt, shift)
                    self.assertEqual(
                        shortcuts.sequence_from_event(event(keysym, state)),
                        expected)


class RunnerExtractTests(unittest.TestCase):
    def test_open_path_and_folder_platforms(self) -> None:
        target = Path("E:/proj/build/app.bin")
        folder = Path("E:/proj/build")

        # Windows：os.startfile / explorer
        started: list[str] = []
        recorder = _PopenRecorder()
        with _patch_platform("Windows"), \
                mock.patch.object(runner, "os",
                                  SimpleNamespace(startfile=started.append)), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=recorder)):
            self.assertTrue(runner.open_path(target))
            self.assertEqual(started, [str(target)])
            self.assertEqual(recorder.calls, [])
            self.assertTrue(runner.open_folder(folder))
            self.assertEqual(recorder.calls[0],
                             ((["explorer", str(folder)],), {}))

        # Linux：xdg-open
        recorder = _PopenRecorder()
        with _patch_platform("Linux"), \
                mock.patch.object(runner, "os", SimpleNamespace()), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=recorder)):
            self.assertTrue(runner.open_path(target))
            self.assertTrue(runner.open_folder(folder))
            self.assertEqual(recorder.calls, [
                ((["xdg-open", str(target)],), {}),
                ((["xdg-open", str(folder)],), {}),
            ])

        # 启动失败返回 False
        failing = _PopenRecorder(OSError("no xdg-open"))
        with _patch_platform("Linux"), \
                mock.patch.object(runner, "os", SimpleNamespace()), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=failing)):
            self.assertFalse(runner.open_path(target))
            self.assertFalse(runner.open_folder(folder))

    def test_open_vscode_and_editor_platforms(self) -> None:
        temp = tempdirs.temp_dir("logic-runner")
        try:
            root = temp / "proj"
            root.mkdir()
            file = root / "CMakeLists.txt"
            file.write_bytes(b"x")
            code_path = "/usr/bin/code"

            # Windows 有 code：cmd.exe /c code / code -g（带 CREATE_NO_WINDOW）
            recorder = _PopenRecorder()
            with _patch_platform("Windows"), \
                    mock.patch.object(runner, "shutil",
                                      SimpleNamespace(which=lambda name: "C:/code.cmd")), \
                    mock.patch.object(runner, "subprocess",
                                      SimpleNamespace(Popen=recorder)):
                self.assertTrue(runner.open_vscode(root, file))
                self.assertTrue(runner.open_editor(file, 12))
                self.assertEqual(
                    recorder.calls[0],
                    ((["cmd.exe", "/c", "C:/code.cmd", str(file)],),
                     {"creationflags": runner.CREATE_NO_WINDOW}))
                self.assertEqual(
                    recorder.calls[1],
                    ((["C:/code.cmd", "-g", f"{file}:12"],),
                     {"creationflags": runner.CREATE_NO_WINDOW}))

            # Windows 无 code：explorer /select；带 line 时不弹资源管理器
            recorder = _PopenRecorder()
            with _patch_platform("Windows"), \
                    mock.patch.object(runner, "shutil",
                                      SimpleNamespace(which=lambda name: None)), \
                    mock.patch.object(runner, "subprocess",
                                      SimpleNamespace(Popen=recorder)):
                self.assertFalse(runner.open_vscode(root))
                self.assertTrue(runner.open_editor(file))
                self.assertFalse(runner.open_editor(file, 3))
                self.assertEqual(
                    recorder.calls,
                    [((["explorer.exe", f"/select,{file}"],), {})])

            # Linux 有 code：直接启动 code，不经 cmd.exe
            recorder = _PopenRecorder()
            with _patch_platform("Linux"), \
                    mock.patch.object(runner, "shutil",
                                      SimpleNamespace(which=lambda name: code_path)), \
                    mock.patch.object(runner, "subprocess",
                                      SimpleNamespace(Popen=recorder)):
                self.assertTrue(runner.open_vscode(root))
                self.assertTrue(runner.open_editor(file, 12))
                self.assertEqual(recorder.calls, [
                    (([code_path, str(root)],), {}),
                    (([code_path, "-g", f"{file}:12"],), {}),
                ])

            # Linux 无 code：xdg-open 打开父目录；带 line 返回 False
            recorder = _PopenRecorder()
            with _patch_platform("Linux"), \
                    mock.patch.object(runner, "shutil",
                                      SimpleNamespace(which=lambda name: None)), \
                    mock.patch.object(runner, "subprocess",
                                      SimpleNamespace(Popen=recorder)):
                self.assertFalse(runner.open_vscode(root))
                self.assertTrue(runner.open_editor(file))
                self.assertFalse(runner.open_editor(file, 3))
                self.assertEqual(
                    recorder.calls,
                    [((["xdg-open", str(file.parent)],), {})])
        finally:
            tempdirs.cleanup(temp)

    def test_open_console_platforms(self) -> None:
        bat = Path("E:/proj/start_gdb.bat")

        recorder = _PopenRecorder()
        with _patch_platform("Windows"), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=recorder)):
            self.assertTrue(runner.open_console(bat))
            self.assertEqual(
                recorder.calls[0],
                ((["cmd.exe", "/c", "start", "", str(bat)],),
                 {"creationflags": runner.CREATE_NO_WINDOW}))

        recorder = _PopenRecorder()
        with _patch_platform("Linux"), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=recorder)):
            self.assertTrue(runner.open_console(bat))
            self.assertEqual(recorder.calls,
                             [((["xdg-open", str(bat)],), {})])

        failing = _PopenRecorder(OSError("boom"))
        with _patch_platform("Windows"), \
                mock.patch.object(runner, "subprocess",
                                  SimpleNamespace(Popen=failing)):
            self.assertFalse(runner.open_console(bat))


if __name__ == "__main__":
    unittest.main()
