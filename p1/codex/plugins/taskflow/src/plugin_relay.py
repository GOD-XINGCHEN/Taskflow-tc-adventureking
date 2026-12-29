"""A process-local tool registry with an authenticated loopback stdio bridge."""

import hashlib
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress

_HOST = "127.0.0.1"
_PORT = "TASKFLOW_RELAY_PORT"
_KEY = "TASKFLOW_RELAY_KEY"
_LIMIT = 1 << 20
_CONNECTIONS = 8
_REQUEST_TIMEOUT = 3
_RESPONSE_TIMEOUT = 100  # Local calls get 15s, manager-mediated requests up to 90s.
_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def _encode(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(data) > _LIMIT:
        raise ValueError
    raw = data.encode("utf-8")
    if len(raw) > _LIMIT:
        raise ValueError
    return raw


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError
        obj[key] = value
    return obj


def _decode(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    # Reject non-finite numbers (including exponent overflow) and lone surrogates.
    _encode(obj)
    return obj


def _read(sock, size, deadline):
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock.settimeout(remaining)
        part = sock.recv(size - len(data))
        if not part:
            raise ConnectionError
        data.extend(part)
    return bytes(data)


def _authenticate(sock, key, deadline, *, server):
    # Both endpoints prove possession before either discloses any JSON.
    local = secrets.token_bytes(32)
    sock.sendall(local)
    remote = _read(sock, 32, deadline)
    ours, theirs = (b"S", b"C") if server else (b"C", b"S")
    sock.sendall(hmac.digest(key, ours + local + remote, hashlib.sha256))
    expected = hmac.digest(key, theirs + remote + local, hashlib.sha256)
    if not hmac.compare_digest(_read(sock, 32, deadline), expected):
        raise ConnectionError


def _receive(sock, deadline):
    size = int.from_bytes(_read(sock, 4, deadline), "big")
    if not 0 < size <= _LIMIT:
        raise ValueError
    return _decode(_read(sock, size, deadline))


def _send(sock, obj):
    raw = _encode(obj)
    sock.sendall(len(raw).to_bytes(4, "big") + raw)


def _error(code, message):
    return {"error": {"code": code, "message": message}}


def _dispatch(request, tools, names, call):
    if not isinstance(request, dict):
        return _error(-32600, "Invalid Request")
    method = request.get("method")
    params = request.get("params", {})
    if not isinstance(params, dict):
        return _error(-32602, "Invalid params")
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"result": {
            "protocolVersion": version if version in _VERSIONS else _VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "plugin-relay", "version": "1.0.0"},
        }}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": tools}}
    if method != "tools/call":
        return _error(-32601, "Method not found")

    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(name, str) or name not in names or not isinstance(arguments, dict):
        return _error(-32602, "Invalid params")
    try:
        text = call(name, arguments)
        if not isinstance(text, str) or len(text) > _LIMIT:
            raise ValueError
    except Exception:
        return {"result": {"isError": True, "content": [
            {"type": "text", "text": "Tool execution failed"}
        ]}}
    return {"result": {"content": [{"type": "text", "text": text}], "isError": False}}


def _close(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)
    with suppress(OSError):
        sock.close()


