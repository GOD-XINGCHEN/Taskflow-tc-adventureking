"""Deployment facts, session-local evidence and manager-authorized choices."""
import json, os, re, worker_discovery
from pathlib import Path
from planner import need, amount, decide, available
from lifecycle import can_afford, credits, totals, spent_decimal, reserved_decimal

def label(v):
    return isinstance(v,str) and 0<len(v)<=256 and v.strip()==v and v.isprintable()

def resources(rows,optional=False):
    need(isinstance(rows,list),'catalog')
    models={}
    for row in rows:
        need(isinstance(row,dict) and row.keys()<=set(('model','efforts','available')),'catalog')
        model=row['model'];efforts=row.get('efforts')
        need(label(model) and model not in models and type(row.get('available',True)) is bool,'model')
        if not optional or 'efforts' in row:
            need(isinstance(efforts,list) and all(label(e) for e in efforts) and len(set(efforts))==len(efforts),'efforts')
        models[model]=dict(model=model,efforts=efforts,available=row.get('available',True))
    return models

def catalog():
    # This is a deployment declaration, never an assertion of service health.
    port=os.getenv('TF_CHAT_PORT','')
    enabled=os.getenv('TF_ENABLE_MODEL')=='1'
    source='manifest' if 'TF_CHAT_CATALOG' in os.environ else 'environment' if 'TF_CHAT_MODELS' in os.environ else 'single'
    out=dict(source=source,enabled=enabled,probed=False,models=[],resources=[])
    if not enabled:return dict(out,reason='disabled')
    try:
        need(port.isascii() and port.isdigit() and 0<int(port)<=65535,'port')
        if source=='manifest':
            f=Path(os.environ['TF_CHAT_CATALOG'])
            need(f.is_absolute() and f.is_file() and f.stat().st_size<=262144,'manifest')
            rows=json.loads(f.read_bytes())
        elif source=='environment':rows=json.loads(os.environ['TF_CHAT_MODELS'])
        else:rows=[dict(model=os.environ['TF_CHAT_MODEL'])]
        models=resources(rows,source=="single")
        out.update(models=[k for k,v in models.items() if v['available']],resources=list(models.values()))
    except (KeyError,OSError,ValueError,TypeError,RecursionError):
        out.update(reason='invalid_or_missing_deployment')
    return out

def supports(facts,c,provider='chat'):
    if provider=='codex':
        info=facts.get('workers',{}).get('codex',{})
        return bool(info.get('available') and (not c.get('effort') or info.get('supportsEffort')))
    if provider=='agent':
        info=facts.get('workers',{}).get('agent',{})
        if not info.get('available'):return False
        rows=info.get('resources',[])
    else:rows=facts['resources']
    return any(r['model']==c['model'] and r['available'] and
               (not c.get('effort') or r['efforts'] is None or c['effort'] in r['efforts'])
               for r in rows)

def choices(n):
    primary={k:n[k] for k in ('model','effort','credits') if k in n}
    return [primary,*n.get('fallbacks',[])]

def validate(n):
    if not n.get('provider'):
        need('fallbacks' not in n and 'routing' not in n,'provider_required')
        return
    need(n['provider'] in ('chat','codex','agent'),'provider')
    need('workspace' not in n and 'action' not in n,'ambiguous_executor')
    need(n.get('routing','primary') in ('primary','reliability','cost','speed'),'routing')
    need(isinstance(n.get('fallbacks',[]),list),'fallbacks')
    seen=set()
    for c in choices(n):
        need(isinstance(c,dict) and c.keys()<={'model','effort','credits'},'model')
        if n['provider']=='codex':
            for field in ('model','effort'):
                if field in c:need(label(c[field]) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_./:+-]*',c[field]),field)
        else:need(label(c.get('model')),'model')
        if 'effort' in c:need(label(c['effort']),'effort')
        if 'credits' in c:amount(c['credits'])
        k=pair(c);need(k not in seen,'duplicate_choice');seen.add(k)

def pair(c):return c.get('model'),c.get('effort')

