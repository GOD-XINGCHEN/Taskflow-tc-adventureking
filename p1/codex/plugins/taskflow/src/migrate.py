"""Offline TaskFlow 1.x ledger migration. Never invoked through MCP or a plan."""
import argparse
from contextlib import closing, nullcontext, ExitStack
import json
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planner import digest, need

SCHEMA = (
    'create table if not exists runs(id text primary key,owner text,body text)',
    'create table if not exists panel_positions(run text primary key,v integer,sequence integer,position text)',
    'create table if not exists thread_roots(thread text primary key,root text not null)',
)
CLOSED = ('delivered','rolled_back','stopped','rejected')


def store_path(directory):
    directory = Path(directory).absolute()
    for path in (directory,*directory.parents):
        need(not path.is_symlink() and not path.is_junction(), 'store_link')
    directory = directory.resolve()
    need(directory != directory.parent, 'store_root')
    for f in ('ledger.db','ledger.db-wal','ledger.db-shm','ledger.db-journal'):
        path = directory/f
        need(not path.is_symlink() and not path.is_junction(), 'store_link')
        if path.exists():
            need(path.is_file() and path.stat().st_nlink == 1, 'store_link')
    return directory


def separate(a, b):
    need(not a.is_relative_to(b) and not b.is_relative_to(a), 'overlap')


def connect(directory, write=False):
    uri = (directory/'ledger.db').as_uri() + ('?mode=rwc' if write else '?mode=ro')
    db = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        db.execute('pragma trusted_schema=off')
        db.execute('begin immediate' if write else 'begin')
    except BaseException:
        db.close()
        raise
    return db


def tables(db):
    try:
        # SQLite resolves identifiers without regard to ASCII case.
        return {name.lower() for name, in db.execute("select name from sqlite_master where type='table'")}
    except sqlite3.OperationalError as exc:
        if getattr(exc, 'sqlite_errorname', '') == 'SQLITE_READONLY_ROLLBACK':
            raise ValueError('ledger_needs_recovery: reopen this ledger in its original host, '
                             'then close the host and retry') from exc
        raise


def identity(host, session, root):
    need(host in ('codex','dsh') and isinstance(session,str) and session.strip(), 'session')
    tid = host+'/'+session
    return digest([tid,str(root)]), digest(tid)


def idle_run(key, body):
    run = json.loads(body)
    need(isinstance(run, dict) and run.get('id') == key and 'plan' in run and
         'v' in run and isinstance(run.get('phase'), str), 'invalid_run')
    need(not any(run.get(k) for k in ('pending','active','draining')) and
         run['phase'] not in ('running','applying','interrupted'), 'workspace_busy')
    return run


def compatible_table(db, table, expected):
    # The key column can compare differently from its PK index. Only the
    # engine's default collation and rowid tables support all reads and joins.
    sql, = db.execute("select sql from sqlite_master where type='table' and name=? collate nocase",
                      (table,)).fetchone()
    if re.search(r'\b(?:collate|without)\b', sql, re.I):
        return False
    columns = [(r[1].lower(),r[2],r[5],r[6])
               for r in db.execute('pragma table_xinfo('+table+')')]
    if columns != [(name,kind,pk,0) for name,kind,pk in expected]:
        return False
    # A secondary UNIQUE ON CONFLICT REPLACE can silently delete an unrelated
    # run. Check both preview and apply before trusting the target's keys.
    for _, index, unique, origin, _ in db.execute('pragma index_list('+table+')'):
        if unique:
            if origin != 'pk':
                return False
            if any(coll != 'BINARY' or descending for coll, descending in db.execute(
                    'select coll,"desc" from pragma_index_xinfo(?) where key=1', (index,))):
                return False
    return not db.execute("select 1 from sqlite_master where type='trigger' and tbl_name=? collate nocase",
                          (table,)).fetchone()


