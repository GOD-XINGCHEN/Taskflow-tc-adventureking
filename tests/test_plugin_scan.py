import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


_here = Path(__file__).resolve().parent
sys.path.insert(0, str(_here))
if _here.name == "tests":
    _src = _here.parent / "p1/codex/plugins/taskflow/src"
    if _src.is_dir():
        sys.path.insert(0, str(_src))

import plugin_scan
from plugin_scan import inspect_package


class PluginScanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "sample package"
        self.root.mkdir()

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_manifest_hosts_and_exact_root_variables(self):
        cases = (
            (".codex-plugin/plugin.json", "codex", "${CODEX_PLUGIN_ROOT}"),
            (".claude-plugin/plugin.json", "claude", "${CLAUDE_PLUGIN_ROOT}"),
            (".cursor-plugin/plugin.json", "cursor", "${CURSOR_PLUGIN_ROOT}"),
            ("gemini-extension.json", "gemini", "${extensionPath}"),
            ("plugin.json", "agent-plugins", "${PLUGIN_ROOT}"),
        )
        for filename, host, token in cases:
            with self.subTest(host=host):
                wrong = "${extensionPath}" if host != "gemini" else "${CLAUDE_PLUGIN_ROOT}"
                path = self.write(filename, {
                    "name": "example",
                    "mcpServers": {
                        "run": {"command": token + "/bin/tool", "args": ["--root=" + token]},
                        "wrong": {"command": "node", "args": [wrong + "/script.js"]},
                        "mixed": {"command": token + "/${OTHER}"},
                    },
                })
                root = str(self.root.resolve())
                self.assertEqual(inspect_package(self.root), {
                    "host": host, "name": "example", "skills": {},
                    "servers": {"run": {"command": root + "/bin/tool", "args": ["--root=" + root]}},
                    "unsupported": ["mixed", "wrong"],
                })
                path.unlink()

    def test_manifest_reference_and_implicit_mcp(self):
        self.write(".claude-plugin/plugin.json", {"mcpServers": "./mcp.json"})
        self.write("mcp.json", {"mcpServers": {"one": {
            "command": "node", "args": ["${CLAUDE_PLUGIN_ROOT}/app.js"],
        }}})
        self.write(".mcp.json", {"two": {"command": "helper"}})
        result = inspect_package(self.root)
        self.assertEqual(result["name"], self.root.name)
        self.assertEqual(result["servers"], {
            "one": {"command": "node", "args": [str(self.root.resolve()) + "/app.js"]},
            "two": {"command": "helper", "args": []},
        })

    def test_standalone_mcp_and_vscode(self):
        for filename, host, field in (
            (".mcp.json", "mcp", "mcpServers"),
            ("mcp.json", "mcp", "mcpServers"),
            (".vscode/mcp.json", "vscode", "servers"),
        ):
            with self.subTest(filename=filename):
                path = self.write(filename, {field: {
                    "good": {"type": "stdio", "command": "uvx", "args": ["tool"]},
                    "net": {"type": "http", "url": "https://example.invalid/private"},
                }})
                result = inspect_package(self.root)
                self.assertEqual(result["host"], host)
                self.assertEqual(result["servers"], {"good": {"command": "uvx", "args": ["tool"]}})
                self.assertEqual(result["unsupported"], ["net"])
                path.unlink()

    def test_opencode_local_only(self):
        self.write("opencode.json", {"mcp": {
            "tool": {"type": "local", "command": ["python", "-m", "example"], "enabled": True},
            "env": {"type": "local", "command": ["tool"], "environment": {"A": "dummy"}},
            "off": {"type": "local", "command": ["tool"], "enabled": False},
            "remote": {"type": "remote", "url": "https://example.invalid"},
            "empty": {"type": "local", "command": []},
            "var": {"type": "local", "command": ["tool", "{env:EXAMPLE}"]},
        }})
        result = inspect_package(self.root)
        self.assertEqual(result["host"], "opencode")
        self.assertEqual(result["servers"], {"tool": {"command": "python", "args": ["-m", "example"]}})
        self.assertEqual(result["unsupported"], ["empty", "env", "off", "remote", "var"])

    def test_combined_manifests_and_jsonc(self):
        self.write(".codex-plugin/plugin.json", {"name":"shared"})
        self.write(".claude-plugin/plugin.json", {"mcpServers":{"one":{"command":"node"}}})
        self.write("opencode.jsonc", b'{"mcp":{/*test*/"servers":{"two":{"type":"local",'
                   b'"command":["python","-m","alpha",],},},},// footer\n}')
        info = inspect_package(self.root)
        self.assertEqual(set(info['servers']),{'one','two'})
        self.assertEqual(info['servers']['two']['args'],['-m','alpha'])
        self.assertEqual(plugin_scan._jsonc('"https://example.org/a/*b*/"'),'"https://example.org/a/*b*/"')

    def test_unsafe_servers_only_disclose_names(self):
        bad = {
            "env": {"env": {"K": "dummy-value"}},
            "empty-env": {"env": {}},
            "auth": {"headers": {"Authorization": "dummy-value"}},
            "api": {"apiKey": "dummy-value"},
            "flag": {"args": ["--api-key=dummy-value"]},
            "password": {"args": ["--password", "dummy-value"]},
            "bearer": {"args": ["Bearer dummy-value"]},
            "url": {"args": ["https://dummy-value@example.invalid"]},
            "variable": {"command": "${HOME}/dummy-value"},
            "windows": {"args": [r"%USERPROFILE%\dummy-value"]},
            "shell": {"args": ["$HOME/dummy-value"]},
            "traversal": {"command": "../dummy-value"},
            "relative": {"args": [r"--file=folder\..\dummy-value"]},
            "wrong-type": {"args": ["dummy-value", 3]},
            "blank": {"command": " "},
        }
        self.write("mcp.json", {"mcpServers": {k: {"command": "node", **v} for k, v in bad.items()}})
        result = inspect_package(self.root)
        self.assertEqual(result["servers"], {})
        self.assertEqual(result["unsupported"], sorted(bad))
        self.assertNotIn("dummy-value", repr(result))

    def test_markdown_discovery_is_shallow_and_never_opens_files(self):
        for path in ("skills/a/SKILL.md", "skills/b/nested/SKILL.md", "skills/c/README.md",
                     "commands/a.md", "commands/build.md", "commands/sub/ignored.md"):
            self.write(path, b"\xff\xfe")
        with patch.object(Path, "open", side_effect=AssertionError("read Markdown")):
            result = inspect_package(self.root)
        self.assertEqual(result["host"], "skills")
        self.assertEqual(result["skills"], {"a": "skills/a/SKILL.md", "build": "commands/build.md"})

    def test_manifest_cannot_read_outside_or_markdown(self):
        other = self.base / "other.json"
        other.write_text("{}", encoding="utf-8")
        self.write("skills/test/SKILL.md", b"{}")
        for ref in ("../other.json", r".\..\other.json", "./sub/../../other.json",
                    str(other.resolve()), "./skills/test/SKILL.md"):
            with self.subTest(ref=ref):
                self.write("plugin.json", {"mcpServers": ref})
                with self.assertRaises(ValueError):
                    inspect_package(self.root)

    def test_reparse_directory_is_skipped_before_descent(self):
        self.write(".vscode/mcp.json", b"invalid")
        original = Path.lstat

        def fake_lstat(path):
            if path.name == ".vscode":
                return SimpleNamespace(st_mode=stat.S_IFDIR,
                                       st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, "lstat", fake_lstat):
            self.assertEqual(inspect_package(self.root)["servers"], {})

    def test_redirected_skill_directory(self):
        from skill_source import read_skill
        outside = self.base / "external"
        outside.mkdir()
        (outside / "SKILL.md").write_text("Do not read")
        (outside / "tool").write_bytes(b"")
        link = self.root / "skills/linked"
        link.parent.mkdir()
        if os.name == "nt":
            from _winapi import CreateJunction
            CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.write(".mcp.json", {"mcpServers": {"link": {"command": "./skills/linked/tool"}}})
        result = inspect_package(self.root)
        self.assertEqual(result["skills"], {})
        self.assertEqual(result["servers"], {})
        self.assertEqual(result["unsupported"], ["link"])
        with self.assertRaisesRegex(ValueError, "skill_link"):
            read_skill(link / "SKILL.md")

    def test_symlinks_do_not_escape_package(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_bytes(b"")
        (outside / "mcp.json").write_bytes(b'{"bad":{"command":"tool"}}')
        (self.root / "skills").mkdir()
        try:
            (self.root / "skills/linked").symlink_to(outside, target_is_directory=True)
            (self.root / "mcp.json").symlink_to(outside / "mcp.json")
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation unavailable")
        self.write(".mcp.json", {"mcpServers": {"link": {"command": "./skills/linked/tool"}}})
        result = inspect_package(self.root)
        self.assertEqual(result["skills"], {})
        self.assertEqual(result["servers"], {})
        self.assertEqual(result["unsupported"], ["link"])
        self.write("plugin.json", {"mcpServers": "./mcp.json"})
        with self.assertRaises(ValueError):
            inspect_package(self.root)

    def test_conflicting_sources_cannot_restore_rejected_servers(self):
        self.write("plugin.json", {"mcpServers": "./config/mcp.json"})
        self.write("config/mcp.json", {"mcpServers": {
            "changed": {"command": "one"}, "unsafe": {"command": "run", "env": {}},
        }})
        self.write(".mcp.json", {"mcpServers": {
            "changed": {"command": "two"}, "unsafe": {"command": "run"},
        }})
        result = inspect_package(self.root)
        self.assertEqual(result["servers"], {})
        self.assertEqual(result["unsupported"], ["changed", "unsafe"])

    def test_invalid_or_oversized_json_does_not_leak(self):
        for data in (b'{"dummy-value":', b'{"key":1,"key":2}', b"[]", b"\xff", b" " * 65 + b"{}"):
            self.write("plugin.json", data)
            with patch.object(plugin_scan, "_MAX_BYTES", 64), self.assertRaises(ValueError) as error:
                inspect_package(self.root)
            self.assertNotIn("dummy-value", str(error.exception))
            self.assertNotIn(str(self.root), str(error.exception))
            self.assertIsNone(error.exception.__context__)

    def test_scan_limit_includes_ignored_entries(self):
        for i in range(3):
            self.write(f"commands/{i}.txt", b"")
        with patch.object(plugin_scan, "_MAX_ENTRIES", 2), self.assertRaises(ValueError):
            inspect_package(self.root)


if __name__ == "__main__":
    unittest.main()
