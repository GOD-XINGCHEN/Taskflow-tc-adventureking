"""Run with python -I -B -X utf8 tests/test_codex_bundle.py."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from threading import Timer
import unittest
from unittest.mock import patch


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = Path("tools/build_codex.py")
SOURCE = Path("p1/codex")
MARKET = Path(".agents/plugins/marketplace.json")
PLUGIN = Path("plugins/taskflow")
MANIFEST = Path(".codex-plugin/plugin.json")


def put(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def run_build(repo: Path, cwd: Path, *args: Path):
    return subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", repo / SCRIPT, *args],
        cwd=cwd, capture_output=True, encoding="utf-8", timeout=30,
    )


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        self.repo = self.temp / "repo"
        self.source = self.repo / SOURCE
        self.plugin = self.source / PLUGIN
        self.output = self.temp / "离线 市场"
        put(self.repo / SCRIPT, (ROOT / SCRIPT).read_bytes())
        put(self.source / MARKET, (ROOT / SOURCE / MARKET).read_bytes())
        self.payload = {
            MANIFEST: (ROOT / SOURCE / PLUGIN / MANIFEST).read_bytes(),
            "src/server.py": b"raise RuntimeError('do not run when building')\n",
            "src/taskflow/__init__.py": b"",
            "src/board.html": b"<html></html>\n",
            "skills/taskflow/SKILL.md": b"# TaskFlow\n",
            "skills/taskflow/references/usage.md": b"usage\n",
            "assets/icon.svg": b"<svg/>\n",
            "assets/images/board.png": b"\x89PNG\r\n\x1a\n",
            "NOTICE.txt": b"notice\n",
            "README.md": b"readme\n",
            "SECURITY.md": b"security\n",
            "LICENSE": b"license\n",
            ".codexignore": b"__pycache__/\n",
        }
        for name, data in self.payload.items():
            put(self.plugin / name, data)
        config = json.loads((ROOT / SOURCE / PLUGIN / ".mcp.json").read_bytes())
        server = config["mcpServers"]["taskflow"]
        server["env_vars"] = ["HOME", "TASKFLOW_WORKSPACE", "XDG_DATA_HOME", "EXTRA"]
        server["args"].append("--fixture")
        self.mcp = self.plugin / ".mcp.json"
        self.mcp.write_text(json.dumps(config), encoding="utf-8")

    def test_clean_marketplace(self):
        for name in (
            ".env", "store.db", ".codex-plugin/cache.json", "src/server.pyc",
            "src/__pycache__/cached.py", "src/.venv/tool.py", "src/debug.html",
            "src/taskflow/server.py~", "src/build/unused.py", "skills/taskflow/debug.log",
            "skills/taskflow/.private/secret.md", "assets/.DS_Store", "assets/key.pem",
        ):
            put(self.plugin / name, b"private")
        put(self.source / "plugins/other/src/server.py", b"unrelated")
        original = self.mcp.read_bytes()
        result = run_build(self.repo, self.temp, Path(self.output.name))
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = {
            path.relative_to(self.output): path.read_bytes()
            for path in self.output.rglob("*") if path.is_file()
        }
        config = json.loads(actual.pop(PLUGIN / ".mcp.json"))
        expected = json.loads(original)
        expected["mcpServers"]["taskflow"]["command"] = os.path.abspath(sys.executable)
        self.assertEqual(config, expected)
        self.assertEqual(self.mcp.read_bytes(), original)
        self.assertEqual(actual, {
            MARKET: (ROOT / SOURCE / MARKET).read_bytes(),
            **{PLUGIN / name: data for name, data in self.payload.items()},
        })
        self.assertFalse((self.output / PLUGIN / "src/server.py").samefile(
            self.plugin / "src/server.py"
        ))

    def test_older_environment_list(self):
        config = json.loads(self.mcp.read_bytes())
        config["mcpServers"]["taskflow"]["env_vars"] = ["CODEX_HOME"]
        self.mcp.write_text(json.dumps(config), encoding="utf-8")
        result = run_build(self.repo, self.temp, self.output)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.output / PLUGIN / ".mcp.json").read_bytes())
        self.assertEqual(data["mcpServers"]["taskflow"]["env_vars"],
                         ["CODEX_HOME", "HOME", "XDG_DATA_HOME"])

    def assert_rejected(self, *args):
        result = run_build(self.repo, self.temp, *args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_one_destination_required(self):
        self.assert_rejected()
        self.assert_rejected(self.output, self.temp / "other")
        self.assertFalse(self.output.exists())

    def test_interrupted_staging_never_publishes_an_empty_output(self):
        stage = runpy.run_path(str(self.repo / SCRIPT))["staged_output"]
        for archive in (False, True):
            target = self.temp / ("test.zip" if archive else "folder")
            with self.subTest(archive=archive):
                before = set(self.temp.iterdir())
                with self.assertRaises(KeyboardInterrupt):
                    with stage(target, archive=archive) as path:
                        if archive:
                            with path.open("xb"):
                                raise KeyboardInterrupt
                        raise KeyboardInterrupt
                self.assertEqual(set(self.temp.iterdir()), before)
                with stage(target, archive=archive) as path:
                    (path if archive else path / "entry").write_bytes(b"complete")
                    self.assertFalse(target.exists())
                self.assertEqual((target if archive else target / "entry").read_bytes(), b"complete")

    def test_staging_does_not_replace_concurrent_outputs(self):
        stage = runpy.run_path(str(self.repo / SCRIPT))["staged_output"]
        for archive in (False, True):
            target = self.temp / ("other.zip" if archive else "other")
            with self.assertRaises(FileExistsError):
                with stage(target, archive=archive) as path:
                    (path if archive else path / "entry").write_bytes(b"candidate")
                    if archive:
                        target.write_bytes(b"busy")
                    else:
                        target.mkdir()
            if archive:
                self.assertEqual(target.read_bytes(), b"busy")
            else:
                self.assertEqual(list(target.iterdir()), [])

    def test_no_overwrite(self):
        self.output.mkdir()
        self.assert_rejected(self.output)
        self.assertEqual(list(self.output.iterdir()), [])
        sentinel = self.output / MARKET
        put(sentinel, b"existing")
        self.assert_rejected(self.output)
        self.assert_rejected(sentinel)
        self.assertEqual(sentinel.read_bytes(), b"existing")
        self.assertFalse((self.output / PLUGIN).exists())

    def test_no_recursive_output(self):
        for parent in (self.source, self.plugin / "src"):
            with self.subTest(parent=parent):
                self.assert_rejected(parent / "new" / "bundle")
                self.assertFalse((parent / "new").exists())

    def test_incomplete_source_leaves_no_output(self):
        board = self.plugin / "src/board.html"
        board.unlink()
        self.assert_rejected(self.output)
        self.assertFalse(self.output.exists())

    def test_invalid_config_leaves_no_output(self):
        for data in (b"{", b'{"mcpServers":{"taskflow":{}}}'):
            with self.subTest(data=data):
                self.mcp.write_bytes(data)
                self.assert_rejected(self.output)
                self.assertFalse(self.output.exists())

    def test_write_failure_removes_partial_output(self):
        build = runpy.run_path(str(self.repo / SCRIPT))["build"]
        original_open = Path.open
        before = set(self.temp.iterdir())

        def fail_mcp(path, *args, **kwargs):
            if path.match(PLUGIN / ".mcp.json") and args[:1] == ("xb",):
                self.assertFalse(self.output.exists())
                raise OSError("simulated write failure")
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "open", fail_mcp):
            with self.assertRaisesRegex(OSError, "simulated write failure"):
                build(self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(set(self.temp.iterdir()), before)
        self.assertTrue(self.mcp.is_file())

    def test_hard_link(self):
        private = self.temp / "private"
        private.write_bytes(b"private")
        try:
            (self.plugin / "src/linked.py").hardlink_to(private)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(str(exc))
        self.assert_rejected(self.output)
        self.assertFalse(self.output.exists())

    def link_directory(self, link: Path, target: Path):
        try:
            if os.name == "nt":
                # Junctions work without the Windows symlink privilege.
                from _winapi import CreateJunction

                CreateJunction(str(target), str(link))
            else:
                link.symlink_to(target, target_is_directory=True)
        except (ImportError, OSError, NotImplementedError) as exc:
            self.skipTest(str(exc))

    def test_directory_link(self):
        private = self.temp / "private"
        put(private / "extra.py", b"private")
        self.link_directory(self.plugin / "src/linked", private)
        self.assert_rejected(self.output)
        self.assertFalse(self.output.exists())

    def test_output_through_link(self):
        alias = self.temp / "alias"
        self.link_directory(alias, self.plugin)
        self.assert_rejected(alias / "bundle")
        self.assertFalse((self.plugin / "bundle").exists())


class RealServerTests(unittest.TestCase):
    def rpc(self, process, method, params, request_id=None):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()
        if request_id is None:
            return
        for line in process.stdout:
            reply = json.loads(line)
            if reply.get("id") == request_id:
                self.assertIn("result", reply)
                return reply["result"]
        self.fail(f"Server closed stdout before replying to {method}")

    def test_stdio_tools_list(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        output = temp / "market"
        result = run_build(ROOT, temp, output)
        self.assertEqual(result.returncode, 0, result.stderr)
        market = json.loads((output / MARKET).read_bytes())
        entry = next(item for item in market["plugins"] if item["name"] == "taskflow")
        self.assertEqual(entry["source"]["source"], "local")
        plugin = output / entry["source"]["path"]
        self.assertEqual(plugin, output / PLUGIN)
        manifest = json.loads((plugin / MANIFEST).read_bytes())
        self.assertEqual(Path(manifest["mcpServers"]), Path(".mcp.json"))
        config = json.loads((plugin / manifest["mcpServers"]).read_bytes())
        server = config["mcpServers"]["taskflow"]
        self.assertEqual(server["command"], os.path.abspath(sys.executable))
        self.assertEqual(server["cwd"], ".")
        self.assertTrue({"HOME", "XDG_DATA_HOME"}.issubset(server["env_vars"]))

        # Keep state, workspace and user directories local to this test.
        env = {
            key: os.environ[key]
            for key in ("SYSTEMROOT", "WINDIR", "PATH", "LANG") if key in os.environ
        }
        for key in ("HOME", "XDG_DATA_HOME", "LOCALAPPDATA", "APPDATA", "CODEX_HOME",
                    "TASKFLOW_WORKSPACE"):
            directory = temp / key
            directory.mkdir()
            env[key] = str(directory)
        env.update(USERPROFILE=env["HOME"], TF_TEST_ROOT=str(temp),
                   TMP=str(temp), TEMP=str(temp), TMPDIR=str(temp),
                   TF_ENABLE_MODEL="0", TF_ENABLE_AGENT_WORKER="0", TF_ENABLE_CODEX_WORKER="0")
        with subprocess.Popen(
            [server["command"], *server["args"]], cwd=plugin / server["cwd"], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
        ) as process:
            # Bound blocking reads on both Windows and POSIX pipes.
            deadline = Timer(30, process.kill)
            deadline.start()
            try:
                self.rpc(process, "initialize", {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "bundle-test", "version": "1"},
                }, 1)
                self.rpc(process, "notifications/initialized", {})
                tools = self.rpc(process, "tools/list", {}, 2)["tools"]
                response = self.rpc(process, "tools/call", {
                    "name":"taskflow_pm_context", "arguments":{}, "_meta":{"threadId":"offline-check"},
                }, 3)
                self.assertFalse(response.get("isError"), response)
                context = json.loads(response["content"][0]["text"])
                self.assertEqual(Path(context["root"]), Path(env["TASKFLOW_WORKSPACE"]).resolve())
                self.assertIn("主动询问一次模型授权", context["modelPrompt"])
                process.stdin.close()
                self.assertEqual(process.wait(), 0)
            finally:
                deadline.cancel()
                if process.poll() is None:
                    process.kill()
        self.assertIsInstance(tools, list)
        self.assertEqual(len(tools),28)
        self.assertIn('taskflow_pm_reply',{t['name'] for t in tools})
        self.assertIn('taskflow_pm_use',{t['name'] for t in tools})
        self.assertTrue(all(tool.get("name") for tool in tools))


if __name__ == "__main__":
    unittest.main()
