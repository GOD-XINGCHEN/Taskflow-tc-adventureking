"""Offline tests for the host-specific TaskFlow plugin files."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).parent
if (HERE / 'harness_native.py').is_file():
    MODULE_DIRS = [str(HERE)]
else:
    MODULE_DIRS = [str(HERE.parent / 'tools'), str(HERE.parent / 'p1/codex/plugins/taskflow/src')]
with patch.object(sys, 'path', MODULE_DIRS + sys.path):
    from harness_native import native_files


BASE = Path('C:/' if os.name == 'nt' else '/')
COMMAND = str(BASE / '开发 工具' / ('python.exe' if os.name == 'nt' else 'python3.13'))
SCRIPT = str(BASE / '本机 插件' / 'src' / 'server.py')
WORKSPACE = str(BASE / '测试 项目')
VERSION = '2.7.4'
BODY = '# 使用说明\n\n先确认工作区。\n\n---\n\n保留正文。\n'.encode()
SKILL = b'---\nname: taskflow\ndescription: "plan --- verify"\n---\n\n' + BODY


class NativeFilesTests(unittest.TestCase):
    def generate(self, host, *, profile='team-1', skill=SKILL):
        args = ['-I', '-B', '-X', 'utf8', SCRIPT, '--harness', host, '--root', WORKSPACE]
        if profile is not None:
            args.extend(['--profile', profile])
        original = args.copy()
        files = native_files(host, COMMAND, args, VERSION, skill)
        self.assertEqual(args, original)

        decoded = {}
        for name, content in files.items():
            self.assertIsInstance(content, bytes, name)
            if name.endswith('.json'):
                self.assertTrue(content.endswith(b'\n'), name)
                decoded[name] = json.loads(content.decode('utf-8'))
            else:
                decoded[name] = content
        return decoded, original

    def check_manifest(self, manifest, **extra):
        description = manifest.pop('description')
        self.assertIsInstance(description, str)
        self.assertTrue(description.strip())
        self.assertEqual(manifest, {'name': 'taskflow', 'version': VERSION, **extra})

    def test_qoder_and_buddy_plugins(self):
        for host, config, script in (
            ('qoder', '.mcp.json', '${QODER_PLUGIN_ROOT}/src/server.py'),
            ('workbuddy', 'mcp.json', '${CODEBUDDY_PLUGIN_ROOT}/src/server.py'),
            ('codebuddy', 'mcp.json', '${CODEBUDDY_PLUGIN_ROOT}/src/server.py'),
        ):
            with self.subTest(host=host):
                files, args = self.generate(host)
                self.check_manifest(files.pop(f'.{host}-plugin/plugin.json'))
                server = {'command': COMMAND, 'args': [*args[:4], script, *args[5:]]}
                expected = {config: {'mcpServers': {'taskflow': server}}}
                if host in ('workbuddy', 'codebuddy'):
                    expected[f'.{host}/mcp.json'] = {
                        'mcpServers': {'taskflow': {'command': COMMAND, 'args': args}},
                    }
                self.assertEqual(files, expected)

    def test_kimi_path_command_and_absolute_fallbacks(self):
        files, args = self.generate('kimi')
        server = {
            'command': 'python.exe' if os.name == 'nt' else 'python3',
            'cwd': './',
            'args': [*args[:4], './src/server.py', *args[5:]],
        }
        self.check_manifest(files.pop('kimi.plugin.json'), skills='./skills/',
                            mcpServers={'taskflow': server})
        fallback = {'mcpServers': {'taskflow': {'command': COMMAND, 'args': args}}}
        self.assertEqual(files, {'.kimi-code/mcp.json': fallback, '.kimi/mcp.json': fallback})

    def test_qwen_extension_and_context(self):
        files, args = self.generate('qwen')
        server = {
            'command': COMMAND,
            'args': [*args[:4], '${extensionPath}/src/server.py', *args[5:]],
        }
        self.assertEqual(files, {
            'qwen-extension.json': {
                'name': 'taskflow', 'version': VERSION, 'contextFileName': 'QWEN.md',
                'mcpServers': {'taskflow': server},
            },
            'QWEN.md': BODY,
        })

    def test_qwen_preserves_markdown_and_line_endings(self):
        for skill, expected in (
            (SKILL.replace(b'\n', b'\r\n'), BODY.replace(b'\n', b'\r\n')),
            (BODY, BODY),
            (b'---\nno closing delimiter\n', b'---\nno closing delimiter\n'),
        ):
            with self.subTest(skill=skill):
                files, _ = self.generate('qwen', skill=skill)
                self.assertEqual(files['QWEN.md'], expected)

    def test_without_profile(self):
        files, args = self.generate('workbuddy', profile=None)
        for path in ('mcp.json', '.workbuddy/mcp.json'):
            self.assertEqual(files[path]['mcpServers']['taskflow']['args'][5:], args[5:])

    def test_unknown_host(self):
        with self.assertRaises(ValueError):
            self.generate('unknown')


if __name__ == '__main__':
    unittest.main()
