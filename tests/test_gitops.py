"""git 操作测试：在临时仓库里跑真实 git（本机需有 git）。"""
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tempdirs  # noqa: E402
from buildgui import gitops  # noqa: E402

HAS_GIT = bool(shutil.which("git"))


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return (out.stdout or "").strip()


@unittest.skipUnless(HAS_GIT, "需要本机安装 git")
class GitOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempdirs.temp_dir("gitops")
        self.repo = self.temp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Botyard Test")
        git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "a.txt").write_text("one\n", encoding="utf-8")
        git(self.repo, "add", "a.txt")
        git(self.repo, "commit", "-q", "-m", "init")

    def tearDown(self) -> None:
        tempdirs.cleanup(self.temp)

    def test_branch_and_status(self) -> None:
        self.assertTrue(gitops.is_repo(self.repo))
        self.assertEqual(gitops.current_branch(self.repo), "main")
        self.assertEqual(gitops.status_entries(self.repo), [])
        (self.repo / "a.txt").write_text("two\n", encoding="utf-8")
        entries = gitops.status_entries(self.repo)
        self.assertEqual(entries, [("M", "a.txt")])
        self.assertTrue(gitops.is_dirty(self.repo))
        gitops.stash_push(self.repo, "before switch")
        self.assertFalse(gitops.is_dirty(self.repo))

    def test_commit_selected(self) -> None:
        (self.repo / "a.txt").write_text("changed\n", encoding="utf-8")
        (self.repo / "b.txt").write_text("new\n", encoding="utf-8")
        rc, out, err = gitops.commit_selected(self.repo, ["a.txt"], "only a")
        self.assertEqual(rc, 0, err)
        entries = dict((path, status) for status, path in gitops.status_entries(self.repo))
        self.assertNotIn("a.txt", entries)
        self.assertEqual(entries.get("b.txt"), "??")

    def test_switch_branch(self) -> None:
        gitops.run(self.repo, "branch", "feature", check=True)
        locals_, _ = gitops.branches(self.repo)
        self.assertIn("feature", locals_)
        gitops.switch_branch(self.repo, "feature")
        self.assertEqual(gitops.current_branch(self.repo), "feature")

    def test_worktree_lifecycle(self) -> None:
        path = self.temp / "repo-wt"
        gitops.add_worktree(self.repo, path, "wt-branch", new_branch=True, base="main")
        trees = gitops.worktrees(self.repo)
        paths = {item.path.resolve() for item in trees}
        self.assertIn(path.resolve(), paths)
        item = next(item for item in trees if item.path.resolve() == path.resolve())
        self.assertEqual(item.branch_label, "wt-branch")
        gitops.remove_worktree(self.repo, path)
        self.assertFalse(path.exists())

    def test_log_graph(self) -> None:
        self.assertIn("init", gitops.log_graph(self.repo))

    def test_broken_worktree_detected(self) -> None:
        from buildgui import model
        broken = self.temp / "broken"
        broken.mkdir()
        (broken / ".git").write_text("gitdir: E:/no/such/repo/.git/worktrees/x\n",
                                     encoding="utf-8")
        self.assertTrue(model.broken_worktree(broken))
        self.assertFalse(model.broken_worktree(self.repo))

    def test_load_non_cmake_repo_as_product(self) -> None:
        from buildgui import model
        product = model.load_product(
            self.repo, {"id": "git-only", "displayName": "git-only", "kind": "git-only"})
        self.assertEqual(product.kind, "git-only")
        self.assertEqual(product.entries, [])
        self.assertEqual(product.git_branch, "main")
        self.assertTrue(any("CMakePresets.json" in item for item in product.warnings))

    def test_switch_branch_enables_cmake_project(self) -> None:
        import json
        from buildgui import model
        gitops.run(self.repo, "switch", "-c", "with-cmake", check=True)
        (self.repo / "CMakePresets.json").write_text(json.dumps({
            "version": 3,
            "configurePresets": [{"name": "controller", "hidden": False,
                                  "binaryDir": "${sourceDir}/build/${presetName}",
                                  "cacheVariables": {}}],
        }), encoding="utf-8")
        git(self.repo, "add", "CMakePresets.json")
        git(self.repo, "commit", "-q", "-m", "add cmake")
        record = {"id": "p", "displayName": "p", "kind": "git-only"}
        gitops.switch_branch(self.repo, "main")
        before = model.load_product(self.repo, record)
        self.assertEqual(before.kind, "git-only")
        self.assertEqual(before.entries, [])
        gitops.switch_branch(self.repo, "with-cmake")
        after = model.load_product(self.repo, record)
        self.assertEqual(after.kind, "presets-only")
        self.assertTrue(any(entry.preset == "controller" for entry in after.entries))


if __name__ == "__main__":
    unittest.main()