def unbound_codex(db, schema):
    # Before the first workspace is bound, Workspaces has only created
    # thread_roots. Accept the exact empty bootstrap schema, not arbitrary DBs.
    return (schema == {'thread_roots'} and
            compatible_table(db, 'thread_roots', [('thread','TEXT',1), ('root','TEXT',0)]) and
            [r[1:] for r in db.execute('pragma table_info(thread_roots)')] ==
            [('thread','TEXT',0,None,1), ('root','TEXT',1,None,0)] and
            db.execute('select 1 from thread_roots limit 1').fetchone() is None)


def taskflow_runs(db, schema):
    # Older ledgers may have only runs. Every existing table used below
    # must agree with the engine's key and positional column order.
    expected = {
        'runs': [('id','TEXT',1), ('owner','TEXT',0), ('body','TEXT',0)],
        'thread_roots': [('thread','TEXT',1), ('root','TEXT',0)],
        'panel_positions': [('run','TEXT',1), ('v','INTEGER',0),
                            ('sequence','INTEGER',0), ('position','TEXT',0)],
    }
    return 'runs' in schema and all(compatible_table(db,table,columns)
                                    for table,columns in expected.items() if table in schema)


def prepare_target(db, existing, apply):
    if db is None:
        return set()
    schema = tables(db)
    if apply and not existing and not schema:
        # Leave a usable empty ledger if the first import is interrupted.
        for sql in SCHEMA:
            db.execute(sql)
        db.commit()
        # Match Engine's journal mode before any payload can spill to disk.
        db.execute('pragma journal_mode=wal').fetchone()
        db.execute('begin immediate')
        schema = tables(db)
    need(taskflow_runs(db, schema) or unbound_codex(db, schema), 'target_not_taskflow')
    # Recheck every owner under the same lock as the inserts. A successful
    # preview grants no permission to write to a subsequently busy ledger.
    if 'runs' in schema:
        for key, body in db.execute('select id,body from runs'):
            idle_run(key, body)
    if apply:
        for sql in SCHEMA:
            db.execute(sql)
    return schema


def migrate(source, target, *, apply=False, mapping=None):
    """Copy logical records from a consistent read snapshot, preserving run IDs."""
    src, dst = store_path(source), store_path(target)
    separate(src, dst)
    separate(dst, Path(__file__).resolve().parent.parent)
    need((src/'ledger.db').is_file(), 'source_missing')
    ledger = dst/'ledger.db'
    existing = ledger.exists()
    if not existing or ledger.stat().st_size == 0:
        # BEGIN IMMEDIATE can leave only the empty file and its journal if
        # the first CREATE never committed. Do not adopt unrelated stores.
        if dst.exists():
            for item in dst.iterdir():
                if item.name == '.taskflow-data':
                    need(not item.is_symlink() and item.is_file() and
                         item.stat().st_size == 0 and item.stat().st_nlink == 1, 'target_not_empty')
                else:
                    need(existing and item.name in ('ledger.db','ledger.db-journal'), 'target_not_empty')
        existing = False
    bindings = ()
    new_owner = None
    with closing(connect(src)) as old, ExitStack() as readers:
        schema = tables(old)
        if unbound_codex(old, schema):
            need(not mapping, 'no_matching_session')
            return copy_snapshot(dst, existing, apply, (), (), None)
        need(taskflow_runs(old, schema), 'not_taskflow_1x')
        where = ''
        params = ()
        if mapping:
            source_root = mapping['from_root']
            # The old system may no longer exist. Preserve its exact stored spelling.
            need(Path(source_root).is_absolute() or PureWindowsPath(source_root).is_absolute(), 'from_root')
            old_owner,_ = identity(mapping['from_host'], mapping['from_session'], source_root)
            root = Path(mapping['to_root']).resolve(strict=True)
            need(root.is_dir() and root.parent != root, 'to_root')
            for path in (src, dst, Path(__file__).resolve().parent.parent):
                separate(root, path)
            new_owner, thread = identity(mapping['to_host'], mapping['to_session'], root)
            if mapping['to_host']=='codex':
                bindings = ((thread, str(root)),)
            where = ' where r.owner=?'
            params = (old_owner,)
        elif 'thread_roots' in schema:
            for value, in old.execute('select root from thread_roots'):
                need(Path(value).is_absolute(), 'remap_required')
                separate(dst, Path(value).resolve())
            bindings = readers.enter_context(closing(old.execute('select thread,root from thread_roots')))

        # Validate before creating the destination. Keep this read transaction
        # open for both passes, so even a WAL writer cannot change the snapshot.
        matched = False
        for key, body in old.execute('select r.id,r.body from runs r'+where, params):
            run = idle_run(key, body)
            if mapping:
                need(run['phase'] in CLOSED, 'finish_before_remap')
            matched = True
        need(matched or not mapping, 'no_matching_session')

        if 'panel_positions' in schema:
            query = ('select r.id,r.owner,r.body,p.run,p.v,p.sequence,p.position '
                     'from runs r left join panel_positions p on p.run=r.id')
        else:
            query = 'select r.id,r.owner,r.body,null,null,null,null from runs r'
        rows = readers.enter_context(closing(old.execute(query+where+' order by r.rowid', params)))
        return copy_snapshot(dst, existing, apply, bindings, rows, new_owner)


