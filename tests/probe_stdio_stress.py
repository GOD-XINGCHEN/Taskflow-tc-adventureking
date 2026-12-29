"""Stress live TaskFlow stdio sessions sharing one disposable project and ledger.

    python tests/probe_stdio_stress.py --clients 4 --warmup 10 --rounds 500

Each measured round reads history, status and panel history in every session.
Snapshots before, during and after the workload use bytes for resident memory.
"""

import argparse
import asyncio
from contextlib import closing, suppress
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time


SRC = Path(__file__).resolve().parents[1] / "p1/codex/plugins/taskflow/src"
PROTOCOL = "2025-06-18"


if sys.platform == "win32":
    import ctypes as ct
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    class ProcessMemoryCounters(ct.Structure):
        _fields_ = [
            ("cb", DWORD),
            ("PageFaultCount", DWORD),
            ("PeakWorkingSetSize", ct.c_size_t),
            ("WorkingSetSize", ct.c_size_t),
            ("QuotaPeakPagedPoolUsage", ct.c_size_t),
            ("QuotaPagedPoolUsage", ct.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ct.c_size_t),
            ("QuotaNonPagedPoolUsage", ct.c_size_t),
            ("PagefileUsage", ct.c_size_t),
            ("PeakPagefileUsage", ct.c_size_t),
        ]

    kernel = ct.WinDLL("kernel32", use_last_error=True)

    def winapi(name, result, *args):
        fn = getattr(kernel, name)
        fn.restype = result
        fn.argtypes = args
        return fn

    open_process = winapi("OpenProcess", HANDLE, DWORD, BOOL, DWORD)
    close_handle = winapi("CloseHandle", BOOL, HANDLE)
    get_handles = winapi("GetProcessHandleCount", BOOL, HANDLE, ct.POINTER(DWORD))
    get_memory = winapi("K32GetProcessMemoryInfo", BOOL, HANDLE,
                        ct.POINTER(ProcessMemoryCounters), DWORD)

    def sample(pid):
        # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
        handle = open_process(0x0400 | 0x0010, False, pid)
        if not handle:
            raise ct.WinError(ct.get_last_error())
        try:
            count = DWORD()
            memory = ProcessMemoryCounters()
            memory.cb = ct.sizeof(memory)
            if not get_handles(handle, ct.byref(count)):
                raise ct.WinError(ct.get_last_error())
            if not get_memory(handle, ct.byref(memory), memory.cb):
                raise ct.WinError(ct.get_last_error())
            return {"handles": count.value, "rss_bytes": memory.WorkingSetSize}
        finally:
            close_handle(handle)

else:
    def sample(pid):
        proc = Path("/proc") / str(pid)
        pages = int((proc / "statm").read_text(encoding="ascii").split()[1])
        return {"fds": len(os.listdir(proc / "fd")),
                "rss_bytes": pages * os.sysconf("SC_PAGE_SIZE")}


def child_environment(home):
    # Allow only OS essentials. Never inherit worker settings, tokens or store paths.
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                "XDG_DATA_HOME", "CODEX_HOME", "DSH_HOME", "TMPDIR", "TMP", "TEMP"):
        env[key] = str(home)
    env.update(TF_ENABLE_CODEX_WORKER="0", TF_ENABLE_AGENT_WORKER="0")
    return env


