"""Concurrent desktop sessions opening a brand new ledger."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'p1/codex/plugins/taskflow/src'))
from core import Engine


class ColdStart(unittest.TestCase):
    def test_shared_ledger(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = base/'project'
        root.mkdir()
        def session(i):
            host = 'codex' if i%2 else 'dsh'
            barrier.wait(timeout=10)
            e = Engine(root,store,host+'/'+str(i),host=host)
            run = e.call('propose',dict(plan=dict(nodes=[dict(id='x',seconds=1,action=3,who='manager')])))
            self.assertEqual([r['id'] for r in e.call('history',{})],[run['id']])
            return run['id']
        with ThreadPoolExecutor(8) as pool:
            for batch in range(8):
                store = base/str(batch)
                barrier = threading.Barrier(8)
                results = list(pool.map(session,range(8)))
                self.assertEqual(len(set(results)),8)


if __name__=='__main__':
    unittest.main()
