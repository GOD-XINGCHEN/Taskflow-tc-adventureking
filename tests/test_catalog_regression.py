import errno
import json
import os
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "p1/codex/plugins/taskflow/src"))
import plugin_catalog_cli as catalog
from plugin_scan import inspect_package


class CatalogRegressionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_installed_devin_and_windsurf(self):
        config = json.dumps({"mcpServers": {"docs": {"command": "python", "args": ["server.py"]}}})
        for folder in (".devin", ".windsurf"):
            path = self.root / folder
            path.mkdir()
            (path / "mcp_config.json").write_text(config, encoding="utf-8")
        with patch.dict(os.environ, {"CODEX_HOME": "", "KIMI_CODE_HOME": "", "XDG_CONFIG_HOME": ""}):
            rows = catalog.preview(catalog.installed(self.root))
        self.assertEqual({row["name"]: (row["host"], row["servers"]) for row in rows},
                         {".devin": ("devin", ["docs"]), ".windsurf": ("windsurf", ["docs"])})
        self.assertEqual(inspect_package(self.root)["host"], "devin")

    def scan(self, *args):
        with (
            patch.dict(os.environ, {"CODEX_HOME": "", "KIMI_CODE_HOME": "", "XDG_CONFIG_HOME": ""}),
            patch.object(Path, "home", return_value=self.root),
            patch.object(sys, "argv", ["plugin_catalog_cli.py", "scan", *args]),
            redirect_stdout(StringIO()) as output,
        ):
            catalog.main()
        return json.loads(output.getvalue())

    def test_installed_agents_is_antigravity(self):
        folder = self.root / ".agents"
        folder.mkdir()
        (folder / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"demo": {"command": "python3"}}}), encoding="utf-8")
        rows = self.scan("--installed")
        self.assertEqual([(row["host"], row["servers"]) for row in rows], [("antigravity", ["demo"])])

    def test_vscode_direct_and_parent_scan(self):
        folder = self.root / ".vscode"
        folder.mkdir()
        (folder / "mcp.json").write_text(
            '{"servers": {"demo": {"type": "stdio", "command": "python3"}}, // local\n}',
            encoding="utf-8")
        for path in (self.root, folder):
            row, = self.scan(str(path))
            self.assertEqual((row["host"], row["servers"]), ("vscode", ["demo"]))

    def test_trae_parent_and_installed_scan(self):
        folder = self.root / ".trae"
        folder.mkdir()
        (folder / "mcp.json").write_text(
            json.dumps({"mcpServers": {"demo": {"command": "python3"}}}), encoding="utf-8")
        for rows in (self.scan(str(self.root)), self.scan("--installed")):
            self.assertEqual([(row["host"], row["servers"]) for row in rows], [("trae", ["demo"])])

    def test_parent_scan_keeps_independent_hosts(self):
        for folder, server in ((".factory", "build"), (".roo", "lint")):
            path = self.root / folder
            path.mkdir()
            (path / "mcp.json").write_text(
                json.dumps({"mcpServers": {server: {"command": "python3"}}}), encoding="utf-8")
        for rows in (self.scan(str(self.root)), self.scan("--installed")):
            self.assertCountEqual([(row["host"], row["servers"]) for row in rows],
                                  [("droid", ["build"]), ("roo", ["lint"])])
        self.assertEqual(set(inspect_package(self.root)["servers"]), {"build", "lint"})

    def test_manifest_inline_servers_keep_their_hosts(self):
        (self.root / ".claude-plugin").mkdir()
        for relative, server in ((".claude-plugin/plugin.json", "build"), ("gemini-extension.json", "lint")):
            manifest = {"name": "demo", "mcpServers": {server: {"command": "python3"}}}
            (self.root / relative).write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "SKILL.md").touch()
        rows = self.scan(str(self.root))
        self.assertCountEqual([(row["host"], row["servers"], row["skills"]) for row in rows],
                              [("claude", ["build"], [self.root.name]), ("gemini", ["lint"], [])])
        self.assertEqual(set(inspect_package(self.root)["servers"]), {"build", "lint"})

    def test_manifest_names_follow_host(self):
        (self.root / ".claude-plugin").mkdir()
        for relative, name, server in (
            (".claude-plugin/plugin.json", "alpha", "build"),
            ("gemini-extension.json", "beta", "lint"),
        ):
            manifest = {"name": name, "mcpServers": {server: {"command": "python3"}}}
            (self.root / relative).write_text(json.dumps(manifest), encoding="utf-8")
        rows = self.scan(str(self.root))
        self.assertCountEqual([(row["host"], row["name"], row["servers"]) for row in rows],
                              [("claude", "alpha", ["build"]), ("gemini", "beta", ["lint"])])
        info = inspect_package(self.root)
        self.assertEqual(info["name"], "alpha")
        self.assertEqual(set(info["servers"]), {"build", "lint"})

    def test_manifest_references_keep_first_owner_per_file(self):
        (self.root / ".claude-plugin").mkdir()
        for relative, source in (
            (".claude-plugin/plugin.json", ".mcp.json"),
            ("gemini-extension.json", "lint.json"),
            ("qwen-extension.json", "./.mcp.json"),
        ):
            (self.root / relative).write_text(json.dumps({"mcpServers": source}), encoding="utf-8")
        for source, script in (
            (".mcp.json", "${CLAUDE_PLUGIN_ROOT}/build.py"),
            ("lint.json", "${extensionPath}/lint.py"),
        ):
            spec = {"command": "python", "args": [script]}
            (self.root / source).write_text(json.dumps({"mcpServers": {"docs": spec}}), encoding="utf-8")
        rows = self.scan(str(self.root))
        self.assertCountEqual([(row["host"], row["servers"], row["unsupported"]) for row in rows],
                              [("claude", ["docs"], []), ("gemini", ["docs"], [])])
        info = inspect_package(self.root)
        self.assertEqual(info["servers"], {})
        self.assertEqual(info["unsupported"], ["docs"])

    def test_host_conflicts_are_local_to_preview(self):
        for folder, servers in (
            (".factory", {"docs": {"command": "python"}, "extra": {"enabled": False}}),
            (".roo", {"docs": {"command": "node"}, "extra": {"command": "python"}}),
        ):
            path = self.root / folder
            path.mkdir()
            (path / "mcp.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        rows = self.scan(str(self.root))
        self.assertCountEqual([(row["host"], row["servers"], row["unsupported"]) for row in rows],
                              [("droid", ["docs"], ["extra"]), ("roo", ["docs", "extra"], [])])
        info = inspect_package(self.root)
        self.assertEqual(info["servers"], {})
        self.assertEqual(info["unsupported"], ["docs", "extra"])

    def test_installed_xdg_mcp_config_hosts(self):
        config = json.dumps({"mcpServers": {"demo": {"command": "python"}}})
        for name in (".config", "custom"):
            with self.subTest(name=name):
                base = self.root / name
                for folder in ("devin", "agents"):
                    path = base / folder
                    path.mkdir(parents=True)
                    (path / "mcp_config.json").write_text(config, encoding="utf-8")
                env = {"CODEX_HOME": "", "KIMI_CODE_HOME": "",
                       "XDG_CONFIG_HOME": "" if name == ".config" else str(base)}
                with patch.dict(os.environ, env):
                    rows = catalog.preview(catalog.installed(self.root))
                self.assertEqual({row["path"]: (row["host"], row["servers"]) for row in rows}, {
                    str(base / "devin"): ("devin", ["demo"]),
                    str(base / "agents"): ("antigravity", ["demo"]),
                })

    def test_installed_mcp_settings_match_parent_scan(self):
        config = json.dumps({"mcpServers": {"demo": {"command": "python"}}})
        for relative, host in (
            (".factory", "droid"), (".qoder-cn", "qoder-cn"), (".roo", "roo"),
            (".comate", "comate"), (".kilocode", "kilocode"), (".kimi", "kimi"),
            (".kimi-code", "kimi"), (".continue/mcpServers", "continue"),
            (".kiro/settings", "kiro"), (".codebuddy", "codebuddy"), (".workbuddy", "workbuddy"),
        ):
            with self.subTest(relative=relative):
                folder = self.root / relative
                folder.mkdir(parents=True)
                path = folder / "mcp.json"
                path.write_text(config, encoding="utf-8")
                for rows in (self.scan(str(self.root)), self.scan("--installed")):
                    self.assertEqual([(row["host"], row["servers"]) for row in rows], [(host, ["demo"])])
                path.unlink()

    def test_kiro_and_qcoder_share_settings_per_server(self):
        folder = self.root / ".kiro/settings"
        folder.mkdir(parents=True)
        (folder / "mcp.json").write_text(json.dumps({"mcpServers": {
            "q": {"command": "python3", "transport": "stdio"},
            "k": {"command": "python3"},
            "remote": {"command": "python3", "transport": "sse"},
            "disabled": {"command": "python3", "transport": "stdio", "enabled": False},
        }}), encoding="utf-8")
        for rows in (self.scan(str(self.root)), self.scan("--installed")):
            self.assertCountEqual([(row["host"], row["servers"], row["unsupported"]) for row in rows],
                                  [("kiro", ["k"], ["remote"]), ("qcoder", ["q"], ["disabled"])])
        info = inspect_package(self.root)
        self.assertEqual(set(info["servers"]), {"k", "q"})
        self.assertEqual(info["unsupported"], ["disabled", "remote"])

    def test_installed_settings_preserve_placeholder_and_ignore_unrelated_fields(self):
        folder = self.root / ".workbuddy"
        folder.mkdir()
        (folder / "mcp.json").write_text(json.dumps({
            "mcpServers": {"demo": {"command": "python", "args": ["${PLUGIN_ROOT}/run.py"]}},
            "servers": {"other": {"command": "python"}},
        }), encoding="utf-8")
        info = inspect_package(folder)
        self.assertEqual(info["servers"], {"demo": {"command": "python", "args": [str(folder) + "/run.py"]}})

    def test_installed_custom_kimi_home(self):
        folder = self.root / "custom-kimi"
        folder.mkdir()
        (folder / "mcp.json").write_text(
            json.dumps({"mcpServers": {"demo": {"command": "python"}}}), encoding="utf-8")
        with patch.dict(os.environ, {"CODEX_HOME": "", "KIMI_CODE_HOME": str(folder), "XDG_CONFIG_HOME": ""}):
            rows = catalog.preview(catalog.installed(self.root))
        self.assertEqual([(row["host"], row["servers"]) for row in rows], [("kimi", ["demo"])])

    def test_unrelated_settings_folder_keeps_generic_format(self):
        folder = self.root / "settings"
        folder.mkdir()
        (folder / "mcp.json").write_text(
            json.dumps({"servers": {"demo": {"command": "python"}}}), encoding="utf-8")
        row, = self.scan(str(folder))
        self.assertEqual((row["host"], row["servers"]), ("mcp", ["demo"]))

    def test_opencode_nested_server_named_command(self):
        spec = {"type": "local", "command": ["python3", "run.py"]}
        (self.root / "opencode.json").write_text(
            json.dumps({"mcp": {"servers": {"command": spec}}}), encoding="utf-8")
        row, = self.scan(str(self.root))
        self.assertEqual(row["servers"], ["command"])
        self.assertEqual(row["unsupported"], [])

    def test_opencode_nested_invalid_entry_keeps_local_sibling(self):
        spec = {"type": "local", "command": ["python3"]}
        (self.root / "opencode.json").write_text(
            json.dumps({"mcp": {"servers": {"broken": False, "build": spec}}}), encoding="utf-8")
        row, = self.scan(str(self.root))
        self.assertEqual(row["servers"], ["build"])
        self.assertEqual(row["unsupported"], ["broken"])

    def test_opencode_direct_server_named_servers(self):
        spec = {"type": "local", "command": ["python3", "run.py"]}
        (self.root / "opencode.json").write_text(
            json.dumps({"mcp": {"servers": spec}}), encoding="utf-8")
        row, = self.scan(str(self.root))
        self.assertEqual(row["servers"], ["servers"])
        self.assertEqual(row["unsupported"], [])

    def test_remote_server_named_servers_keeps_local_sibling(self):
        config = {"mcp": {
            "servers": {"type": "remote", "url": "https://example.invalid"},
            "localOne": {"type": "local", "command": ["python3"]},
        }}
        for filename in ("opencode.json", "kilo.json"):
            (self.root / filename).write_text(json.dumps(config), encoding="utf-8")
        rows = self.scan(str(self.root))
        self.assertCountEqual([(row["host"], row["servers"], row["unsupported"]) for row in rows],
                              [("opencode", ["localOne"], ["servers"]), ("kilocode", ["localOne"], ["servers"])])

    def test_opencode_direct_server_rejects_object_command(self):
        spec = {"type": "local", "command": {"type": "local", "command": ["python3"]}}
        (self.root / "opencode.json").write_text(
            json.dumps({"mcp": {"servers": spec}}), encoding="utf-8")
        row, = self.scan(str(self.root))
        self.assertEqual(row["servers"], [])
        self.assertEqual(row["unsupported"], ["servers"])

    def test_installed_without_known_directories(self):
        self.assertEqual(self.scan("--installed"), [])

    def test_scan_requires_folder_or_installed(self):
        with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as caught:
            self.scan()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("specify a package or --installed", errors.getvalue())

    def make_plugin(self, args):
        self.package = self.root / "plugin"
        self.package.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.package / "server.py").touch()
        spec = {"command": "python", "args": args}
        (self.package / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"docs": spec}}), encoding="utf-8")

    def export_tool(self, target):
        with patch.object(catalog, "resolve"):
            catalog.export(self.package, self.workspace, [], ["search=docs/lookup"], target)
        return json.loads(target.read_text(encoding="utf-8"))["plugins"]["search"]

    def test_manifest_keeps_shared_mcp_and_skills_beside_vscode(self):
        self.make_plugin(["server.py"])
        (self.package / ".codex-plugin").mkdir()
        (self.package / ".codex-plugin/plugin.json").write_text('{"name":"example"}', encoding="utf-8")
        (self.package / "SKILL.md").touch()
        (self.package / ".vscode").mkdir()
        (self.package / ".vscode/mcp.json").write_text(
            json.dumps({"servers": {"lint": {"command": "python3"}}}), encoding="utf-8")
        rows = self.scan(str(self.package))
        self.assertCountEqual([(row["host"], row["servers"], row["skills"]) for row in rows],
                              [("codex", ["docs"], ["plugin"]), ("vscode", ["lint"], [])])
        target = self.root / "catalog.json"
        with patch.object(catalog, "resolve"):
            catalog.export(self.package, self.workspace, [], ["check=lint/run"], target)
        entry = json.loads(target.read_text(encoding="utf-8"))["plugins"]["check"]
        self.assertEqual(entry["tool"], "run")

    def test_export_preserves_literal_filename(self):
        self.make_plugin(["server.py", "--exclude-name", "README.md"])
        (self.package / "README.md").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [str(self.package / "server.py"), "--exclude-name", "README.md"])

    def test_export_preserves_literal_relative_name(self):
        relative = "docs/README.md"
        literals = ["--exclude-name", relative, "--match", "./docs/README.md", relative]
        self.make_plugin(["server.py", *literals, "--file", relative])
        (self.package / "docs").mkdir()
        (self.package / relative).touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [
            str(self.package / "server.py"), *literals, "--file", str(self.package / relative),
        ])

    def test_export_preserves_arguments_after_script_separator(self):
        literals = ["--", "--config", "cfg.json", "--file=cfg.json"]
        self.make_plugin(["server.py", *literals])
        (self.package / "cfg.json").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [str(self.package / "server.py"), *literals])

    def test_export_distinguishes_interpreter_and_script_separators(self):
        self.make_plugin(["-I", "--", "-run.py", "--config", "cfg.json", "--", "--input=cfg.json"])
        (self.package / "-run.py").touch()
        (self.package / "cfg.json").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [
            "-I", "--", str(self.package / "-run.py"), "--config", str(self.package / "cfg.json"),
            "--", "--input=cfg.json",
        ])

    def test_export_relative_paths_after_flags(self):
        self.make_plugin(["-I", "-B", "server.py", "--config", "config.json", "--input", "./data.txt"])
        (self.package / "config.json").touch()
        (self.package / "data.txt").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [
            "-I", "-B", str(self.package / "server.py"), "--config", str(self.package / "config.json"),
            "--input", str(self.package / "data.txt"),
        ])

    def test_module_name_is_not_a_script(self):
        self.make_plugin(["-m", "docs"])
        (self.package / "docs").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], ["-m", "docs"])

    def test_export_combined_python_module_flag(self):
        args = ["-Im", "json.tool", "server.py", "--config=cfg.json"]
        self.make_plugin(args)
        (self.package / "json.tool").touch()
        (self.package / "cfg.json").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], args[:-1] + ["--config=" + str(self.package / "cfg.json")])

    def test_export_script_after_interpreter_option_values(self):
        flags = ["-X", "utf8", "-I", "-W", "ignore", "--check-hash-based-pycs", "always"]
        self.make_plugin(flags + ["server.py", "--config", "cfg.json"])
        for name in ("utf8", "ignore", "always", "cfg.json"):
            (self.package / name).touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], flags + [
            str(self.package / "server.py"), "--config", str(self.package / "cfg.json"),
        ])

    def test_export_inline_file_options(self):
        literals = ["--exclude-name=cfg.json", "--config=missing.json", "--path=", "cfg.json"]
        self.make_plugin(["-Xutf8", "server.py", "--config=cfg.json", "--file=./cfg.json",
                          "--path=data/one=two.txt", *literals])
        (self.package / "cfg.json").touch()
        (self.package / "data").mkdir()
        (self.package / "data/one=two.txt").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], [
            "-Xutf8", str(self.package / "server.py"), "--config=" + str(self.package / "cfg.json"),
            "--file=" + str(self.package / "cfg.json"), "--path=" + str(self.package / "data/one=two.txt"),
            *literals,
        ])

    def test_export_module_after_interpreter_flags(self):
        args = ["-X", "utf8", "-m", "docs", "server.py", "--config=cfg.json"]
        self.make_plugin(args)
        (self.package / "docs").touch()
        (self.package / "cfg.json").touch()
        entry = self.export_tool(self.root / "catalog.json")
        self.assertEqual(entry["args"], args[:-1] + ["--config=" + str(self.package / "cfg.json")])

    def test_node_preloads_do_not_consume_script_position(self):
        for name in ("helper", "setup.js", "server.js"):
            (self.root / name).touch()
        spec = {"command": "node", "args": ["-r", "helper", "--require=./setup.js", "server.js", "helper"]}
        with patch.object(catalog, "_resolve_command", return_value="node"):
            entry = catalog._entry(self.root, spec, "lookup")
        self.assertEqual(entry["args"], [
            "-r", "helper", "--require=" + str(self.root / "setup.js"), str(self.root / "server.js"), "helper",
        ])

    def test_failed_export_can_retry_without_overwriting(self):
        self.make_plugin(["server.py"])
        fdopen = os.fdopen

        @contextmanager
        def failing_stream(fd, mode):
            with fdopen(fd, mode) as stream:
                def write(data):
                    count = stream.write(data[:8])
                    if failure == "write":
                        raise OSError(errno.ENOSPC, "disk full")
                    return count

                yield stream if failure == "close" else SimpleNamespace(write=write)
            if failure == "close":
                raise OSError(errno.ENOSPC, "disk full")

        for failure in ("write", "short", "close"):
            with self.subTest(failure=failure):
                target = self.root / (failure + ".json")
                with patch.object(catalog.os, "fdopen", failing_stream):
                    with self.assertRaises(OSError):
                        self.export_tool(target)
                self.assertFalse(target.exists())
                self.assertEqual(self.export_tool(target)["tool"], "lookup")
                original = target.read_bytes()
                with self.assertRaises(FileExistsError):
                    self.export_tool(target)
                self.assertEqual(target.read_bytes(), original)

    def test_interrupted_export_can_retry(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        fdopen = os.fdopen

        @contextmanager
        def interrupted_stream(fd, mode):
            with fdopen(fd, mode):
                def write(data):
                    raise KeyboardInterrupt

                yield SimpleNamespace(write=write)

        with patch.object(catalog.os, "fdopen", interrupted_stream):
            with self.assertRaises(KeyboardInterrupt):
                self.export_tool(target)
        self.assertFalse(target.exists())
        self.assertEqual(self.export_tool(target)["tool"], "lookup")

    def test_interrupted_before_stream_open_can_retry(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        before = set(self.root.iterdir())
        with patch.object(catalog.os, "fdopen", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.export_tool(target)
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(self.export_tool(target)["tool"], "lookup")

    def test_export_cleans_up_if_sync_fails(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        before = set(self.root.iterdir())
        with patch.object(catalog.os, "fsync", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                self.export_tool(target)
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertEqual(self.export_tool(target)["tool"], "lookup")

    def test_export_preserves_concurrent_creation_on_close(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        fdopen = os.fdopen

        @contextmanager
        def concurrent_writer(fd, mode):
            with fdopen(fd, mode) as stream:
                self.assertFalse(target.exists())
                yield stream
            with target.open("xb") as other:
                other.write(b"concurrent")

        before = set(self.root.iterdir())
        with patch.object(catalog.os, "fdopen", concurrent_writer):
            with self.assertRaises(FileExistsError):
                self.export_tool(target)
        self.assertEqual(target.read_bytes(), b"concurrent")
        self.assertEqual(set(self.root.iterdir()), before | {target})

    def test_export_without_hard_links(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        before = set(self.root.iterdir())
        error = OSError(errno.EPERM, "hard links unavailable")
        with patch.object(catalog.os, "link", side_effect=error):
            if os.name == "nt":
                self.assertEqual(self.export_tool(target)["tool"], "lookup")
            else:
                with self.assertRaises(OSError) as caught:
                    self.export_tool(target)
                self.assertEqual(caught.exception.errno, errno.EPERM)
                self.assertEqual(set(self.root.iterdir()), before)

    def test_interrupted_after_publish_keeps_complete_output(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        operation = "rename" if os.name == "nt" else "link"
        publish = getattr(os, operation)

        def interrupted_publish(source, destination):
            self.assertEqual(Path(source).parent, target.parent)
            publish(source, destination)
            raise KeyboardInterrupt

        before = set(self.root.iterdir())
        with patch.object(catalog.os, operation, interrupted_publish):
            with self.assertRaises(KeyboardInterrupt):
                self.export_tool(target)
        self.assertEqual(set(self.root.iterdir()), before | {target})
        data = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["plugins"]["search"]["tool"], "lookup")

    def test_failed_close_leaves_replacement_untouched(self):
        self.make_plugin(["server.py"])
        target = self.root / "catalog.json"
        fdopen = os.fdopen

        @contextmanager
        def replaced_on_close(fd, mode):
            with fdopen(fd, mode) as stream:
                yield stream
            replacement = self.root / "replacement.json"
            replacement.write_bytes(b"replacement")
            replacement.replace(target)
            raise OSError(errno.ENOSPC, "disk full")

        with patch.object(catalog.os, "fdopen", replaced_on_close):
            with self.assertRaises(OSError):
                self.export_tool(target)
        self.assertEqual(target.read_bytes(), b"replacement")


if __name__ == "__main__":
    unittest.main()
