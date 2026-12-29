"""Phase 2b 后端测试：Git 端点（契约 §3.8 / G9）。

在 tests/.tmp 下的临时真实 git 仓库（本地 git init / 本地 bare 远端）上测试；
不联网、不触碰真实产品仓库；受保护路径 control.c 红线与 commit 勾选语义均有覆盖。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import (WebTestCase, git_cmd, init_git_repo,  # noqa: E402
                         wait_until)


CONTROL_FILE = "products/common/app/src/control.c"


class GitEndpointTests(WebTestCase):
    def make_repo(self, files: dict | None = None) -> Path:
        base = {
            CONTROL_FILE: "int ctrl = 1;\n",
            "README.md": "hello\n",
        }
        if files:
            base.update(files)
        return init_git_repo(self.world.alpha, files=base)

    def add_remote(self, root: Path) -> Path:
        remote = self.world.root / "remote.git"
        remote.mkdir(parents=True, exist_ok=True)
        git_cmd(remote, "init", "--bare")
        git_cmd(root, "remote", "add", "origin", str(remote))
        git_cmd(root, "push", "-u", "origin", "main")
        return remote

    def add_ghost_product(self, product_id: str = "ghost"):
        """登记一个非 git 目录产品：.git 文件指向非仓库目录 → git 报错 → not_a_repo。

        注意：tests/.tmp 位于 build-gui 仓库工作树内，普通目录会被 git 向上识别
        为外层仓库；用无效 gitdir 才能稳定模拟「不是有效 git 仓库」的产品。
        """
        root = self.world.products_dir / product_id
        root.mkdir(parents=True, exist_ok=True)
        target = self.world.root / f"{product_id}-not-a-repo"
        target.mkdir(parents=True, exist_ok=True)
        (root / ".git").write_text(f"gitdir: {target}\n", encoding="utf-8")
        data = json.loads(self.world.registry_path.read_text(encoding="utf-8"))
        data["products"].append({
            "id": product_id, "displayName": product_id,
            "path": f"products/{product_id}", "kind": "presets-only", "note": ""})
        self.world.registry_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return root

    def collect_git_done(self, handle, task_id: str, since: int = 0,
                         timeout: float = 8.0):
        """rc=0 的 git 任务在 git_done 之后广播 products_changed，故收到它即完成。"""
        events = self.sse_events(handle, since=since, until_type="products_changed",
                                 timeout=timeout)
        done = [event for event in events if event["type"] == "git_done"
                and event["payload"].get("task_id") == task_id]
        self.assertTrue(done, f"未收到 task {task_id} 的 git_done：{events}")
        return done[-1]["payload"], events

    # ------------------------------------------------------------ read endpoints
    def test_branches_status_log_and_not_a_repo(self):
        root = self.make_repo()
        git_cmd(root, "branch", "dev")
        self.add_ghost_product("ghost")
        handle = self.start_server()

        branches = handle.get("/api/git/branches?product=alpha")
        self.assertEqual(branches.status, 200, branches.text())
        bdata = branches.json()
        self.assertEqual(bdata["current"], "main")
        self.assertEqual(bdata["locals"], ["dev", "main"])
        self.assertEqual(bdata["remotes"], [])

        clean = handle.get("/api/git/status?product=alpha").json()
        self.assertEqual(clean["branch"], "main")
        self.assertTrue(clean["commit"])
        self.assertEqual(clean["dirty"], False)
        self.assertEqual(clean["entries"], [])

        (root / "README.md").write_text("changed\n", encoding="utf-8")
        (root / "new.txt").write_text("new\n", encoding="utf-8")
        dirty = handle.get("/api/git/status?product=alpha").json()
        self.assertTrue(dirty["dirty"])
        entries = {(item["status"], item["path"]) for item in dirty["entries"]}
        self.assertIn(("M", "README.md"), entries)
        self.assertIn(("??", "new.txt"), entries)

        log = handle.get("/api/git/log?product=alpha&limit=300")
        self.assertEqual(log.status, 200, log.text())
        ldata = log.json()
        self.assertEqual(ldata["limit"], 300)
        self.assertIn("init", ldata["text"])
        self.assertEqual(ldata["lines"], len(ldata["text"].splitlines()))
        one = handle.get("/api/git/log?product=alpha&limit=1").json()
        self.assertEqual(one["lines"], 1)
        for bad in ("0", "1001", "abc", "-1"):
            resp = handle.get("/api/git/log?product=alpha&limit=" + bad)
            self.assertEqual(resp.status, 400, bad)
            self.assertEqual(resp.json()["error"]["code"], "invalid_field")

        # 非 git 产品（ghost 路径 git 无法识别）→ 409 not_a_repo；未知产品 404
        not_repo = handle.get("/api/git/status?product=ghost")
        self.assertEqual(not_repo.status, 409)
        self.assertEqual(not_repo.json()["error"]["code"], "not_a_repo")
        self.assertEqual(handle.get("/api/git/branches?product=nope").status, 404)
        self.assertEqual(handle.get("/api/git/worktrees?product=ghost").status, 409)

    # ------------------------------------------------------------ fetch/pull/commit
    def test_commit_selected_validation_and_async_result(self):
        root = self.make_repo()
        (root / "a.txt").write_text("a\n", encoding="utf-8")
        (root / "b.txt").write_text("b\n", encoding="utf-8")
        handle = self.start_server()

        empty = handle.post("/api/git/commit", {
            "product": "alpha", "files": [], "message": "m"})
        self.assertEqual(empty.status, 400)
        self.assertEqual(empty.json()["error"]["code"], "validation_error")
        self.assertIn("没有勾选", empty.json()["error"]["message"])
        no_msg = handle.post("/api/git/commit", {
            "product": "alpha", "files": ["a.txt"], "message": "  "})
        self.assertEqual(no_msg.status, 400)
        self.assertIn("提交信息不能为空", no_msg.json()["error"]["message"])
        for bad_path in ("../escape.txt", str(root / "a.txt"), "a\x00b"):
            resp = handle.post("/api/git/commit", {
                "product": "alpha", "files": [bad_path], "message": "m"})
            self.assertEqual(resp.status, 400, bad_path)
            self.assertEqual(resp.json()["error"]["code"], "validation_error")

        since = handle.session.bus.latest_seq
        res = handle.post("/api/git/commit", {
            "product": "alpha", "files": ["a.txt"], "message": "add a"})
        self.assertEqual(res.status, 202, res.text())
        data = res.json()
        self.assertTrue(data["accepted"])
        self.assertEqual(data["task_id"], "git-0001")
        self.assertEqual(data["title"], "提交 alpha")
        done, events = self.collect_git_done(handle, data["task_id"], since=since)
        self.assertEqual(done["task_id"], "git-0001")
        self.assertEqual(done["rc"], 0)
        self.assertEqual(done["error"], "")
        self.assertEqual(done["product"], "alpha")
        log_lines = [line["text"] for event in events if event["type"] == "log"
                     for line in event["payload"]["lines"]]
        self.assertIn("提交 alpha：完成", log_lines)
        changed = [event for event in events
                   if event["type"] == "products_changed"]
        self.assertTrue(any(e["payload"]["reason"] == "git" for e in changed))

        # 仅勾选 a.txt 进入提交；b.txt 仍在工作区
        committed = git_cmd(root, "show", "--name-only", "--pretty=format:", "HEAD").stdout
        self.assertIn("a.txt", committed)
        self.assertNotIn("b.txt", committed)
        status = git_cmd(root, "status", "--porcelain").stdout
        self.assertIn("b.txt", status)
        self.assertEqual(git_cmd(root, "log", "-1", "--pretty=%s").stdout.strip(), "add a")

        # 不提供 reset/stash/clean/checkout 独立端点
        for path in ("/api/git/reset", "/api/git/stash", "/api/git/clean",
                     "/api/git/checkout"):
            resp = handle.post(path, {"product": "alpha"})
            self.assertEqual(resp.status, 404, path)
            self.assertEqual(resp.json()["error"]["code"], "not_found")

        # 每产品 git 锁：忙 → 409 git_busy
        lock = handle.session._git_lock("alpha")
        lock.acquire()
        try:
            busy = handle.post("/api/git/fetch", {"product": "alpha"})
            self.assertEqual(busy.status, 409)
            self.assertEqual(busy.json()["error"]["code"], "git_busy")
        finally:
            lock.release()

    def test_fetch_and_pull_with_local_remote(self):
        root = self.make_repo()
        self.add_remote(root)
        handle = self.start_server()

        since = handle.session.bus.latest_seq
        fetch_res = handle.post("/api/git/fetch", {"product": "alpha"})
        self.assertEqual(fetch_res.status, 202, fetch_res.text())
        fdata = fetch_res.json()
        self.assertEqual(fdata["title"], "获取 alpha")
        self.assertTrue(fdata["task_id"].startswith("git-"))
        done, events = self.collect_git_done(handle, fdata["task_id"], since=since)
        self.assertEqual(done["task_id"], fdata["task_id"])
        self.assertEqual(done["rc"], 0)
        self.assertEqual(done["error"], "")
        log_lines = [line["text"] for event in events if event["type"] == "log"
                     for line in event["payload"]["lines"]]
        self.assertTrue(any("正在获取远端" in line for line in log_lines))
        self.assertIn("获取 alpha：完成", log_lines)

        bad_mode = handle.post("/api/git/pull", {"product": "alpha", "mode": "octopus"})
        self.assertEqual(bad_mode.status, 400)
        self.assertEqual(bad_mode.json()["error"]["code"], "invalid_option")
        self.assertEqual(handle.post("/api/git/pull", {"product": "alpha"}).status, 400)

        # 脏工作区拦下
        (root / "README.md").write_text("dirty\n", encoding="utf-8")
        dirty = handle.post("/api/git/pull", {"product": "alpha", "mode": "ff"})
        self.assertEqual(dirty.status, 409)
        self.assertEqual(dirty.json()["error"]["code"], "dirty")
        self.assertTrue(dirty.json()["error"]["details"]["entries"])
        (root / "README.md").write_text("hello\n", encoding="utf-8")

        since2 = handle.session.bus.latest_seq
        pull_res = handle.post("/api/git/pull", {"product": "alpha", "mode": "ff"})
        self.assertEqual(pull_res.status, 202, pull_res.text())
        pdata = pull_res.json()
        self.assertEqual(pdata["mode"], "ff")
        self.assertEqual(pdata["title"], "拉取 alpha")
        done2, events2 = self.collect_git_done(handle, pdata["task_id"], since=since2)
        self.assertEqual(done2["task_id"], pdata["task_id"])
        self.assertEqual(done2["rc"], 0)
        log_lines2 = [line["text"] for event in events2 if event["type"] == "log"
                      for line in event["payload"]["lines"]]
        self.assertIn("拉取 alpha：完成", log_lines2)
        changed = [event for event in events2
                   if event["type"] == "products_changed"]
        self.assertTrue(any(e["payload"]["reason"] == "git" for e in changed))

        # 非仓库 / Git 失败路径
        self.add_ghost_product("ghost")
        # 已在运行的会话需重载产品清单才能看到新登记记录
        handle.post("/api/products/reload", {})
        self.assertEqual(handle.post("/api/git/fetch", {"product": "ghost"}).status, 409)
        self.assertEqual(handle.post("/api/git/pull", {
            "product": "ghost", "mode": "merge"}).status, 409)
        self.assertEqual(handle.post("/api/git/fetch", {"product": "nope"}).status, 404)
        self.assertEqual(handle.post("/api/git/fetch", {}).status, 400)

    # ------------------------------------------------------------ switch + protected guard
    def test_switch_dirty_stash_and_protected_dirty_file(self):
        root = self.make_repo()
        git_cmd(root, "branch", "dev")
        handle = self.start_server()

        # 干净切换 → 直接 switch
        clean = handle.post("/api/git/switch", {
            "product": "alpha", "branch": "dev", "remote": False,
            "stash_confirm": False})
        self.assertEqual(clean.status, 200, clean.text())
        self.assertEqual(clean.json()["stashed"], False)
        self.assertEqual(clean.json()["switched"], True)
        self.assertEqual(git_cmd(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(),
                         "dev")

        # 已是当前分支 → 409 already_on_branch
        again = handle.post("/api/git/switch", {"product": "alpha", "branch": "dev"})
        self.assertEqual(again.status, 409)
        self.assertEqual(again.json()["error"]["code"], "already_on_branch")
        self.assertEqual(handle.post("/api/git/switch", {
            "product": "alpha", "branch": "main"}).status, 200)

        # 非受保护脏文件：未确认 → 409 dirty（带清单）；确认后 stash + 切换
        (root / "README.md").write_text("dirty readme\n", encoding="utf-8")
        not_confirmed = handle.post("/api/git/switch", {
            "product": "alpha", "branch": "dev", "stash_confirm": False})
        self.assertEqual(not_confirmed.status, 409)
        ndata = not_confirmed.json()
        self.assertEqual(ndata["error"]["code"], "dirty")
        self.assertIn({"status": "M", "path": "README.md"},
                      ndata["error"]["details"]["entries"])
        self.assertEqual(git_cmd(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(),
                         "main")
        self.assertEqual(git_cmd(root, "stash", "list").stdout.strip(), "")

        confirmed = handle.post("/api/git/switch", {
            "product": "alpha", "branch": "dev", "stash_confirm": True})
        self.assertEqual(confirmed.status, 200, confirmed.text())
        self.assertTrue(confirmed.json()["stashed"])
        self.assertEqual(git_cmd(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(),
                         "dev")
        stash_list = git_cmd(root, "stash", "list").stdout
        self.assertIn("botyard-gui: before switch to dev", stash_list)
        stash_count = len([line for line in stash_list.splitlines() if line.strip()])

        # 回到 main；红线：待 stash 改动含受保护 control.c（stash_confirm 也拒绝）
        self.assertEqual(handle.post("/api/git/switch", {
            "product": "alpha", "branch": "main"}).status, 200)
        control = root / CONTROL_FILE
        control.write_text("int ctrl = 2; // local edit\n", encoding="utf-8")
        for confirm_flag in (False, True):
            protected = handle.post("/api/git/switch", {
                "product": "alpha", "branch": "dev",
                "stash_confirm": confirm_flag})
            self.assertEqual(protected.status, 409, confirm_flag)
            pdata = protected.json()
            self.assertEqual(pdata["error"]["code"], "protected_dirty_file")
            self.assertEqual(pdata["error"]["details"]["protected"], [CONTROL_FILE])
            entries = pdata["error"]["details"]["entries"]
            self.assertIn({"status": "M", "path": CONTROL_FILE}, entries)
            self.assertIn("受保护文件", pdata["error"]["message"])
            # 不执行 stash、不切换分支、文件内容不变
            self.assertEqual(git_cmd(root, "rev-parse", "--abbrev-ref", "HEAD")
                             .stdout.strip(), "main")
            self.assertEqual(len([line for line in git_cmd(
                root, "stash", "list").stdout.splitlines() if line.strip()]),
                stash_count)
            self.assertEqual(control.read_text(encoding="utf-8"),
                             "int ctrl = 2; // local edit\n")

    # ------------------------------------------------------------ worktrees
    def test_worktrees_lifecycle_prune_repair_register(self):
        root = self.make_repo()
        handle = self.start_server()

        listed = handle.get("/api/git/worktrees?product=alpha")
        self.assertEqual(listed.status, 200, listed.text())
        ldata = listed.json()
        self.assertEqual(ldata["count"], 1)
        item = ldata["worktrees"][0]
        self.assertTrue(item["is_main"])
        self.assertTrue(item["is_dir"])
        self.assertTrue(item["registered"])
        self.assertEqual(item["branch_label"], "main")
        self.assertIn(str(root.resolve()), ldata["registered_roots"])

        # create 校验
        bad_base = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "", "branch": "x",
            "path": str(self.world.products_dir / "wt-bad")})
        self.assertEqual(bad_base.status, 400)
        self.assertEqual(bad_base.json()["error"]["code"], "invalid_field")
        bad_branch = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "bad name",
            "path": str(self.world.products_dir / "wt-bad")})
        self.assertEqual(bad_branch.status, 400)
        self.assertEqual(bad_branch.json()["error"]["code"], "invalid_branch")
        exists = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "-x",
            "path": str(root)})
        self.assertEqual(exists.status, 400)
        self.assertEqual(exists.json()["error"]["code"], "invalid_branch")
        path_exists = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "feat",
            "path": str(root)})
        self.assertEqual(path_exists.status, 400)
        self.assertEqual(path_exists.json()["error"]["code"], "path_exists")

        # 新建（不登记）；未提交改动导致非 force 移除失败，force 成功
        wt_path = self.world.products_dir / "alpha-feature-x"
        created = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "feature-x",
            "path": str(wt_path), "new_branch": True, "register": False})
        self.assertEqual(created.status, 200, created.text())
        cdata = created.json()
        self.assertEqual(cdata["branch"], "feature-x")
        self.assertEqual(cdata["registered"], False)
        self.assertEqual(cdata["already_registered"], False)
        self.assertIsNone(cdata["product"])
        self.assertTrue(wt_path.is_dir())
        self.assertEqual(wt_path.resolve(), Path(cdata["path"]))
        wt_list = handle.get("/api/git/worktrees?product=alpha").json()
        self.assertEqual(wt_list["count"], 2)
        feature = next(item for item in wt_list["worktrees"]
                       if Path(item["path"]) == wt_path.resolve())
        self.assertFalse(feature["is_main"])
        self.assertFalse(feature["registered"])
        self.assertEqual(feature["branch_label"], "feature-x")

        # 主仓库不能移除；未知工作树 400
        main_remove = handle.post("/api/git/worktrees/remove", {
            "product": "alpha", "path": str(root)})
        self.assertEqual(main_remove.status, 400)
        self.assertEqual(main_remove.json()["error"]["code"], "main_repo_cannot_remove")
        unknown = handle.post("/api/git/worktrees/remove", {
            "product": "alpha", "path": str(self.world.root / "no-wt")})
        self.assertEqual(unknown.status, 400)
        self.assertEqual(unknown.json()["error"]["code"], "unknown_worktree")

        (wt_path / "untracked.txt").write_text("keep me", encoding="utf-8")
        failed = handle.post("/api/git/worktrees/remove", {
            "product": "alpha", "path": str(wt_path), "force": False})
        self.assertEqual(failed.status, 409)
        self.assertEqual(failed.json()["error"]["code"], "remove_failed")
        self.assertIn("message", failed.json()["error"]["details"])
        forced = handle.post("/api/git/worktrees/remove", {
            "product": "alpha", "path": str(wt_path), "force": True})
        self.assertEqual(forced.status, 200, forced.text())
        self.assertTrue(forced.json()["removed"])
        self.assertFalse(wt_path.exists())

        # 新建并登记为产品：写 products.json、更新 state.product、广播
        wt_reg = self.world.products_dir / "alpha-dev"
        reg_created = handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "dev-wt",
            "path": str(wt_reg), "new_branch": True, "register": True})
        self.assertEqual(reg_created.status, 200, reg_created.text())
        rdata = reg_created.json()
        self.assertTrue(rdata["registered"])
        self.assertFalse(rdata["already_registered"])
        self.assertEqual(rdata["product"], "alpha-dev")
        records = json.loads(self.world.registry_path.read_text(encoding="utf-8"))
        self.assertIn("alpha-dev", [item["id"] for item in records["products"]])
        self.assertEqual(json.loads(self.world.state_path.read_text(encoding="utf-8"))
                         ["product"], "alpha-dev")
        events = self.sse_events(handle, since=0, until_type="products_changed")
        self.assertTrue(any(e["type"] == "products_changed"
                            and e["payload"]["reason"] == "git" for e in events))
        wts = handle.get("/api/git/worktrees?product=alpha").json()
        dev_item = next(item for item in wts["worktrees"]
                        if Path(item["path"]) == wt_reg.resolve())
        self.assertTrue(dev_item["registered"])

        # 已登记的工作树再次 register → already true
        already = handle.post("/api/git/worktrees/register", {
            "product": "alpha", "path": str(wt_reg)})
        self.assertEqual(already.status, 200, already.text())
        self.assertTrue(already.json()["registered"])
        self.assertTrue(already.json()["already"])
        self.assertEqual(already.json()["product"], "alpha-dev")

        # 未登记工作树 register → 新登记 + 返回 record
        wt_new = self.world.products_dir / "alpha-feat2"
        self.assertEqual(handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "feat2",
            "path": str(wt_new), "new_branch": True, "register": False}).status, 200)
        registered = handle.post("/api/git/worktrees/register", {
            "product": "alpha", "path": str(wt_new)})
        self.assertEqual(registered.status, 200, registered.text())
        reg_data = registered.json()
        self.assertTrue(reg_data["registered"])
        self.assertFalse(reg_data["already"])
        self.assertEqual(reg_data["product"], "alpha-feat2")
        self.assertEqual(reg_data["record"]["id"], "alpha-feat2")
        self.assertEqual(handle.post("/api/git/worktrees/register", {
            "product": "alpha", "path": str(self.world.root / "missing")}).json()
            ["error"]["code"], "unknown_worktree")

        # prune：手动删除工作树目录后列出 prunable，再 prune 清理
        wt_prune = self.world.products_dir / "alpha-prune"
        self.assertEqual(handle.post("/api/git/worktrees/create", {
            "product": "alpha", "base": "main", "branch": "prune-me",
            "path": str(wt_prune), "new_branch": True, "register": False}).status, 200)
        shutil.rmtree(wt_prune)
        before_prune = handle.get("/api/git/worktrees?product=alpha").json()
        stale = next(item for item in before_prune["worktrees"]
                     if Path(item["path"]) == wt_prune.resolve())
        self.assertTrue(stale["prunable"])
        pruned = handle.post("/api/git/worktrees/prune", {"product": "alpha"})
        self.assertEqual(pruned.status, 200)
        self.assertTrue(pruned.json()["pruned"])
        after_prune = handle.get("/api/git/worktrees?product=alpha").json()
        self.assertFalse(any(Path(item["path"]) == wt_prune.resolve()
                             for item in after_prune["worktrees"]))

        # repair：成功 200 repaired；GitError → 409 git_error；未知路径 400
        with mock.patch("buildgui.web_session.gitops.repair_worktree") as repair:
            ok = handle.post("/api/git/worktrees/repair", {
                "product": "alpha", "path": str(wt_reg)})
            self.assertEqual(ok.status, 200)
            self.assertTrue(ok.json()["repaired"])
            repair.assert_called_once()
        with mock.patch("buildgui.web_session.gitops.repair_worktree",
                        side_effect=__import__("buildgui.gitops", fromlist=["GitError"]).GitError("broken")):
            bad = handle.post("/api/git/worktrees/repair", {
                "product": "alpha", "path": str(wt_reg)})
            self.assertEqual(bad.status, 409)
            self.assertEqual(bad.json()["error"]["code"], "git_error")
        self.assertEqual(handle.post("/api/git/worktrees/repair", {
            "product": "alpha", "path": str(self.world.root / "nope")}).status, 400)
