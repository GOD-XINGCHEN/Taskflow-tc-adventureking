"""Offline migration must leave both ledgers intact while either is busy."""
from contextlib import closing, contextmanager
from itertools import product
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
from migrate import SCHEMA, identity, migrate

BUSY = (
    dict(phase='running'), dict(phase='applying'), dict(phase='interrupted'),
    dict(pending=['x']), dict(active={'a': dict(id='a', node='x')}),
    dict(draining={'a': dict(id='a', node='x')}),
)


def body(key, **changes):
    run = dict(id=key, v=1, phase='stopped', pending=[], active={}, draining={},
               plan=dict(nodes=[dict(id='x', who='manager', seconds=1)]))
    return json.dumps(run | changes)


@contextmanager
def ledger(store):
    with closing(sqlite3.connect(store / 'ledger.db')) as db, db:
        yield db


def seed(store, session, root, keys):
    store.mkdir()
    root.mkdir()
    owner, thread = identity('codex', session, root)
    with ledger(store) as db:
        for sql in SCHEMA:
            db.execute(sql)
        db.execute('insert into thread_roots values (?,?)', (thread, str(root)))
        for seq, key in enumerate(keys):
            pos = dict(x=0, y=0, z=1, scroll=0, selected='x',
                       expanded=[False] * 4, xy={'x': [42, seq]})
            db.execute('insert into runs values (?,?,?)', (key, owner, body(key)))
            db.execute('insert into panel_positions values (?,?,?,?)', (key, 1, seq, json.dumps(pos)))


@contextmanager
def stores(remap):
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        src, dst = base / 'source', base / 'target'
        old, new = base / 'old', base / 'new'
        seed(src, 'old', old, ('s1', 's2'))
        seed(dst, 'unrelated', base / 'other', ('t1', 't2'))
        new.mkdir()
        mapping = dict(from_host='codex', from_session='old', from_root=str(old),
                       to_host='codex', to_session='new', to_root=str(new))
        yield src, dst, mapping if remap else None


def set_state(store, key, **changes):
    with ledger(store) as db:
        db.execute('update runs set body=? where id=?', (body(key, **changes), key))


def snapshot(store):
    with ledger(store) as db:
        return {table: set(db.execute(f'select * from {table}'))
                for table in ('runs', 'thread_roots', 'panel_positions')}


class MigrationBusy(unittest.TestCase):
    def test_wal_snapshot_survives_changes_between_validation_and_copy(self):
        import migrate as migration
        with stores(False) as (src, dst, _):
            with ledger(src) as db:
                self.assertEqual(db.execute('pragma journal_mode=wal').fetchone(), ('wal',))
            source, target = snapshot(src), snapshot(dst)
            validate = migration.idle_run

            def concurrent_write(key, raw):
                checked = validate(key, raw)
                if key == 's2':
                    with ledger(src) as writer:
                        writer.execute('update runs set body=? where id=?',
                                       (body('s1', phase='running'), 's1'))
                        writer.execute('delete from panel_positions')
                        writer.execute('delete from thread_roots')
                return checked

            with patch.object(migration, 'idle_run', side_effect=concurrent_write):
                self.assertEqual(migrate(src, dst, apply=True)['imported'], 2)
            self.assertNotEqual(snapshot(src), source)
            self.assertEqual(snapshot(dst), {k: target[k] | source[k] for k in target})
            self.assert_busy(src, dst, None, True)

    def test_legacy_runs_only_and_late_layout_conflict(self):
        with stores(False) as (src, dst, _):
            with ledger(src) as db:
                db.execute('drop table panel_positions')
                db.execute('drop table thread_roots')
            with ledger(dst) as db:
                db.execute('insert into panel_positions values (?,?,?,?)', ('s2', 2, 0, '{}'))
            before = snapshot(dst)
            for apply in (False, True):
                with self.assertRaisesRegex(ValueError, 'position_conflict'):
                    migrate(src, dst, apply=apply)
                self.assertEqual(snapshot(dst), before)
            with ledger(dst) as db:
                db.execute("delete from panel_positions where run='s2'")
            result = migrate(src, dst, apply=True)
            self.assertEqual((result['runs'], result['positions'], result['bindings']), (2, 0, 0))
            self.assertEqual(migrate(src, dst, apply=True)['imported'], 0)

    def assert_busy(self, src, dst, mapping, apply):
        before = snapshot(src), snapshot(dst)
        with self.assertRaisesRegex(ValueError, '^workspace_busy$'):
            migrate(src, dst, mapping=mapping, apply=apply)
        self.assertEqual((snapshot(src), snapshot(dst)), before)

    def test_busy(self):
        cases = product((False, True), ('source', 'target'), (False, True), BUSY)
        for remap, side, apply, state in cases:
            with self.subTest(remap=remap, side=side, apply=apply, state=state):
                with stores(remap) as (src, dst, mapping):
                    store, key = (src, 's2') if side == 'source' else (dst, 't2')
                    set_state(store, key, **state)
                    self.assert_busy(src, dst, mapping, apply)

    def test_target_busy_after_preflight(self):
        for remap in (False, True):
            with self.subTest(remap=remap), stores(remap) as (src, dst, mapping):
                source, target = snapshot(src), snapshot(dst)
                preview = migrate(src, dst, mapping=mapping)
                self.assertEqual((preview['new'], preview['imported']), (2, 0))
                self.assertEqual((snapshot(src), snapshot(dst)), (source, target))

                set_state(dst, 't2', phase='running')
                self.assert_busy(src, dst, mapping, apply=True)
                set_state(dst, 't2')

                incoming = source.copy()
                if mapping:
                    root = mapping['to_root']
                    owner, thread = identity(mapping['to_host'], mapping['to_session'], root)
                    incoming['runs'] = {(key, owner, raw) for key, _, raw in source['runs']}
                    incoming['thread_roots'] = {(thread, root)}
                expected = {table: target[table] | incoming[table] for table in target}
                for count in (2, 0):
                    result = migrate(src, dst, mapping=mapping, apply=True)
                    self.assertEqual(result['imported'], count)
                    self.assertEqual((snapshot(src), snapshot(dst)), (source, expected))


if __name__ == '__main__':
    unittest.main()
