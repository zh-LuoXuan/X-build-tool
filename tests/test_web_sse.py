"""G6 SSE/日志批量/重连补发/环形缓冲/UTF-8/断开清理（5 项）。"""
from __future__ import annotations

import json
import socket
import sys
import time
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from web_fixture import WebTestCase, wait_until  # noqa: E402
from buildgui import runner  # noqa: E402


class SseTests(WebTestCase):
    def test_sse_headers_heartbeat_and_event_envelope_seq(self) -> None:
        session = self.new_session(sse_heartbeat=0.05)
        handle = self.start_server(session, sse_heartbeat=0.05)
        stream = handle.open_sse({"since": 0})
        try:
            self.assertEqual(stream.status, 200)
            self.assertEqual(stream.header("Content-Type"),
                             "text/event-stream; charset=utf-8")
            cache = stream.header("Cache-Control")
            self.assertIn("no-cache", cache)
            self.assertIn("no-transform", cache)
            self.assertEqual(stream.header("Connection"), "keep-alive")
            self.assertEqual(stream.header("X-Accel-Buffering"), "no")
            self.assertEqual(stream.header("X-Content-Type-Options"), "nosniff")
            # 首个心跳注释帧格式
            frame = stream.next_frame(timeout=1.5)
            self.assertIsNotNone(frame)
            self.assertEqual(frame[0], "comment")
            self.assertRegex(frame[1], r"^: hb \d+$")
            # 事件信封 {seq,type,payload} 且 seq 单调递增
            first = session.publish_event("error", {
                "source": "test", "code": "x", "message": "m", "detail": None})
            second = session.publish_event("products_changed", {
                "reason": "test", "message": "", "product": None})
            event1 = stream.next_event(timeout=2.0)
            event2 = stream.next_event(timeout=2.0)
            self.assertIsNotNone(event1)
            self.assertIsNotNone(event2)
            self.assertEqual(set(event1), {"seq", "type", "payload"})
            self.assertEqual(event1["seq"], first["seq"])
            self.assertEqual(event2["seq"], second["seq"])
            self.assertGreater(event2["seq"], event1["seq"])
            self.assertEqual(event1["type"], "error")
            self.assertEqual(event1["payload"]["code"], "x")
            self.assertEqual(event2["type"], "products_changed")
        finally:
            stream.close()

    def test_log_batching_and_control_event_order(self) -> None:
        session = self.new_session(log_batch_window=0.5)
        handle = self.start_server(session, sse_heartbeat=0.2)
        stream = handle.open_sse({"since": 0})
        try:
            session.emit_log("line-a", "out", job_id="job-x")
            session.emit_log("line-b", "warn", job_id="job-x")
            session.emit_log("line-c", "err", job_id="job-x")
            # 控制事件前 flush 日志批次：日志事件 seq 一定小于 job_done
            session.publish_control("job_done", {
                "job_id": "job-x", "kind": "compile", "rc": 0})
            event1 = stream.next_event(timeout=2.0)
            event2 = stream.next_event(timeout=2.0)
            self.assertIsNotNone(event1)
            self.assertIsNotNone(event2)
            self.assertEqual(event1["type"], "log")
            payload = event1["payload"]
            self.assertEqual(payload["job_id"], "job-x")
            self.assertEqual([line["text"] for line in payload["lines"]],
                             ["line-a", "line-b", "line-c"])
            self.assertEqual(event2["type"], "job_done")
            self.assertGreater(event2["seq"], event1["seq"])
        finally:
            stream.close()

    def test_since_replay_and_live_continuation(self) -> None:
        session = self.new_session()
        handle = self.start_server(session)
        events = [session.publish_event("error", {
            "source": "test", "code": str(index), "message": "m",
            "detail": None}) for index in range(3)]
        self.assertEqual([item["seq"] for item in events], [1, 2, 3])
        stream = handle.open_sse({"since": 1})
        try:
            first = stream.next_event(timeout=2.0)
            second = stream.next_event(timeout=2.0)
            self.assertEqual([first["seq"], second["seq"]], [2, 3])
            self.assertIsNone(stream.next_event(timeout=0.2))
        finally:
            stream.close()
        # since 等于最新：只推实时，不补发历史
        stream2 = handle.open_sse({"since": 3})
        try:
            self.assertIsNone(stream2.next_event(timeout=0.2))
            fresh = session.publish_event("products_changed", {
                "reason": "live", "message": "", "product": None})
            live = stream2.next_event(timeout=2.0)
            self.assertEqual(live["seq"], fresh["seq"])
            self.assertEqual(live["payload"]["reason"], "live")
        finally:
            stream2.close()

    def test_since_expired_and_invalid_triggers_reload(self) -> None:
        session = self.new_session(event_buffer_size=5)
        handle = self.start_server(session)
        for index in range(8):
            session.publish_event("error", {
                "source": "test", "code": str(index + 1),
                "message": "m", "detail": None})
        self.assertEqual(session.bus.buffer_size, 5)
        self.assertEqual(session.bus.latest_seq, 8)
        stream = handle.open_sse({"since": 0})
        try:
            received = []
            for _ in range(6):
                event = stream.next_event(timeout=2.0)
                self.assertIsNotNone(event)
                received.append(event)
            self.assertEqual([item["seq"] for item in received[:5]],
                             [4, 5, 6, 7, 8])
            reload_event = received[5]
            self.assertEqual(reload_event["seq"], 0)
            self.assertEqual(reload_event["type"], "reload")
            self.assertEqual(reload_event["payload"]["reason"], "since_expired")
            self.assertEqual(reload_event["payload"]["latest_seq"], 8)
        finally:
            stream.close()
        # 非法 since 同样补发缓冲全部 + reload
        stream2 = handle.open_sse({"since": "not-a-number"})
        try:
            received2 = []
            for _ in range(6):
                event = stream2.next_event(timeout=2.0)
                self.assertIsNotNone(event)
                received2.append(event)
            self.assertEqual(received2[-1]["type"], "reload")
            self.assertEqual(received2[-1]["payload"]["reason"], "since_expired")
            self.assertEqual([item["seq"] for item in received2[:5]],
                             [4, 5, 6, 7, 8])
        finally:
            stream2.close()

    def test_utf8_gbk_log_decode_and_disconnect_cleanup(self) -> None:
        # Windows 输出解码：UTF-8 优先，GBK 兜底
        self.assertEqual(runner.decode_line("中文输出".encode("gbk")), "中文输出")
        self.assertEqual(runner.decode_line("中文输出".encode("utf-8")), "中文输出")
        self.assertEqual(runner.decode_line("crlf\r\n".encode("utf-8")), "crlf")
        session = self.new_session(sse_heartbeat=0.05)
        handle = self.start_server(session, sse_heartbeat=0.05)
        text = "C:\\路径 空格\\main.c:42:5: error: 错误信息"
        session.emit_log(text, "out")
        session.publish_control("job_done", {"job_id": "j", "kind": "compile",
                                             "rc": 1})
        # 原样字节流：UTF-8 中文不能被转义成 \uXXXX
        sock = socket.create_connection(("127.0.0.1", handle.port), timeout=3)
        try:
            request = (
                f"GET /api/events?since=0&token={handle.token} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{handle.port}\r\n\r\n"
            ).encode("utf-8")
            sock.sendall(request)
            sock.settimeout(2.0)
            buffer = b""
            while b"job_done" not in buffer:
                try:
                    chunk = sock.recv(4096)
                except (socket.timeout, TimeoutError):
                    break
                if not chunk:
                    break
                buffer += chunk
            self.assertIn("错误信息".encode("utf-8"), buffer)
            self.assertNotIn(b"\\u4e2d", buffer)
            self.assertIn(b'"diag"', buffer)
        finally:
            sock.close()
        # 断开连接后订阅数归零（无泄漏）
        self.assertTrue(wait_until(lambda: session.bus.subscriber_count == 0,
                                   timeout=3.0))
        stream = handle.open_sse()
        try:
            self.assertTrue(wait_until(lambda: session.bus.subscriber_count == 1,
                                       timeout=2.0))
        finally:
            stream.close()
        self.assertTrue(wait_until(lambda: session.bus.subscriber_count == 0,
                                   timeout=3.0))


if __name__ == "__main__":
    unittest.main()
