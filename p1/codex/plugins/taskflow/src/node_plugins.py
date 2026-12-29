"""One approved attempt, one allowlist. Nothing here imports a plugin into the host."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

import attempt_sandbox
import node_catalog as catalog
from planner import Refusal, digest, dump, need


@contextmanager
def _scratch():
    temp = tempfile.TemporaryDirectory(prefix='tf-mcp-')
    try:
        yield temp.name
    finally:
        # A Windows process can keep its current directory busy briefly after exit.
        deadline = time.monotonic()+2
        while True:
            try:
                temp.cleanup()
                break
            except OSError as exc:
                if getattr(exc,'winerror',None) not in (5,32,145) or time.monotonic()>=deadline:
                    raise Refusal('plugin_cleanup') from None
                time.sleep(.05)


def _run(spec, inputs, cancel, timeout, *, describe=False):
    import plugin_wire

    with _scratch() as folder:
        env = {k:v for k,v in os.environ.items() if k.upper() in (
            'SYSTEMROOT','WINDIR','SYSTEMDRIVE','LANG','LC_ALL','PATHEXT')}
        env.update(HOME=folder,USERPROFILE=folder,APPDATA=folder,LOCALAPPDATA=folder,
                   TMP=folder,TEMP=folder,TMPDIR=folder,PATH=os.defpath,
                   PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
        args = [spec['command'],*spec['args']]
        kw = dict(cwd=folder,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL)
        if os.name=='nt':
            from codex_worker import _windows_tree as tree
        else:
            from posix_tree import process_tree as tree
        need(not cancel.is_set(),'plugin_cancelled')
        try:
            with ExitStack() as stack:
                # Close pipes only after killing the process group, even on blocked reads.
                pipes = stack.enter_context(ExitStack())
                proc = stack.enter_context(tree(args,**kw))
                pipes.callback(proc.stdout.close)
                pipes.callback(proc.stdin.close)
                result = plugin_wire.invoke(proc,spec['tool'],inputs,cancel,timeout,describe=describe)
        except (ValueError, OSError, subprocess.SubprocessError, RecursionError) as exc:
            if cancel.is_set():
                raise Refusal('plugin_cancelled') from None
            if str(exc)=='plugin_tool_error':
                raise Refusal('plugin_tool_error') from None
            raise Refusal('plugin_timeout' if 'timeout' in str(exc) else 'plugin_failed') from None
        need(not cancel.is_set(),'plugin_cancelled')
        if describe:
            schema = result.get('inputSchema')
            need(isinstance(schema,dict) and schema.get('type')=='object','plugin_schema')
            desc = result.get('description') or spec['description']
            need(isinstance(desc,str),'plugin_description')
            info = dict(inputSchema=schema,description=desc[:1024])
            catalog.safe_data(info,16384,'plugin_schema')
            return info
        need(isinstance(result,str) and len(result.encode())<=catalog.MAX_RESULT,'plugin_result_size')
        need(not attempt_sandbox._contains_secret(Path('result.txt'),result.encode()),'plugin_result_sensitive')
        return result


class Access:
    """Callbacks can run on a relay thread. Use a private ledger connection per call."""
    def __init__(self,engine,key,node,ticket,grants,host,version):
        self.engine = engine
        self.key = key
        self.node = node
        self.ticket = ticket
        self.grants = grants
        self.host,self.version = host,version
        self.closed = threading.Event()
        need(not self.is_set(),'plugin_cancelled')
        self.entries = catalog.selected(engine.store,engine.root,grants,host)
        self.tools = [dict(name='tf_'+alias,description=self.entries['plugins'][alias]['description'],
                           inputSchema=self.entries['plugins'][alias]['inputSchema'])
                      for alias in node.get('plugins',[])]
        self.audit = []
        self.lock = threading.Lock()

    def is_set(self):
        if self.closed.is_set():
            return True
        with self.engine.ro() as db:
            self.engine.check_binding(db)
            row = db.execute("select json_extract(body,?),json_extract(body,'$.phase') from runs "
                             'where id=? and owner=?',
                             ('$.active.'+dump(self.node['id'])+'.id',self.key,self.engine.session)).fetchone()
        return not row or row!=(self.ticket,'running')

    def close(self):
        self.closed.set()
        # A disconnected Codex worker can leave an active relay call behind.
        with self.lock:
            pass

    def call(self,name,arguments,timeout=90):
        need(isinstance(name,str) and name.startswith('tf_') and
             name[3:] in self.node.get('plugins',[]),'plugin_scope')
        return self.invoke(name[3:],arguments,timeout)

    def invoke(self,alias,arguments,timeout=90):
        need(isinstance(arguments,dict),'plugin_arguments')
        catalog.safe_data(arguments,catalog.MAX_INPUT,'plugin_arguments')
        need(self.lock.acquire(blocking=False),'plugin_busy')
        try:
            need(len(self.audit)<catalog.MAX_CALLS,'plugin_limit')
            need(not self.is_set(),'plugin_cancelled')
            spec = catalog.selected(self.engine.store,self.engine.root,self.grants,self.host)['plugins'][alias]
            item = dict(plugin=alias,ok=False)
            self.audit.append(item)
            if spec.get('host'):
                text = self.engine.host_tools.invoke(self,alias,spec['tool'],arguments,timeout)
            else:
                text = _run(spec,arguments,self,min(15,timeout))
            item.update(ok=True,bytes=len(text.encode()),digest=digest(text))
            return text
        finally:
            self.lock.release()

    def prepare(self,job):
        # Do not modify the original immutable lease input or persist source contents.
        data = dict(job['data'])
        for tool in self.tools:
            spec = self.entries['plugins'][tool['name'][3:]]
            if spec['discover']:
                tool.update(_run(spec,{},self,10,describe=True))
        for name,skill in self.entries['skills'].items():
            data['skill:'+name] = skill['text']
        for call in self.node.get('pluginCalls',[]):
            data['plugin:'+call['id']] = self.invoke(call['plugin'],call['arguments'])
        extra = {k:v for k,v in data.items() if k.startswith(('skill:','plugin:'))}
        need(len(dump(extra).encode())<=128000,'plugin_context_size')
        need(not self.is_set(),'plugin_cancelled')
        return dict({k:v for k,v in job.items() if k not in ('nodeGrants','hostTools')},data=data)


def manager(engine,arg):
    """Resolve a manual lease without holding a database write lock over plugin I/O."""
    key, node_id, ticket = arg['id'], arg['node'], arg['attempt']
    with engine.tx() as db:
        engine.check_binding(db)
        state = engine.get(db,key)
        need(state['phase']=='running' and type(arg.get('v')) is int and state['v']==arg['v'],'stale')
        active = state['active'].get(node_id)
        need(active and active.get('manual') and active['id']==ticket,'stale_attempt')
        node = next(n for n in state['plan']['nodes'] if n['id']==node_id)
        from core import makejob
        need(digest(makejob(state,node))==active['input'],'stale_input')
        grants = state.get('nodeGrants',{}).get(node_id)
        need(grants and sum(k in arg for k in ('skill','plugin','call'))==1,'plugin_scope')
        access = Access(engine,key,node,ticket,grants,state['plan'].get('hostTools',{}),state['v'])
        if 'skill' in arg:
            name = catalog.alias(arg['skill'])
            need(name in node.get('skills',[]),'plugin_scope')
            return dict(skill=name,text=access.entries['skills'][name]['text'])
        if 'call' in arg:
            fixed = next((c for c in node.get('pluginCalls',[]) if c['id']==arg['call']),None)
            need(fixed and 'arguments' not in arg,'plugin_scope')
            name, inputs = fixed['plugin'],fixed['arguments']
        else:
            name, inputs = catalog.alias(arg['plugin']),arg.get('arguments',{})
            need(name in node.get('plugins',[]),'plugin_scope')
        row = next(a for a in state['attempts'] if a['id']==ticket)
        if name in access.host:
            need(isinstance(inputs,dict),'plugin_arguments')
            catalog.safe_data(inputs,catalog.MAX_INPUT,'plugin_arguments')
            return dict(managerTool=access.host[name]['tool'],plugin=name,arguments=inputs)
        need(len(row.get('pluginCalls',[]))<catalog.MAX_CALLS,'plugin_limit')
        need(not active.get('pluginBusy'),'plugin_busy')
        active['pluginBusy'] = True
        engine.save(db,state)
    try:
        result = access.invoke(name,inputs)
    finally:
        with engine.tx() as db:
            state = engine.get(db,key)
            active = state['active'].get(node_id,{})
            if active.get('id')==ticket:
                active.pop('pluginBusy',None)
            row = next(a for a in state['attempts'] if a['id']==ticket)
            row.setdefault('pluginCalls',[]).extend(access.audit)
            engine.save(db,state)
    need(not access.is_set(),'stale_attempt')
    return dict(plugin=name,text=result)
