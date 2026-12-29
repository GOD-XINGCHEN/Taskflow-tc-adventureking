import argparse,sys,json,os,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from core import Engine,HOME,dump,need,Refusal
from deployment import data_root,private_directory,HARNESSES,fixed_session
VERSION='1.1.6'
MODEL_PROMPT=('每个新任务开始时，先查 taskflow_pm_context，在首次定案前主动询问一次模型授权。'
              '说清可用模型、建议并发数和可能消耗额度，询问“本次允许使用这些模型节点并发开发吗？”'
              '本任务已明确授权或拒绝时不重复问。用户明确授权整个当前会话时，在该范围内直接执行，单次授权只限本任务。新会话重新询问，未获明确同意不得启用模型节点。')
ops='open panel context propose start approve status history delivery revise merge reject retry recover rollback pause resume commit send usage concern resolve hold release stop use reply'.split()
PLUGIN_HINT=('空参 context 的 nodeCatalog 仅列出本机已登记能力。按需为各节点单独选择 skills 别名。'
             '多轮 agent、codex 和手动经理节点用 plugins 指定可调用工具，单轮或计算节点用 pluginCalls 指定固定调用。'
             '告知用户技能、工具和输入范围，用户同意后才可设置 plan.authorizePlugins=true 并批准当前版本。'
             '模型授权不包含插件授权。宿主已有的工具可声明 plan.hostTools，经理按 status.hostRequests 核对并调用后用 taskflow_pm_reply 回复。禁止自行下载、扩大权限或把口令写入计划。')