@contextmanager
def relay(
    tools: list[dict], call: Callable[[str, dict], str]
) -> Iterator[dict[str, str]]:
    """Yield environment overrides for an isolated plugin_relay.py subprocess."""
    if not isinstance(tools, list) or not callable(call):
        raise TypeError("Expected a tool list and a callable")
    catalog = []
    names = set()
    for tool in tools:
        if not isinstance(tool, dict):
            raise ValueError("Invalid tool")
        name = tool.get("name")
        description = tool.get("description")
        schema = tool.get("inputSchema")
        if (not isinstance(name, str) or not name or name in names
                or not isinstance(description, str) or not isinstance(schema, dict)
                or schema.get("type", "object") != "object"):
            raise ValueError("Invalid tool")
        names.add(name)
        catalog.append({"name": name, "description": description, "inputSchema": schema})
    # Detach nested schemas from the caller before exposing the listener.
    catalog = json.loads(_encode(catalog), object_pairs_hook=_unique_object)
    key = secrets.token_bytes(32)
    active = set()
    lock = threading.Lock()
    stopped = threading.Event()

    def serve(conn):
        try:
            conn.settimeout(_REQUEST_TIMEOUT)
            deadline = time.monotonic() + _REQUEST_TIMEOUT
            _authenticate(conn, key, deadline, server=True)
            request = _receive(conn, deadline)
            if not stopped.is_set():
                reply = _dispatch(request, catalog, names, call)
                conn.settimeout(_REQUEST_TIMEOUT)
                _send(conn, reply)
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            _close(conn)
            with lock:
                active.discard(conn)

    def accept():
        while not stopped.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with lock:
                if stopped.is_set() or len(active) >= _CONNECTIONS:
                    _close(conn)
                    continue
                active.add(conn)
            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((_HOST, 0))
        listener.listen(_CONNECTIONS)
        listener.settimeout(0.1)
        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        try:
            env = {_PORT: str(listener.getsockname()[1]), _KEY: key.hex()}
            # A standalone Windows process may need SystemRoot to load Winsock.
            if os.name == "nt" and "SystemRoot" in os.environ:
                env["SystemRoot"] = os.environ["SystemRoot"]
            yield env
        finally:
            stopped.set()
            _close(listener)
            with lock:
                connections = tuple(active)
            for conn in connections:
                _close(conn)
            thread.join(timeout=0.2)


def _forward(port, key, method, params):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(_REQUEST_TIMEOUT)
        sock.connect((_HOST, port))
        deadline = time.monotonic() + _REQUEST_TIMEOUT
        _authenticate(sock, key, deadline, server=False)
        _send(sock, {"method": method, "params": params})
        return _receive(sock, time.monotonic() + _RESPONSE_TIMEOUT)


def _response(identifier, payload):
    try:
        return _encode({"jsonrpc": "2.0", "id": identifier, **payload})
    except (ValueError, RecursionError):
        if isinstance(identifier, str) and len(_encode(identifier)) > _LIMIT - 128:
            identifier = None
        return _encode({"jsonrpc": "2.0", "id": identifier, **_error(-32603, "Internal error")})


def _handle(raw, port, key):
    try:
        request = _decode(raw)
    except (ValueError, RecursionError):
        return _response(None, _error(-32700, "Parse error"))
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)):
        return _response(None, _error(-32600, "Invalid Request"))
    if "id" not in request:
        return None  # Notifications never execute a tool or produce stdout.
    identifier = request["id"]
    if type(identifier) not in (int, str):
        return _response(None, _error(-32600, "Invalid Request"))
    try:
        payload = _forward(port, key, request["method"], request.get("params", {}))
    except (OSError, ValueError, RecursionError):
        payload = _error(-32603, "Internal error")
    return _response(identifier, payload)


def main():
    try:
        port = int(os.environ[_PORT])
        key = bytes.fromhex(os.environ[_KEY])
        if not 1 <= port <= 65535 or len(key) != 32:
            return 1
    except (KeyError, ValueError):
        return 1

    source, sink = sys.stdin.buffer, sys.stdout.buffer
    write_lock = threading.Lock()
    pending = None

    def emit(reply):
        if reply is not None:
            with write_lock:
                sink.write(reply + b"\n")
                sink.flush()

    def respond(line):
        with suppress(OSError):
            emit(_handle(line,port,key))

    try:
        while raw := source.readline(_LIMIT + 1):
            if len(raw) > _LIMIT:
                while raw and not raw.endswith(b"\n"):
                    raw = source.readline(_LIMIT + 1)
                emit(_response(None, _error(-32700, "Parse error")))
                continue
            try:
                msg = _decode(raw)
            except (ValueError,RecursionError):
                msg = None
            if isinstance(msg,dict) and msg.get('method')=='tools/call' and 'id' in msg:
                if pending and pending.is_alive():
                    emit(_response(msg['id'],_error(-32000,"Tool busy")))
                    continue
                pending = threading.Thread(target=respond,args=(raw,),daemon=True)
                pending.start()
                pending.join(.1)
            else:
                respond(raw)
        if pending:
            pending.join(_RESPONSE_TIMEOUT)
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
