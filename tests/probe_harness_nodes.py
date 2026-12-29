"""Opt in to real local Codex workers behind generated harness launchers.

The test client emulates host manifest handling. No GUI client or marketplace
is loaded. Only synthetic prompts and a test stdio server are used.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_harnesses import Harness, ROOT, command, config
from test_node_plugins import REGISTRY, spec

HOSTS = ('qcoder','qoder','kimi','workbuddy')


def exercise(host, base):
    project, package, store = (base/host/name for name in ('work','plugin','store'))
    project.mkdir(parents=True)
    store.mkdir()
    subprocess.run([sys.executable,'-I','-B',str(ROOT/'tools/build_harness.py'),host,
                    str(package),'--workspace',str(project)],capture_output=True,timeout=30,check=True)
    argv = command(package,host)
    if host=='kimi':
        server = config(package/'kimi.plugin.json')['mcpServers']['taskflow']
        argv = [server['command'],*server['args']]
    value = secrets.token_hex(6)
    skill = store/'guide.md'
    skill.write_text(f'Call tf_{host} exactly once with this JSON argument object\n'
                     +json.dumps({'value':value}),'utf8')
    catalog = dict(skills=dict(guide=str(skill)),plugins={host:spec()})
    (store/REGISTRY).write_text(json.dumps(catalog),'utf8')
    worker = dict(id='probe',who='worker',provider='codex',effort='max',seconds=90,
                  timeoutSeconds=240,skills=['guide'],plugins=[host],
                  task='Synthetic local test. Follow your skill and call the provided node_tools MCP '
                       'tool exactly once. Return only its exact text on one line. Copy all characters '
                       'including the prefix. No punctuation, quotes, commentary or formatting. No shell, '
                       'file access, network requests or other actions. If unavailable say unavailable.')
    check = dict(expr=dict(op='read',key='probe'),expected='echo-'+value)
    plan = dict(nodes=[worker],authorizeModels=True,authorizePlugins=True,
                required=['verify'],tests=[dict(id='verify',checks=[check])])
    client = Harness()
    client.base, client.env = package, os.environ.copy()
    with client.open(host,'--store',str(store),argv=argv,timeout=300) as peer:
        ctx = peer.call('pm_context')
        assert ctx['host']==host and ctx['root']==str(project)
        assert ctx['workers']['codex']['available'], 'requires an existing Codex CLI'
        row = peer.call('pm_start',plan=plan)
        assert row['phase']=='approval' and not row['attempts']
        ref = dict(id=row['id'],v=row['v'])
        peer.call('approve',**ref)
        end = time.monotonic()+260
        while time.monotonic()<end:
            row = peer.call('delivery',seconds=10,**ref)
            if row['phase']!='running':
                break
        else:
            peer.call('stop',confirm=True,**ref)
            raise TimeoutError(host)
        attempt, = row['attempts']
        actual = row.get('done',{}).get('probe',{}).get('value')
        calls = [(c.get('plugin'),c.get('ok')) for c in attempt.get('pluginCalls',[])]
        assert row['phase']=='review', (host,row['phase'],row.get('error'),attempt.get('error'),
            dict(calls=calls,expectedLength=len(check['expected']),
                 outputLength=len(actual) if isinstance(actual,str) else None,
                 tokenPresent=isinstance(actual,str) and value in actual,
                 prefixPresent=isinstance(actual,str) and actual.startswith('echo-')))
        assert [c['ok'] for c in row['checks']]==[True]
        assert [(c['plugin'],c['ok']) for c in attempt['pluginCalls']]==[(host,True)]
        delivered = peer.call('merge',revision=row['revision'],**ref)
        assert delivered['phase']=='delivered'
        assert (project/'output.md').read_bytes()==row['report'].encode()
        peer.call('rollback',**ref)
        assert not (project/'output.md').exists()
        return dict(host=host,thread=attempt['threadId'],pid=attempt['pid'],
                    start=attempt['start'],end=attempt['end'],tool=host,checks=1,
                    model=attempt.get('observedModel'),effort=attempt.get('observedEffort'),
                    usage=row['meter']['reported'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',required=True,
                        help='Spend model quota on four concurrent local Codex workers')
    parser.parse_args()
    if not __debug__:
        parser.error('Run without -O so the verification checks remain enabled.')
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=len(HOSTS)) as pool:
        path = Path(tmp).resolve()
        jobs = [pool.submit(exercise,host,path) for host in HOSTS]
        rows = [future.result() for future in jobs]
    overlap = min(a['end'] for a in rows)-max(a['start'] for a in rows)
    assert overlap>0 and len({r['thread'] for r in rows})==len(HOSTS)
    assert len({r['pid'] for r in rows})==len(HOSTS)
    print(json.dumps(dict(results=rows,overlapSeconds=round(overlap,3))))


if __name__=='__main__':
    main()
