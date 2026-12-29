"""Phase 2b 后端测试：合并烧录端点（契约 §3.11 / G12）。

用临时 boot/app 产物 + 链接脚本 fixture 验证 plan/merge 地址与字节拼接、
merge 写出文件与 state.merge；flash 用 mock Runner 验证统一前台 job 锁、
merge_flash_done + job_done 双发（冻结 #14）、product.debug_for(entry) 与
state.debug 的 verify/erase（冻结 #12）以及各失败分支；不烧录真实硬件。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, use_fake_toolchain, wait_until  # noqa: E402

BOOT_BASE = 0x08000000
APP_BASE = 0x08003000
APP_REGION_LEN = 0x10000
BOOT_BYTES = b"\x11" * 32
APP_BYTES = b"\xAA" * 64


class MergeRunner:
    """mock Runner：记录 argv；按命令类型返回可配置 rc；dump_image 时写读回文件。"""

    def __init__(self, *, dump_data: bytes | None = None,
                 rc_erase: int = 0, rc_flash: int = 0, rc_dump: int = 0):
        self.dump_data = dump_data
        self.rc_erase = rc_erase
        self.rc_flash = rc_flash
        self.rc_dump = rc_dump
        self.calls: list[list[str]] = []

    def reset_cancel(self) -> None:
        pass

    def cancel(self) -> bool:
        return False

    def run_blocking(self, argv, cwd, env, on_line, on_command=None):
        argv = [str(part) for part in argv]
        self.calls.append(argv)
        cmd = " ".join(argv)
        if "dump_image" in cmd:
            match = re.search(r"dump_image \{([^}]+)\}", cmd)
            if match and self.dump_data is not None:
                Path(match.group(1)).write_bytes(self.dump_data)
            on_line("read back done")
            return self.rc_dump
        if "flash erase_sector" in cmd:
            on_line("erased")
            return self.rc_erase
        on_line("programmed")
        return self.rc_flash


class MergeEndpointTests(WebTestCase):
    def setup_merge_world(self):
        """alpha 作为 App（加链接脚本与产物），新增 boot 产品与产物。"""
        alpha = self.world.alpha
        (alpha / "app.ld").write_text(
            "MEMORY\n{\n"
            f"  FLASH (rx) : ORIGIN = 0x{APP_BASE:08X}, LENGTH = 0x{APP_REGION_LEN:X}\n"
            "  RAM (xrw)  : ORIGIN = 0x20000000, LENGTH = 0x10000\n}\n",
            encoding="utf-8")
        app_bin = alpha / "build" / "Debug" / "bin" / "app-alpha-s2-palm-v1.0.0.bin"
        app_bin.write_bytes(APP_BYTES)
        # 清掉 World 自带的 old-artifact.bin，确保 app_bin 唯一、缺失场景可测
        (alpha / "build" / "Debug" / "bin" / "old-artifact.bin").unlink(missing_ok=True)
        # 追加 all 汇总 preset 用于 merge_not_applicable
        presets = json.loads((alpha / "CMakePresets.json").read_text(encoding="utf-8"))
        presets["configurePresets"].append({
            "name": "all", "displayName": "All",
            "binaryDir": "${sourceDir}/build/All",
            "cacheVariables": {"BOTYARD_VARIANT": "all"}})
        (alpha / "CMakePresets.json").write_text(
            json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")

        boot = self.world.products_dir / "boot"
        (boot / "build" / "ctrl-s2-core_h7" / "bin").mkdir(parents=True, exist_ok=True)
        (boot / "CMakePresets.json").write_text(json.dumps({
            "version": 4,
            "configurePresets": [{
                "name": "ctrl-s2-core_h7",
                "displayName": "Boot H7",
                "binaryDir": "${sourceDir}/build/ctrl-s2-core_h7",
                "cacheVariables": {"BOTYARD_VARIANT": "ctrl-s2-core_h7"},
            }],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        boot_bin = boot / "build" / "ctrl-s2-core_h7" / "bin" / "boot-ctrl-s2-core_h7-v2.0.5.bin"
        boot_bin.write_bytes(BOOT_BYTES)
        (boot / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.20)\n", encoding="utf-8")

        data = json.loads(self.world.registry_path.read_text(encoding="utf-8"))
        data["products"].append({
            "id": "botyard-hand-boot", "displayName": "Boot",
            "path": "products/boot", "kind": "presets-only", "note": ""})
        self.world.registry_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return alpha, boot, app_bin, boot_bin

    def expected_merged(self, app_base: int = APP_BASE,
                        app_bytes: bytes = APP_BYTES) -> bytes:
        offset = app_base - BOOT_BASE
        return BOOT_BYTES + b"\xFF" * (offset - len(BOOT_BYTES)) + app_bytes

    def start_merge(self, *, runner=None):
        session = self.new_session()
        use_fake_toolchain(session)
        if runner is not None:
            session.runner = runner
        return self.start_server(session)

    def plan_payload(self, **overrides):
        payload = {
            "product": "alpha", "preset": "palm-debug",
            "boot_product": None, "boot_preset": "ctrl-s2-core_h7",
            "app_base": None,
        }
        payload.update(overrides)
        return payload

    # ------------------------------------------------------------ plan
    def test_plan_fields_warnings_and_validation(self):
        alpha, boot, app_bin, boot_bin = self.setup_merge_world()
        handle = self.start_merge()
        state_before = self.state_data()

        res = handle.post("/api/merge/plan", self.plan_payload())
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        plan = data["plan"]
        self.assertEqual(plan["product_id"], "alpha")
        self.assertEqual(plan["preset"], "palm-debug")
        self.assertEqual(plan["boot_product_id"], "botyard-hand-boot")
        self.assertEqual(plan["boot_preset"], "ctrl-s2-core_h7")
        self.assertEqual(plan["boot_version"], "2.0.5")
        self.assertEqual(plan["app_bin"], str(app_bin.resolve()))
        self.assertEqual(plan["app_bin_size"], len(APP_BYTES))
        self.assertEqual(plan["boot_bin"], str(boot_bin.resolve()))
        self.assertEqual(plan["boot_bin_size"], len(BOOT_BYTES))
        self.assertEqual(plan["app_base"], "0x08003000")
        self.assertEqual(plan["app_base_int"], APP_BASE)
        self.assertEqual(plan["app_end"], "0x08013000")
        self.assertEqual(plan["region_source"], str((alpha / "app.ld").resolve()))
        self.assertEqual(plan["linker_base"], "0x08003000")
        self.assertTrue(plan["merged_path"].endswith(
            "merged-app-alpha-s2-palm-v1.0.0-bl2.0.5.bin"))
        self.assertTrue(any("boot 版本 v2.0.5" in item for item in plan["warnings"]))
        self.assertEqual(data["saved"], {
            "bootPreset": "ctrl-s2-core_h7",
            "appBase": "0x08003000",
            "linkerBase": "0x08003000",
        })
        # plan 只读：不写输出文件、不改状态
        self.assertFalse(Path(plan["merged_path"]).exists())
        self.assertEqual(self.state_data()["merge"], state_before["merge"])

        # 手动基址：允许大于 BOOT_BASE 且生成不一致警告
        manual = handle.post("/api/merge/plan",
                             self.plan_payload(app_base="0x08004000")).json()
        self.assertEqual(manual["plan"]["app_base"], "0x08004000")
        self.assertTrue(any("不一致" in item for item in manual["plan"]["warnings"]))
        # 非法/过小基址 400 invalid_app_base
        for bad_base in ("zzz", "0x08000000", "0x07FFFFFC", 123):
            resp = handle.post("/api/merge/plan", self.plan_payload(app_base=bad_base))
            self.assertEqual(resp.status, 400, bad_base)
            self.assertEqual(resp.json()["error"]["code"], "invalid_app_base")

        # 已存 appBase 保留；沿用链接脚本旧值时跟随新链接脚本
        handle.session.state["merge"] = {"alpha": {
            "bootPreset": "ctrl-s2-core_h7",
            "appBase": "0x08004000", "linkerBase": "0x08003000"}}
        kept = handle.post("/api/merge/plan",
                           self.plan_payload(boot_preset=None)).json()
        self.assertEqual(kept["plan"]["app_base"], "0x08004000")
        self.assertEqual(kept["plan"]["boot_preset"], "ctrl-s2-core_h7")
        handle.session.state["merge"] = {"alpha": {
            "bootPreset": "ctrl-s2-core_h7",
            "appBase": "0x08002000", "linkerBase": "0x08002000"}}
        followed = handle.post("/api/merge/plan",
                               self.plan_payload(boot_preset=None)).json()
        self.assertEqual(followed["plan"]["app_base"], "0x08003000")

        # 默认 boot_preset 缺失 → 404 boot_preset_missing
        handle.session.state["merge"] = {}
        no_boot_preset = handle.post("/api/merge/plan",
                                     self.plan_payload(boot_preset=None))
        self.assertEqual(no_boot_preset.status, 404)
        self.assertEqual(no_boot_preset.json()["error"]["code"], "boot_preset_missing")

        # 校验错误码
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "alpha", "preset": "all"}).json()["error"]["code"],
            "merge_not_applicable")
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "botyard-hand-boot", "preset": "ctrl-s2-core_h7"}).json()
            ["error"]["code"], "is_boot_product")
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "alpha", "preset": "nope", "boot_preset": "ctrl-s2-core_h7"}).status,
            404)
        self.assertEqual(handle.post("/api/merge/plan",
                                     self.plan_payload(product="nope")).status, 404)
        self.assertEqual(handle.post("/api/merge/plan",
                                     self.plan_payload(preset="nope")).status, 404)
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "alpha", "preset": "palm-debug",
            "boot_product": "alpha", "boot_preset": "ctrl-s2-core_h7"}).json()
            ["error"]["code"], "boot_product_missing")
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "alpha", "preset": "palm-debug",
            "boot_product": "nope", "boot_preset": "ctrl-s2-core_h7"}).json()
            ["error"]["code"], "boot_product_missing")
        # beta 无链接脚本也没有兜底基址 → 400 merge_plan_error
        self.assertEqual(handle.post("/api/merge/plan", {
            "product": "beta", "preset": "beta-release",
            "boot_preset": "ctrl-s2-core_h7"}).json()["error"]["code"],
            "merge_plan_error")

        # boot/app 产物缺失
        boot_bin.unlink()
        missing_boot = handle.post("/api/merge/plan", self.plan_payload())
        self.assertEqual(missing_boot.status, 404)
        self.assertEqual(missing_boot.json()["error"]["code"], "boot_bin_missing")
        boot_bin.write_bytes(BOOT_BYTES)
        app_bin.unlink()
        missing_app = handle.post("/api/merge/plan", self.plan_payload())
        self.assertEqual(missing_app.status, 404)
        self.assertEqual(missing_app.json()["error"]["code"], "app_bin_missing")

    # ------------------------------------------------------------ merge
    def test_merge_writes_file_state_and_validation(self):
        alpha, boot, app_bin, boot_bin = self.setup_merge_world()
        handle = self.start_merge()

        res = handle.post("/api/merge/merge", self.plan_payload())
        self.assertEqual(res.status, 200, res.text())
        data = res.json()
        merged_path = Path(data["merged_path"])
        self.assertTrue(merged_path.is_file())
        merged = merged_path.read_bytes()
        self.assertEqual(merged, self.expected_merged())
        self.assertEqual(data["size"], len(merged))
        self.assertEqual(data["app_base"], "0x08003000")
        self.assertEqual(data["plan"]["product_id"], "alpha")
        self.assertEqual(data["state_merge"], {
            "bootPreset": "ctrl-s2-core_h7",
            "appBase": "0x08003000", "linkerBase": "0x08003000"})
        state = self.state_data()
        self.assertEqual(state["merge"]["alpha"], {
            "bootPreset": "ctrl-s2-core_h7",
            "appBase": "0x08003000", "linkerBase": "0x08003000"})

        # 手动基址：合并文件按新基址填充
        manual = handle.post("/api/merge/merge",
                             self.plan_payload(app_base="0x08004000"))
        self.assertEqual(manual.status, 200, manual.text())
        self.assertEqual(Path(manual.json()["merged_path"]).read_bytes(),
                         self.expected_merged(app_base=0x08004000))
        self.assertEqual(manual.json()["state_merge"]["appBase"], "0x08004000")
        self.assertEqual(manual.json()["state_merge"]["linkerBase"], "0x08003000")

        # app 超出 Flash 区域（boot 也超出偏移）→ 400 merge_invalid + details.errors
        app_bin.write_bytes(b"\x55" * (APP_REGION_LEN + 1))
        boot_bin.write_bytes(b"\x22" * (APP_BASE - BOOT_BASE + 1))
        invalid = handle.post("/api/merge/merge",
                              self.plan_payload(app_base="0x08003000"))
        self.assertEqual(invalid.status, 400)
        self.assertEqual(invalid.json()["error"]["code"], "merge_invalid")
        errors = invalid.json()["error"]["details"]["errors"]
        self.assertEqual(len(errors), 2)
        self.assertTrue(any("超出 Flash 区域" in item for item in errors))
        self.assertIn("；", invalid.json()["error"]["message"])
        boot_bin.write_bytes(BOOT_BYTES)

        # 缺产物 → 404
        app_bin.unlink()
        self.assertEqual(handle.post("/api/merge/merge", self.plan_payload()).json()
                         ["error"]["code"], "app_bin_missing")
        app_bin.write_bytes(APP_BYTES)
        boot_bin.unlink()
        self.assertEqual(handle.post("/api/merge/merge", self.plan_payload()).json()
                         ["error"]["code"], "boot_bin_missing")

    # ------------------------------------------------------------ flash
    def test_flash_success_double_events_and_debug_for(self):
        alpha, boot, app_bin, boot_bin = self.setup_merge_world()
        expected = self.expected_merged()
        runner = MergeRunner(dump_data=expected)
        handle = self.start_merge(runner=runner)
        # 状态里故意放不同的接口/目标：flash 必须用 product.debug_for(entry)（冻结 #12）
        with handle.session.state_lock:
            handle.session.state["debug"]["alpha:palm-debug"].update({
                "interface": "interface/stlink.cfg", "target": "target/stm32g0x.cfg",
                "transport": "jtag", "speedKHz": 500, "verify": True,
                "erase": False})

        since = handle.session.bus.latest_seq
        res = handle.post("/api/merge/flash", self.plan_payload(confirm=True))
        self.assertEqual(res.status, 202, res.text())
        data = res.json()
        self.assertTrue(data["accepted"])
        self.assertEqual(data["kind"], "merge_flash")
        self.assertTrue(data["job_id"].startswith("job-"))
        self.assertEqual(data["size"], len(expected))
        self.assertEqual(data["merged_path"], str(
            (alpha / "build" / "Debug" / "bin"
             / "merged-app-alpha-s2-palm-v1.0.0-bl2.0.5.bin").resolve()))
        self.assertTrue(wait_until(lambda: not handle.session.busy, timeout=5))
        events = self.sse_events(handle, since=since, until_type="job_done", timeout=5)
        types = [event["type"] for event in events]
        self.assertIn("job_started", types)
        self.assertIn("merge_flash_done", types)
        self.assertIn("job_done", types)
        # 冻结决定 #14：先 merge_flash_done 后 job_done
        flash_done = [e for e in events if e["type"] == "merge_flash_done"][-1]
        job_done = [e for e in events if e["type"] == "job_done"
                    and e["payload"]["kind"] == "merge_flash"][-1]
        self.assertLess(events.index(flash_done), events.index(job_done))
        payload = flash_done["payload"]
        self.assertEqual(payload["job_id"], data["job_id"])
        self.assertTrue(payload["ok"])
        self.assertIn("烧录完成，读回一致", payload["message"])
        self.assertIn(f"{len(expected):,} 字节", payload["message"])
        self.assertTrue(Path(payload["dump"]).is_file())
        self.assertEqual(payload["product"], "alpha")
        self.assertEqual(payload["preset"], "palm-debug")
        self.assertIn("elapsed", payload)
        done = job_done["payload"]
        self.assertEqual(done["job_id"], data["job_id"])
        self.assertEqual(done["rc"], 0)
        self.assertEqual(done["extra"]["merge_flash"]["ok"], True)
        self.assertEqual(done["extra"]["merge_flash"]["message"], payload["message"])
        self.assertEqual(done["extra"]["merge_flash"]["dump"], payload["dump"])
        # 日志：命令行与输出
        log_lines = [line["text"] for event in events if event["type"] == "log"
                     for line in event["payload"]["lines"]]
        self.assertTrue(any(line.startswith("$ ") and "program {" in line
                            for line in log_lines))
        self.assertTrue(any("dump_image" in line for line in log_lines))
        self.assertIn("programmed", log_lines)
        self.assertIn("read back done", log_lines)
        # Runner 调用：verify=true、erase=false → 仅烧录 + 读回
        self.assertEqual(len(runner.calls), 2)
        flash_cmd = " ".join(runner.calls[0])
        dump_cmd = " ".join(runner.calls[1])
        self.assertIn("program {", flash_cmd)
        self.assertIn(f"0x{BOOT_BASE:08X}", flash_cmd)
        self.assertIn("verify", flash_cmd)
        self.assertIn("dump_image {", dump_cmd)
        self.assertNotIn("flash erase_sector", " ".join(runner.calls[0]))
        # 冻结决定 #12：OpenOCD 配置取 product.debug_for(entry)（默认 cmsis-dap/h7x），
        # 不叠加 state.debug 的 stlink/g0x
        cfg_path = handle.session.cache_dir() / "openocd" / "merge-alpha.cfg"
        self.assertTrue(cfg_path.is_file())
        cfg_text = cfg_path.read_text(encoding="utf-8")
        self.assertIn("source [find interface/cmsis-dap.cfg]", cfg_text)
        self.assertIn("source [find target/stm32h7x.cfg]", cfg_text)
        self.assertNotIn("stlink", cfg_text)
        self.assertNotIn("stm32g0x", cfg_text)
        self.assertIn(str(cfg_path), flash_cmd)
        self.assertEqual(runner.calls[0][0], str(
            (handle.session.cache_dir() / "fake-toolchain" / "openocd.exe")))

    def test_flash_erase_verify_state_and_failure_branches(self):
        alpha, boot, app_bin, boot_bin = self.setup_merge_world()
        expected = self.expected_merged()
        runner = MergeRunner(dump_data=expected)
        handle = self.start_merge(runner=runner)
        with handle.session.state_lock:
            handle.session.state["debug"]["alpha:palm-debug"].update({
                "verify": False, "erase": True})

        # verify=false / erase=true 取 state.debug；erase→flash→dump 三步
        res = handle.post("/api/merge/flash", self.plan_payload())
        self.assertEqual(res.status, 202, res.text())
        job_id = res.json()["job_id"]
        self.assertTrue(wait_until(lambda: not handle.session.busy, timeout=5))
        self.assertEqual(len(runner.calls), 3)
        self.assertIn("flash erase_sector 0 0 last", " ".join(runner.calls[0]))
        self.assertIn("program {", " ".join(runner.calls[1]))
        self.assertNotIn(" verify", " ".join(runner.calls[1]))
        self.assertIn("dump_image {", " ".join(runner.calls[2]))
        events = self.sse_events(handle, since=0, until_type="job_done", timeout=5)
        done = [e for e in events if e["type"] == "job_done"
                and e["payload"]["job_id"] == job_id][-1]
        self.assertEqual(done["payload"]["rc"], 0)
        self.assertTrue(done["payload"]["extra"]["merge_flash"]["ok"])

        def run_flash(new_runner, *, verify=True, erase=False, confirm=True):
            handle.session.runner = new_runner
            with handle.session.state_lock:
                handle.session.state["debug"]["alpha:palm-debug"].update({
                    "verify": verify, "erase": erase})
            before = handle.session.bus.latest_seq
            resp = handle.post("/api/merge/flash", self.plan_payload(confirm=confirm))
            self.assertEqual(resp.status, 202, resp.text())
            self.assertTrue(wait_until(lambda: not handle.session.busy, timeout=5))
            evs = self.sse_events(handle, since=before, until_type="job_done",
                                  timeout=5)
            flash = [e for e in evs if e["type"] == "merge_flash_done"][-1]["payload"]
            job = [e for e in evs if e["type"] == "job_done"
                   and e["payload"]["job_id"] == resp.json()["job_id"]][-1]["payload"]
            return resp.json(), flash, job

        # 全片擦除失败
        data, flash, job = run_flash(
            MergeRunner(dump_data=expected, rc_erase=1), erase=True)
        self.assertFalse(flash["ok"])
        self.assertEqual(flash["message"], "全片擦除失败，已停止")
        self.assertEqual(flash["dump"], "")
        self.assertEqual(job["rc"], 1)
        self.assertFalse(job["extra"]["merge_flash"]["ok"])
        self.assertEqual(flash["job_id"], data["job_id"])

        # 烧录失败
        data, flash, job = run_flash(
            MergeRunner(dump_data=expected, rc_flash=1))
        self.assertFalse(flash["ok"])
        self.assertEqual(flash["message"], "烧录失败")
        self.assertEqual(flash["dump"], "")
        self.assertEqual(job["rc"], 1)

        # 读回失败
        data, flash, job = run_flash(
            MergeRunner(dump_data=expected, rc_dump=1))
        self.assertFalse(flash["ok"])
        self.assertEqual(flash["message"], "读回失败")
        self.assertEqual(flash["dump"], "")
        self.assertEqual(job["rc"], 1)

        # 读回不一致：报告字节数与首个地址
        corrupt = bytearray(expected)
        corrupt[10] ^= 0xFF
        data, flash, job = run_flash(MergeRunner(dump_data=bytes(corrupt)))
        self.assertFalse(flash["ok"])
        self.assertIn("读回不一致：1 个字节，首个在 0x0800000A", flash["message"])
        self.assertTrue(flash["dump"])
        self.assertEqual(job["rc"], 1)
        self.assertFalse(job["extra"]["merge_flash"]["ok"])

        # 输出字节数不一致（读回截断）也失败
        data, flash, job = run_flash(MergeRunner(dump_data=expected[:-4]))
        self.assertFalse(flash["ok"])
        self.assertIn("读回不一致", flash["message"])

        # 统一前台 job 锁 busy → 409 busy，不写盘/不发 job 事件
        merged_path = Path(data["merged_path"])
        if merged_path.exists():
            merged_path.unlink()
        with handle.session._guard:
            handle.session.busy = True
        busy = handle.post("/api/merge/flash", self.plan_payload())
        self.assertEqual(busy.status, 409)
        self.assertEqual(busy.json()["error"]["code"], "busy")
        with handle.session._guard:
            handle.session.busy = False
        self.assertFalse(merged_path.exists())