URI='ui://taskflow-rewrite/graph.html'
RESOURCE=dict(uri=URI,name='任务拓扑',mimeType='text/html;profile=mcp-app')
def name(op):return 'taskflow_'+('pm_' if op in ('context','propose','start','commit','recover','use','reply') else '')+op
def tool(k):
    if k=='reply':
        required=['id','v','node','attempt','request','plugin','tool']
        return dict(name=name(k),description='仅回复当前 hostRequests 中的一项。核对范围、参数及宿主原有授权后，调用同名宿主工具并回传必要的非敏感文本 text。不可用或不允许时传 decline=true，禁止伪造结果。',
                    inputSchema=dict(type='object',required=required,additionalProperties=False,
                        properties={key:dict(type='integer' if key=='v' else 'boolean' if key=='decline' else 'string')
                                    for key in required+['text','decline']}))
    if k=='use':
        return dict(name=name(k),description='仅当前 awaiting 的手动经理节点。传 id、v、node、attempt，并选 skill 读指令、plugin 加 arguments 调用工具，或 call 执行固定调用。不得代其他节点调用。',
                    inputSchema=dict(type='object',required=['id','v','node','attempt'],additionalProperties=False,
                        properties={key:dict(type='integer' if key=='v' else 'object' if key=='arguments' else 'string')
                                    for key in ('id','v','node','attempt','skill','plugin','arguments','call')}))
    if k=='bind_workspace':
        return dict(name=name(k),description='绑定当前 Codex 会话到用户指定的已有项目绝对目录。创建计划前调用。未结束任务禁止切换，重复绑定同一路径安全。',
                    inputSchema=dict(type='object',properties=dict(root=dict(type='string',minLength=1)),
                                     required=['root'],additionalProperties=False))
    desc={'recover':'失败时先看 decisionRequest，用 context 传 id、v 重比。upgrade 传 node、ticket、reason、model 和可选 effort、credits、fallbacks、routing，重新批准。恢复中断任务。手动票据过期时从 status.refresh 取 action=refresh、node、ticket，传 id、v 定向重新领取。','open':'在当前会话打开任务拓扑。不启动外部浏览器。','context':'空参取部署声明 resources 、同会话 history 和 experience，按授权与任务自由拆分和指派，无默认图。传 id、v 重比剩余工作，也可加 plan 试算 routes 与 outlook，用 managerReason 留下决策依据。模型节点 who=worker、provider=chat、model、task，可选 effort、credits、fallbacks（各自 model、effort、credits）和 routing（primary、reliability、cost、speed），必须先获用户授权，按宿主策略审批。inspect 返回授权文件依赖提示，read 选择全文，excerpts 单独按 path、start、count 取行。比较 plan。nodes 每项 id, seconds, needs, files, action 或 who=manager 等待提交。','propose':'提交拓扑，已授权模型计划默认自动审查。手动确认传 confirm=true。','start':'自主执行 plan。用户要求确认时必须 confirm=true。','merge':'经理验收后提供 id、v、revision 交付到绑定根目录。','commit':'提交经理承担的节点，提供 id、v、node、attempt 和 edits 或 value。','usage':'按唯一 key 上报当轮用量增量。'}
    fields={'id':'string','v':'integer','revision':'string','plan':'object','op':'string','row':'object','node':'string','attempt':'string','edits':'object','editsJSON':'string','text':'string','to':'string','replyTo':'integer','reason':'string','preview':'boolean','rebase':'boolean','compact':'boolean','execution':'string','nodes':'array','confirm':'boolean','seconds':'integer','park':'boolean','survey':'object','inspect':'array','excerpts':'array','read':'array','sequence':'integer','position':'object','action':'string','ticket':'string','model':'string','effort':'string','credits':'number','routing':'string','fallbacks':'array','token':'string','before':'string','after':'string','button':'string'}
    if k in ('propose','start','revise','context'):
        if k!='revise':desc[k]=MODEL_PROMPT+'\n'+desc[k]
        desc[k]=desc.get(k,'修订计划，传 id、v、plan。')+' 最终审核自动连接所有终点。以 output.md 为交付报告，可明确声明该文件，否则自动汇总。交付必须有计划级 required 与 tests。用 read 读取每个 file:相对路径及无文件终点节点 ID 断言预期值，或用受信套件。未覆盖请 revise。'
    schema=dict(type='object',properties={f:dict(type=t) for f,t in fields.items()},additionalProperties=True)
    for key in ('inspect','read'):schema['properties'][key]['items']={'type':'string'}
    schema['properties']['fallbacks']['items']=dict(type='object',required=['model'],properties=dict(model=dict(type='string'),effort=dict(type='string'),credits=dict(type='number',minimum=0)),additionalProperties=False)
    schema['properties']['nodes']['items']={'type':'object'}
    if k in ('context','propose','start','recover','revise'):
        desc[k]+=' workers.codex 表示本机能力。who=worker、provider=codex、task，model 和 effort 可选，timeoutSeconds 为 30–600 秒，默认 300。需 plan.authorizeModels=true，按宿主策略审批。upgrade 可仅调整 effort。'
        desc[k]+=' workers.agent 列出可用模型和推理强度。provider=agent 需要 model、task 和相同审批，使用沙箱工具。maxTurns 为 1–24，默认 12，timeoutSeconds 默认 180。upgrade 可调整模型、推理强度、轮数或超时。'
        desc[k]+=' 独立 Worker 仅接收该节点已批准的 files 原始快照、read 对应的完整 refs 和上游交付文件；行范围引用仅传摘录。显式声明依赖，缺少时修订计划并审批，不复制整个聊天目录。'
        turns=dict(type='integer',minimum=1,maximum=24,default=12)
        timeout=dict(type='integer',minimum=30,maximum=600,description='codex 默认 300 秒，agent 默认 180 秒。')
        props=schema['properties']
        props['nodes']['items']['properties']=dict(provider=dict(type='string',enum=['chat','codex','agent']),
            model=dict(type='string'),effort=dict(type='string'),task=dict(type='string'),timeoutSeconds=timeout,maxTurns=turns)
        props['plan']['properties']=dict(nodes=props['nodes'],authorizeModels=dict(type='boolean',
            description='仅在用户明确授权本任务的模型节点后设为 true。计划审批与模型授权分别处理。'))
        if k=='recover':props.update(timeoutSeconds=timeout,maxTurns=turns)
    if k in ('context','propose','start','revise'):
        desc[k]+=' '+PLUGIN_HINT
        props=schema['properties']
        aliases=dict(type='array',items=dict(type='string'),maxItems=8,uniqueItems=True)
        calls=dict(type='array',maxItems=8,items=dict(type='object',required=['id','plugin','arguments'],
                   properties=dict(id=dict(type='string'),plugin=dict(type='string'),arguments=dict(type='object')),
                   additionalProperties=False))
        props['nodes']['items'].setdefault('properties',{}).update(skills=aliases,plugins=aliases,pluginCalls=calls)
        props['plan'].setdefault('properties',{}).update(nodes=props['nodes'],authorizePlugins=dict(type='boolean'),
            hostTools=dict(type='object',additionalProperties=dict(type='object',required=['tool','description','inputSchema'],
                           properties=dict(tool=dict(type='string'),description=dict(type='string'),inputSchema=dict(type='object')),
                           additionalProperties=False)))
    schema['properties']['excerpts']['items']=dict(type='object',properties=dict(path=dict(type='string'),start=dict(type='integer',minimum=1),count=dict(type='integer',minimum=1)),required=['path','start','count'],additionalProperties=False)
    result=dict(name=name(k),description=desc.get(k,'任务拓扑 '+k+'，写操作须传 id、v。'),inputSchema=schema)
    if k=='open':result['_meta']={'ui':{'resourceUri':URI,'visibility':['model','app']},'openai/ui':{'entrypoints':[{'type':'thread'}]},'openai/outputTemplate':URI}
    if k=='panel':result['_meta']={'ui':{'visibility':['app']}}
    return result
