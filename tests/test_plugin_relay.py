import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SRC = _HERE.parent / "p1/codex/plugins/taskflow/src"
sys.path.insert(0, str(_SRC if _HERE.name == "tests" and _SRC.is_dir() else _HERE))

import plugin_relay


def _tools(name):
    return [{"name": name, "description": "测试工具", "inputSchema": {"type": "object"}}]


def _request(identifier, method, **params):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.work = self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd()))

    def run_worker(self, env, *messages):
        data = b"".join(
            (msg if isinstance(msg, bytes) else json.dumps(msg, ensure_ascii=False).encode())
            + b"\n" for msg in messages
        )
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(plugin_relay.__file__).resolve())],
            env=env, cwd=self.work, input=data, capture_output=True, timeout=10,
        )
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.returncode, 0)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def test_stdio_and_isolation(self):
        calls = []

        def callback(label):
            def record(name, arguments):
                calls.append((label, name, arguments))
                return label + "\n完成"
            return record

        tools = _tools("alpha")
        with (plugin_relay.relay(tools, callback("A")) as a,
              plugin_relay.relay(_tools("beta"), callback("B")) as b):
            self.assertTrue(all(isinstance(v, str) for v in (*a.keys(), *a.values())))
            self.assertNotEqual(a[plugin_relay._PORT], b[plugin_relay._PORT])
            self.assertNotEqual(a[plugin_relay._KEY], b[plugin_relay._KEY])
            self.assertEqual(len(bytes.fromhex(a[plugin_relay._KEY])), 32)
            tools[0]["inputSchema"]["type"] = "array"
            args = {"text": "你好", "items": [1, None, True]}
            replies = self.run_worker(
                a,
                _request(0, "initialize", protocolVersion="2025-06-18",
                         clientInfo={"name": "test", "version": "1"}, capabilities={}),
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                _request("ping", "ping"),
                _request(2, "tools/list"),
                _request(3, "tools/call", name="alpha", arguments=args),
                _request(4, "tools/call", name="beta"),
            )
            self.assertEqual([r["id"] for r in replies], [0, "ping", 2, 3, 4])
            self.assertTrue(all(r["jsonrpc"] == "2.0" for r in replies))
            self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
            self.assertIn("tools", replies[0]["result"]["capabilities"])
            self.assertEqual(replies[1]["result"], {})
            self.assertEqual(replies[2]["result"]["tools"], _tools("alpha"))
            self.assertEqual(replies[3]["result"]["content"], [
                {"type": "text", "text": "A\n完成"}
            ])
            self.assertEqual(replies[4]["error"]["code"], -32602)

            listed, rejected, success = self.run_worker(
                b, _request(1, "tools/list"), _request(2, "tools/call", name="alpha"),
                _request(3, "tools/call", name="beta"),
            )
            self.assertEqual(listed["result"]["tools"], _tools("beta"))
            self.assertEqual(rejected["error"]["code"], -32602)
            self.assertEqual(success["result"]["content"][0]["text"], "B\n完成")

            mixed = {**a, plugin_relay._KEY: b[plugin_relay._KEY]}
            denied = self.run_worker(mixed, _request(1, "tools/list"),
                                     _request(2, "tools/call", name="alpha"))
            self.assertEqual([r["error"]["code"] for r in denied], [-32603, -32603])
        self.assertEqual(calls, [("A", "alpha", args), ("B", "beta", {})])

    def test_validation_bounds_and_safe_errors(self):
        calls = []

        def fail(name, arguments):
            calls.append(arguments)
            if arguments:
                return "x" * (plugin_relay._LIMIT + 1)
            raise RuntimeError("private diagnostic")

        with plugin_relay.relay(_tools("demo"), fail) as env:
            replies = self.run_worker(
                env,
                b"{", b"x" * (plugin_relay._LIMIT + 10),
                b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":NaN}}',
                b'{"jsonrpc":"2.0","id":1,"id":2,"method":"ping"}',
                b"[]",
                {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "demo"}},
                _request(1, "unknown"),
                _request(2, "tools/call", name="undeclared"),
                _request(3, "tools/call", name="demo", arguments=[]),
                _request(4, "tools/call", name="demo", arguments=None),
                _request(5, "tools/call", name=["demo"]),
                _request(6, "tools/call", name="demo"),
                _request(7, "tools/call", name="demo", arguments={"big": True}),
                _request(8, "ping"),
            )
            self.assertEqual([r["error"]["code"] for r in replies[:-3]],
                             [-32700] * 4 + [-32600, -32601] + [-32602] * 4)
            self.assertTrue(replies[-3]["result"]["isError"])
            self.assertTrue(replies[-2]["result"]["isError"])
            self.assertEqual(replies[-1], {"jsonrpc": "2.0", "id": 8, "result": {}})
            self.assertNotIn("private diagnostic", str(replies))
            self.assertNotIn(env[plugin_relay._KEY], str(replies))
            self.assertEqual(calls, [{}, {"big": True}])

    def test_connection_limit(self):
        with plugin_relay.relay([], lambda *_: "") as env, ExitStack() as stack:
            address = ("127.0.0.1", int(env[plugin_relay._PORT]))

            def connect():
                sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                sock.settimeout(1)
                sock.connect(address)
                return sock

            for _ in range(plugin_relay._CONNECTIONS):
                self.assertTrue(connect().recv(32))
            extra = connect()
            try:
                self.assertEqual(extra.recv(1), b"")
            except ConnectionResetError:
                pass

    def test_exit_closes_listener_during_callback(self):
        started = threading.Event()
        release = threading.Event()

        def wait_for_release(name, arguments):
            started.set()
            release.wait(5)
            return "done"

        with ExitStack() as cleanup:
            with plugin_relay.relay(_tools("wait"), wait_for_release) as env:
                port = int(env[plugin_relay._PORT])
                key = bytes.fromhex(env[plugin_relay._KEY])
                sock = cleanup.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
                sock.settimeout(2)
                sock.connect(("127.0.0.1", port))
                plugin_relay._authenticate(sock, key, time.monotonic() + 2, server=False)
                plugin_relay._send(sock, {"method": "tools/call", "params": {"name": "wait"}})
                cleanup.callback(release.set)
                self.assertTrue(started.wait(2))
                before = time.monotonic()
            self.assertLess(time.monotonic() - before, 1)
            try:
                self.assertEqual(sock.recv(1), b"")
            except ConnectionResetError:
                pass
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fresh:
                fresh.settimeout(0.5)
                with self.assertRaises(OSError):
                    fresh.connect(("127.0.0.1", port))


if __name__ == "__main__":
    unittest.main()