class Client:
    """One persistent server and at most one outstanding request on its pipes."""

    def __init__(self, index, root, timeout):
        self.host = "codex" if index % 2 == 0 else "dsh"
        self.thread = f"stress-{index}"
        self.session = f"{self.host}/{self.thread}"
        self.root = str(root)
        self.timeout = timeout
        self.proc = None
        self.requests = 0

    def check(self, ok, message):
        if not ok:
            raise RuntimeError(f"{self.session} request {self.requests}: {message}")

    async def rpc(self, method, **params):
        message = dict(jsonrpc="2.0", method=method, params=params)
        if not method.startswith("notifications/"):
            self.requests += 1
            message["id"] = f"{self.session}/{self.requests}"
        try:
            async with asyncio.timeout(self.timeout):
                self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
                await self.proc.stdin.drain()
                if "id" not in message:
                    return
                line = await self.proc.stdout.readline()
        except TimeoutError as exc:
            operation = params.get("name", method)
            raise TimeoutError(f"{self.session} {operation} exceeded {self.timeout}s") from exc

        self.check(line.endswith(b"\n"), "unexpected EOF")
        reply = json.loads(line)
        self.check(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0"
                   and reply.get("id") == message["id"], "invalid JSON-RPC envelope or id")
        self.check("error" not in reply, f"JSON-RPC error {reply.get('error')}")
        self.check(isinstance(reply.get("result"), dict), "invalid JSON-RPC result")
        return reply["result"]

    async def tool(self, name, *, expect_denial=False, **arguments):
        params = dict(name="taskflow_" + name, arguments=arguments)
        if self.host == "codex":
            params["_meta"] = {"threadId": self.thread}
        result = await self.rpc("tools/call", **params)
        content = result.get("content")
        self.check(isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
                   and content[0].get("type") == "text"
                   and isinstance(content[0].get("text"), str), f"invalid {name} content")
        text = content[0]["text"]
        if expect_denial:
            self.check(result.get("isError") is True and text.strip(), "foreign run accessible")
            return
        self.check(result.get("isError", False) is False, f"{name} failed: {text[:200]}")
        return json.loads(text)

    async def start(self, store, env):
        flags = (["--codex"] if self.host == "codex" else
                 ["--session", self.session, "--root", self.root])
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-S", "-X", "utf8", str(SRC / "server.py"),
            "--store", str(store), *flags, cwd=self.root, env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=2**20,
        )
        info = await self.rpc("initialize", protocolVersion=PROTOCOL, capabilities={},
                              clientInfo={"name": "stdio-stress", "version": "1"})
        self.check(info.get("protocolVersion") == PROTOCOL
                   and info["serverInfo"]["name"] == "taskflow-rewrite", "unexpected server")
        await self.rpc("notifications/initialized")
        if self.host == "codex":
            bound = await self.tool("bind_workspace", root=self.root)
            self.check(bound == {"root": self.root, "scope": "thread"}, "wrong binding")
        self.check(await self.tool("history") == [], "new session has history")

        # Keep a single manager-only proposal pending, including under Codex auto-review.
        plan = dict(nodes=[dict(id="x", seconds=1, who="manager", action=3)])
        run = await self.tool("pm_propose", plan=plan, confirm=True)
        self.check(run.get("phase") == "approval" and isinstance(run.get("id"), str)
                   and run["id"] and type(run.get("v")) is int, "invalid pending proposal")
        self.ref = {"id": run["id"], "v": run["v"]}

    def check_history(self, rows):
        self.check(isinstance(rows, list) and len(rows) == 1
                   and rows[0]["id"] == self.ref["id"], "missing or foreign history")

    async def repeat(self, rounds):
        for _ in range(rounds):
            self.check_history(await self.tool("history"))
            run = await self.tool("status", **self.ref)
            self.check(run["id"] == self.ref["id"] and run["v"] == self.ref["v"]
                       and run["phase"] == "approval", "unexpected run or state change")
            panel = await self.tool("panel", op="history", includeWorkspace=True)
            self.check(panel["root"] == self.root, "wrong panel workspace")
            self.check_history(panel["entries"])

    def snapshot(self):
        self.check(self.proc.returncode is None, "server exited before sampling")
        return sample(self.proc.pid)

    async def close(self):
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
            code = await asyncio.wait_for(self.proc.wait(), 5)
            self.check(code == 0, f"server exited with {code}")
        except TimeoutError as exc:
            raise TimeoutError(f"{self.session} failed to exit after EOF") from exc
        finally:
            if self.proc.returncode is None:
                with suppress(ProcessLookupError):
                    self.proc.kill()
                await asyncio.wait_for(self.proc.wait(), 5)


