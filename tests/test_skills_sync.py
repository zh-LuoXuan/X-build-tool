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


if __name__ == "__main__":
    unittest.main()
