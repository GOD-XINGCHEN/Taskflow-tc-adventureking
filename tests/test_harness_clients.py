"""Offline checks for standalone TaskFlow MCP client files."""

import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
TOOLS = HERE if (HERE / 'harness_clients.py').is_file() else HERE.parent / 'tools'
sys.path.insert(0, str(TOOLS))
try:
    from harness_clients import client_files
finally:
    sys.path.pop(0)


COMMAND = r'C:\程序 Files\Python #3 [本地]\python.exe'
SERVER = r'D:\插件 & tools/TaskFlow #1\src\server.py'
WORKSPACE = '/项目 🧪/a: b #tag/[x] {y} & *alias/带"引号"的目录'


def launch_args(host, profile):
    args = ['-I', '-B', '-X', 'utf8', SERVER, '--harness', host, '--root', WORKSPACE]
    if profile is not None:
        args.extend(['--profile', profile])
    return args


class ClientFilesTests(unittest.TestCase):
    def render(self, host, filename, args):
        original = args.copy()
        files = client_files(host, COMMAND, args)
        self.assertEqual(args, original)
        self.assertIn(filename, files)
        data = files[filename]
        self.assertIsInstance(data, bytes)
        text = data.decode('utf-8')
        self.assertTrue(text.endswith('\n'))
        self.assertFalse(text.endswith('\n\n'))
        self.assertNotIn('\r', text)
        return text

    def test_json_clients(self):
        ordinary = {
            'kiro': '.kiro/settings/mcp.json',
            'cline': 'cline_mcp_settings.json',
            'windsurf': 'mcp_config.json',
            'comate': '.comate/mcp.json',
            'qoder-cn': '.qoder-cn/mcp.json',
            'devin': '.devin/mcp_config.json',
            'continue': '.continue/mcpServers/mcp.json',
            'trae': 'mcp.json',
            'roo': '.roo/mcp.json',
            'kilocode': '.kilocode/mcp.json',
            'claude-desktop': 'claude_desktop_config.json',
        }
        cases = [(host, path, 'mcpServers', {}) for host, path in ordinary.items()]
        cases.extend([
            ('qcoder', '.kiro/settings/mcp.json', 'mcpServers', {'transport': 'stdio'}),
            ('droid', '.factory/mcp.json', 'mcpServers', {'type': 'stdio'}),
            ('zed', 'settings.json', 'context_servers', {}),
        ])
        for host, filename, section, fields in cases:
            for profile in (None, 'team-1'):
                with self.subTest(host=host, profile=profile):
                    args = launch_args(host, profile)
                    text = self.render(host, filename, args)
                    server = {'command': COMMAND, 'args': args, **fields}
                    self.assertEqual(json.loads(text), {section: {'taskflow': server}})

    def test_continue_block_and_quoted_scalars(self):
        for profile in (None, 'team-1'):
            with self.subTest(profile=profile):
                args = launch_args('continue', profile)
                args[args.index('--root') + 1] += '/!\t"\\\n  - name: injected\r\x85\u2028\u2029'
                text = self.render('continue', 'alternatives/taskflow.yaml', args)
                lines = text.splitlines()
                self.assertEqual(lines[:7], [
                    'name: "TaskFlow"',
                    'version: "1.0.0"',
                    'schema: "v1"',
                    'mcpServers:',
                    '  - name: "taskflow"',
                    '    command: ' + json.dumps(COMMAND, ensure_ascii=False),
                    '    args:',
                ])
                self.assertEqual(len(lines), 7 + len(args))
                for line, arg in zip(lines[7:], args, strict=True):
                    self.assertTrue(line.startswith('      - "'), line)
                    self.assertEqual(json.loads(line.removeprefix('      - ')), arg)

    def test_continue_empty_args_is_an_array(self):
        text = self.render('continue', 'alternatives/taskflow.yaml', [])
        self.assertTrue(text.endswith('\n    args: []\n'))

    def test_unknown_host(self):
        args = launch_args('unknown', None)
        original = args.copy()
        with self.assertRaises(ValueError):
            client_files('unknown', COMMAND, args)
        self.assertEqual(args, original)


if __name__ == '__main__':
    unittest.main()
