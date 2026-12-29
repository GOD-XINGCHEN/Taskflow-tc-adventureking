"""Synthetic, offline installations. Never touch a user's actual profiles."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'p1/codex/plugins/taskflow/src'))
import beta_archive
from migrate import migrate, SCHEMA
from plugin_catalog_cli import installed, preview
from server import Workspaces


class HostRegression(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.base/'source'
        self.source.mkdir()
        with closing(sqlite3.connect(self.source/'ledger.db')) as db, db:
            for sql in SCHEMA:
                db.execute(sql)
            row = dict(id='run', phase='stopped', v=1, plan={})
            db.execute('insert into runs values (?,?,?)', ('run', 'session', json.dumps(row)))

    def test_archive_fails_closed_on_unreadable_nested_directory(self):
        logs = self.base/'archive'/'logs'
        logs.mkdir(parents=True)
        (logs/'a.txt').write_text('required')
        scan = os.scandir
        def restrict(path):
            if Path(path) == logs:
                raise PermissionError('cannot list logs')
            return scan(path)
        with patch.object(os,'scandir',side_effect=restrict):
            with self.assertRaisesRegex(PermissionError,'cannot list logs'):
                beta_archive.inventory(logs.parent)

    def verify_empty_target(self, dest):
        self.assertEqual(migrate(self.source, dest)['new'], 1)
        self.assertEqual(migrate(self.source, dest, apply=True)['imported'], 1)
        self.assertEqual(migrate(self.source, dest, apply=True)['imported'], 0)

    def test_before_codex_binding(self):
        dest = self.base/'codex'
        Workspaces(SimpleNamespace(store=dest, root=None, legacy_root=None)).db.close()
        self.verify_empty_target(dest)

    def test_offline_data_marker(self):
        dest = self.base/'offline'
        dest.mkdir()
        marker = dest/'.taskflow-data'
        marker.write_bytes(b'foreign')
        with self.assertRaisesRegex(ValueError, 'target_not_empty'):
            migrate(self.source, dest, apply=True)
        marker.write_bytes(b'')
        self.verify_empty_target(dest)
        self.assertEqual(marker.read_bytes(), b'')

    def test_existing_foreign_table(self):
        dest = self.base/'other'
        dest.mkdir()
        with closing(sqlite3.connect(dest/'ledger.db')) as db:
            db.execute('create table thread_roots(thread, root)')
        for apply in (False, True):
            with self.assertRaisesRegex(ValueError, 'target_not_taskflow'):
                migrate(self.source, dest, apply=apply)

    def test_foreign_runs_with_unbound_source(self):
        unbound = self.base/'unbound'
        Workspaces(SimpleNamespace(store=unbound, root=None, legacy_root=None)).db.close()
        for i, columns in enumerate(('id integer primary key, body text, elapsed real',
                                     'id text primary key, body text, owner text',
                                     'id integer primary key, owner text, body text',
                                     'id text, owner text, body text')):
            with self.subTest(columns=columns):
                foreign = self.base/str(i)
                foreign.mkdir()
                ledger = foreign/'ledger.db'
                with closing(sqlite3.connect(ledger)) as db:
                    db.execute('create table runs('+columns+')')
                original = ledger.read_bytes()
                for apply in (False, True):
                    with self.assertRaisesRegex(ValueError, 'target_not_taskflow'):
                        migrate(unbound, foreign, apply=apply)
                    self.assertEqual(ledger.read_bytes(), original)
                    with self.assertRaisesRegex(ValueError, 'not_taskflow_1x'):
                        migrate(foreign, self.base/'new', apply=apply)
                    self.assertFalse((self.base/'new').exists())

    def test_auxiliary_tables_cannot_silently_swap_columns(self):
        for i, sql in enumerate((
            'create table thread_roots(root text not null, thread text primary key)',
            'create table THREAD_ROOTS(root text not null, thread text primary key)',
            'create table panel_positions(run text primary key, sequence integer, v integer, position text)',
            'create table Panel_Positions(run text primary key, sequence integer, v integer, position text)',
        )):
            with self.subTest(table=sql):
                dest = self.base/('wrong-order-'+str(i))
                dest.mkdir()
                ledger = dest/'ledger.db'
                with closing(sqlite3.connect(ledger)) as db:
                    db.execute(SCHEMA[0])
                    db.execute(sql)
                before = ledger.read_bytes()
                for apply in (False, True):
                    with self.assertRaisesRegex(ValueError,'target_not_taskflow'):
                        migrate(self.source, dest, apply=apply)
                    self.assertEqual(ledger.read_bytes(), before)
                    with self.assertRaisesRegex(ValueError,'not_taskflow_1x'):
                        migrate(dest, self.base/'unused', apply=apply)
                    self.assertFalse((self.base/'unused').exists())

    def test_nonstandard_ledger_cannot_replace_another_run(self):
        for i, (columns, extra) in enumerate((
            ('id text primary key, owner text unique on conflict replace, body text', None),
            ('id text primary key collate nocase, owner text, body text', None),
            ('id text primary key desc, owner text, body text', None),
            ('id text primary key, owner text, body text', 'create unique index only_one on runs(owner)'),
            ('id text primary key, owner text, body text',
             'create trigger erase after insert on runs begin delete from runs where id != new.id; end'),
        )):
            with self.subTest(columns=columns, extra=extra):
                dest = self.base/('custom-'+str(i))
                dest.mkdir()
                ledger = dest/'ledger.db'
                row = ('old','session', json.dumps(dict(id='old',phase='delivered',v=1,plan={})))
                with closing(sqlite3.connect(ledger)) as db, db:
                    db.execute('create table runs('+columns+')')
                    db.execute('insert into runs values (?,?,?)', row)
                    if extra:
                        db.execute(extra)
                before = ledger.read_bytes()
                for apply in (False, True):
                    with self.assertRaisesRegex(ValueError, 'target_not_taskflow'):
                        migrate(self.source, dest, apply=apply)
                    self.assertEqual(ledger.read_bytes(), before)
                    with closing(sqlite3.connect(ledger)) as db:
                        self.assertEqual(db.execute('select * from runs').fetchall(), [row])

    def test_custom_key_semantics_and_without_rowid_refused_in_both_directions(self):
        for i, ddl in enumerate((
            (SCHEMA[0]+' without rowid',),
            (SCHEMA[0], 'create table thread_roots(thread text collate nocase,root text not null,'
                        'primary key(thread collate binary))'),
        )):
            dest = self.base/('unsupported-'+str(i))
            dest.mkdir()
            ledger = dest/'ledger.db'
            with closing(sqlite3.connect(ledger)) as db, db:
                for sql in ddl:
                    db.execute(sql)
                if i:
                    db.execute('insert into thread_roots values (?,?)', ('T1', str(self.base/'work')))
                    with closing(sqlite3.connect(self.source/'ledger.db')) as old, old:
                        old.execute('insert into thread_roots values (?,?)', ('t1', str(self.base/'work')))
            before = ledger.read_bytes()
            for apply in (False, True):
                with self.assertRaisesRegex(ValueError, 'target_not_taskflow'):
                    migrate(self.source, dest, apply=apply)
                self.assertEqual(ledger.read_bytes(), before)
                with self.assertRaisesRegex(ValueError, 'not_taskflow_1x'):
                    migrate(dest, self.base/'unused', apply=apply)
                self.assertFalse((self.base/'unused').exists())

    def test_empty_runs_only_ledger(self):
        early = self.base/'early'
        early.mkdir()
        with closing(sqlite3.connect(early/'ledger.db')) as db:
            db.execute(SCHEMA[0])
        empty = self.base/'empty'
        empty.mkdir()
        (empty/'ledger.db').touch()
        self.assertEqual(migrate(early, empty, apply=True)['runs'], 0)
        self.verify_empty_target(early)

    def test_custom_codex_home(self):
        home = self.base/'CodexData'
        home.mkdir()
        (home/'config.toml').write_text('[mcp_servers.demo]\ncommand="python"\n')
        with patch.dict(os.environ, CODEX_HOME=str(home), clear=True):
            entries = list(installed(self.base))
            self.assertIn(home, entries)
            self.assertEqual(preview([home])[0]['servers'], ['demo'])
        with patch.dict(os.environ, clear=True):
            self.assertEqual(preview([home]), [])

    def test_beta_archive_on_native_paths(self):
        source = self.base/'20260101-010101-abcdef'
        source.mkdir()
        state = dict(id=source.name, plan=dict(nodes=[dict(id='x')]), final='x',
                     tasks={'x':dict(status='done')}, events=[])
        (source/'state.json').write_text(json.dumps(state))
        data = self.base/'data'
        data.mkdir()
        (data/'.taskflow-data').touch()
        args = SimpleNamespace(run=source, output=None, archive=None)
        result = beta_archive.handle('archive-beta', args, data, self.base/'work', self.base/'install')
        self.assertIn(source.name, json.dumps(result))
        self.assertEqual(len(list((data/'beta-archives').glob('*/state.json'))), 1)

    def test_damaged_rollback_preserves_active_installation(self):
        bundle = self.base/'bundle'
        bundle.mkdir()
        installer = bundle/'install.py'
        installer.write_bytes((ROOT/'windows/install.py').read_bytes())
        project, dest = self.base/'project', self.base/'installed'
        project.mkdir()

        def command(action, *args):
            return subprocess.run([sys.executable, '-I', '-B', str(installer), action, dest, *args],
                                  capture_output=True, timeout=20)
        for version, action in (('A','install'), ('B','upgrade')):
            (bundle/'bundle.json').write_text(json.dumps(dict(version=version, sha256={})))
            result = command(action, '--workspace', project, '--data', self.base/'data')
            self.assertEqual(result.returncode, 0, result.stderr)
        files = [dest/path for path in ('install.json','mcp.json','.agents/plugins/marketplace.json')]
        original = [p.read_bytes() for p in files]
        old = dest/json.loads(original[0])['history'][-1]/'dsh/runtime.json'
        prior = old.read_bytes()
        old.write_bytes(b'')
        self.assertNotEqual(command('rollback').returncode, 0)
        self.assertEqual([p.read_bytes() for p in files], original)
        self.assertEqual(command('verify').returncode, 0)
        old.write_bytes(prior)
        self.assertEqual(command('rollback').returncode, 0)
        self.assertEqual(json.loads(files[0].read_bytes())['version'], 'A')
        self.assertEqual(command('verify').returncode, 0)
