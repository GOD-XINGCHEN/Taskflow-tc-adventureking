"""Offline hand-off between installed 1.x hosts. Use isolated synthetic runs."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'p1/codex/plugins/taskflow/src'
sys.path.insert(0, str(SRC))
from core import Engine
from server import Workspaces
from types import SimpleNamespace

PLAN = dict(nodes=[dict(id='x', who='manager', seconds=1, files=['a.txt'], action='任务')],
            required=['a'], tests=[dict(id='a', checks=[dict(
                expr=dict(op='read', key='file:a.txt'), expected='任务')])])


class Migration(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.base/'项目 A'
        self.project.mkdir()
        self.store = self.base/'store'
        self.other = self.base/'B'
        self.other.mkdir()
        self.env = {k:v for k,v in os.environ.items() if not k.startswith(('TASKFLOW_', 'TF_'))}
        self.env.update(TF_ENABLE_CODEX_WORKER='0', TF_ENABLE_AGENT_WORKER='0')

    def execute(self, host, store, session, root, requests, source=SRC, plugin=False):
        args = [sys.executable, '-I', '-B', '-X', 'utf8', str(source/'server.py')]
        args += ['--codex'] if host=='codex' else ['--session', 'dsh/'+session, '--root', str(root)]
        env = dict(self.env)
        if plugin:
            args += ['--plugin']
            env['TASKFLOW_'+host.upper()+'_STORE'] = str(store)
        else:
            args += ['--store', str(store)]
            if host=='codex':
                args += ['--root', str(root)]
        p = subprocess.Popen(args, env=env, stdin=-1, stdout=-1, encoding='utf8')
        def call(tool, **kw):
            q = dict(id=1, method='tools/call', jsonrpc='2.0', params=dict(
                name='taskflow_'+tool, arguments=kw, _meta=dict(threadId=session)))
            p.stdin.write(json.dumps(q)+'\n')
            p.stdin.flush()
            r = json.loads(p.stdout.readline())['result']
            self.assertFalse(r.get('isError'), r)
            return json.loads(r['content'][0]['text'])
        with p:
            try:
                return requests(call)
            finally:
                p.stdin.close()
                self.assertEqual(p.wait(timeout=10), 0)

    def deliver(self, call):
        run = call('pm_start', plan=PLAN)
        ref = dict(id=run['id'], v=run['v'])
        for _ in range(200):
            run = call('status', **ref)
            if run['phase']!='running':
                break
            time.sleep(.04)
        self.assertEqual(run['phase'], 'review', run)
        xy = {'x':[42,23], run['reviewNode']['id']:[1,2]}
        call('panel', op='view_save', **ref, sequence=0, position=dict(
            x=0, y=0, z=1, scroll=0, selected='x', expanded=[False]*4, xy=xy))
        self.assertEqual(call('merge', revision=run['revision'], **ref)['phase'], 'delivered')
        return ref

    def test_restart(self):
        # The host exited after stop and before the last worker callback.
        opts = SimpleNamespace(store=self.store, root=None, legacy_root=None)
        ws = Workspaces(opts)
        self.addCleanup(ws.db.close)
        def bind(root):
            return ws.resolve('codex/t', dict(name='taskflow_bind_workspace', arguments=dict(root=str(root))))
        e = bind(self.project)
        run = e.call('propose', dict(plan=PLAN))
        with e.tx() as db:
            row = e.get(db, run['id'])
            lease = dict(id='retired', node='x', hostPid=os.getpid(), hostBirth=e.birth)
            row.update(phase='stopped', draining={'retired':lease}, attempts=[lease])
            e.save(db, row)
        with self.assertRaisesRegex(ValueError, 'workspace_busy'):
            bind(self.other)
        # Simulate a recycled PID after restart, then verify actual cleanup.
        with e.tx() as db:
            row = e.get(db, run['id'])
            row['draining']['retired']['hostBirth'] = 'old'
            e.save(db, row)
        self.assertEqual(bind(self.other).root, self.other)
        with self.assertRaisesRegex(ValueError, 'workspace_changed'):
            e.call('delivery',dict(id=run['id']))
        state = bind(self.project).call('status', dict(id=run['id']))
        self.assertEqual(state['draining'], [])
        self.assertTrue(state['attempts'][0]['exitObservedAfterRestart'])

    def test_migration(self):
        for old, new in [('codex','dsh'), ('dsh','codex')]:
            with self.subTest(old=old):
                src = self.store/old
                dest = self.base/('new '+new)
                ref = self.execute(old, src, 'old', self.project, self.deliver,
                                   Path(os.getenv('TF_OLD_'+old.upper()+'_SRC', SRC)))
                def check(call):
                    self.assertEqual(call('history')[0]['id'], ref['id'])
                    self.assertEqual(call('status', **ref)['phase'], 'delivered')
                    self.assertEqual(call('panel', op='view_load', **ref)['position']['xy']['x'], [42,23])
                self.execute(old, src, 'old', self.project, check, plugin=True)
                cmd = [sys.executable, '-I', '-B', str(SRC/'migrate.py'), str(src), str(dest),
                       '--from-host',old,'--from-session','old','--from-root',str(self.project),
                       '--to-host',new,'--to-session','next','--to-root',str(self.other)]
                for f in self.project.iterdir():
                    (self.other/f.name).write_bytes(f.read_bytes())
                self.assertEqual(json.loads(subprocess.check_output(cmd))['runs'], 1)
                self.assertFalse(dest.exists())
                self.assertEqual(json.loads(subprocess.check_output([*cmd,'--apply']))['imported'], 1)
                self.execute(new, dest, 'next', self.other, check, plugin=True)
                self.assertEqual(json.loads(subprocess.check_output([*cmd,'--apply']))['imported'], 0)
                self.execute(old, src, 'old', self.project, check)
                outsider = Engine(self.other, dest, new+'/outsider')
                self.assertEqual(outsider.call('history', {}), [])
                (self.other/'a.txt').write_text('new content')
                self.assertEqual(Engine(self.other,dest,new+'/next').call('status',ref)['phase'],'drift')

    def test_idle_store(self):
        from migrate import migrate
        dest = self.base/'dest'
        ref = self.execute('codex', self.store, 'old', self.project, self.deliver)
        e = Engine(self.project, self.store, 'dsh/old')
        row = e.call('start',dict(plan=dict(nodes=[dict(id='x',who='manager',seconds=1)])))
        with self.assertRaisesRegex(ValueError,'busy'):
            migrate(self.store, dest, apply=True)
        self.assertFalse(dest.exists())
        e.call('stop', dict(id=row['id'],v=row['v'],confirm=True))
        (self.store/'trusted-tools').mkdir()
        (self.store/'trusted-tools/secret').write_text('do not transfer')
        self.assertEqual(migrate(self.store, dest, apply=True)['imported'], 2)
        self.assertFalse((dest/'trusted-tools').exists())
        self.assertEqual(self.execute('codex',dest,'old',self.project,lambda c:c('history'),plugin=True)[0]['id'],ref['id'])
        with closing(sqlite3.connect(dest/'ledger.db')) as db:
            db.execute("update runs set owner='other' where id=?", (row['id'],))
            db.execute("delete from runs where id=?", (ref['id'],))
            db.commit()
            with self.assertRaisesRegex(ValueError,'conflict'):
                migrate(self.store, dest, apply=True)
            self.assertEqual(db.execute('select count(*) from runs').fetchone()[0],1)
            db.execute('update thread_roots set root=?', (str(self.other),))
            db.commit()
            with self.assertRaisesRegex(ValueError,'binding_conflict'):
                migrate(self.store, dest, apply=True)
        with self.assertRaisesRegex(ValueError,'overlap'):
            migrate(self.store, self.project/'inside', apply=True)
        with self.assertRaisesRegex(ValueError,'overlap'):
            migrate(self.store, self.store, apply=True)

    def test_target_locked_during_validation(self):
        import migrate
        self.execute('codex', self.store, 'old', self.project, self.deliver)
        target = self.base/'target'
        migrate.migrate(self.store, target, apply=True)
        validate = migrate.idle_run
        with closing(sqlite3.connect(target/'ledger.db', timeout=0)) as rival:
            extra = dict(id='extra', plan={}, v=1, phase='stopped')
            rival.execute('insert into runs values (?,?,?)', ('extra','other',json.dumps(extra)))
            rival.commit()
            observed = []
            def check_lock(key, body):
                if key == 'extra':
                    with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                        rival.execute('begin immediate')
                    observed.append(key)
                return validate(key, body)
            with patch.object(migrate, 'idle_run', side_effect=check_lock):
                self.assertEqual(migrate.migrate(self.store, target, apply=True)['new'], 0)
            self.assertEqual(observed, ['extra'])
            rival.execute('begin immediate')

    def test_unrelated_target_is_preserved(self):
        from migrate import migrate
        self.execute('codex', self.store, 'old', self.project, self.deliver)
        target = self.base/'foreign'
        target.mkdir()
        ledger = target/'ledger.db'
        ledger.touch()
        (target/'unrelated').write_bytes(b'keep')
        for apply in (False, True):
            with self.assertRaisesRegex(ValueError, 'target_not_empty'):
                migrate(self.store, target, apply=apply)
        self.assertEqual(ledger.stat().st_size, 0)
        with closing(sqlite3.connect(ledger)) as db:
            db.execute('create table other(id)')
        before = ledger.read_bytes()
        for apply in (False, True):
            with self.assertRaisesRegex(ValueError, 'target_not_taskflow'):
                migrate(self.store, target, apply=apply)
        self.assertEqual(ledger.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
