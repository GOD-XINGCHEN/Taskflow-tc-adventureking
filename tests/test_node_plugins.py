"""Exercise real stdio subprocesses and engine approvals with temporary trusted catalogs."""
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'p1/codex/plugins/taskflow/src'
sys.path.insert(0,str(SRC))
from core import Engine
from node_catalog import REGISTRY
from server import handle

ECHO = ROOT/'tests/fixtures/echo_plugin.py'


def spec(script=ECHO):
    return dict(command=sys.executable,args=['-I','-B',str(script)],tool='echo',description='Echo text',
                inputSchema=dict(type='object',properties=dict(value=dict(type='string')),
                                 required=['value'],additionalProperties=False))


def call(value='sample'):
    return dict(id='echo_result',plugin='greet',arguments=dict(value=value))


def check(key,expected):
    return dict(required=['verify'],tests=[dict(id='verify',checks=[
        dict(expr=dict(op='read',key=key),expected=expected)])])


def plan(*nodes,**extra):
    return dict(nodes=[dict({'id':'a','seconds':1,'who':'worker'},**n) for n in nodes],
                authorizePlugins=True,**extra)


class Nodes(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,TF_SECRET='private',TF_ENABLE_CODEX_WORKER='0',
                                     TF_ENABLE_AGENT_WORKER='0',TF_ENABLE_MODEL='0'))
        self.root,self.store = self.base/'project',self.base/'store'
        self.root.mkdir()
        self.skill = self.base/'fixture'/'SKILL.md'
        self.skill.parent.mkdir()
        self.skill.write_text('---\nname: fixture\ndescription: Guidance\n---\nLOCAL-INSTRUCTION','utf8')
        self.engine = Engine(self.root,self.store,'manager',host='codex')
        # A terminal phase can be visible while the last scheduler transaction
        # still has ledger.db open. Only join workers launched by this engine.
        workers = []
        launch = self.engine.launch
        def track(*args):
            workers.append(threading.current_thread())
            return launch(*args)
        def join_workers():
            for worker in workers:
                worker.join(6)
                self.assertFalse(worker.is_alive(),'worker still holding the temporary store')
        self.engine.launch = track
        self.addCleanup(join_workers)
        self.data = dict(skills=dict(style=str(self.skill)),plugins=dict(greet=spec()))
        self.save()

    def save(self):
        (self.store/REGISTRY).write_text(json.dumps(self.data),'utf8')

    def wait(self,ref,phase='review'):
        stop = time.monotonic()+20
        while True:
            row = self.engine.call('status',ref)
            if row['phase']!='running' or time.monotonic()>stop:
                self.assertEqual(row['phase'],phase,(row.get('error'),row['attempts']))
                return row
            time.sleep(.04)

    def begin(self,p,approve=True):
        row = self.engine.call('start',dict(plan=p))
        self.assertEqual(row['phase'],'approval')
        self.assertFalse(row['attempts'])
        ref = dict(id=row['id'],v=row['v'])
        if approve:
            self.engine.call('approve',ref)
        return ref

    def test_node_skills(self):
        n = dict(skills=['style'],action=dict(op='contains',args=[dict(op='read',key='skill:style'),
                                                                   'LOCAL-INSTRUCTION']))
        row = self.wait(self.begin(plan(n,**check('a',True))))
        self.assertTrue(row['done']['a']['value'])
        self.assertNotIn(str(self.skill),json.dumps(row))
        ctx = self.engine.call('context',{})
        self.assertEqual(ctx['nodeCatalog']['skills']['style']['description'],'Guidance')
        self.assertNotIn('LOCAL-INSTRUCTION',json.dumps(ctx))
        with self.assertRaisesRegex(ValueError,'plugin_authorization'):
            self.engine.call('start',dict(plan=dict(nodes=plan(n)['nodes'])))
        with self.assertRaisesRegex(ValueError,'plugin_unavailable'):
            self.engine.call('context',dict(plan=plan(dict(action=1,skills=['other']))))

    def test_node_plugins(self):
        n = dict(action=dict(op='read',key='plugin:echo_result'),pluginCalls=[call('中文')],files=['a.txt'])
        p = plan(n,**check('file:a.txt','echo-中文'))
        ctx = self.engine.call('context',dict(plan=p))
        self.assertEqual(list(ctx['nodeGrants']['a']['plugins']),['greet'])
        ref = self.begin(p)
        row = self.wait(ref)
        self.assertTrue(row['attempts'][0]['pluginCalls'][0]['ok'])
        self.assertNotIn(str(ECHO),json.dumps(row))
        self.engine.call('merge',dict(ref,revision=row['revision']))
        self.assertEqual((self.root/'a.txt').read_text('utf8'),'echo-中文')
        self.engine.call('rollback',ref)
        self.assertFalse((self.root/'a.txt').exists())

    def test_prepared_inputs_visible_only_to_automatic_node_checks(self):
        n = dict(skills=['style'],pluginCalls=[call()],action=True,
                 **check('plugin:echo_result','echo-sample'))
        n['tests'][0]['checks'].append(dict(expr=dict(op='contains',args=[
            dict(op='read',key='skill:style'),'LOCAL-INSTRUCTION']),expected=True))
        row = self.wait(self.begin(plan(n,**check('a',True))))
        self.assertEqual([c['ok'] for c in row['attempts'][0]['checks']],[True,True])
        self.assertNotIn('echo-sample',json.dumps({k:v for k,v in row.items() if k!='plan'}))
        n.pop('action')
        with self.assertRaisesRegex(ValueError,'scope'):
            self.engine.call('start',dict(plan=plan(dict(n,who='manager'))))

    def test_isolation(self):
        one = dict(who='manager',skills=['style'],plugins=['greet'])
        two = dict(who='manager',id='b',needs=['a'])
        p = plan(one,two)
        ref = self.begin(p)
        row = self.engine.call('status',ref)
        ticket = row['awaiting']['a']
        args = dict(ref,node='a',attempt=ticket)
        self.assertIn('LOCAL-INSTRUCTION',self.engine.call('use',dict(args,skill='style'))['text'])
        request = dict(args,plugin='greet',arguments={'value':'manual'})
        self.assertEqual(self.engine.call('use',request)['text'],'echo-manual')
        bad = [dict(request,node='b'),dict(request,v=2),dict(request,plugin='other'),
               dict(request,attempt='wrong'),dict(request,call='echo_result')]
        for item in bad:
            with self.assertRaises(ValueError):
                self.engine.call('use',item)
        outsider = Engine(self.root,self.store,'outsider')
        with self.assertRaisesRegex(ValueError,'session'):
            outsider.call('use',request)
        self.engine.call('commit',dict(args,value=1))
        with self.assertRaises(ValueError):
            self.engine.call('use',request)
        other = self.engine.call('status',ref)['awaiting']['b']
        with self.assertRaisesRegex(ValueError,'plugin_scope'):
            self.engine.call('use',dict(request,node='b',attempt=other))
        self.engine.call('stop',dict(ref,confirm=True))

    def test_drift(self):
        p = plan(dict(action=1,skills=['style']),**check('a',1))
        ref = self.begin(p,False)
        self.skill.write_text('new','utf8')
        with self.assertRaisesRegex(ValueError,'plugin_changed'):
            self.engine.call('approve',ref)
        row = self.engine.call('revise',dict(ref,plan=p))
        ref.update(v=row['v'])
        self.engine.call('approve',ref)
        row = self.wait(ref)
        self.skill.write_text('updated','utf8')
        with self.assertRaisesRegex(ValueError,'plugin_changed'):
            self.engine.call('merge',dict(ref,revision=row['revision']))
        self.assertEqual(self.engine.call('context',dict(ref,plan=p))['retained'],[])
        revised = self.engine.call('revise',dict(ref,plan=p))
        self.assertFalse(revised['done'])
        self.assertEqual(revised['versions'][-1]['nodeGrants'],row['nodeGrants'])
        self.assertNotEqual(revised['nodeGrants'],row['nodeGrants'])

    def test_catalog_export(self):
        folder = self.base/'plugin'
        (folder/'skills'/'shared').mkdir(parents=True)
        (folder/'skills'/'shared'/'SKILL.md').write_bytes(self.skill.read_bytes())
        (folder/'sample.py').write_bytes(ECHO.read_bytes())
        manifest = dict(mcpServers={'local':dict(command='python',args=['-I','-B','./sample.py']),
                                    'remote':dict(url='https://example.invalid')})
        (folder/'.mcp.json').write_text(json.dumps(manifest),'utf8')
        cli = [sys.executable,'-I','-B','-X','utf8',str(SRC/'plugin_catalog_cli.py')]
        summary = json.loads(subprocess.check_output([*cli,'scan',folder]))[0]
        self.assertEqual(summary['servers'],['local'])
        self.assertEqual(summary['unsupported'],['remote'])
        self.assertNotIn('sample.py',str(summary))
        output = self.base/'new.json'
        args = [*cli,'export',folder,'--workspace',self.root,'--output',output,
                '--skill','style=shared','--tool','greet=local/echo']
        subprocess.run(args,capture_output=True,check=True,timeout=10)
        self.assertNotEqual(subprocess.run(args,capture_output=True,timeout=10).returncode,0)
        self.assertIn(str(folder/'sample.py'),json.loads(output.read_bytes())['plugins']['greet']['args'])
        (self.store/REGISTRY).write_bytes(output.read_bytes())
        n = dict(action=dict(op='read',key='plugin:echo_result'),skills=['style'],pluginCalls=[call()])
        row = self.wait(self.begin(plan(n,**check('a','echo-sample'))))
        self.assertTrue(row['checks'][0]['ok'])

    def host_plan(self):
        spec = dict(tool='existing_clock',description='Return current time',inputSchema={'type':'object'})
        fixed = dict(id='clock_result',plugin='clock',arguments={})
        return plan(dict(action=dict(op='read',key='plugin:clock_result'),pluginCalls=[fixed]),
                    hostTools={'clock':spec},**check('a','fixture-time'))

    def test_host_request(self):
        ref = self.begin(self.host_plan())
        row = self.engine.call('delivery',dict(ref,seconds=5))
        item, = row['hostRequests']
        self.assertEqual(item['tool'],'existing_clock')
        self.assertEqual(item['arguments'],{})
        self.assertEqual(self.engine.call('status',dict(ref,compact=True))['hostRequests'],[item])
        reply = {k:v for k,v in item.items() if k!='arguments'}
        for bad in [dict(reply,v=2),dict(reply,request='x'),dict(reply,node='wrong'),dict(reply,plugin='greet'),
                    dict(reply,tool='different'),dict(reply,attempt='stale')]:
            with self.assertRaises(ValueError):
                self.engine.call('reply',dict(bad,text='fixture-time'))
        with self.assertRaisesRegex(ValueError,'sensitive'):
            self.engine.call('reply',dict(reply,text='Bearer '+'x'*32))
        request = dict(name='taskflow_pm_reply',arguments=dict(reply,text='fixture-time'))
        self.assertFalse(handle(self.engine,'tools/call',request).get('isError'))
        self.assertTrue(handle(self.engine,'tools/call',request)['isError'])
        row = self.wait(ref)
        self.assertEqual(row['hostRequests'],[])
        self.assertTrue(row['attempts'][0]['pluginCalls'][0]['ok'])
        self.assertEqual(row['done']['a']['value'],'fixture-time')

    def test_host_revoke_and_decline(self):
        for stop in (True,False):
            ref = self.begin(self.host_plan())
            item, = self.engine.call('delivery',dict(ref,seconds=5))['hostRequests']
            if stop:
                self.engine.call('stop',dict(ref,confirm=True))
                with self.assertRaisesRegex(ValueError,'stale_request'):
                    self.engine.call('reply',dict(item,text='fixture-time'))
                self.assertEqual(self.drained(ref)['phase'],'stopped')
            else:
                self.engine.call('reply',dict(item,decline=True))
                self.assertEqual(self.wait(ref,'repair')['error'],'host_declined')
            self.assertFalse(self.engine.call('status',ref)['hostRequests'])

    def test_deny_unknown_and_over_budget(self):
        with self.assertRaisesRegex(ValueError,'plugin_limit'):
            n = dict(who='manager',plugins=['greet'],pluginCalls=[dict(call(),id='k'+str(i)) for i in range(8)])
            self.engine.call('context',dict(plan=plan(n)))
        denied = self.host_plan()
        denied['hostTools']['clock']['tool']='mcp__taskflow__taskflow_pm_start'
        with self.assertRaisesRegex(ValueError,'host_tool'):
            self.engine.call('context',dict(plan=denied))

    def test_invalid_config_and_plan(self):
        for extra in (dict(plugins=['greet']),dict(skills=['../style']),dict(skills=['style']*2),
                      dict(pluginCalls=[dict(call(),command='bad')]),
                      dict(pluginCalls=[call('Bearer '+'a'*40)]),dict(pluginCalls=[call(),call()])):
            with self.assertRaises(ValueError):
                self.engine.call('context',dict(plan=plan(dict(action=1,**extra))))
        for bad in (dict(command='python'),dict(tool='taskflow_pm_start'),dict(env={}),
                    dict(args=[str(SRC/'server.py')]),dict(command='npx')):
            self.data['plugins']['greet'] = dict(spec(),**bad)
            self.save()
            self.assertEqual(self.engine.call('context',{})['nodeCatalog']['unavailable'],['plugins:greet'])
            with self.assertRaises(ValueError):
                self.engine.call('start',dict(plan=plan(dict(action=1,pluginCalls=[call()]))))
        (self.store/REGISTRY).write_text('{"plugins":{},"plugins":{}}','utf8')
        self.assertEqual(self.engine.call('context',{})['nodeCatalog']['error'],'plugin_registry')
        clean = dict(nodes=[dict(id='a',seconds=1,action=1)],**check('a',1))
        row = self.engine.call('start',dict(plan=clean))
        self.wait(dict(id=row['id'],v=row['v']))

    def test_manager_mcp(self):
        p = plan(dict(who='manager',pluginCalls=[call()]))
        def rpc(name,**kw):
            result = handle(self.engine,'tools/call',dict(name='taskflow_'+name,arguments=kw))
            self.assertFalse(result.get('isError'),result)
            return json.loads(result['content'][0]['text'])
        row = rpc('pm_start',plan=p)
        self.assertEqual(row['autoReview']['decision'],'manual')
        ref = dict(id=row['id'],v=row['v'])
        rpc('approve',**ref)
        ticket = rpc('status',**ref)['awaiting']['a']
        result = rpc('pm_use',**ref,node='a',attempt=ticket,call='echo_result')
        self.assertEqual(result['text'],'echo-sample')
        self.assertNotIn('echo-sample',json.dumps(rpc('status',**ref)))
        rpc('stop',**ref,confirm=True)

    def test_protected_results(self):
        p = plan(dict(action=1,pluginCalls=[call('secret')]),**check('a',1))
        row = self.wait(self.begin(p),'repair')
        self.assertEqual(row['error'],'plugin_result_sensitive')
        self.assertNotIn('A'*32,json.dumps(row))
        self.assertFalse(row['attempts'][0]['pluginCalls'][0]['ok'])

    def drained(self,ref):
        end = time.monotonic()+6
        while time.monotonic()<end:
            row = self.engine.call('status',ref)
            if not row['draining']:
                break
            time.sleep(.05)
        self.assertFalse(row['draining'])
        return row

    def test_cancel_plugin(self):
        ref = self.begin(plan(dict(action=1,pluginCalls=[call('wait')]),**check('a',1)))
        time.sleep(.4)
        self.engine.call('stop',dict(ref,confirm=True))
        row = self.drained(ref)
        self.assertFalse(row['done'])
        self.assertEqual(row['phase'],'stopped')

    def test_chat_and_workspace_inputs(self):
        import workspace
        from types import SimpleNamespace
        self.store.joinpath('.taskflow-data').touch()
        script = self.base/'compute.py'
        script.write_text('import json\nfrom pathlib import Path\ndata=json.loads(Path("inputs.json").read_bytes())["data"]\n'
                          'print(json.dumps({"value":data["plugin:echo_result"] if "skill:style" in data else ""}))')
        def emit(path,data):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data if isinstance(data,bytes) else json.dumps(data).encode())
        opt = SimpleNamespace(tool='probe',script=script,access='read',action='grant-tool',
                              target=self.base/'app',codex=None)
        grant = workspace.install(opt,dict(data=self.store,workspace=self.root),emit)
        inputs = dict(skills=['style'],pluginCalls=[call()])
        ws = dict(**inputs,workspace=dict(tool='probe',version=grant['version']),tools=['workspace'])
        state = self.wait(self.begin(plan(ws,authorizeWorkspace=True,**check('a','echo-sample'))))
        self.assertTrue(state['checks'][0]['ok'])
        seen = []
        def chat(job,n):
            seen.append(job)
            return dict(value=job['data']['plugin:echo_result'])
        with patch.dict(os.environ,TF_ENABLE_MODEL='1',TF_CHAT_PORT='54321',TF_CHAT_MODEL='one'), \
             patch('core.provider.request',side_effect=chat):
            n = dict(**inputs,task='test',provider='chat',model='one')
            self.wait(self.begin(plan(n,authorizeModels=True,**check('a','echo-sample'))))
        self.assertIn('LOCAL-INSTRUCTION',seen[0]['data']['skill:style'])
        self.assertNotIn(str(ECHO),json.dumps(seen))

    def test_plugin_version(self):
        ref = self.begin(plan(dict(action=1,pluginCalls=[call()]),**check('a',1)),False)
        self.data['plugins']['greet']['description']='Different tool'
        self.save()
        with self.assertRaisesRegex(ValueError,'plugin_changed'):
            self.engine.call('approve',ref)
        self.assertEqual(self.engine.call('status',ref)['attempts'],[])

    def test_retry_agent_dynamic_schema(self):
        import agent_worker
        self.data['plugins']['greet'].pop('inputSchema')
        self.save()
        observed = []
        def exchange(url,headers,payload,timeout,usage,cancel):
            body = json.loads(payload)
            observed.append(body)
            usage['requests'] += 1
            msg = dict(role='assistant')
            if len(observed)<3:
                args = dict(value='bad-input' if len(observed)==1 else 'retried')
                msg.update(tool_calls=[dict(id='n'+str(len(observed)),type='function',
                                function=dict(name='tf_greet',arguments=json.dumps(args)))])
            else:
                msg['content']='completed'
            choice = dict(message=msg,finish_reason='stop' if 'content' in msg else 'tool_calls')
            return dict(model='one',choices=[choice]),None
        with patch.dict(os.environ,TF_ENABLE_AGENT_WORKER='1',TF_AGENT_MODELS='[{"model":"one"}]',
                        TF_AGENT_ENDPOINT='http://127.0.0.1:1/v1/test'), \
             patch.object(agent_worker,'_request',side_effect=exchange):
            n = dict(task='test',plugins=['greet'],provider='agent',model='one')
            row = self.wait(self.begin(plan(n,authorizeModels=True,**check('a','completed'))))
        self.assertEqual([c['ok'] for c in row['attempts'][0]['pluginCalls']],[False,True])
        self.assertEqual(observed[0]['tools'][-1]['function']['description'],'Discovered echo')
        self.assertIn('plugin_tool_error',observed[1]['messages'][-1]['content'])
        self.assertIn('echo-retried',observed[2]['messages'][-1]['content'])


if __name__=='__main__':
    unittest.main()
