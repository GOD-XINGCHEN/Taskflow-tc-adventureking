"""Interrupt synthetic offline installs and builds without touching host profiles."""
from contextlib import chdir
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]

# Die inside the operation, bypassing Python exception handlers and finally blocks.
INTERRUPT = """
import os, runpy, shutil, sys
from pathlib import Path
point, sys.argv = sys.argv[1], sys.argv[2:]
dest = Path(sys.argv[2])
copyfile, replace = shutil.copyfile, os.replace
if point == 'journal':
    os.fsync = lambda fd: os._exit(73)
def copy(src, dst):
    if point == 'copy' and Path(src).name == 'payload':
        Path(dst).write_bytes(b'part')
        os._exit(73)
    return copyfile(src, dst)
def publish(src, dst):
    replace(src, dst)
    if Path(dst) == dest/point:
        os._exit(73)
shutil.copyfile, os.replace = copy, publish
runpy.run_path(sys.argv[0], run_name='__main__')
"""


class InstallerRegression(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bundle = self.base/'bundle'
        self.bundle.mkdir()
        self.installer = self.bundle/'install.py'
        self.installer.write_bytes((ROOT/'windows/install.py').read_bytes())
        self.dest = self.base/'installed'
        self.project = self.base/'project'
        self.project.mkdir()
        self.data = self.base/'data'
        self.options = ('--workspace', self.project, '--data', self.data)
        self.package('A')

    def package(self, version):
        hashes = {}
        for name in ('first', 'src/payload'):
            path = self.bundle/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'partial payload '+version.encode())
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.bundle/'bundle.json').write_text(json.dumps(dict(version=version, sha256=hashes)))

    def command(self, action, *args, stop=None, fail=False):
        hook = ['-c', INTERRUPT, stop] if stop else []
        result = subprocess.run([sys.executable, '-I', '-B', *hook, str(self.installer),
                                 action, self.dest, *args], capture_output=True, timeout=20)
        if fail:
            self.assertNotEqual(result.returncode, 0)
        else:
            self.assertEqual(result.returncode, 73 if stop else 0, result.stderr)
        return result

    def tree(self):
        return {p.relative_to(self.dest): p.read_bytes() if p.is_file() else None
                for p in self.dest.rglob('*')}

    def metadata(self):
        return json.loads((self.dest/'install.json').read_bytes())

    def test_early_exit_cannot_leave_an_invalid_live_journal(self):
        self.command('install', *self.options, stop='journal')
        self.assertEqual(self.tree(), {})
        self.command('install', *self.options)
        self.command('verify')

    def test_repair_before_journal_needs_original_options(self):
        self.command('install', *self.options, stop='journal')
        for args in ((), self.options[:2], self.options[2:]):
            result = self.command('repair', *args, fail=True)
            self.assertIn(b'original --workspace and --data', result.stderr)
            self.assertEqual(self.tree(), {})
        self.command('repair', *self.options)
        self.command('verify')
        self.assertEqual(self.metadata()['workspace'], str(self.project))
        self.assertEqual(self.metadata()['data'], str(self.data))

    def test_verify_checks_entire_registration(self):
        self.command('install', *self.options)
        target = self.dest/'.agents/plugins/marketplace.json'
        original = target.read_bytes()
        for field, bad in [('name',''), ('policy',{}), ('category','other')]:
            with self.subTest(field=field):
                registry = json.loads(original)
                registry['plugins'][0][field] = bad
                target.write_text(json.dumps(registry), encoding='utf8')
                self.command('verify', fail=True)
        target.write_bytes(original)
        self.command('verify')

    def test_registration_paths_cannot_silently_redirect_upgrade(self):
        self.command('install', *self.options)
        record = self.dest/'install.json'
        other = self.base/'other'
        other.mkdir()
        original = record.read_bytes()
        for field in ('workspace','data'):
            damaged = json.loads(original)
            damaged[field] = str(other)
            record.write_text(json.dumps(damaged))
            before = self.tree()
            for action in ('verify','upgrade','repair'):
                with self.subTest(field=field,action=action):
                    self.assertIn(b'installation paths differ', self.command(action,fail=True).stderr)
                    self.assertEqual(self.tree(),before)
                    self.assertEqual(list(other.iterdir()),[])
        record.write_bytes(original)
        self.command('verify')
        runtime = self.dest/self.metadata()['active']/'dsh/runtime.json'
        runtime.write_bytes(b'broken')
        self.command('verify', fail=True)
        self.command('repair')
        self.command('verify')

    def test_retry_initial_copy(self):
        for action in ('install', 'repair'):
            with self.subTest(action=action):
                self.command('install', *self.options, stop='copy')
                self.command(action, *(self.options if action == 'install' else ()))
                self.command('verify')
                m = self.metadata()
                self.assertEqual((m['workspace'], m['data']), (str(self.project), str(self.data)))
                self.assertEqual(len(m['releases']), 1)
                self.command('uninstall')
                self.assertFalse(self.dest.exists())

    def test_initial_repair_keeps_context_until_matching_retry(self):
        self.command('install', *self.options, stop='.agents/plugins/marketplace.json')
        pending = self.tree()
        self.command('verify', fail=True)
        self.package('B')
        self.command('repair', fail=True)
        self.assertEqual(self.tree(), pending)
        self.package('A')
        self.command('repair')
        self.command('verify')
        self.command('uninstall')

    def test_recovery_can_itself_be_interrupted(self):
        self.command('install', *self.options)
        original = self.tree()
        self.package('B')
        self.command('upgrade', stop='.agents/plugins/marketplace.json')
        self.command('verify', stop='mcp.json')
        self.command('verify')
        self.assertEqual(self.tree(), original)

    def test_live_writer_cannot_be_mistaken_for_a_crash(self):
        self.command('install', *self.options, stop='copy')
        original = self.tree()
        guard = runpy.run_path(str(self.installer))['install_guard']
        with guard(self.dest):
            self.command('repair', fail=True)
            self.assertEqual(self.tree(), original)
        self.command('repair')
        self.command('verify')

    def test_interrupted_entries_and_history(self):
        self.command('install', *self.options)
        original = self.tree()
        self.command('repair', stop='mcp.json')
        self.command('verify')
        self.assertEqual(self.tree(), original)
        self.package('B')
        for point in ('copy', 'mcp.json', '.agents/plugins/marketplace.json'):
            with self.subTest(point=point):
                self.command('upgrade', stop=point)
                self.command('verify')
                self.assertEqual(self.tree(), original)
        self.command('upgrade', stop='install.json')
        self.command('verify')
        self.assertEqual(self.metadata()['version'], 'B')
        upgraded = self.tree()
        self.command('rollback', stop='mcp.json')
        self.command('verify')
        self.assertEqual(self.tree(), upgraded)
        self.command('rollback')
        self.command('verify')
        self.assertEqual(self.metadata()['version'], 'A')
        self.assertEqual(len(self.metadata()['releases']), 2)
        self.command('uninstall')

    def test_refuse_unowned_or_damaged_transaction(self):
        self.dest.mkdir()
        foreign = self.dest/'bundle-0123456789ab'
        foreign.mkdir()
        self.command('install', *self.options, fail=True)
        self.assertTrue(foreign.is_dir())
        foreign.rmdir()
        self.command('install', *self.options, stop='copy')
        new = next(self.dest.glob('bundle-*'))
        extra = new/'unknown'
        extra.mkdir()
        original = self.tree()
        self.command('repair', fail=True)
        self.assertEqual(self.tree(), original)
        extra.rmdir()
        known = new/'first'
        saved = known.read_bytes()
        known.write_bytes(b'foreign')
        original = self.tree()
        self.command('repair', fail=True)
        self.assertEqual(self.tree(), original)
        known.write_bytes(saved)
        log = self.dest/'.taskflow-install.json'
        record = json.loads(log.read_bytes())
        record['transaction']['release']['dir'] = '../project'
        log.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        original = self.tree()
        self.command('install', *self.options, fail=True)
        self.assertEqual(self.tree(), original)
        self.assertTrue(self.project.is_dir())

    def test_changed_entry_blocks_recovery(self):
        self.command('install', *self.options)
        self.package('B')
        self.command('upgrade', stop='mcp.json')
        (self.dest/'mcp.json').write_bytes(b'foreign')
        original = self.tree()
        self.command('uninstall', fail=True)
        self.assertEqual(self.tree(), original)

    def test_upgrade_recovery_checks_shared_directories_before_cleanup(self):
        self.command('install', *self.options)
        original = self.tree()
        self.package('B')
        self.command('upgrade', stop='copy')
        for name in ('.agents/plugins/note.txt', '.agents/note.txt', 'note.txt'):
            with self.subTest(name=name):
                extra = self.dest/name
                extra.write_bytes(b'foreign')
                pending = self.tree()
                self.command('verify', fail=True)
                self.assertEqual(self.tree(), pending)
                extra.unlink()
        extra = self.dest/'bundle-0123456789ab'
        extra.mkdir()
        pending = self.tree()
        self.command('verify', fail=True)
        self.assertEqual(self.tree(), pending)
        extra.rmdir()
        self.command('verify')
        self.assertEqual(self.tree(), original)

    def test_upgrade_recovery_preserves_installed_releases_and_runtime_files(self):
        self.command('install', *self.options)
        first = self.dest/self.metadata()['active']
        self.package('B')
        self.command('upgrade')
        (first/'src/runtime.log').write_bytes(b'local')
        original = self.tree()
        self.package('C')
        for point in ('.agents/plugins/marketplace.json', 'install.json'):
            with self.subTest(point=point):
                self.command('upgrade', stop=point)
                extra = self.dest/'.agents/plugins/note.txt'
                extra.write_bytes(b'foreign')
                pending = self.tree()
                self.command('verify', fail=True)
                self.assertEqual(self.tree(), pending)
                extra.unlink()
                self.command('verify')
                if point == 'install.json':
                    self.assertEqual(self.metadata()['version'], 'C')
                    self.assertEqual((first/'src/runtime.log').read_bytes(), b'local')
                    self.assertFalse((self.dest/'.taskflow-install.json').exists())
                else:
                    self.assertEqual(self.tree(), original)


