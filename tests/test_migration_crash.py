"""Crash an offline migration in a disposable child and retry on the same stores."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
import migrate


SOURCE_IDS = ('run-a', 'run-b', 'run-c')
TABLES = ('runs', 'panel_positions', 'thread_roots')


def seed(store, keys):
    store.mkdir()
    with closing(sqlite3.connect(store / 'ledger.db')) as db:
        for sql in migrate.SCHEMA:
            db.execute(sql)
        for v, key in enumerate(keys, 1):
            root = store.parent / ('project-' + key)
            root.mkdir()
            owner, thread = migrate.identity('codex', key, root)
            body = json.dumps(dict(id=key, v=v, plan={'payload': 'x' * 65536}, phase='delivered'))
            position = json.dumps(dict(x=v, y=-v, z=1))
            db.execute('insert into runs values (?,?,?)', (key, owner, body))
            db.execute('insert into panel_positions values (?,?,?,?)',
                       (key, v, 10 + v, position))
            db.execute('insert into thread_roots values (?,?)', (thread, str(root)))
        db.commit()


def crash_child(source, target, during_init):
    sqlite3.enable_callback_tracebacks(True)
    original_connect = migrate.connect

    def connect(directory, write=False):
        db = original_connect(directory, write)
        if not write:
            return db

        db.execute('pragma cache_size=3')  # Force uncommitted pages onto disk.
        last_changes = 0

        def trace(_sql):
            nonlocal last_changes
            if during_init:
                if _sql.lower().startswith('create table'):
                    os._exit(74)
                return
            # Tracing precedes execution. Inspect completed writes on this connection.
            if not db.in_transaction or db.total_changes == last_changes:
                return
            last_changes = db.total_changes  # Our own SELECTs also trigger tracing.
            if 'runs' in migrate.tables(db):
                visible = {key for key, in db.execute('select id from runs')}
                if 0 < len(visible.intersection(SOURCE_IDS)) < len(SOURCE_IDS):
                    os._exit(73)

        db.set_trace_callback(trace)
        return db

    migrate.connect = connect
    migrate.migrate(source, target, apply=True)
    raise AssertionError('Migration finished without observing a partial run import')


class MigrationCrash(unittest.TestCase):
    def snapshot(self, store, *, allow_empty=False):
        path = store / 'ledger.db'
        rows = {table: [] for table in TABLES}
        if allow_empty and not path.exists():
            return rows
        # Allow SQLite to recover a hot journal, without creating a missing ledger.
        with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db:
            self.assertEqual(db.execute('pragma integrity_check').fetchall(), [('ok',)], store)
            present = migrate.tables(db)
            for table in TABLES:
                if allow_empty and table not in present:
                    continue
                rows[table] = db.execute(f'select * from {table} order by 1').fetchall()
        return rows

    def check_recovery(self, *, existing, during_init=False):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source, target = base / 'source', base / 'target'
        seed(source, SOURCE_IDS)
        if existing:
            seed(target, ('local',))
        original = self.snapshot(source)
        source_bytes = (source / 'ledger.db').read_bytes()
        before = self.snapshot(target, allow_empty=not existing)
        merged = {table: sorted(before[table] + original[table]) for table in TABLES}

        child = subprocess.run(
            [sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()),
             '--crash-init' if during_init else '--crash-child', str(source), str(target)],
            cwd=base, stdin=subprocess.DEVNULL, capture_output=True, encoding='utf8', timeout=30,
        )
        self.assertEqual(child.returncode, 74 if during_init else 73, child.stderr or child.stdout)

        # Preview must work before a writable connection has recovered a new target.
        try:
            self.assertEqual(migrate.migrate(source, target)['new'], len(SOURCE_IDS))
        except ValueError as exc:
            if not existing or 'ledger_needs_recovery' not in str(exc):
                raise

        def check_stores(expected):
            self.assertEqual(self.snapshot(source), original)
            self.assertEqual((source / 'ledger.db').read_bytes(), source_bytes)
            actual = self.snapshot(target, allow_empty=not expected['runs'])
            self.assertEqual(actual, expected)

        check_stores(before)
        # Leave the recovered files in place for both preflight and apply.
        for new, current in ((len(SOURCE_IDS), before), (0, merged)):
            for apply in (False, True):
                result = migrate.migrate(source, target, apply=apply)
                self.assertEqual(result['applied'], apply)
                self.assertEqual(result['runs'], len(original['runs']))
                self.assertEqual(result['positions'], len(original['panel_positions']))
                self.assertEqual(result['bindings'], len(original['thread_roots']))
                self.assertEqual(result['new'], new)
                self.assertEqual(result['imported'], new if apply else 0)
                check_stores(merged if apply else current)

    def test_existing_target(self):
        self.check_recovery(existing=True)

    def test_interrupted_initialization(self):
        self.check_recovery(existing=False, during_init=True)

    def test_new_target(self):
        self.check_recovery(existing=False)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] in ('--crash-child', '--crash-init'):
        crash_child(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1] == '--crash-init')
    else:
        unittest.main()
