"""Explicit live smoke test for an installed Codex CLI. Off during test discovery."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_node_plugins import Engine, REGISTRY, spec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live',action='store_true',required=True,help='Use model quota for two synthetic Codex tasks')
    parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        root, store = base/'demo',base/'store'
        root.mkdir()
        engine = Engine(root,store,'probe',host='codex')
        catalog = dict(skills={},plugins={})
        plan = dict(nodes=[],authorizePlugins=True,authorizeModels=True,required=[],tests=[],limit=2)
        for alias in ('left','right'):
            value = secrets.token_hex(6)
            skill = base/(alias+'.md')
            skill.write_text('Use tf_'+alias+' with the argument value set to '+value+'.','utf8')
            catalog['skills'][alias]=str(skill)
            catalog['plugins'][alias]=spec()
            plan['nodes'].append(dict(id=alias,seconds=120,who='worker',provider='codex',effort='max',
                task='Synthetic offline tool test. Follow your skill. You must call the one provided node_tools '
                     'MCP tool exactly once. Return just the raw text from that tool, with no quotes or explanation. '
                     'No shell, files, network requests or other actions. If unavailable just say unavailable.',
                skills=[alias],plugins=[alias],timeoutSeconds=300))
            plan['required'].append(alias)
            plan['tests'].append(dict(id=alias,checks=[dict(expr=dict(op='read',key=alias),expected='echo-'+value)]))
        (store/REGISTRY).write_text(json.dumps(catalog),'utf8')
        run = engine.call('start',dict(plan=plan))
        ref = dict(id=run['id'],v=run['v'])
        assert run['phase']=='approval',run['phase']
        engine.call('approve',ref)
        until = time.monotonic()+335
        while True:
            run = engine.call('status',ref)
            if (run['phase']!='running' and not run['running']) or time.monotonic()>until:
                break
            time.sleep(.5)
        if run['running']:
            engine.call('stop',dict(ref,confirm=True))
        attempts = run['attempts']
        print(json.dumps(dict(phase=run['phase'],error=run.get('error'),attempts=[
            {k:a.get(k) for k in ('node','pid','threadId','observedEffort','error','pluginCalls','start','end')}
            for a in attempts],checks=[r['ok'] for r in run['checks']],meter=run['meter']['reported'])))
        assert len(attempts)==2 and len({a['threadId'] for a in attempts})==2
        assert max(a['start'] for a in attempts)<min(a['end'] for a in attempts)
        for a in attempts:
            assert [(c['plugin'],c['ok']) for c in a.get('pluginCalls',[])]==[(a['node'],True)]
        assert run['phase']=='review' and len(run['checks'])==2 and all(r['ok'] for r in run['checks'])
        assert engine.call('merge',dict(ref,revision=run['revision']))['phase']=='delivered'
        print('PASS two independent Codex CLI workers with different skills and live stdio tool grants')


if __name__=='__main__':
    main()