async def together(calls):
    # A failed client cancels the other pending reads before shutdown starts.
    async with asyncio.TaskGroup() as group:
        for call in calls:
            group.create_task(call)


async def exercise(clients, store, env, args):
    await together(c.start(store, env) for c in clients)
    expected = {c.ref["id"] for c in clients}
    if len(expected) != len(clients):
        raise RuntimeError("duplicate run ids")

    # Separate ledgers could also pass the negative status checks.
    uri = (store / "ledger.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        owners = dict(db.execute("SELECT id, owner FROM runs"))
    if set(owners) != expected or len(set(owners.values())) != len(clients):
        raise RuntimeError("expected one run per session in the shared ledger")
    await together(c.tool("status", expect_denial=True, **clients[i - 1].ref)
                   for i, c in enumerate(clients))

    await together(c.repeat(args.warmup) for c in clients)
    warm = [c.snapshot() for c in clients]
    initial = sum(c.requests for c in clients)
    start = time.monotonic()
    samples = []
    completed = 0
    intervals = min(args.rounds, args.intervals)
    for i in range(1, intervals+1):
        boundary = args.rounds * i // intervals
        await together(c.repeat(boundary-completed) for c in clients)
        samples.append([c.snapshot() for c in clients])
        completed = boundary
    elapsed = time.monotonic() - start
    processes = []
    for j, (c, before) in enumerate(zip(clients, warm)):
        after = samples[-1][j]
        delta = {k: after[k] - before[k] for k in before}
        processes.append(dict(host=c.host, pid=c.proc.pid, session=c.session,
                              warm=before, end=after, delta=delta,
                              samples=[row[j] for row in samples]))
    measured = sum(c.requests for c in clients) - initial
    if measured != 3 * len(clients) * args.rounds:
        raise RuntimeError("incomplete workload")
    return dict(ok=True, clients=len(clients), warmup=args.warmup, rounds=args.rounds,
                measured_requests=measured, seconds=round(elapsed, 3), processes=processes)


async def probe(args):
    with tempfile.TemporaryDirectory(prefix="taskflow-stdio-") as directory:
        base = Path(directory).resolve()
        root, store, home = base / "project", base / "store", base / "home"
        for path in (root, store, home):
            path.mkdir(mode=0o700)
        clients = [Client(i, root, args.timeout) for i in range(args.clients)]
        try:
            async with asyncio.timeout(args.deadline):
                report = await exercise(clients, store, child_environment(home), args)
        except TimeoutError as exc:
            raise TimeoutError(f"workload exceeded {args.deadline}s") from exc
        finally:
            # Let every child finish cleanup even if one fails to exit cleanly.
            exits = await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)
        for error in exits:
            if isinstance(error, BaseException):
                raise error
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=int, default=4, help="alternating Codex/DSH servers")
    parser.add_argument("--rounds", type=int, default=500, help="measured rounds per client")
    parser.add_argument("--warmup", type=int, default=10, help="extra warmup rounds per client")
    parser.add_argument("--intervals", type=int, default=10, help="resource sampling intervals")
    parser.add_argument("--timeout", type=int, default=30, help="seconds per stdio exchange")
    parser.add_argument("--deadline", type=int, default=600, help="seconds for the whole workload")
    args = parser.parse_args()
    if sys.platform not in ("win32", "linux"):
        parser.error("resource sampling requires Windows or Linux")
    if args.clients < 2 or min(args.rounds, args.warmup, args.timeout, args.deadline, args.intervals) < 1:
        parser.error("use at least two clients and positive rounds, warmup and time limits")
    try:
        result = asyncio.run(probe(args))
    except (Exception, KeyboardInterrupt) as exc:
        while isinstance(exc, BaseExceptionGroup):
            exc = exc.exceptions[0]
        result = dict(ok=False, error=f"{type(exc).__name__}: {exc}")
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
