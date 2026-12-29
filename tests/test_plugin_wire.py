import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


_here = Path(__file__).resolve()
if _here.parent.name == "tests":
    _src = _here.parents[1] / "p1/codex/plugins/taskflow/src"
    if _src.is_dir():
        sys.path.insert(0, str(_src))

from plugin_wire import invoke


def _reply(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _init(version="2025-06-18"):
    return _reply(1, {
        "protocolVersion": version,
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "sample", "version": "1"},
    })


def _line(message):
    return json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"


def _proc(*messages):
    wire = b"".join(m if isinstance(m, bytes) else _line(m) for m in messages)
    return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(wire))


def _sent(proc):
    return [json.loads(line) for line in proc.stdin.getvalue().splitlines()]


def _content(text):
    return {"content": [{"type": "text", "text": text}]}


_TOOLS = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
_NOTICE = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "log"}}


def _call(result):
    return _proc(_init(), _reply(2, _TOOLS), _reply(3, result))


class PluginWireTests(unittest.TestCase):
    def run_tool(self, proc):
        return invoke(proc, "echo", {}, threading.Event(), 2.0)

    def reject(self, proc, code=r"plugin_[a-z_]+"):
        with self.assertRaisesRegex(ValueError, "^" + code + "$") as caught:
            self.run_tool(proc)
        self.assertIsNone(caught.exception.__context__)

    def test_handshake_ping_paging_and_text_priority(self):
        ping = {"jsonrpc": "2.0", "method": "ping", "id": "server-7"}
        proc = _proc(
            _NOTICE, _init(), ping,
            _reply(2, {"tools": [], "nextCursor": "page/2"}),
            _NOTICE, _reply(3, _TOOLS),
            _reply(4, {
                "content": [{"type": "text", "text": " first "}, {"type": "text", "text": "尾"}],
                "structuredContent": {"ignored": True},
            }),
        )
        args = {"input": "第一行\nsecond"}
        self.assertEqual(invoke(proc, "echo", args, threading.Event(), 2.0), " first \n尾")
        init, notice, first, pong, second, call = _sent(proc)
        self.assertTrue(all(m["jsonrpc"] == "2.0" for m in _sent(proc)))
        self.assertEqual((init["id"], init["method"]), (1, "initialize"))
        self.assertIn("protocolVersion", init["params"])
        self.assertIn("clientInfo", init["params"])
        self.assertEqual(init["params"]["capabilities"], {})
        self.assertEqual(notice["method"], "notifications/initialized")
        self.assertNotIn("id", notice)
        self.assertEqual((first["id"], first["method"], first["params"]), (2, "tools/list", {}))
        self.assertEqual(pong, _reply("server-7", {}))
        self.assertEqual((second["id"], second["method"]), (3, "tools/list"))
        self.assertEqual(second["params"], {"cursor": "page/2"})
        self.assertEqual((call["id"], call["method"]), (4, "tools/call"))
        self.assertEqual(call["params"], {"name": "echo", "arguments": args})
        self.assertFalse(proc.stdout.closed)

    def test_versions_and_structured_only(self):
        data = {"key": ["中文", 2, None]}
        for version in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
            with self.subTest(version=version):
                proc = _proc(_init(version), _reply(2, _TOOLS), _reply(3, {"structuredContent": data}))
                self.assertEqual(json.loads(self.run_tool(proc)), data)
        self.reject(_proc(_init("unknown")), "plugin_version")

    def test_missing_tool_and_bad_pages_never_call(self):
        pages = [
            [{"tools": [{"name": "echo_more"}]}],
            [{"tools": [{"name": "echo"}, None]}],
            [{"tools": [{"name": "echo", "inputSchema": []}]}],
            [{"tools": {}}],
            [{"tools": [], "nextCursor": 5}],
            [{"tools": [], "nextCursor": "again"}] * 2,
            [{"tools": [], "nextCursor": str(i)} for i in range(9)],
        ]
        for sequence in pages:
            with self.subTest(sequence=sequence):
                proc = _proc(_init(), *(_reply(i, page) for i, page in enumerate(sequence, 2)))
                self.reject(proc)
                self.assertNotIn("tools/call", [m["method"] for m in _sent(proc)])
                self.assertLessEqual(len(_sent(proc)), 10)

    def test_reject_malformed_messages_and_bad_ids(self):
        for bad in (
            b"", b"\xff\n", b"{\n", b"[]\n", _line(_init()).rstrip(),
            b'{"jsonrpc":"2.0","id":0,"id":1,"result":{"protocolVersion":"2025-06-18"}}\n',
            dict(_init(), jsonrpc="1.0"), dict(_init(), id=True), dict(_init(), id="1"),
            dict(_init(), id=1.0), dict(_init(), id=2), dict(_init(), error=None),
            dict(_init(), method="notifications/message"),
            dict(_NOTICE, id=42), dict(_NOTICE, params=[]), _reply(1, []),
        ):
            with self.subTest(bad=bad):
                self.reject(_proc(bad))
        self.reject(_proc(_init(), _reply(2, _TOOLS), _reply(2, _content("wrong"))))
        self.reject(_proc(*([_NOTICE] * 33), _init()), "plugin_too_many_events")

    def test_errors_are_sanitized(self):
        secret = "/private/external/message"
        err = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32603, "message": secret}}
        self.reject(_proc(err), "plugin_rpc_error")
        self.reject(_call(dict(_content(secret), isError=True)), "plugin_tool_error")

        class BrokenPipe:
            def write(self, data):
                raise OSError(secret)

        proc = _proc()
        proc.stdin = BrokenPipe()
        self.reject(proc, "plugin_io")

    def test_reject_bad_call_results(self):
        for result in (
            {}, {"content": "text"}, _content(5), {"content": [None]},
            {"structuredContent": []}, {"structuredContent": {"bad": float("nan")}},
            dict(_content("ok"), isError="false"), {"content": [{"type": "unknown"}]},
        ):
            with self.subTest(result=result):
                self.reject(_call(result))

    def test_byte_limits(self):
        line = _line(_init())
        padded = b" " * (1024 * 1024 - len(line)) + line
        proc = _proc(padded, _reply(2, _TOOLS), _reply(3, _content("ok")))
        self.assertEqual(self.run_tool(proc), "ok")
        self.reject(_proc(b" " + padded), "plugin_line_too_long")
        exact = "界" * 10922 + "xy"
        self.assertEqual(self.run_tool(_call(_content(exact))), exact)
        self.reject(_call(_content(exact + "z")), "plugin_result_too_large")
        self.reject(_call({"structuredContent": {"k": exact}}), "plugin_result_too_large")

    def test_pre_cancel_and_expired_timeout_do_no_io(self):
        cancel = threading.Event()
        proc = _proc()
        for timeout in (0, -1, float("inf"), float("nan")):
            with self.assertRaisesRegex(ValueError, "^plugin_timeout$"):
                invoke(proc, "echo", {}, cancel, timeout)
        cancel.set()
        with self.assertRaisesRegex(ValueError, "^plugin_cancelled$"):
            invoke(proc, "echo", {}, cancel, 1.0)
        self.assertEqual(_sent(proc), [])

    def test_deadline_is_shared_across_requests(self):
        now = 0.0

        class TimedResponses(io.BytesIO):
            def readline(self, size):
                nonlocal now
                now += 0.6
                return super().readline(size)

        proc = _call(_content("late"))
        proc.stdout = TimedResponses(proc.stdout.getvalue())
        with patch("plugin_wire.time", SimpleNamespace(monotonic=lambda: now)):
            with self.assertRaisesRegex(ValueError, "^plugin_timeout$"):
                invoke(proc, "echo", {}, threading.Event(), 1.0)
        self.assertEqual([m["method"] for m in _sent(proc)], [
            "initialize", "notifications/initialized", "tools/list",
        ])

    def test_cancellation_and_timeout_interrupt_blocked_io(self):
        for mode in ("read", "write"):
            with self.subTest(mode=mode):
                release = threading.Event()
                cancel = threading.Event()

                class Blocked(io.BytesIO):
                    def readline(self, size):
                        self.worker = threading.current_thread()
                        cancel.set()
                        release.wait(3)
                        return _line(_init())

                    def write(self, data):
                        self.worker = threading.current_thread()
                        release.wait(3)
                        return super().write(data)

                proc = _proc()
                stream = Blocked()
                if mode == "read":
                    proc.stdout = stream
                    timeout, code = 2.0, "plugin_cancelled"
                else:
                    proc.stdin = stream
                    timeout, code = 0.1, "plugin_timeout"
                start = time.monotonic()
                try:
                    with self.assertRaisesRegex(ValueError, "^" + code + "$"):
                        invoke(proc, "echo", {}, cancel, timeout)
                    self.assertLess(time.monotonic() - start, 1.0)
                    self.assertTrue(stream.worker.daemon)
                finally:
                    release.set()
                    stream.worker.join(1)
                self.assertFalse(stream.worker.is_alive())
                self.assertEqual(len(_sent(proc)), 1)


if __name__ == "__main__":
    unittest.main()