def codex_review(e,op,arg,value):
    if op not in ('start','propose','revise','recover') or not isinstance(value,dict) or value.get('phase')!='approval':
        return value
    plan=value['plan']
    if value.get('nodeGrants'):
        return dict(value,autoReview=dict(decision='manual',reason='node_plugins'))
    if arg.get('preview') or arg.get('execution')=='preview' or arg.get('confirm') or plan.get('confirm'):
        return value
    # Use the normal approval transaction so stale versions, drift and capacity
    # checks remain authoritative. Never grant a missing model/workspace permission.
    if plan.get('authorizeWorkspace') or any(n.get('workspace') or n.get('checkout') for n in plan['nodes']):
        return dict(value,autoReview=dict(decision='manual',reason='workspace'))
    if any(n.get('provider') for n in plan['nodes']) and plan.get('authorizeModels') is not True:
        return value
    ref=dict(id=value['id'],v=value['v'])
    try:
        approved=e.call('approve',ref)
    except Refusal as exc:
        return dict(e.call('status',dict(id=ref['id'])),autoReview=dict(decision='blocked',reason=str(exc)))
    return dict(approved,autoReview=dict(decision='approve' if approved['phase']=='running' else 'blocked',source='codex_policy',**ref))

def handle(e,method,p):
    if method=='initialize':
        version=p.get('protocolVersion','2025-06-18')
        if version not in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25'):
            version='2025-11-25'
        return dict(protocolVersion=version,capabilities={'tools':{},'resources':{}},
                    serverInfo={'name':'taskflow-rewrite','version':VERSION},instructions=MODEL_PROMPT)
    if method=='ping':return {}
    if method=='resources/list':return dict(resources=[RESOURCE])
    if method=='resources/templates/list':return dict(resourceTemplates=[])
    if method=='resources/read':
        need(p['uri']==URI,'uri')
        return dict(contents=[dict(**RESOURCE,text=(HOME/'board.html').read_text(encoding='utf8'),_meta={'ui':{'csp':{'connectDomains':[],'resourceDomains':[]}}})])
    if method=='tools/list':return dict(tools=list(map(tool,ops)))
    if method=='tools/call':
        try:
            if e is None and p['name']=='taskflow_pm_context' and not p.get('arguments'):
                return dict(content=[dict(type='text',text=dump(dict(root=None,needsBinding=True,tool='taskflow_bind_workspace',modelPrompt=MODEL_PROMPT)))])
            if e is None and (p['name']=='taskflow_open' or
                              (p['name']=='taskflow_panel' and p.get('arguments',{}).get('op')=='history')):
                if p['name']=='taskflow_open':
                    return dict(content=[dict(type='text',text='请先绑定工作区')],_meta=dict(snapshot=[]))
                empty=dict(entries=[],root=None) if p['arguments'].get('includeWorkspace') else []
                return dict(content=[dict(type='text',text=dump(empty))])
            need(e,'workspace_unbound: taskflow_bind_workspace')
            op=next(k for k in ops if name(k)==p['name'])
            arg=p.get('arguments',{})
            if op in ('panel','open'):
                op=arg.get('op','history') if op=='panel' else 'history'
                need(op in ('history','status','propose','revise','approve','pause','resume','merge','reject','rollback','send','retry','recover','prepare_view','observe_view','view_load','view_save','hold','release','stop'),'panel')
            value=e.call(op,arg)
            if op=='context' and not arg:
                value=dict(value,modelPrompt=MODEL_PROMPT,pluginPrompt=PLUGIN_HINT)
                if getattr(e,'host',None) in HARNESSES:
                    value.update(host=e.host,workspaceScope='fixed',historyScope=e.history_scope)
            if op=='history' and p['name']=='taskflow_panel' and arg.get('includeWorkspace'):
                value=dict(entries=value,root=str(e.root))
            if getattr(e,'host',None)=='codex':value=codex_review(e,op,arg,value)
            if p['name']=='taskflow_open':
                text=dump(dict(root=str(e.root),entries=value)) if getattr(e,'host',None) in HARNESSES else '当前会话任务拓扑'
                return dict(content=[dict(type='text',text=text)],_meta=dict(snapshot=value))
            return dict(content=[dict(type='text',text=dump(value))])
        except Exception as exc:
            return dict(isError=True,content=[dict(type='text',text=str(exc) or 'invalid')])
    raise ValueError('method')
