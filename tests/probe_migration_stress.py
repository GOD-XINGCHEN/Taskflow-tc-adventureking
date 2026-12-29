"""Opt-in, synthetic large-ledger migration benchmark. No host profile required."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'p1/codex/plugins/taskflow/src'))
from migrate import SCHEMA, migrate


def measure(old, new, apply, expected):
    tracemalloc.start()
    start = time.perf_counter()
    try:
        result = migrate(old, new, apply=apply)
        elapsed = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    if result != expected:
        raise AssertionError(result)
    return dict(seconds=round(elapsed, 3), python_peak_mib=round(peak / 2**20, 2))


def probe(rows, kib):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        src, dst = root/'source', root/'target'
        src.mkdir()
        with closing(sqlite3.connect(src/'ledger.db')) as db, db:
            for sql in SCHEMA:
                db.execute(sql)
            db.execute('insert into thread_roots values (?,?)', ('thread', str(root/'project')))
            payload = 'X' * (1024 * kib)
            for i in range(rows):
                key = str(i)
                body = json.dumps(dict(id=key, plan={'name':'迁移', 'task':payload}, v=1,
                                       phase='delivered'), ensure_ascii=False)
                db.execute('insert into runs values (?,?,?)', (key, 'owner', body))
                if i % 2 == 0:
                    db.execute('insert into panel_positions values (?,?,?,?)',
                               (key, 1, i, json.dumps({'x':i, 'y':0})))
        counts = dict(runs=rows, positions=(rows+1)//2, bindings=1)
        report = dict(**counts, size_mib=round((src/'ledger.db').stat().st_size / 2**20, 2))
        for name, apply, count in [('preview', False, rows), ('apply', True, rows), ('repeat', True, 0)]:
            expected = dict(**counts, applied=apply, new=count, imported=count if apply else 0)
            report[name] = measure(src, dst, apply, expected)
            if not apply and dst.exists():
                raise AssertionError('preview wrote target')
        with closing(sqlite3.connect(dst/'ledger.db')) as db:
            db.execute('attach database ? as original', (str(src/'ledger.db'),))
            for table in ('runs', 'panel_positions', 'thread_roots'):
                for left, right in (('main','original'), ('original','main')):
                    if db.execute(f'select * from {left}.{table} except select * from {right}.{table} limit 1').fetchone():
                        raise AssertionError(table)
            if db.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise AssertionError('corrupt destination')
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=4096)
    parser.add_argument('--kib', type=int, default=16)
    args = parser.parse_args()
    if min(args.rows, args.kib) < 1:
        parser.error('rows and kib must be positive')
    print(json.dumps(probe(args.rows, args.kib)))
