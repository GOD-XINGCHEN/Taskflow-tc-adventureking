"""Exercise the static scanner without touching installed plugins or user settings."""

import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


_SOURCE = Path(__file__).with_name("plugin_scan.py")
if not _SOURCE.is_file():
    _SOURCE = _SOURCE.parent.parent / "p1/codex/plugins/taskflow/src/plugin_scan.py"
_SPEC = importlib.util.spec_from_file_location("plugin_scan", _SOURCE)
scanner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scanner)

_ROOT = Path.cwd() / "sample"
_LOCAL = {"command": "python", "args": ["main.py"]}


def preview(files, *, links=(), hardlinks=(), root=_ROOT):
    """Model only filesystem operations, leaving parsing and path checks intact."""
    contents = {root / name: value for name, value in files.items()}
    links = {root / name for name in links}
    hardlinks = {root / name for name in hardlinks}

    class PackagePath(type(root)):
        def resolve(self, strict=False):
            if self != root:
                raise AssertionError(self)
            return self

        def lstat(self):
            if not self.is_relative_to(root):
                raise AssertionError(self)
            if self in links:
                mode = stat.S_IFLNK
            elif self in contents:
                mode = stat.S_IFREG
            elif self == root or any(self in path.parents for path in contents):
                mode = stat.S_IFDIR
            else:
                raise FileNotFoundError
            return SimpleNamespace(st_mode=mode, st_nlink=2 if self in hardlinks else 1)

        def open(self, mode):
            if mode != "rb" or self.name == "SKILL.md":
                raise AssertionError(self)
            value = contents[self]
            if not isinstance(value, str):
                value = json.dumps(value)
            return io.BytesIO(value.encode("utf-8"))

    with patch.object(scanner, "Path", PackagePath):
        return scanner.inspect_package(root)


