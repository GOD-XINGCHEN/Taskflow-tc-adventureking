import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


_test_file = Path(__file__).resolve()
_src = _test_file.parent
if not (_src / 'skill_source.py').is_file():
    _src = _test_file.parents[1] / 'p1/codex/plugins/taskflow/src'
if _src.is_dir():
    sys.path.insert(0, str(_src))

from planner import Refusal
from skill_source import read_skill


class ReadSkillTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.skill = self.root / 'SKILL.md'

    def assertRefused(self, path):
        with self.assertRaises(Refusal) as caught:
            read_skill(path)
        self.assertRegex(str(caught.exception), r'\Askill_[a-z_]+\Z')

    def test_plugin_preserves_complete_text(self):
        folder = self.root / '.codex' / 'skills' / 'sample'
        folder.mkdir(parents=True)
        text = (
            "---\r\nname: 'demo'\r\n"
            'description: "\u8bf4\u660e: one # two"\r\n'
            "metadata:\r\n  name: nested\r\n---\r\n"
            "# Heading\r\nname: body\r\n\r\n"
        )
        skill = folder / 'SKILL.md'
        skill.write_bytes(text.encode('utf-8-sig'))
        (folder / 'other.md').write_bytes(b'\xff')
        (folder / 'run.py').write_bytes(b'raise AssertionError')
        expected = dict(name='demo', description='\u8bf4\u660e: one # two', text=text)
        with patch.object(Path, 'iterdir', side_effect=AssertionError):
            self.assertEqual(read_skill(folder), expected)
            self.assertEqual(read_skill(skill), expected)

    def test_plain_skill_uses_parent_name(self):
        text = '# Instructions\n---\nname: body\n---\n'
        self.skill.write_bytes(text.encode())
        self.assertEqual(read_skill(self.skill), dict(name=self.root.name, description='', text=text))

    def test_command_requires_explicit_selection(self):
        command = self.root / 'build.docs.md'
        text = "---\nname: ''\ndescription: Build: docs\n---\nRun."
        command.write_bytes(text.encode())
        nested = self.root / 'nested'
        nested.mkdir()
        (nested / 'SKILL.md').write_bytes(b'Other skill')
        self.assertRefused(self.root)
        self.assertEqual(read_skill(command), dict(name='build.docs', description='Build: docs', text=text))

    def test_byte_limit_includes_bom_and_multibyte_text(self):
        text = 'a' * (96*1024 - 5) + '\xe9'
        data = text.encode('utf-8-sig')
        self.skill.write_bytes(data)
        self.assertEqual(read_skill(self.skill)['text'], text)
        self.skill.write_bytes(data + b'!')
        self.assertRefused(self.skill)

    def test_metadata_limits_and_invalid_headers(self):
        name = 'n' * 128
        description = 'd' * 1024
        text = f'---\nname: {name}\ndescription: {description}\n---\nBody'
        self.skill.write_bytes(text.encode())
        self.assertEqual(read_skill(self.skill), dict(name=name, description=description, text=text))
        for header in (f'name: {name}x', f'description: {description}x',
                       'name: "unfinished', 'name: a\nname: b', 'description: |'):
            with self.subTest(length=len(header)):
                self.skill.write_bytes(f'---\n{header}\n---\nBody'.encode())
                self.assertRefused(self.skill)
        self.skill.write_bytes(b'---\nname: incomplete\n')
        self.assertRefused(self.skill)

    def test_multiline_descriptions(self):
        for header,expected in [('>-\n  One\n  two','One two'),('|\n  One\n  two','One\ntwo'),
                                ("'One\n  two'",'One two')]:
            self.skill.write_text(f'---\ndescription: {header}\nname: demo\n---\nContent','utf8')
            self.assertEqual(read_skill(self.skill)['description'],expected)

    def test_invalid_text_and_sensitive_content(self):
        for data in (b'', b' \r\n\t', b'\xef\xbb\xbf', b'bad\x00text', b'\xff',
                     b'password = "dummy"', b'api_key: dummy', b'Bearer ' + b'x' * 16,
                     b'---\nname: sk-' + b'x' * 24 + b'\n---\nBody'):
            with self.subTest(length=len(data)):
                self.skill.write_bytes(data)
                self.assertRefused(self.skill)

    def test_missing_wrong_type_and_sensitive_names(self):
        self.assertRefused(self.root / 'missing-private-path.md')
        for name in ('run.py', 'notes.txt', 'credentials.md', '.env.md', 'private-key.md'):
            path = self.root / name
            path.write_bytes(b'Harmless text')
            self.assertRefused(path)
        self.skill.mkdir()
        self.assertRefused(self.root)

    def test_multiple_hard_links(self):
        self.skill.write_bytes(b'Body')
        alias = self.root / 'alias.md'
        try:
            alias.hardlink_to(self.skill)
        except (OSError, NotImplementedError):
            self.skipTest('Hard links unavailable')
        self.assertRefused(self.root)
        self.assertRefused(alias)

    def test_file_and_ancestor_symlinks(self):
        folder = self.root / 'real' / 'nested'
        folder.mkdir(parents=True)
        source = folder / 'SKILL.md'
        source.write_bytes(b'Body')
        redirect = self.root / 'redirect'
        try:
            self.skill.symlink_to(source)
            redirect.symlink_to(folder.parent, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('Symbolic links unavailable')
        self.assertRefused(self.root)
        self.assertRefused(self.skill)
        self.assertRefused(redirect / 'nested' / 'SKILL.md')

    def test_junction_in_parent_chain(self):
        self.skill.write_bytes(b'Body')
        with patch.object(Path, 'is_junction', lambda path: path == self.root):
            self.assertRefused(self.skill)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'Requires named pipes')
    def test_fifo(self):
        os.mkfifo(self.skill)
        self.assertRefused(self.skill)


if __name__ == '__main__':
    unittest.main()
