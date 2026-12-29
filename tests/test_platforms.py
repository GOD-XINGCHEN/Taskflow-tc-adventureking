"""Shared plugin deployment, process ownership and prompt contract."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT/'p1/codex/plugins/taskflow'
SRC = PLUGIN/'src'
sys.path.insert(0, str(SRC))
import core
import deployment
import leases
import posix_tree
import server
import worker_discovery


class Platform(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_platform_paths(self):
        env = dict(HOME=str(self.tmp), LOCALAPPDATA=str(self.tmp/'win'), XDG_DATA_HOME=str(self.tmp/'xdg'))
        suffix = Path('TaskFlow/v1')
        self.assertEqual(deployment.data_root('win32',env), self.tmp/'win'/suffix)
        self.assertEqual(deployment.data_root('linux',env), self.tmp/'xdg'/suffix)
        self.assertEqual(deployment.data_root('darwin',env), self.tmp/'Library/Application Support'/suffix)
        env['XDG_DATA_HOME']='relative'
        self.assertEqual(deployment.data_root('linux',env), self.tmp/'.local/share'/suffix)
        for platform in ('win32','linux','darwin'):
            self.assertIsNone(deployment.data_root(platform,{}))
        for bad in ['NUL','x/con.txt','LPT1','../a','a/b.','a\\b','a:b','a/..','.ssh/key']:
            with self.assertRaises(ValueError,msg=bad):
                core.clean(self.tmp,bad)
        self.assertEqual(core.clean(self.tmp,'项目 A/new.py'), self.tmp/'项目 A/new.py')

    def test_real_defaults(self):
        root = self.tmp/'项目 A'
        root.mkdir()
        env = dict(os.environ)
        for k in list(env):
            if k.startswith(('TASKFLOW_', 'TF_')):
                del env[k]
        env.update(HOME=str(self.tmp), LOCALAPPDATA=str(self.tmp), XDG_DATA_HOME=str(self.tmp/'data'),
                   TF_ENABLE_CODEX_WORKER='0',TF_ENABLE_AGENT_WORKER='0')
        for host in ('codex','dsh'):
            flags = ['--codex'] if host=='codex' else ['--session','dsh/guest','--root',str(root)]
            request = dict(id=1, method='tools/call', jsonrpc='2.0',
                           params=dict(name='taskflow_pm_context', arguments={}, _meta=dict(threadId='guest',cwd=str(root))))
            response = subprocess.check_output([sys.executable,'-I','-B',str(SRC/'server.py'),'--plugin',*flags],
                                               input=(json.dumps(request)+'\n').encode(),env=env,timeout=15)
            result = json.loads(response)['result']
            self.assertFalse(result.get('isError'), result)
            data = json.loads(result['content'][0]['text'])
            self.assertEqual(data['root'], str(root))
            self.assertEqual(data['modelPrompt'],server.MODEL_PROMPT)
            folder = deployment.data_root(env=env)/host
            self.assertTrue((folder/'ledger.db').exists())
            if os.name=='posix':
                self.assertEqual(folder.stat().st_mode & 0o077,0)

    def test_permission_prompt(self):
        for path in (PLUGIN/'skills/taskflow/SKILL.md',ROOT/'windows/pack/codex/skills/taskflow-rewrite/SKILL.md'):
            text = path.read_text(encoding='utf8')
            self.assertIn(server.MODEL_PROMPT, text)
            self.assertIn('即使打算由经理直做', text)
        for op in ('context','start','propose'):
            tool = server.tool(op)
            self.assertTrue(tool['description'].startswith(server.MODEL_PROMPT))
            field = tool['inputSchema']['properties']['plan']['properties']['authorizeModels']
            self.assertNotIn('default',field)
        self.assertIn('本任务已明确授权或拒绝时不重复问',server.MODEL_PROMPT)
        self.assertIn('明确授权整个当前会话',server.MODEL_PROMPT)
        self.assertIn('新会话重新询问',server.MODEL_PROMPT)
        self.assertNotIn('authorizeModels',server.handle(None,'tools/call',dict(name='taskflow_pm_context'))['content'][0]['text'])

    def test_darwin_group_cleanup_requires_confirmed_exit(self):
        denied = PermissionError(errno.EPERM, 'operation not permitted')
        worker = Mock(pid=1234)
        with (patch.object(posix_tree, 'sys', platform='darwin') as platform,
              patch.object(posix_tree, 'signal', SIGKILL=9),
              patch.object(posix_tree, 'os') as system):
            for code in (0, 17):
                worker.poll.return_value = code
                system.killpg.reset_mock()
                system.killpg.side_effect = [denied, ProcessLookupError()]
                posix_tree._kill_group(worker)
                self.assertEqual(system.killpg.call_args_list, [call(worker.pid, 9), call(worker.pid, 0)])
            for host, code, probe in [('darwin', None, None), ('linux', 0, None),
                                      ('darwin', 0, None), ('darwin', 0, denied)]:
                with self.subTest(host=host, code=code, probe=probe):
                    platform.platform = host
                    worker.poll.return_value = code
                    system.killpg.reset_mock()
                    system.killpg.side_effect = [denied, probe]
                    with self.assertRaises(PermissionError):
                        posix_tree._kill_group(worker)
                    expected = [call(worker.pid, 9)]
                    if host == 'darwin' and code is not None:
                        expected.append(call(worker.pid, 0))
                    self.assertEqual(system.killpg.call_args_list, expected)

    @unittest.skipUnless(os.name=='posix','POSIX child status')
    def test_worker_exit_status(self):
        for code in (0, 17):
            with self.subTest(code=code), posix_tree.process_tree(
                    [sys.executable, '-I', '-B', '-c', f'raise SystemExit({code})']) as proc:
                self.assertEqual(proc.wait(timeout=8), code)

    @unittest.skipUnless(os.name=='posix','POSIX CLI, modes and process groups')
    def test_native_worker(self):
        binary = self.tmp/'codex'
        binary.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo "codex 1.2"; exit 0; fi\n'
                          'test "$TMPDIR" = "$HOME" || exit 4\ntest "$CODEX_HOME" != "$HOME" || exit 5\n'
                          'test -f "$CODEX_HOME/auth.json" || exit 6\ncat >/dev/null\nprintf OK > result.txt\n')
        binary.chmod(0o700)
        home = self.tmp/'.codex'
        home.mkdir()
        (home/'auth.json').write_text('{}')
        (home/'config.toml').write_text('model = "fixture"\n')
        project = self.tmp/'proj'
        project.mkdir()
        store = self.tmp/'store'
        with patch.dict(os.environ,{'TF_CODEX_BIN':str(binary),'HOME':str(self.tmp),'PATH':os.defpath},clear=True):
            self.assertEqual(worker_discovery.codex_info()['defaultModel'],'fixture')
            import threading
            result = core.codex_worker.run_codex_task(project,store,'r','id',
                       dict(task='test',files=['result.txt']),{}, {},threading.Event())
            self.assertEqual(result.get('value'),{'result.txt':'OK'},result)
            self.assertFalse((store/'r/id/codex-home').exists())
            self.assertFalse(list(project.iterdir()))

    @unittest.skipUnless(os.name=='posix','POSIX parent loss')
    def test_abrupt_host_exit(self):
        child = "import os,time;from pathlib import Path;Path('pid').write_text(str(os.getpid()));time.sleep(25)"
        host = ("import os,sys,time;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
                "from posix_tree import process_tree\n"
                "with process_tree([sys.executable,'-I','-c',sys.argv[2]]) as tree:\n"
                " while not Path('pid').exists():time.sleep(.01)\n"
                " os._exit(0)\n")
        subprocess.run([sys.executable,'-I','-B','-c',host,str(SRC),child],cwd=self.tmp,check=True,timeout=10)
        pid = int((self.tmp/'pid').read_text())
        until = time.monotonic()+4
        while leases.birth(pid) and time.monotonic()<until:
            time.sleep(.02)
        self.assertIsNone(leases.birth(pid))

    def test_local_workspace_tool(self):
        from types import SimpleNamespace
        import workspace
        tmp = self.tmp
        root = tmp/'project'
        root.mkdir()
        e = core.Engine(root,tmp/'state','s')
        (e.store/'.taskflow-data').touch()
        path = tmp/'compute.py'
        path.write_text('import json\nfrom pathlib import Path\nprint(json.dumps(dict(value=len(json.loads(Path("inputs.json").read_bytes())["data"]))))')
        def emit(path, data):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data if isinstance(data,bytes) else json.dumps(data).encode())
        spec = SimpleNamespace(tool='probe',script=path,access='read',action='grant-tool',target=tmp/'app',codex=None)
        grant = workspace.install(spec,dict(data=e.store,workspace=root),emit)
        plan = dict(authorizeWorkspace=True,nodes=[dict(id='a',who='worker',seconds=2,tools=['workspace'],
                     workspace=dict(tool='probe',version=grant['version']))])
        run = e.call('start',dict(plan=plan))
        self.assertEqual(run['phase'],'approval')
        ref = dict(id=run['id'],v=run['v'])
        e.call('approve',ref)
        result = e.call('delivery',dict(ref,seconds=10))
        self.assertEqual(result['phase'],'review',result['attempts'])
        self.assertEqual(result['done']['a']['value'],0)
        self.assertIn('inputs.json',result['attempts'][0]['workspace']['reads'])
