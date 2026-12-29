import json
import math
import threading
import time


_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_MAX_LINE = 1024 * 1024
_MAX_RESULT = 32768
_MAX_PAGES = 8
_MAX_EVENTS = 32


class _Fault(Exception):
    pass


def _require(valid):
    if not valid:
        raise _Fault("plugin_protocol")


def _object(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _number(token):
    value = float(token)
    _require(math.isfinite(value))
    return value


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _text(result):
    failed = result.get("isError", False)
    _require(type(failed) is bool)
    if failed:
        raise _Fault("plugin_tool_error")

    content = result.get("content", [])
    _require(isinstance(content, list))
    parts = []
    for block in content:
        _require(isinstance(block, dict))
        kind = block.get("type")
        if kind == "text":
            _require(isinstance(block.get("text"), str))
            parts.append(block["text"])
        else:
            _require(kind in ("image", "audio", "resource", "resource_link"))

    if "structuredContent" in result:
        _require(isinstance(result["structuredContent"], dict))
    if parts:
        text = "\n".join(parts)
    elif "structuredContent" in result:
        text = _json(result["structuredContent"])
    else:
        raise _Fault("plugin_no_text")
    if len(text.encode("utf-8")) > _MAX_RESULT:
        raise _Fault("plugin_result_too_large")
    return text


class _Client:
    def __init__(self, proc, check):
        self.proc = proc
        self.check = check
        self.request_id = 0
        self.events = 0

    def send(self, **fields):
        data = (_json({"jsonrpc": "2.0", **fields}) + "\n").encode("utf-8")
        if len(data) > _MAX_LINE:
            raise _Fault("plugin_line_too_long")
        pending = memoryview(data)
        while pending:
            self.check()
            written = self.proc.stdin.write(pending)
            if not written or not 0 < written <= len(pending):
                raise _Fault("plugin_io")
            pending = pending[written:]
        self.check()
        self.proc.stdin.flush()

    def read(self):
        self.check()
        line = self.proc.stdout.readline(_MAX_LINE + 1)
        self.check()
        if len(line) > _MAX_LINE:
            raise _Fault("plugin_line_too_long")
        _require(line.endswith(b"\n"))
        msg = json.loads(
            line.decode("utf-8"), object_pairs_hook=_object,
            parse_constant=_number, parse_float=_number,
        )
        _require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0")
        return msg

    def request(self, method, params):
        self.request_id += 1
        self.send(id=self.request_id, method=method, params=params)
        while True:
            msg = self.read()
            if "method" not in msg:
                _require(type(msg.get("id")) is int and msg["id"] == self.request_id)
                _require("params" not in msg)
                if "error" in msg:
                    raise _Fault("plugin_rpc_error")
                _require(isinstance(msg.get("result"), dict))
                return msg["result"]

            _require("result" not in msg and "error" not in msg)
            _require(isinstance(msg.get("params", {}), dict))
            self.events += 1
            if self.events > _MAX_EVENTS:
                raise _Fault("plugin_too_many_events")
            if "id" in msg:
                _require(msg["method"] == "ping" and type(msg["id"]) in (int, str))
                self.send(id=msg["id"], result={})
            else:
                method = msg["method"]
                _require(isinstance(method, str) and method.startswith("notifications/"))

    def find_tool(self, tool):
        params = {}
        cursors = set()
        for _ in range(_MAX_PAGES):
            page = self.request("tools/list", params)
            tools = page.get("tools")
            _require(isinstance(tools, list))
            found = None
            for item in tools:
                _require(isinstance(item, dict))
                name = item.get("name")
                _require(isinstance(name, str) and name.strip())
                _require(isinstance(item.get("inputSchema", {}), dict))
                if name == tool:
                    found = item
            if "nextCursor" in page:
                cursor = page["nextCursor"]
                _require(isinstance(cursor, str) and cursor and cursor not in cursors)
                cursors.add(cursor)
                params = {"cursor": cursor}
            if found:
                return found
            if "nextCursor" not in page:
                raise _Fault("plugin_tool_not_found")
        raise _Fault("plugin_page_limit")

    def call(self, tool, arguments, describe=False):
        init = self.request("initialize", {
            "protocolVersion": _VERSIONS[0],
            "capabilities": {},
            "clientInfo": {"name": "taskflow", "version": "1.0"},
        })
        if init.get("protocolVersion") not in _VERSIONS:
            raise _Fault("plugin_version")
        capabilities = init.get("capabilities", {})
        _require(isinstance(capabilities, dict))
        _require(isinstance(capabilities.get("tools", {}), dict))
        _require(isinstance(init.get("serverInfo", {}), dict))
        self.send(method="notifications/initialized")
        item = self.find_tool(tool)
        if describe:
            return item
        return _text(self.request("tools/call", {"name": tool, "arguments": arguments}))


def _invoke(proc, tool, arguments, cancel, timeout, describe=False):
    if not isinstance(tool, str) or not tool.strip() or not isinstance(arguments, dict):
        raise _Fault("plugin_arguments")
    if type(timeout) not in (int, float) or not math.isfinite(timeout):
        raise _Fault("plugin_timeout")
    deadline = time.monotonic() + timeout
    stopped = threading.Event()
    done = threading.Event()
    output = None
    error = "plugin_io"

    def check():
        if stopped.is_set() or cancel.is_set():
            raise _Fault("plugin_cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Fault("plugin_timeout")
        return remaining

    def worker():
        nonlocal output, error
        try:
            output = _Client(proc, check).call(tool, arguments, describe)
        except _Fault as exc:
            error = exc.args[0]
        except (ValueError, TypeError, RecursionError):
            error = "plugin_protocol"
        except Exception:
            error = "plugin_io"
        finally:
            done.set()

    check()
    threading.Thread(target=worker, daemon=True).start()
    try:
        while not done.wait(min(check(), 0.02)):
            pass
        check()
        if output is None:
            raise _Fault(error)
        return output
    finally:
        # The parent owns the pipes and will unblock any outstanding I/O.
        stopped.set()


def invoke(proc, tool: str, arguments: dict, cancel, timeout: float, *, describe=False):
    try:
        return _invoke(proc, tool, arguments, cancel, timeout, describe)
    except _Fault as exc:
        code = exc.args[0]
    except Exception:
        code = "plugin_io"
    raise ValueError(code)
