"""Scoped recovery, explicit node controls and read-only waits."""
import copy,time
from planner import need
from lifecycle import amend,can_afford
def wait_for(engine,arg):
    seconds=arg.get('seconds',0);park=arg.get('park',False)
    need(type(seconds)==int and 0<=seconds<=15 and type(park)==bool,'wait_bounds')
    until=time.monotonic()+(480 if park else seconds)
    while True:
        with engine.ro() as db:
            engine.check_binding(db)
            s=engine.get(db,arg['id'])
            if 'v' in arg:need(type(arg['v'])==int and arg['v']==s['v'],'stale')
            if s['plan'].get('hostTools') and engine.host_tools.pending(s):
                return engine.public(s)
            if s['phase']!='running' or s.get('held') or any(x['manual'] for x in s['active'].values()) or time.monotonic()>=until:
                return engine.public(s)
        time.sleep(min(.15,max(0,until-time.monotonic())))
from leases import revoke
def control(s,op,arg):
    need(arg.get('confirm') is True,'confirmation')
    need(s['phase'] in ('running','paused','held','repair','budget','blocked'),'phase')
    if op=='stop':
        revoke(s,list(s['active']),'stopped');s['phase']='stopped';return
    need(s['phase'] in ('running','paused','held'),'phase')
    i=arg['node'];held=s.setdefault('held',[])
    need(i in [n['id'] for n in s['plan']['nodes']] and i not in s['done'],'node_state')
    if op=='hold':
        need(i not in held,'node_state')
        revoke(s,[i],'held');held.append(i)
    else:
        need(i in held,'node_state');held.remove(i)
        if s['phase']=='held':s['phase']='running'
def _single_text(s,n):
    # A timeout can leave no output. Infer its shape from scoped inputs only.
    def resolve(expr,shape_only=False):
        if not isinstance(expr,dict) or 'op' not in expr:return expr
        op=expr['op']
        if op=='literal':return expr.get('value')
        if op=='read':
            key=expr['key']
            if key in n.get('needs',[]):return s['done'][key]['value']
            if isinstance(key,str) and key.startswith('ref:') and key[4:] in n.get('read',[]):
                return s['refs'][key[4:]]
            raise KeyError(key)
        args=expr.get('args',[])
        if not isinstance(args,list):raise TypeError('args')
        if op=='wait':return resolve(args[1],shape_only)
        if shape_only and op in ('concat','upper','encode'):return ''
        if op=='get':return resolve(args[0])[resolve(args[1])]
        # Only pure operations on resolved literals can reach the evaluator.
        # Selected values and input data must never be interpreted as actions.
        if op not in ('json','encode','upper','int','concat','add','mul','sub','div','contains','equal'):
            raise ValueError(op)
        from unit import run
        result=run(dict(op=op,args=[dict(op='literal',value=resolve(a)) for a in args]),{})
        # Nested encodes can double the number of escapes at every step.
        if isinstance(result,str) and len(result)>1_000_000:raise ValueError('size')
        return result
    try:return isinstance(resolve(n.get('action'),shape_only=True),str)
    except (LookupError,TypeError,ValueError,AttributeError,ArithmeticError,RecursionError):return False