class HarnessDiscoveryTests(unittest.TestCase):
    def test_project_formats_and_unsupported_transports(self):
        for name, section, host in (
            ('.comate/mcp.json','mcpServers','comate'),
            ('.qoder/settings.local.json','mcpServers','qoder'),
            ('.qoder-cn/mcp.json','mcpServers','qoder-cn'),
            ('.continue/mcpServers/mcp.json','mcpServers','continue'),
            ('.devin/mcp_config.json','mcpServers','devin'),
            ('.agents/mcp_config.json','mcpServers','antigravity'),
            ('settings.json','context_servers','zed'),
            ('.zed/settings.json','context_servers','zed'),
        ):
            with self.subTest(name=name):
                result = preview({name:{section:{'local':_LOCAL,'remote':{'url':'https://invalid.test'}}},
                                  'main.py':''})
                self.assertEqual(result['host'],host)
                self.assertEqual(result['servers'],{'local':_LOCAL})
                self.assertEqual(result['unsupported'],['remote'])

        result = preview({'.kilo/kilo.jsonc':'{/*kilo*/"mcp":{"one":{"type":"local",'
                          '"command":["python","main.py"],},"two":{"type":"remote"}}}', 'main.py':''})
        self.assertEqual(result['servers'],{'one':_LOCAL})
        self.assertEqual(result['unsupported'],['two'])

    def test_user_roots_and_empty_antigravity_file(self):
        # Real directory layout, but never inspect this machine's home or launch tools.
        with patch.object(sys,'path',[str(_SOURCE.parent),*sys.path]):
            import plugin_catalog_cli as cli
        with tempfile.TemporaryDirectory() as path:
            home = Path(path).resolve()
            custom = home/'custom-kimi'
            skill = 'skills/local/SKILL.md'
            cache = home/'.codebuddy/plugins/cache/publisher/tool/0.2'
            for root in (home/'.qoder', home/'.workbuddy', home/'.gemini/config',
                         custom, cache, home/'.qwen/extensions/demo', home/'ignored'):
                (root/skill).parent.mkdir(parents=True)
                (root/skill).write_text('Offline support','utf8')
            (home/'.gemini/config/mcp_config.json').touch()
            settings = home/'.kiro/settings'
            settings.mkdir(parents=True)
            (settings/'mcp.json').write_text(json.dumps({
                'mcpServers':{'one':{'transport':'stdio','command':'python'}}}),'utf8')
            with patch.dict(os.environ,CODEX_HOME='',KIMI_CODE_HOME=str(custom),XDG_CONFIG_HOME=''):
                entries = {Path(row['path']):row for row in cli.preview(cli.installed(home))}
            self.assertNotIn(home/'ignored',entries)
            self.assertEqual(entries[settings]['servers'],['one'])
            self.assertEqual(entries[settings]['host'],'qcoder')
            for root in (home/'.qoder', home/'.workbuddy', home/'.gemini/config',
                         custom, cache, home/'.qwen/extensions/demo'):
                self.assertEqual(entries[root]['skills'],['local'])

    def test_manifests_and_root_expansion(self):
        for path, host, token in (
            (".qoder-plugin/plugin.json", "qoder", "${QODER_PLUGIN_ROOT}"),
            (".codebuddy-plugin/plugin.json", "codebuddy", "${CODEBUDDY_PLUGIN_ROOT}"),
            (".workbuddy-plugin/plugin.json", "workbuddy", "${CODEBUDDY_PLUGIN_ROOT}"),
            ("kimi.plugin.json", "kimi", None),
            (".kimi-plugin/plugin.json", "kimi", None),
            ("qwen-extension.json", "qwen", "${extensionPath}"),
        ):
            with self.subTest(path=path):
                prefix = token or "."
                expected = str(_ROOT) if token else "."
                server = {"command": prefix + "/run", "args": ["--file=" + prefix + "/main.py"]}
                result = preview({path: {"name": "demo", "mcpServers": {"local": server}}})
                self.assertEqual(result["host"], host)
                self.assertEqual(result["name"], "demo")
                self.assertEqual(result["servers"], {"local": {
                    "command": expected + "/run", "args": ["--file=" + expected + "/main.py"],
                }})
                self.assertEqual(result["unsupported"], [])

    def test_buddy_alias_in_references_and_shared_mcp(self):
        for host in ("codebuddy", "workbuddy"):
            with self.subTest(host=host):
                result = preview({
                    f".{host}-plugin/plugin.json": {"mcpServers": "./config/local.json"},
                    "config/local.json": {"mcpServers": {"one": {
                        "command": "${PLUGIN_ROOT}/run", "args": ["${CODEBUDDY_PLUGIN_ROOT}/a"],
                    }}},
                    ".mcp.json": {"two": {"command": "${PLUGIN_ROOT}/run"}},
                    f".{host}/mcp.json": {"mcpServers": {
                        "three": {"command": "${CODEBUDDY_PLUGIN_ROOT}/run"},
                        "foreign": {"command": "${QODER_PLUGIN_ROOT}/run"},
                    }},
                })
                self.assertEqual(result["unsupported"], ["foreign"])
                self.assertEqual(result["servers"], {
                    "one": {"command": f"{_ROOT}/run", "args": [f"{_ROOT}/a"]},
                    "two": {"command": f"{_ROOT}/run", "args": []},
                    "three": {"command": f"{_ROOT}/run", "args": []},
                })

    def test_manifest_priority_and_token_scope(self):
        result = preview({
            ".codex-plugin/plugin.json": {"name": "first"},
            ".qoder-plugin/plugin.json": {"name": "second", "mcpServers": {
                "qoder": {"command": "${QODER_PLUGIN_ROOT}/run"},
                "foreign": {"command": "${PLUGIN_ROOT}/run"},
            }},
            "qwen-extension.json": {"mcpServers": "./qwen.json"},
            "qwen.json": {"servers": {"qwen": {"command": "${extensionPath}/run"}}},
            ".mcp.json": {"mcpServers": {
                "codex": {"command": "${CODEX_PLUGIN_ROOT}/run"},
                "wrong": {"command": "${QODER_PLUGIN_ROOT}/run"},
            }},
        })
        self.assertEqual((result["host"], result["name"]), ("codex", "first"))
        self.assertEqual(result["unsupported"], ["foreign", "wrong"])
        self.assertEqual(result["servers"], {
            name: {"command": f"{_ROOT}/run", "args": []}
            for name in ("codex", "qoder", "qwen")
        })

    def test_both_kimi_manifests_keep_first_name_and_merge(self):
        result = preview({
            "kimi.plugin.json": {"name": "first", "mcpServers": {"one": _LOCAL}},
            ".kimi-plugin/plugin.json": {"name": "second", "mcpServers": {"two": _LOCAL}},
        })
        self.assertEqual(result["name"], "first")
        self.assertEqual(result["servers"], {"one": _LOCAL, "two": _LOCAL})

    def test_settings_only_read_mcp_servers(self):
        for path, host in (
            (".kiro/settings/mcp.json", "kiro"),
            (".workbuddy/mcp.json", "workbuddy"),
            (".codebuddy/mcp.json", "codebuddy"),
            (".kimi-code/mcp.json", "kimi"),
            (".kimi/mcp.json", "kimi"),
            (".qwen/settings.json", "qwen"),
            (".factory/mcp.json", "droid"),
            (".roo/mcp.json", "roo"),
            (".kilocode/mcp.json", "kilocode"),
            ("mcp_config.json", "windsurf"),
            ("cline_mcp_settings.json", "cline"),
            ("claude_desktop_config.json", "claude-desktop"),
        ):
            with self.subTest(path=path):
                settings = {"servers": {"unrelated": _LOCAL}, "other": _LOCAL}
                empty = preview({path: settings})
                self.assertEqual(empty["servers"], {})
                self.assertEqual(empty["unsupported"], [])
                settings["mcpServers"] = {"good": _LOCAL, "off": dict(_LOCAL, enabled=False)}
                result = preview({path: settings})
                self.assertEqual(result["host"], host)
                self.assertEqual(result["servers"], {"good": _LOCAL})
                self.assertEqual(result["unsupported"], ["off"])

    def test_qcoder_transport_is_scoped_to_kiro_settings(self):
        stdio = dict(_LOCAL, transport="stdio")
        result = preview({
            ".kiro/settings/mcp.json": {"mcpServers": {
                "explicit": stdio, "implicit": _LOCAL,
                "remote": dict(_LOCAL, transport="sse"),
                "null": dict(_LOCAL, transport=None),
                "mixed": dict(stdio, type="http"),
                "extra": dict(stdio, env={}),
            }},
            ".roo/mcp.json": {"mcpServers": {"other": stdio}},
        })
        self.assertEqual(result["host"], "qcoder")
        self.assertEqual(result["servers"], {"explicit": _LOCAL, "implicit": _LOCAL})
        self.assertEqual(result["unsupported"], ["extra", "mixed", "null", "other", "remote"])
        self.assertEqual(preview({"mcp.json": {"plain": stdio}})["unsupported"], ["plain"])

    def test_settings_referenced_by_manifest_still_use_strict_format(self):
        result = preview({
            "qwen-extension.json": {"mcpServers": ".qwen/settings.json"},
            ".qwen/settings.json": {"servers": {"unrelated": _LOCAL}},
            ".kiro/settings/mcp.json": {"mcpServers": {"ok": _LOCAL}},
        })
        self.assertEqual(result["host"], "qwen")
        self.assertEqual(result["servers"], {"ok": _LOCAL})
        self.assertEqual(result["unsupported"], [])

    def test_shared_settings_use_first_reference_only(self):
        path = ".kiro/settings/mcp.json"
        result = preview({
            ".qoder-plugin/plugin.json": {"mcpServers": "./" + path},
            ".codebuddy-plugin/plugin.json": {"mcpServers": path},
            path: {"mcpServers": {
                "shared": {"transport": "stdio", "command": "${QODER_PLUGIN_ROOT}/run"},
            }},
        })
        self.assertEqual(result["host"], "qoder")
        self.assertEqual(result["servers"], {"shared": {"command": f"{_ROOT}/run", "args": []}})
        self.assertEqual(result["unsupported"], [])

    def test_unsafe_services_expose_only_names(self):
        rejected = {
            "disabled": {"disabled": True},
            "off": {"enabled": False},
            "number": {"enabled": 1},
            "env": {"env": {"DATA": "sensitive"}},
            "headers": {"headers": {}},
            "cwd": {"cwd": "."},
            "url": {"url": "https://example.invalid"},
            "sse": {"type": "sse"},
            "unknown": {"autoApprove": ["sensitive"]},
            "launcher": {"command": "env"},
            "root-launcher": {"command": "${PLUGIN_ROOT}/bin/env"},
            "shell-variable": {"command": "cmd", "args": ["/c", "echo !DATA!"]},
            "inline-token": {"command": "python", "args": ["--token=sensitive"]},
            "network": {"command": "https://example.invalid"},
            "variable": {"command": "${HOME}/run"},
            "percent": {"args": ["%TEMP%"]},
            "credential": {"args": ["--api-key=sensitive"]},
            "escape": {"command": "${PLUGIN_ROOT}/../run"},
            "traversal": {"args": [r"${CODEBUDDY_PLUGIN_ROOT}\..\run"]},
            "share": {"command": r"\\host\share\run"},
            "bad-args": {"args": ["a"] * 129},
            "bad-timeout": {"timeout": True},
        }
        mapping = {key: dict(command="sensitive") | spec for key, spec in rejected.items()}
        mapping["ok"] = dict(_LOCAL, enabled=True, type="stdio", timeout=5)
        result = preview({".workbuddy-plugin/plugin.json": {"mcpServers": mapping}})
        self.assertEqual(result["servers"], {"ok": _LOCAL})
        self.assertEqual(result["unsupported"], sorted(rejected))
        self.assertNotIn("sensitive", json.dumps(result))

    def test_conflicts_and_rejections_cannot_be_reintroduced(self):
        result = preview({
            ".codebuddy-plugin/plugin.json": {"mcpServers": {
                "same": {"command": "${PLUGIN_ROOT}/run"}, "conflict": _LOCAL,
                "unsafe": _LOCAL, "early": dict(_LOCAL, disabled=True),
            }},
            ".workbuddy/mcp.json": {"mcpServers": {
                "same": {"command": "${CODEBUDDY_PLUGIN_ROOT}/run"},
                "conflict": {"command": "node"}, "unsafe": dict(_LOCAL, headers={}),
            }},
            "claude_desktop_config.json": {"mcpServers": {
                "conflict": _LOCAL, "unsafe": _LOCAL, "early": _LOCAL,
            }},
        })
        self.assertEqual(result["servers"], {"same": {"command": f"{_ROOT}/run", "args": []}})
        self.assertEqual(result["unsupported"], ["conflict", "early", "unsafe"])

    def test_links_and_hardlinks_do_not_bypass_path_checks(self):
        result = preview({
            ".qoder-plugin/plugin.json": {"mcpServers": {
                "parent": {"command": "${QODER_PLUGIN_ROOT}/bin/run"},
                "file": {"command": "python", "args": ["${QODER_PLUGIN_ROOT}/main.py"]},
            }},
            "bin/run": "", "main.py": "",
            ".factory/mcp.json": {"mcpServers": {"hidden": _LOCAL}},
            "mcp_config.json": {"mcpServers": {"hidden": _LOCAL}},
        }, links=("bin", ".factory"), hardlinks=("main.py", "mcp_config.json"))
        self.assertEqual(result["servers"], {})
        self.assertEqual(result["unsupported"], ["file", "parent"])

    def test_invalid_input_keeps_generic_error_and_limits(self):
        for files in (
            {".qwen/settings.json": {"mcpServers": []}},
            {".roo/mcp.json": '{"mcpServers": {}, "mcpServers": {}}'},
            {"kimi.plugin.json": " " * (512 * 1024) + "{}"},
            {"qwen-extension.json": {"mcpServers": "../outside.json"}},
            {".qoder-plugin/plugin.json": {"mcpServers": "missing.json"}},
            {".kimi/mcp.json": {"mcpServers": {str(i): _LOCAL for i in range(512)}},
             ".factory/mcp.json": {"mcpServers": {"extra": _LOCAL}}},
        ):
            with self.subTest(paths=list(files)):
                with self.assertRaisesRegex(ValueError, "^Invalid or oversized plugin package$") as err:
                    preview(files)
                self.assertIsNone(err.exception.__context__)

    def test_legacy_formats_and_skill_preview(self):
        result = preview({
            "config.toml": '[mcp_servers.codex]\ncommand = "python"\nargs = ["main.py"]',
            "opencode.jsonc": '{"mcp":{"oc":{"type":"local","command":["python","main.py"],}}}',
            ".vscode/mcp.json": '{// comment\n"servers":{"vs":{"command":"python","args":["main.py"]}}}',
            "SKILL.md": "must never be read",
        }, root=Path.cwd() / ".codex")
        self.assertEqual(result["host"], "codex")
        self.assertEqual(result["servers"], {"codex": _LOCAL, "oc": _LOCAL, "vs": _LOCAL})
        self.assertEqual(result["skills"], {".codex": "SKILL.md"})


if __name__ == "__main__":
    unittest.main()