def copy_snapshot(dst, existing, apply, bindings, rows, new_owner):
    """Stream records and layouts together. Keep only the current record in Python."""
    if apply:
        dst.mkdir(mode=0o700, parents=True, exist_ok=True)
    target_db = closing(connect(dst,apply)) if apply or existing else nullcontext()
    imported = runs = positions = roots = 0
    with target_db as db:
        schema = prepare_target(db, existing, apply)
        for thread, root in bindings:
            roots += 1
            prior = db.execute('select root from thread_roots where thread=?',(thread,)).fetchone() if 'thread_roots' in schema else None
            need(not prior or prior==(root,), 'binding_conflict')
            if apply and not prior:
                db.execute('insert or abort into thread_roots(thread,root) values (?,?)',(thread,root))
        for key, owner, body, pos_key, version, sequence, position in rows:
            runs += 1
            if new_owner is not None:
                owner = new_owner
            layout = (version, sequence, position) if pos_key is not None else None
            if layout is not None:
                positions += 1
            prior = db.execute('select owner,body from runs where id=?',(key,)).fetchone() if 'runs' in schema else None
            need(not prior or prior==(owner,body), 'run_conflict')
            pos = db.execute('select v,sequence,position from panel_positions where run=?',(key,)).fetchone() if 'panel_positions' in schema else None
            need(not pos or pos==layout, 'position_conflict')
            if not prior:
                imported += 1
                if apply:
                    db.execute('insert or abort into runs(id,owner,body) values (?,?,?)',(key,owner,body))
            if apply and not pos and layout is not None:
                db.execute('insert or abort into panel_positions(run,v,sequence,position) values (?,?,?,?)',
                           (key,*layout))
        if apply:
            need(db.execute('pragma quick_check').fetchall()==[('ok',)], 'target_integrity')
            db.commit()
    return dict(applied=apply, runs=runs, positions=positions, bindings=roots,
                imported=imported if apply else 0, new=imported)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Existing 1.x store directory')
    parser.add_argument('target', type=Path, help='Destination store directory')
    parser.add_argument('--apply',action='store_true',help='Commit changes. Default is read-only.')
    fields = []
    for side in ('from','to'):
        for name in ('host','session','root'):
            fields.append(side+'_'+name)
            parser.add_argument('--'+side+'-'+name,choices=('codex','dsh') if name=='host' else None)
    args = parser.parse_args()
    mapping = {k:vars(args)[k] for k in fields if vars(args)[k] is not None}
    if mapping and len(mapping)!=len(fields):
        parser.error('provide all six --from-* and --to-* fields to remap one session')
    try:
        print(json.dumps(migrate(args.source,args.target,apply=args.apply,mapping=mapping)))
    except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