def recovery(engine,s,arg):
    i=arg['node'];action=arg['action']
    need(s['phase']=='repair','phase')
    n=next((x for x in s['plan']['nodes'] if x['id']==i),None)
    rec=next((a for a in reversed(s['attempts']) if a['v']==s['v'] and a['node']==i),None)
    need(n and rec and rec.get('error') and rec['id']==arg.get('ticket'),'ticket')
    paths=n.get('files',[])
    failed=s.get('failed',{}).get(rec['id'],{})
    if action=='inspect':
        names=arg.get('paths',paths)
        need(set(names)<=set(paths),'scope')
        return dict(ticket=rec['id'],error=rec['error'],files={p:failed[p] for p in names if p in failed},missing=[p for p in names if p not in failed])
    need(isinstance(arg.get('reason'),str) and arg['reason'].strip(),'reason')
    if action=='stop':
        revoke(s,list(s['active']),'stopped');s.update(phase='stopped');return
    p=copy.deepcopy(s['plan']);target=next(x for x in p['nodes'] if x['id']==i)
    if action=='takeover':
        need(not p.get('managerZero') or not paths,'manager_zero')
        need(n.get('kind')!='verify' and ('workspace' not in n or paths),'weakened')
        edits=arg.get('edits',{})
        if 'files' in arg:
            edits={r['path']:r['content'] if 'content' in r else {'find':r['find'],'replace':r['replace']} for r in arg['files']}
        need(set(edits)==set(paths),'scope')
        value={k:amend(failed.get(k),v) for k,v in edits.items()} if paths else arg['value']
        if len(paths)==1 and (rec.get('singleText') or (not failed and _single_text(s,n))):
            value=value[paths[0]]
        target.update(who='manager',action=dict(op='literal',value=value))
        if target.get('checkout'):
            # Binary inputs are only legal on workspace checkouts.
            target['read']=[k for k in target['read'] if not p['refs'][k].get('asset')]
        for k in ('provider','model','effort','credits','fallbacks','routing','timeoutSeconds','maxTurns','workspace','checkout','skills','plugins','pluginCalls'):target.pop(k,None)
        if p.get('hostTools'):
            referenced={name for row in p['nodes'] for name in row.get('plugins',[])}
            referenced.update(c['plugin'] for row in p['nodes'] for c in row.get('pluginCalls',[]))
            p['hostTools']={k:v for k,v in p['hostTools'].items() if k in referenced}
        if 'workspace' in target.get('tools',[]):
            target['tools']=[t for t in target['tools'] if t!='workspace']
            if not target['tools']:target.pop('tools')
        need(not p.get('explicit') and not p.get('override'),'explicit_constraint')
    elif action=='upgrade':
        need(n.get('provider'),'upgrade_scope')
        if n['provider']=='agent':
            current=dict(model=rec['model'],effort=rec.get('effort'),maxTurns=n.get('maxTurns',12),
                         timeoutSeconds=n.get('timeoutSeconds',180))
            need(any(arg.get(k,v)!=v for k,v in current.items()),'model')
            arg={**{k:v for k,v in current.items() if v is not None},**arg}
            for k in ('maxTurns','timeoutSeconds'):
                if k in n or arg[k]!=current[k]:target[k]=arg[k]
        elif n['provider']=='codex':
            need('model' in arg or 'effort' in arg or 'timeoutSeconds' in arg,'model')
            arg={**{k:rec[k] for k in ('model','effort') if rec.get(k)},**arg}
            target.pop('model',None)
            need((rec.get('model'),rec.get('effort'),n.get('timeoutSeconds',300))!=(arg.get('model'),arg.get('effort'),arg.get('timeoutSeconds',n.get('timeoutSeconds',300))),'model')
        else:
            need(arg.get('model'),'model')
            need((rec.get('model'),rec.get('effort'))!=(arg.get('model'),arg.get('effort')),'model')
        for k in ('effort','fallbacks','routing','credits'):target.pop(k,None)
        target.update({k:arg[k] for k in ('model','effort','credits','fallbacks','routing') if k in arg})
        if n['provider']=='codex' and 'timeoutSeconds' in arg:target['timeoutSeconds']=arg['timeoutSeconds']
        # A fallback's quote belongs to its exact model and effort.
        choice=(target.get('model'),target.get('effort'))
        if 'credits' not in target and (n['provider']=='agent' or
                (n['provider']=='codex' and choice==(rec.get('model'),rec.get('effort')))):
            price=next((c.get('credits') for c in [n,*n.get('fallbacks',[])]
                        if (c.get('model'),c.get('effort'))==choice),None)
            if price is not None:target['credits']=price
        need(can_afford(s,target),'budget')
    else:need(False,'operation')
    engine.propose(s,p,True)