def history(db,owner,current=None):
    # Exclude stale callbacks, cancelled leases and other sessions, never return job data.
    stats={}
    def add(run):
        usage={u['attempt']:u for u in run['usage'] if u.get('attempt') and u.get('final')}
        for a in run['attempts']:
            if (not a.get('model') and a.get('provider')!='codex') or 'end' not in a or 'revoked' in a or a.get('notSent'):continue
            key=(a.get('provider','chat'),a['kind'],*pair(a))
            r=stats.setdefault(key,dict(kind=a['kind'],provider=a.get('provider','chat'),model=a['model'],effort=a.get('effort'),
                         attempts=0,failed=0,seconds=0,priced=0,credits=0))
            r['attempts']+=1;r['failed']+=int('error' in a)
            if 'error' not in a:r['seconds']+=max(0,a['end']-a['start'])
            cost=usage.get(a['id'],{}).get('credits')
            if cost is not None:r['priced']+=1;r['credits']+=cost
    for key,b in db.execute('select id,body from runs where owner=? order by rowid desc limit 64',(owner,)):
        if current is None or key!=current['id']:add(json.loads(b))
    if current:add(current)
    for r in stats.values():
        duration=r.pop('seconds');passed=r['attempts']-r['failed']
        r['meanSeconds']=duration/passed if passed else None
        r['meanCredits']=r.pop('credits')/r['priced'] if r['priced'] else None
        r['failureEstimate']=(r['failed']+1)/(r['attempts']+2)
    return stats

def facts(db,owner,s=None,brief=False):
    result=list(history(db,owner,s).values())
    return dict(**catalog(),workers=worker_discovery.discover(),history=result,historyScope='same session and root, recent runs, node outcomes',
                adviceOnly=True,experience=[] if brief else experience(db,owner))

def effective(n,c):
    return dict({k:v for k,v in n.items() if k not in ('model','effort','credits')},**c)

def compare(s,n,facts,exclude=()):
    mode=n.get('routing','primary')
    options=[]
    for idx,c in enumerate(choices(n)):
        h=next((r for r in facts['history'] if r.get('provider','chat')==n.get('provider','chat') and r['kind']==n.get('kind','implement') and pair(r)==pair(c)),{})
        estimate=h.get('failureEstimate',.5)
        cost=c.get('credits',h.get('meanCredits'))
        seconds=h.get('meanSeconds')
        if seconds is None:seconds=n.get('seconds')
        why=('attempted' if pair(c) in exclude else 'unavailable' if not supports(facts,c,n.get('provider','chat')) else
             'budget' if not can_afford(s,effective(n,c)) else None)
        dimensions=dict(cost=cost,speed=seconds,estimatedFailure=estimate)
        axis=estimate if mode in ('primary','reliability') else dimensions[mode]
        rank=(int(mode=='primary' and idx!=0),axis is None,axis or 0,estimate,cost is None,cost or 0,idx)
        options.append((rank,dict(choice=c,excluded=why,metrics=dimensions,samples=h.get('attempts',0))))
    ranked=[o for _,o in sorted(options)]
    selected=next((r['choice'] for r in ranked if not r['excluded']),None)
    return dict(policy=mode,selected=selected,comparison=ranked)

def retryable(error):
    return error in ('timeout','agent_max_turns','codex_exit','codex_unavailable','invalid_generation','model_transport','model_unavailable','model_http_408','model_http_429') or error.startswith(('failed:','model_http_5'))

def used(s,n,*,sent_only=False):
    return {pair(a) for a in s['attempts'] if a['node']==n['id'] and a['v']==s['v'] and
            not a.get('revoked') and 'error' in a and 'model' in a and not (sent_only and a.get('notSent'))}

def retry_nodes(s,op):
    # Only explicit retry reopens a failed, sent choice. Resume can restore an unsent route.
    latest={}
    for a in s['attempts']:
        if a.get('provider') and a['v']==s['v'] and a.get('error') and not a.get('revoked'):
            latest[a['node']]=a
    return {i:op for i,a in latest.items() if op=='retry' or a.get('notSent')}