class BuildRegression(unittest.TestCase):
    def test_interrupt_retry_and_exclusive_output(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(chdir(base))
        for name in ('p1/codex/plugins/taskflow/src/board.html', 'windows/pack/dsh/package.json',
                     'windows/pack/codex/.codex-plugin/plugin.json', 'windows/install.py', 'README.md'):
            path = base/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'{}')
        runtime = base/'python.zip'
        with zipfile.ZipFile(runtime, 'w') as z:
            z.writestr('python.exe', b'offline')
        out = base/'dist/package.zip'
        server = SimpleNamespace(VERSION='A', tool=str, ops=[])
        self.enterContext(patch.dict(sys.modules, server=server))
        self.enterContext(patch.object(sys, 'argv', ['build.py', str(runtime), str(out)]))
        self.enterContext(patch.object(sys, 'path', sys.path.copy()))
        real_sha = hashlib.sha256
        archive = runtime.read_bytes()

        def checksum(data):
            if data == archive:
                return SimpleNamespace(hexdigest=lambda: '1e803610b140cbf69dfa2ceaaeb39651bef75a239c381289e827c30862a27b93')
            return real_sha(data)

        def build():
            with patch.object(hashlib, 'sha256', checksum):
                runpy.run_path(str(ROOT/'windows/build.py'), run_name='__main__')

        write = zipfile.ZipFile.writestr

        def interrupt(z, *args, **kwargs):
            write(z, *args, **kwargs)
            raise KeyboardInterrupt

        with patch.object(zipfile.ZipFile, 'writestr', interrupt), self.assertRaises(KeyboardInterrupt):
            build()
        self.assertEqual(list(out.parent.iterdir()), [])
        build()
        with zipfile.ZipFile(out) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(json.loads(z.read('bundle.json'))['version'], 'A')
        original = out.read_bytes()
        with self.assertRaises(FileExistsError):
            build()
        self.assertEqual(out.read_bytes(), original)