class Workspaces:
    """One persistent Codex thread binding per store. DSH keeps its host binding."""
    def __init__(self,opts):
        import sqlite3
        self.opts=opts
        self.engines={}
        self.store=Path(opts.store).resolve()
        private_directory(self.store)
        self.lock=threading.Lock()
        self.db=sqlite3.connect(self.store/'ledger.db',timeout=30,check_same_thread=False)
        with self.db:
            self.db.execute('create table if not exists thread_roots(thread text primary key, root text not null)')

    def validate(self,value):
        need(isinstance(value,str) and value.strip() and Path(value).is_absolute(),'workspace_absolute')
        need(not value.startswith(('\\\\','//')),'workspace_local')
        root=Path(value).resolve(strict=True)
        need(root.is_dir() and root!=root.parent,'workspace_directory')
        for excluded in (HOME.parent,self.store):
            need(not root.is_relative_to(excluded) and not excluded.is_relative_to(root),'workspace_overlap')
        return root

    def lookup(self,key):
        row=self.db.execute('select root from thread_roots where thread=?',(key,)).fetchone()
        return row[0] if row else None

    def legacy(self,tid):
        from core import digest
        path=self.opts.legacy_root or self.opts.root
        if not path or not Path(path).is_absolute() or not Path(path).is_dir():return
        if not self.db.execute("select 1 from sqlite_master where type='table' and name='runs'").fetchone():return
        root=str(Path(path).resolve())
        if self.db.execute('select 1 from runs where owner=? limit 1',(digest([tid,root]),)).fetchone():
            return root

    def resolve(self,tid,p):
        from core import digest
        key=digest(tid)
        prior=self.lookup(key)
        old=prior or self.legacy(tid)
        bind=p.get('name')=='taskflow_bind_workspace'
        if bind:
            arg=p.get('arguments',{})
            need(set(arg)=={'root'},'workspace_root_required')
            target=arg['root']
        else:
            target=old or (p.get('_meta') or {}).get('cwd') or self.opts.root
            if not target:return None
        cached=self.engines.get(tid)
        root=self.validate(target)
        if not bind and prior:need(root==Path(prior),'workspace_changed')
        if cached and prior==str(root)==str(cached.root):return cached
        if old and root==Path(old):root=Path(old)
        engine=Engine(root,self.store,tid,host='codex')
        # Re-check inside the ledger write lock. A concurrent start either
        # commits first and prevents a switch, or sees a stale binding in call().
        with self.db:
            self.db.execute('begin immediate')
            need(self.lookup(key)==prior,'workspace_changed')
            if old and root!=Path(old):
                import leases
                owner=digest([tid,old])
                leases.reap_stopped(self.db,self.store,owner)
                for body, in self.db.execute('select body from runs where owner=?',(owner,)):
                    s=json.loads(body)
                    need(s['phase'] in ('stopped','rejected','rolled_back','delivered') and
                         not s.get('active') and not s.get('draining') and not s.get('pending'),
                         'workspace_busy: '+s['id']+' '+s['phase'])
            self.db.execute('insert or replace into thread_roots values(?,?)',(key,str(root)))
        engine.binding_key=key
        self.engines[tid]=engine
        return engine

