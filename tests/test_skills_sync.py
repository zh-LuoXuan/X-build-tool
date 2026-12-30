"""botyard-skills 同步测试：定位仓库、更新锁表备份、假脚本跑通全流程。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import skills_sync  # noqa: E402


def make_repo(root: Path, name: str = "botyard-skills") -> Path:
    repo = root / name
    (repo / "skills" / "active" / "keil-to-cmake" / "scripts").mkdir(parents=True)
    (repo / "skills" / "active" / "keil-to-cmake" / "assets" / "tools" / "setup").mkdir(parents=True)
    (repo / "skills" / "active" / "agent-rules" / "scripts").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "skills" / "active" / "keil-to-cmake" / "scripts" / "sync-project.py").write_text(
        "import sys, pathlib\npathlib.Path(sys.argv[1], 'synced.txt').write_text('ok')\n",
        encoding="utf-8")
    (repo / "skills" / "active" / "agent-rules" / "scripts" / "sync-agent-rules.py").write_text(
        "import sys, pathlib\npathlib.Path(sys.argv[1], 'agents.txt').write_text('ok')\n",
        encoding="utf-8")
    (repo / "scripts" / "install-skills.py").write_text(
        "import pathlib\npathlib.Path('installed.txt').write_text('ok')\n", encoding="utf-8")
    (repo / "skills" / "active" / "keil-to-cmake" / "assets" / "tools" / "setup"
     / "toolchain.lock.json").write_text('{"components": {"cmake": {"version": "9.9.9"}}}\n',
                                          encoding="utf-8")
    return repo


class SkillsSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("skills")
        self.repo = make_repo(self.temp)
        self.tool_dir = self.temp / "tool"
        self.product_root = self.temp / "product"
        self.product_root.mkdir()
        (self.product_root / "team-dev.json").write_text("{}", encoding="utf-8")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_find_repo_by_content_and_skip_old_name(self) -> None:
        self.assertTrue(skills_sync.is_skills_repo(self.repo))
        self.assertEqual(skills_sync.find_repo([self.temp]), self.repo.resolve())

        old_root = self.temp / "old"
        make_repo(old_root, "team-dev-config")
        self.assertIsNone(skills_sync.find_old_dir([self.temp]))
        # 只有旧名目录时：不选中它，但能找到旧目录提示
        fake = tempdirs.temp_dir("skills-old")
        try:
            make_repo(fake, "team-dev-config")
            self.assertIsNone(skills_sync.find_repo([fake]))
            self.assertIsNotNone(skills_sync.find_old_dir([fake]))
        finally:
            tempdirs.cleanup(fake)

    def test_update_lock_copies_and_backs_up(self) -> None:
        target = self.tool_dir / "tools" / "setup" / "toolchain.lock.json"
        target.parent.mkdir(parents=True)
        target.write_text('{"old": true}\n', encoding="utf-8")
        self.assertTrue(skills_sync.lock_differs(self.repo, self.tool_dir))
        changed, backup = skills_sync.update_lock(self.repo, lambda *_: None, self.tool_dir)
        self.assertTrue(changed)
        self.assertIsNotNone(backup)
        self.assertFalse(skills_sync.lock_differs(self.repo, self.tool_dir))
        changed_again, _ = skills_sync.update_lock(self.repo, lambda *_: None, self.tool_dir)
        self.assertFalse(changed_again)

    def test_sync_runs_scripts_lock_and_install(self) -> None:
        messages: list[tuple[str, str]] = []
        emit = lambda text, tag="out": messages.append((text, tag))
        product = SimpleNamespace(id="p1", root=self.product_root)
        skipped = SimpleNamespace(id="p2", root=self.temp / "empty")
        summary = skills_sync.sync(self.repo, [product, skipped], emit,
                                   do_pull=False, tool_dir=self.tool_dir)
        self.assertEqual(summary["products"], [("p1", True)])
        self.assertTrue(summary["installed"])
        self.assertTrue(summary["lock_changed"])
        self.assertTrue((self.product_root / "synced.txt").is_file())
        self.assertTrue((self.product_root / "agents.txt").is_file())
        self.assertTrue((self.repo / "installed.txt").is_file())
        tool_lock = self.tool_dir / "tools" / "setup" / "toolchain.lock.json"
        self.assertIn("9.9.9", tool_lock.read_text(encoding="utf-8"))

    def test_conflict_resolves_by_backup_adopt_and_merging_local_custom(self) -> None:
        # 本地修改冲突不再跳过：备份本地定制 -> --adopt 采用新模板 -> 合并回本地定制。
        import hashlib
        import json
        from unittest import mock

        def write(path: Path, text: str) -> bytes:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = text.encode("utf-8")
            path.write_bytes(data)
            return data

        def digest(data: bytes) -> str:
            return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()

        sync_script = (self.repo / "skills" / "active" / "keil-to-cmake" / "scripts"
                       / "sync-project.py")
        sync_script.write_text(r'''
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
args = sys.argv[2:]
adopt = "--adopt" in args
check = "--check" in args
def enc(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
gen = {
    "CMakePresets.json": enc({
        "version": 3,
        "configurePresets": [{"name": "base", "hidden": True}, {"name": "v"}],
        "buildPresets": [{"name": "v"}],
        "testPresets": [{"name": "v"}],
    }),
    ".vscode/tasks.json": enc({"version": "2.0.0", "tasks": [
        {"label": "configure v", "type": "process"},
        {"label": "build v", "type": "process", "problemMatcher": ["$gcc"]},
    ]}),
    ".vscode/launch.json": enc({"version": "0.2.0", "configurations": [
        {"name": "v — 烧写并调试", "type": "cortex-debug", "request": "launch",
         "executable": "x.elf", "preLaunchTask": "build v"},
        {"name": "v — 连接现有固件", "type": "cortex-debug", "request": "attach",
         "executable": "x.elf"},
    ]}),
    "tools/debug/cmsis-dap-stm32h7.cfg":
        b"source [find interface/cmsis-dap.cfg]\ntransport select swd\n",
    "tools/setup/install-toolchain.sh": b"new script\n",
}
outdated = []
for name, data in gen.items():
    target = root / name
    if not target.exists() or target.read_bytes().replace(b"\r\n", b"\n") != data:
        outdated.append(name)
if check:
    for name in outdated:
        print(f"Out of date: {root / name}")
    raise SystemExit(1 if outdated else 0)
if outdated and not adopt:
    print(f"Error: Locally modified or unmanaged file: {outdated[0]}; review then use --adopt",
          file=sys.stderr)
    raise SystemExit(2)
for name, data in gen.items():
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
hashes = {name: hashlib.sha256(data).hexdigest() for name, data in gen.items()}
(root / ".team-dev-version.json").write_text(
    json.dumps({"version": "9.9.9", "sha256": hashes}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8")
print("Updated")
'''.strip(), encoding="utf-8")

        # 本地定制文件（应保留/合并）与仅过期模板文件（应被新模板覆盖）
        write(self.product_root / "CMakePresets.json", json.dumps({
            "version": 3,
            "configurePresets": [
                {"name": "base", "hidden": True}, {"name": "v"},
                {"name": "v-debug-Og", "inherits": "base"}],
            "buildPresets": [{"name": "v"}, {"name": "v-debug-Og"}],
            "testPresets": [{"name": "v"}],
        }, ensure_ascii=False, indent=2) + "\n")
        write(self.product_root / ".vscode" / "tasks.json", json.dumps({
            "version": "2.0.0",
            "tasks": [
                {"label": "configure v", "type": "process"},
                {"label": "build v", "type": "process",
                 "group": {"kind": "build", "isDefault": True}},
                {"label": "flash v (ST-Link)", "type": "process"},
            ],
        }, ensure_ascii=False, indent=2) + "\n")
        write(self.product_root / ".vscode" / "launch.json", json.dumps({
            "version": "0.2.0",
            "configurations": [
                {"name": "v — 烧写并调试 (DAP)", "type": "cortex-debug",
                 "request": "launch", "executable": "x.elf",
                 "liveWatch": {"enabled": True}},
                {"name": "v — ST-Link 烧写并调试", "type": "cortex-debug",
                 "request": "launch", "executable": "x.elf"},
            ],
        }, ensure_ascii=False, indent=2) + "\n")
        cfg_local = write(
            self.product_root / "tools" / "debug" / "cmsis-dap-stm32h7.cfg",
            "source [find interface/cmsis-dap.cfg]\n"
            "cmsis-dap backend hid\n"
            "transport select swd\n")
        script_local = write(
            self.product_root / "tools" / "setup" / "install-toolchain.sh",
            "old script\n")
        # 上次同步记录：本地定制文件摘要与当前不一致（=本地改过），安装脚本摘要一致（=仅过期）
        (self.product_root / ".team-dev-version.json").write_text(json.dumps({
            "version": "1.0.0",
            "sha256": {
                "CMakePresets.json": "0" * 64,
                ".vscode/tasks.json": "0" * 64,
                ".vscode/launch.json": "0" * 64,
                "tools/debug/cmsis-dap-stm32h7.cfg": "0" * 64,
                "tools/setup/install-toolchain.sh": digest(script_local),
            },
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        messages: list[tuple[str, str]] = []
        emit = lambda text, tag="out": messages.append((text, tag))
        product = SimpleNamespace(id="p1", root=self.product_root)
        with mock.patch("buildgui.skills_sync.cache_dir",
                        return_value=self.temp / "cache"):
            summary = skills_sync.sync(self.repo, [product], emit,
                                       do_pull=False, tool_dir=self.tool_dir)
            backup_dirs = list((self.temp / "cache" / "backups" / "skills").glob("p1-*"))

        self.assertEqual(summary["products"], [("p1", True)])
        self.assertEqual(summary["resolved_products"], ["p1"])
        self.assertEqual(summary["errors"], [])
        self.assertTrue((self.product_root / "agents.txt").is_file())
        # 原件备份：只备份本地改过的文件，不备份单纯过期的安装脚本
        self.assertEqual(len(backup_dirs), 1)
        backup = backup_dirs[0]
        self.assertEqual((backup / "tools" / "debug" / "cmsis-dap-stm32h7.cfg").read_bytes(),
                         cfg_local)
        self.assertTrue((backup / ".vscode" / "tasks.json").is_file())
        self.assertFalse((backup / "tools" / "setup" / "install-toolchain.sh").exists())
        # tasks：本地额外任务与 group 保留，新模板的 problemMatcher 合并进来
        tasks = json.loads((self.product_root / ".vscode" / "tasks.json").read_text(
            encoding="utf-8"))["tasks"]
        by_label = {item["label"]: item for item in tasks}
        self.assertIn("flash v (ST-Link)", by_label)
        self.assertEqual(by_label["build v"]["group"],
                         {"kind": "build", "isDefault": True})
        self.assertEqual(by_label["build v"]["problemMatcher"], ["$gcc"])
        # launch：本地 (DAP)/ST-Link 配置保留并合并 preLaunchTask，新模板的 attach 补上
        configs = json.loads((self.product_root / ".vscode" / "launch.json").read_text(
            encoding="utf-8"))["configurations"]
        names = [item["name"] for item in configs]
        self.assertIn("v — 烧写并调试 (DAP)", names)
        self.assertIn("v — ST-Link 烧写并调试", names)
        self.assertIn("v — 连接现有固件", names)
        self.assertTrue(configs[0]["liveWatch"]["enabled"])
        self.assertEqual(configs[0]["preLaunchTask"], "build v")
        # CMakePresets：模板更新到新版，本地额外 -Og preset 保留
        presets = json.loads((self.product_root / "CMakePresets.json").read_text(
            encoding="utf-8"))
        configure_names = [item["name"] for item in presets["configurePresets"]]
        self.assertIn("v-debug-Og", configure_names)
        build_names = [item["name"] for item in presets["buildPresets"]]
        self.assertIn("v-debug-Og", build_names)
        # 非 JSON 本地定制原样保留；仅过期文件采用新模板
        self.assertEqual((self.product_root / "tools" / "debug"
                          / "cmsis-dap-stm32h7.cfg").read_bytes(), cfg_local)
        self.assertEqual((self.product_root / "tools" / "setup"
                          / "install-toolchain.sh").read_bytes(), b"new script\n")
        self.assertTrue(any("合并保留本地修改" in text for text, _ in messages))
        self.assertTrue(any("本地修改已备份" in text for text, _ in messages))


if __name__ == "__main__":
    unittest.main()