def advice(s,facts):
    p=s['plan']
    pending={n['id']:n for n in p['nodes'] if n['id'] not in s['done'] and n['id'] not in s['active']}
    if not any(n.get('provider') for n in pending.values()):return {}
    order=list(pending)
    if p.get('budget') is not None and len(pending)>1:
        # A revision can still carry the old decision. Project the proposed plan
        # on a copy, giving the live ready queue priority over future starts.
        projected=dict(p,nodes=[dict(n) for n in p['nodes']])
        chosen=decide(projected,s['done']).get('chosen')
        if chosen:
            draining=[dict(role=a.get('role')) for a in s.get('draining',{}).values()]
            ready=available(projected,chosen,set(s['done']),s['active'],s.get('held',[]),draining)
            order=[n['id'] for n in ready]
            order+=[i for i in chosen['timeline'] if i in pending and i not in order]
    trial=dict(s,active=s['active'].copy())
    routes={}
    for i in order:
        n=pending[i]
        if n.get('provider'):
            match=compare(trial,n,facts,used(s,n,sent_only=True))
            routes[i]=match
            if match['selected'] is None:
                # Keep an individually affordable quote for the aggregate
                # forecast without treating it as an admitted route.
                if any(row['excluded']=='budget' for row in match['comparison']):
                    standalone=compare(s,n,facts,used(s,n,sent_only=True))['selected']
                    if standalone is not None:match['standalone']=standalone
                continue
            n=match['selected']
        # Reserve the selected quote only. These are not real attempts.
        trial['active'][i]=dict(id=None,reserve=n.get('credits',0))
    return routes

def request(s):
    if s['phase'] not in ('conflict','budget','repair','blocked'):return None
    t=totals(s)
    reserved=float(reserved_decimal(s))
    budget=s['plan'].get('budget')
    return dict(reason=s.get('error') or s['decision'].get('block'),phase=s['phase'],
                failures=[dict(node=a['node'],ticket=a['id'],error=a['error'],model=a.get('model'),effort=a.get('effort'))
                          for a in s['attempts'] if a['v']==s['v'] and a.get('error') and not a.get('revoked')],
                budget=budget,reserved=reserved,reported=t['reported']['credits'],
                unsettled=bool(t['missing'] or t['unknownCredits']),
                context=dict(id=s['id'],v=s['v']),next='refresh context, decide whether to recover, revise with approval or stop')



def experience(db,owner):
    # Outcomes of previous plans, including native/manual and local-only runs.
    groups={}
    for body, in db.execute('select body from runs where owner=? order by rowid desc limit 64',(owner,)):
        run=json.loads(body)
        if run['phase'] not in ('review','delivered','repair','conflict','stopped','rejected','rolled_back'):continue
        d=run.get('decision',{}).get('chosen')
        if not d:continue
        ns=run['plan']['nodes']
        k=(d['mode'].split(':')[0],len(ns),sum(len(n.get('needs',[])) for n in ns),d['capacity'])
        row=groups.setdefault(k,dict(mode=k[0],nodes=k[1],edges=k[2],capacity=k[3],runs=0,
                           delivered=0,awaitingReview=0,failedAttempts=0,changedPlans=0))
        row['runs']+=1
        row['delivered']+=int(run['phase']=='delivered')
        row['awaitingReview']+=int(run['phase']=='review')
        row['failedAttempts']+=sum('error' in a and 'revoked' not in a for a in run['attempts'])
        row['changedPlans']+=int(run['v']>1)
    return list(groups.values())

def outlook(trial,decision,options):
    pending=[n for n in trial['plan']['nodes'] if n['id'] not in trial['done'] and n['id'] not in trial['active']]
    costs=[(options[n['id']]['selected'] or options[n['id']].get('standalone')) if n.get('provider') else n for n in pending]
    missing=[n['id'] for n,c in zip(pending,costs) if c is None or c.get('credits') is None and n.get('provider')]
    reserve=reserved_decimal(trial)
    known=spent_decimal(trial)
    cap=trial['plan'].get('budget')
    planned=credits(c.get('credits',0) for c in costs if c is not None)
    blocked=[i for i,x in options.items() if x['selected'] is None]
    # A budget exclusion can also mean missing usage or an unpriced model.
    # Count only a provable lower bound, never a rejected primary on top of a fallback.
    minimum=[]
    for i in blocked:
        if i not in missing:continue
        quotes=[r['choice'].get('credits') for r in options[i].get('comparison',[]) if r['excluded']=='budget']
        if quotes and None not in quotes:minimum.append(min(credits([v]) for v in quotes))
    limit=credits([cap]) if cap is not None else None
    return dict(block=decision.get('block'),unroutable=blocked,unpricedOrBlocked=missing,
                pendingCredits=float(planned) if not missing else None,reserved=float(reserve),reported=totals(trial)['reported']['credits'],
                budget=cap,overBudget=limit is not None and (credits([known,reserve,planned,*minimum])>limit or bool(pending) and known>=limit),
                projectedSeconds=decision.get('chosen',{}).get('seconds'),advisoryOnly=True)
