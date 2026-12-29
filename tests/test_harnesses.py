"""Launch the generated MCP commands locally. No host account, network or registration."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'p1/codex/plugins/taskflow/src'
sys.path.insert(0,str(SRC))
from server import MODEL_PROMPT, VERSION
from deployment import HARNESSES, PLUGIN_HOSTS

PLAN = json.loads((ROOT/'tests/fixtures/harness-plan.json').read_bytes())
VARIABLES = dict(claude='CLAUDE_PLUGIN_ROOT',gemini='extensionPath',
                 copilot='PLUGIN_ROOT',cursor='CURSOR_PLUGIN_ROOT',
                 qoder='QODER_PLUGIN_ROOT',workbuddy='CODEBUDDY_PLUGIN_ROOT',
                 codebuddy='CODEBUDDY_PLUGIN_ROOT',qwen='extensionPath',
                 antigravity='PLUGIN_ROOT',openclaw='PLUGIN_ROOT')


def config(path):
    return json.loads(path.read_bytes())


class ManagerGuidance(unittest.TestCase):
    def test_node_capabilities_in_all_manager_prompts(self):
        for path in ('p1/codex/plugins/taskflow/skills/taskflow/SKILL.md',
                     'windows/pack/codex/skills/taskflow-rewrite/SKILL.md',
                     'harnesses/SKILL.md'):
            with self.subTest(path=path):
                text = (ROOT/path).read_text(encoding='utf8')
                for field in ('nodeCatalog','plan.authorizePlugins=true','模型或额度许可不包含插件许可',
                              'pluginCalls','taskflow_pm_use','plan.hostTools','hostRequests',
                              'taskflow_pm_reply','decline=true'):
                    self.assertIn(field,text)


def command(folder, host, legacy=False):
    if host=='kilocode' and not legacy:
        local = config(folder/'.kilo/kilo.jsonc')['mcp']['taskflow']
        assert local['type']=='local'
        return local['command']
    if host=='opencode':
        value = config(folder/('opencode-v1.json' if legacy else 'opencode.json'))['mcp']
        server = (value if legacy else value['servers'])['taskflow']
        assert server['type']=='local'
        return server['command']
    if host=='zed':
        server = config(folder/'settings.json')['context_servers']['taskflow']
    elif host=='vscode' and legacy:
        server = config(folder/'.vscode/mcp.json')['servers']['taskflow']
    else:
        name = {'claude':'.claude-plugin/plugin.json','gemini':'gemini-extension.json',
                'vscode':'.mcp.json','qoder':'.mcp.json','kimi':'kimi.plugin.json',
                'qwen':'qwen-extension.json','qcoder':'.kiro/settings/mcp.json',
                'kiro':'.kiro/settings/mcp.json','qoder-cn':'.qoder-cn/mcp.json',
                'droid':'.factory/mcp.json','continue':'.continue/mcpServers/mcp.json',
                'comate':'.comate/mcp.json','devin':'.devin/mcp_config.json',
                'kilocode':'.kilocode/mcp.json','roo':'.roo/mcp.json',
                'claude-desktop':'claude_desktop_config.json','cline':'cline_mcp_settings.json',
                'windsurf':'mcp_config.json','antigravity':'mcp_config.json'}.get(host,'mcp.json')
        server = config(folder/name)['mcpServers']['taskflow']
    argv = [server['command'],*server['args']]
    if host=='kimi':
        assert server['cwd']=='./' and argv[5]=='./src/server.py'
        # Model the host's cwd. test_host_relocation also runs the raw command.
        argv[5] = str(folder/argv[5])
    if host in VARIABLES:
        variable = '$'+'{'+VARIABLES[host]+'}'
        assert variable in argv[5]
        argv[5] = argv[5].replace(variable,str(folder))
    return argv


class Peer:
    def __init__(self, process):
        self.process = process
        self.seq = 0

    def rpc(self, method, params=None):
        self.seq += 1
        msg = dict(jsonrpc='2.0',id=self.seq,method=method,params=params or {})
        self.process.stdin.write(json.dumps(msg)+'\n')
        self.process.stdin.flush()
        result = json.loads(self.process.stdout.readline())
        if result.get('id')!=self.seq or 'error' in result:
            raise AssertionError(result)
        return result['result']

    def call(self, name, fail=None, **arguments):
        # A client-provided cwd or thread must not change a deployment's scope.
        params = dict(name='taskflow_'+name, arguments=arguments)
        if name=='pm_context':
            params['_meta']=dict(cwd='ignored',threadId='foreign')
        result = self.rpc('tools/call',params)
        text = result['content'][0]['text']
        if fail:
            if not result.get('isError') or fail not in text:
                raise AssertionError(text)
            return
        if result.get('isError'):
            raise AssertionError(text)
        return json.loads(text)


class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name).resolve()
        cls.project = cls.base/'本地 & offline project'
        cls.project.mkdir()
        cls.out = cls.base/'plugins with space'
        cls.env = {k:v for k,v in os.environ.items() if k.upper() in {
            'PATH','SYSTEMROOT','WINDIR','PATHEXT','TEMP','TMP','LANG','TMPDIR'}}
        cls.env.update(HOME=str(cls.base),XDG_DATA_HOME=str(cls.base/'data'),
                       LOCALAPPDATA=str(cls.base/'win'),TF_ENABLE_CODEX_WORKER='0',TF_ENABLE_AGENT_WORKER='0')
        cls.builder = [sys.executable,'-I','-B',str(ROOT/'tools/build_harness.py')]
        subprocess.run([*cls.builder,'all',cls.out,'--workspace',cls.project],check=True,
                       stdout=subprocess.PIPE,env=cls.env,cwd=cls.base,timeout=25)

    @contextmanager
    def open(self, host, *extra, legacy=False, argv=None, timeout=35):
        cmd = argv or command(self.out/host,host,legacy)
        with subprocess.Popen([*cmd,*extra],stdin=-1,stdout=-1,encoding='utf8',
                              cwd=self.base,env=self.env) as process:
            timer = Timer(timeout,process.kill)
            timer.start()
            try:
                peer = Peer(process)
                hello = peer.rpc('initialize',dict(protocolVersion='2025-11-25',capabilities={},
                                                   clientInfo=dict(name='test',version='1')))
                self.assertEqual(hello['protocolVersion'],'2025-11-25')
                self.assertEqual(hello['instructions'],MODEL_PROMPT)
                process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                yield peer
            finally:
                timer.cancel()
                process.stdin.close()
                self.assertEqual(process.wait(12),0)

    def test_plugin_layout(self):
        self.assertEqual(set(p.name for p in self.out.iterdir()),set(HARNESSES))
        for host in HARNESSES:
            folder = self.out/host
            for name in ('src/server.py','src/board.html','src/posix_tree.py','NOTICE.txt','LICENSE'):
                self.assertTrue((folder/name).is_file())
            self.assertIn(MODEL_PROMPT,(folder/'skills/taskflow/SKILL.md').read_text('utf8'))
            self.assertFalse(list(folder.rglob('*.db')))
            self.assertFalse(list(folder.rglob('*.pyc')))
            cmd = command(folder,host)
            self.assertEqual(cmd[1:5],['-I','-B','-X','utf8'])
            self.assertEqual(Path(cmd[5]).resolve(),folder/'src/server.py')
            self.assertEqual(cmd[6:],['--harness',host,'--root',str(self.project)])
            if host in ('opencode','vscode','kilocode'):
                self.assertEqual(cmd,command(folder,host,legacy=True))
        for host,name in [('claude','.claude-plugin/plugin.json'),('cursor','.cursor-plugin/plugin.json'),
                          ('copilot','plugin.json'),('gemini','gemini-extension.json')]:
            meta = config(self.out/host/name)
            self.assertEqual(meta['name'],'taskflow')
            self.assertEqual(meta['version'],VERSION)
        self.assertEqual(config(self.out/'cursor/.cursor-plugin/plugin.json')['mcpServers'],'./mcp.json')
        self.assertIn(MODEL_PROMPT,(self.out/'gemini/GEMINI.md').read_text('utf8'))
        copilot = self.out/'copilot'
        for name in ('plugin','mcp'):
            self.assertEqual(config(copilot/(name+'.json'))['$schema'],
                             'https://agent-plugins.org/schemas/1.0.0/'+name+'.schema.json')
        self.assertFalse(Path(command(copilot,'copilot')[0]).is_absolute())

    def test_list_matches_generated_targets(self):
        before = set(self.base.iterdir())
        result = subprocess.run([*self.builder,'--list'],env=self.env,cwd=self.base,
                                capture_output=True,check=True,timeout=10)
        self.assertEqual(before,set(self.base.iterdir()))
        catalog = json.loads(result.stdout)
        self.assertEqual([item['id'] for item in catalog],list(HARNESSES))
        self.assertEqual(len(set(HARNESSES)),len(HARNESSES))
        self.assertEqual([item['id'] for item in catalog if item['kind']=='plugin'],list(PLUGIN_HOSTS))
        for item in catalog:
            folder = self.out/item['id']
            self.assertTrue((folder/item['entry']).is_file())
            self.assertIn(item['entry'],(folder/'README.md').read_text('utf8'))
        self.assertNotEqual(command(self.out/'qcoder','qcoder'),command(self.out/'kiro','kiro'))

    def test_plugin_archives(self):
        for host in PLUGIN_HOSTS:
            with self.subTest(host=host):
                dest = self.base/(host+'.zip')
                args = [*self.builder,host,dest,'--zip','--workspace',self.project,'--profile','sample']
                build = subprocess.run(args,env=self.env,cwd=self.base,capture_output=True,
                                       check=True,timeout=25)
                self.assertEqual(json.loads(build.stdout),dict(archives=[str(dest)]))
                with zipfile.ZipFile(dest) as archive:
                    self.assertIsNone(archive.testzip())
                    paths = set(archive.namelist())
                    self.assertTrue({'src/server.py','skills/taskflow/SKILL.md','README.md'} <= paths)
                    self.assertFalse(any(name.startswith(('.kimi/','.kimi-code/','.codebuddy/','.workbuddy/'))
                                         or name.startswith('/') or '..' in name.split('/') for name in paths))
                    self.assertIn(MODEL_PROMPT,archive.read('skills/taskflow/SKILL.md').decode())
                    self.assertNotIn(str(dest).encode(),archive.read('README.md'))
                    extracted = self.base/('installed '+host)
                    archive.extractall(extracted)
                cmd = command(extracted,host)
                self.assertEqual(Path(cmd[5]).resolve(),extracted/'src/server.py')
                self.assertEqual(cmd[6:],['--harness',host,'--root',str(self.project),'--profile','sample'])
                with self.open(host,argv=cmd) as peer:
                    self.assertEqual(peer.call('pm_context')['host'],host)
                original = dest.read_bytes()
                self.assertNotEqual(subprocess.run(args,env=self.env,cwd=self.base,
                                    capture_output=True,timeout=10).returncode,0)
                self.assertEqual(original,dest.read_bytes())

    def test_reject_nonportable_archive(self):
        for host,name in (('all','all.zip'),('qcoder','qcoder.zip'),('kimi','no_extension')):
            dest = self.base/name
            result = subprocess.run([*self.builder,host,dest,'--zip','--workspace',self.project],
                                    cwd=self.base,env=self.env,capture_output=True,timeout=10)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(dest.exists())

    def test_stdio(self):
        for host in HARNESSES:
            with self.subTest(host=host), self.open(host) as peer:
                tools = {t['name']:t for t in peer.rpc('tools/list')['tools']}
                self.assertNotIn('taskflow_bind_workspace',tools)
                self.assertEqual(len(tools),27)
                self.assertIn('taskflow_pm_reply',tools)
                self.assertIn('taskflow_pm_use',tools)
                self.assertIn('authorizePlugins',tools['taskflow_pm_propose']['inputSchema']['properties']['plan']['properties'])
                self.assertIn(MODEL_PROMPT,tools['taskflow_pm_propose']['description'])
                context = peer.call('pm_context')
                self.assertEqual(context['host'],host)
                self.assertEqual(context['workspaceScope'],'fixed')
                self.assertEqual(context['root'],str(self.project))
                self.assertEqual(context['historyScope'],'process')
                self.assertEqual(context['modelPrompt'],MODEL_PROMPT)
                peer.call('bind_workspace',fail='host_managed_workspace',root=str(self.base))
                self.assertEqual(peer.call('open')['entries'],[])
                res = peer.rpc('resources/list')['resources'][0]
                self.assertIn('mcp-app',res['mimeType'])
                preview = peer.call('pm_context',plan=PLAN)
                self.assertEqual(preview['decision']['chosen']['mode'],'direct')
                row = peer.call('pm_propose',plan=PLAN,confirm=True)
                self.assertEqual(row['phase'],'approval')
                self.assertFalse(row['attempts'])
                ref = dict(id=row['id'],v=row['v'])
                # Simulated user accepts exactly this revision.
                peer.call('approve',**ref)
                latest = peer.call('delivery',seconds=10,**ref)
                self.assertEqual(latest['phase'],'review',latest.get('error'))
                self.assertEqual(latest['reviewNode']['needs'],['b'])
                self.assertTrue(latest['checks'][0]['ok'])
                peer.call('merge',fail='review',revision='stale',**ref)
                self.assertFalse((self.project/'a.txt').exists())
                delivered = peer.call('merge',revision=latest['revision'],**ref)
                self.assertEqual(delivered['phase'],'delivered')
                self.assertEqual((self.project/'a.txt').read_bytes()+(self.project/'b.txt').read_bytes(),b'AB')
                self.assertEqual((self.project/'output.md').read_bytes(),latest['report'].encode())
                self.assertEqual(peer.call('open')['entries'][0]['id'],row['id'])
                peer.call('rollback',**ref)
                self.assertEqual(list(self.project.iterdir()),[])

    def test_packaged_node_access(self):
        """Exercise the generated server and a real local plugin under each launcher."""
        skill = self.base/'local guide.md'
        skill.write_text('Use the offline dictionary.','utf8')
        local = dict(command=sys.executable, args=['-I','-B',str(ROOT/'tests/fixtures/echo_plugin.py')],
                     tool='echo')
        host_spec = dict(tool='existing_clock',description='Read host date',inputSchema={'type':'object'})
        for host in HARNESSES:
            with self.subTest(host=host):
                store = self.base/('catalog '+host)
                store.mkdir()
                (store/'node-plugins.json').write_text(json.dumps(
                    dict(skills=dict(guide=str(skill)),plugins=dict(dictionary=local))),'utf8')
                with self.open(host,'--store',str(store)) as peer:
                    available = peer.call('pm_context')['nodeCatalog']
                    self.assertEqual(set(available['plugins']),{'dictionary'})
                    self.assertEqual(set(available['skills']),{'guide'})
                    lookup = dict(id='lookup',who='worker',seconds=1,skills=['guide'],
                        pluginCalls=[dict(id='word',plugin='dictionary',arguments=dict(value=host))],
                        action=dict(op='read',key='plugin:word'),required=['instructions'],
                        tests=[dict(id='instructions',checks=[dict(expr=dict(op='contains',args=[
                            dict(op='read',key='skill:guide'),'offline dictionary']),expected=True)])])
                    clock = dict(id='date',who='worker',seconds=1,needs=['lookup'],
                        pluginCalls=[dict(id='date',plugin='clock',arguments={})],
                        action=dict(op='read',key='plugin:date'))
                    checks = [dict(expr=dict(op='read',key=k),expected=v)
                              for k,v in [('lookup','echo-'+host),('date','simulated-date')]]
                    plan = dict(authorizePlugins=True,hostTools=dict(clock=host_spec),
                                nodes=[lookup,clock],required=['results'],tests=[dict(id='results',checks=checks)])
                    row = peer.call('pm_start',plan=plan)
                    self.assertEqual(row['phase'],'approval')
                    self.assertEqual(set(row['nodeGrants']['date']),{'plugins'})
                    self.assertEqual(set(row['nodeGrants']['date']['plugins']),{'clock'})
                    ref = dict(id=row['id'],v=row['v'])
                    peer.call('approve',**ref)
                    pending = peer.call('delivery',seconds=10,**ref)
                    request, = pending['hostRequests']
                    self.assertEqual((request['node'],request['tool'],request.pop('arguments')),
                                     ('date','existing_clock',{}))
                    peer.call('pm_reply',**request,text='simulated-date')
                    latest = peer.call('delivery',seconds=10,**ref)
                    self.assertEqual(latest['phase'],'review',latest.get('error'))
                    self.assertEqual([c['ok'] for c in latest['checks']],[True,True])
                    peer.call('merge',revision=latest['revision'],**ref)
                    self.assertEqual((self.project/'output.md').read_bytes(),latest['report'].encode())
                    peer.call('rollback',**ref)
                    self.assertFalse((self.project/'output.md').exists())

    def test_isolation(self):
        common = ['--store',str(self.base/'shared')]
        with self.open('stdio',*common) as one, self.open('stdio',*common) as two:
            run = one.call('pm_propose',plan=PLAN,confirm=True)
            self.assertEqual(two.call('history'),[])
            two.call('status',fail='session',id=run['id'])
        args = [*common,'--profile','paired']
        with self.open('stdio',*args) as one:
            row = one.call('pm_propose',plan=PLAN,confirm=True)
        with self.open('stdio',*args) as reopened:
            self.assertEqual(reopened.call('pm_context')['historyScope'],'profile')
            self.assertEqual(reopened.call('history')[0]['id'],row['id'])
        with self.open('claude',*args) as other:
            self.assertEqual(other.call('history'),[])
        with self.open('stdio',*common,'--profile','other') as other:
            self.assertEqual(other.call('history'),[])

    def test_generated_profile(self):
        out = self.base/'profile build'
        elsewhere = self.base/'another'
        elsewhere.mkdir()
        subprocess.run([*self.builder,'all',out,'--workspace',self.project,'--profile','team-1'],
                       check=True,stdout=subprocess.PIPE,env=self.env,cwd=self.base,timeout=25)
        for host in HARNESSES:
            with self.subTest(host=host):
                cmd = command(out/host,host)
                self.assertEqual(Path(cmd[5]).resolve(),out/host/'src/server.py')
                self.assertEqual(cmd[6:],['--harness',host,'--root',str(self.project),'--profile','team-1'])
                if host in ('opencode','vscode','kilocode'):
                    self.assertEqual(cmd,command(out/host,host,legacy=True))
                with self.open(host,argv=cmd) as peer:
                    self.assertEqual(peer.call('pm_context')['historyScope'],'profile')
                    row = peer.call('pm_propose',plan=PLAN,confirm=True)
                with self.open(host,argv=cmd) as reopened:
                    self.assertEqual(reopened.call('history')[0]['id'],row['id'])
                cmd[9] = str(elsewhere)
                with self.open(host,argv=cmd) as other:
                    self.assertEqual(other.call('history'),[])

    def test_reject_unsafe_settings(self):
        for dest,extra in [(self.out,[]),(self.project/'bad',[]),(self.base/'invalid',['--profile','../a'])]:
            result = subprocess.run([*self.builder,'claude',dest,'--workspace',self.project,*extra],
                                    cwd=self.base,env=self.env,capture_output=True,timeout=10)
            self.assertNotEqual(result.returncode,0)
        for args in (['--store',str(self.project/'nested')],['--profile','bad/path'],
                     ['--plugin'],['--root','.'],['--root',str(self.out/'stdio')]):
            cmd=command(self.out/'stdio','stdio')
            r = subprocess.run([*cmd,*args],env=self.env,cwd=self.base,input=b'',capture_output=True,timeout=10)
            self.assertNotEqual(r.returncode,0)
        self.assertFalse((self.project/'nested').exists())

    def test_malformed_input(self):
        with self.open('stdio') as peer:
            for msg,err in [('null',-32600),('[]',-32600),('{',-32700),
                            ('{"id":51,"method":"tools/list","params":[]}',-32602)]:
                peer.process.stdin.write(msg+'\n')
                peer.process.stdin.flush()
                reply = json.loads(peer.process.stdout.readline())
                self.assertEqual(reply['error']['code'],err)
            self.assertEqual(peer.rpc('ping'),{})
            self.assertEqual(peer.rpc('initialize',dict(protocolVersion='unknown'))['protocolVersion'],'2025-11-25')


if __name__=='__main__':
    unittest.main()