if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--root');a.add_argument('--store');a.add_argument('--plugin',action='store_true')
    group=a.add_mutually_exclusive_group(required=True)
    group.add_argument('--session');group.add_argument('--codex',action='store_true')
    group.add_argument('--harness',choices=HARNESSES)
    a.add_argument('--profile',help='Explicit shared history name for one fixed harness and workspace')
    a.add_argument('--legacy-root')
    opts=a.parse_args();sessions={}
    if opts.codex:ops.append('bind_workspace')
    if opts.profile is not None and not opts.harness:a.error('--profile requires --harness')
    if opts.harness:
        try:opts.session=fixed_session(opts)
        except (ValueError,OSError) as exc:a.error(str(exc))
    elif opts.plugin:
        if opts.store or (opts.codex and opts.root):
            a.error('ambiguous workspace binding')
        override=os.getenv('TASKFLOW_CODEX_STORE' if opts.codex else 'TASKFLOW_DSH_STORE')
        if opts.codex and not opts.legacy_root:opts.legacy_root=os.getenv('TASKFLOW_LEGACY_ROOT')
        data=data_root()
        if override is not None:
            if not Path(override).is_absolute() or not (Path(override)/'ledger.db').is_file():
                a.error('expected absolute path to an existing TaskFlow store')
            opts.store=Path(override)
        elif data:
            opts.store=data/('codex' if opts.codex else 'dsh')
    elif (not opts.codex and not opts.root) or not opts.store:
        a.error('specify --root and --store')
    if opts.codex and not opts.root:opts.root=os.getenv('TASKFLOW_WORKSPACE')
    bindings=Workspaces(opts) if opts.codex and opts.store else None
    lock=threading.Lock()
    def serve(line):
        request_id=None
        try:
            from worker import unique
            msg=json.loads(line,object_pairs_hook=unique)
            need(isinstance(msg,dict) and isinstance(msg.get('method'),str),'invalid_request')
            if 'id' not in msg:return
            request_id=msg['id']
            p=msg.get('params',{});tid=opts.session
            need(isinstance(p,dict) and isinstance(p.get('_meta',{}),dict),'invalid_params')
            if opts.codex:
                tid=(p.get('_meta') or {}).get('threadId')
                if isinstance(tid,str) and tid.strip():tid='codex/'+tid
                else:tid=None
            engine=None
            if msg['method']=='tools/call':
                try:
                    need(tid,'session_unavailable')
                    if opts.codex:
                        need(bindings,'workspace_store_unavailable')
                        with bindings.lock:engine=bindings.resolve(tid,p)
                    else:
                        need(p['name']!='taskflow_bind_workspace','host_managed_workspace')
                        if tid not in sessions:
                            if opts.plugin:
                                need(opts.root and Path(opts.root).is_absolute() and Path(opts.root).is_dir() and opts.store,'workspace')
                                root=Path(opts.root).resolve()
                                plugin=HOME.resolve().parent
                                need(root.parent!=root and not root.is_relative_to(plugin) and not plugin.is_relative_to(root),'workspace')
                            sessions[tid]=Engine(opts.root,opts.store,tid,host=opts.harness or 'dsh')
                            if opts.harness:sessions[tid].history_scope='profile' if opts.profile else 'process'
                        engine=sessions[tid]
                    if p['name']=='taskflow_bind_workspace':
                        result=dict(content=[dict(type='text',text=dump(dict(root=str(engine.root),scope='thread')))])
                    else:result=handle(engine,msg['method'],p)
                except Exception as exc:
                    result=dict(isError=True,content=[dict(type='text',text=str(exc) or 'invalid')])
                answer={'result':result}
            else:answer={'result':handle(None,msg['method'],p)}
        except (json.JSONDecodeError,UnicodeDecodeError):
            answer={'error':dict(code=-32700,message='parse_error')}
        except Refusal as exc:
            answer={'error':dict(code=-32602 if str(exc)=='invalid_params' else -32600,message=str(exc))}
        except Exception as exc:answer={'error':dict(code=-32601,message=str(exc))}
        with lock:
            sys.stdout.buffer.write((dump(dict(jsonrpc='2.0',id=request_id,**answer))+'\n').encode());sys.stdout.buffer.flush()
    for line in sys.stdin.buffer:
        try:long_wait=json.loads(line).get('params',{}).get('name')=='taskflow_delivery'
        except Exception:long_wait=False
        if long_wait:threading.Thread(target=serve,args=(line,),daemon=True).start()
        else:serve(line)
