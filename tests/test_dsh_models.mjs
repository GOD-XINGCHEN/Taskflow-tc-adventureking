import {createBridge} from '../windows/pack/dsh/model-bridge.js'
import assert from 'node:assert/strict'
import {execFile} from 'node:child_process'
import {cpSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {Readable} from 'node:stream'
import {pathToFileURL} from 'node:url'
import {runInNewContext} from 'node:vm'
import {promisify} from 'node:util'
const seen=[]
const llm={
 listProviders:()=>['a','b','offline'].map(id=>({id})),
 async listModels(id){if(id==='offline')throw Error();return [{id:'same'},{id:'no-tools',supportsTools:false}]},
 async *stream(o){
   seen.push([o.provider,o.model])
   assert.ok(o.sessionId)
   if(!created.has(o.sessionId))created.set(o.sessionId,{calls:[]})
   created.get(o.sessionId).calls.push(o.provider)
   const second=o.messages.length>1
   const granted=o.tools.find(t=>t.name==='tf_greet')
   if(granted){
     assert.match(o.messages[0].content[0].text,/SKILL-GUIDANCE/)
     assert.ok(granted.parameters.properties.value)
     assert.ok(!o.tools.some(t=>t.name==='tf_other'))
     if(second)assert.match(o.messages[2].content[0].text,/echo-dsh/)
   }
   if(second){
     assert.equal(o.messages[1].source.replayState.token,'signature')
     assert.equal(o.messages[2].toolCallId,'x')
   }
   yield {type:'block-end',index:0,block:{type:'tool-call',id:'x',name:second?'finish':granted?'tf_greet':'list_files',arguments:second?'{"summary":"done"}':granted?'{"value":"dsh"}':'{}'}}
   yield {type:'usage',usage:{inputTokens:10,outputTokens:5}}
   yield {type:'finish',reason:{kind:'tool-calls'},replayState:{token:'signature'}}
 }
}
const created=new Map()
let registered=0
const agents={create(){registered++;throw Error('desktop chat must stay silent')}}
const b=await createBridge(llm,agents,'project')
try{
 assert.deepEqual(b.models,['a/same','b/same'])
 const url=b.env.TF_AGENT_ENDPOINT
 assert.equal((await fetch(url,{method:'POST'})).status,403)
 assert.equal((await fetch(url,{method:'POST',headers:{authorization:'Bearer '+b.env.TF_AGENT_API_KEY},body:'{"model":"bad"}'})).status,400)
 await promisify(execFile)(process.env.TASKFLOW_PYTHON||(process.platform==='win32'?'python.exe':'python3'),['-B','-c',`
import sys,threading,tempfile,pathlib
sys.path.insert(0,'p1/codex/plugins/taskflow/src')
import agent_worker
with tempfile.TemporaryDirectory() as temp:
 # Match Engine's canonical workspace and store when TMPDIR uses a symlink.
 root=pathlib.Path(temp).resolve()/'root'
 root.mkdir()
 from concurrent.futures import ThreadPoolExecutor
 def run(i):
  model=['b/same','a/same','b/same'][i]
  n=dict(id='node'+str(i%2),model=model,task='test',files=[],provider='agent')
  updates=[]
  r=agent_worker.run_agent_task(root,root.parent/'data','run','try'+str(i),n,{}, {},threading.Event(),on_update=updates.append)
  assert r.get('message')=='done' and updates[0]['threadId']==r['threadId'],r
  return r['threadId']
 with ThreadPoolExecutor(2) as pool:
  ids=list(pool.map(run,[0,1]))
 ids.append(run(2))
 assert len(set(ids))==3
`],{env:{...process.env,...b.env}})
 assert.equal(created.size,3)
 assert.deepEqual([...created.values()].map(s=>s.calls.join('')).sort(),['aa','bb','bb'])
 await promisify(execFile)(process.env.TASKFLOW_PYTHON||(process.platform==='win32'?'python.exe':'python3'),['-B','-I','-c',`
import sys,json,time,tempfile
from pathlib import Path
sys.path.insert(0,'tests')
from test_node_plugins import Engine,spec,REGISTRY,check
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp).resolve()
    project=folder/'project'
    project.mkdir()
    e=Engine(project,folder/'store','dsh/demo',host='dsh')
    skill=folder/'SKILL.md'
    skill.write_text('SKILL-GUIDANCE')
    (e.store/REGISTRY).write_text(json.dumps(dict(skills=dict(style=str(skill)),plugins=dict(greet=spec(),other=spec()))))
    node=dict(id='x',who='worker',provider='agent',task='Use your registered tool.',seconds=3,
              model='a/same',plugins=['greet'],skills=['style'])
    plan=dict(nodes=[node],authorizePlugins=True,authorizeModels=True,**check('x','done'))
    s=e.call('start',dict(plan=plan))
    assert s['phase']=='approval'
    ref=dict(id=s['id'],v=s['v'])
    e.call('approve',ref)
    state=e.call('delivery',dict(ref,seconds=12))
    assert state['phase']=='review',(state['phase'],state['error'])
    assert state['attempts'][0]['pluginCalls'][0]['ok']
    assert state['attempts'][0]['threadId']
    assert 'SKILL-GUIDANCE' not in json.dumps(state)
`],{env:{...process.env,...b.env},timeout:25000})
 assert.equal(created.size,4)
 console.log('PASS DSH bridge, skill guidance, per-node MCP grant and tool result replay')
 const post=async data=>fetch(url,{method:'POST',headers:{authorization:'Bearer '+b.env.TF_AGENT_API_KEY},body:JSON.stringify(data)})
 const {threadId}=await (await post({model:'a/same',op:'open',node:'x',task:'cancel'})).json()
 assert.equal((await post({model:'b/same',threadId,step:1})).status,409)
 assert.equal((await post({model:'a/same',threadId,op:'close',ok:false})).status,200)
 assert.equal((await post({model:'a/same',threadId,step:1})).status,409)
 assert.ok(!created.has(threadId))
 const review=await b.withReviewer('a/same',new AbortController().signal,async id=>({decision:'approve'}))
 assert.ok(review.reviewSession&&!created.has(review.reviewSession))
 assert.equal(registered,0)
 console.log('Silent independent DSH sessions: concurrency, retry, replay, cancellation, isolation OK')
}finally{b.close()}

const dir=mkdtempSync(join(tmpdir(),'dsh-models-'))
const env=process.env,tools=new Map()
let route,dispose
const call=async(id,name,args={})=>JSON.parse(await tools.get('taskflow_'+name).execute(args,{agent:{session:{id,header:{}}}}))
async function panel(id,op,args={}){
 const req=Object.assign(Readable.from([JSON.stringify({id,query:{op,...args}})]),{
   method:'POST',socket:{remoteAddress:'127.0.0.1'},
   headers:{host:'localhost',origin:'dsh-app://app','content-type':'application/json','x-tf':'sidebar'}
 })
 const res={statusCode:200,setHeader(){},end(body){this.body=body}}
 await route.handler(req,res)
 assert.equal(res.statusCode,200,res.body)
 return JSON.parse(res.body)
}
try{
 process.env={...env,TF_ENABLE_AGENT_WORKER:'1',TF_AGENT_ENDPOINT:'',TF_AGENT_MODELS:''}
 cpSync(new URL('../windows/pack/dsh/',import.meta.url),dir,{recursive:true})
 writeFileSync(join(dir,'runtime.json'),JSON.stringify({command:process.execPath,args:[join(dir,'mock.cjs')]}))
 writeFileSync(join(dir,'mock.cjs'),`
 const approvals=[]
 const info={pid:process.pid,models:JSON.parse(process.env.TF_AGENT_MODELS||'[]')}
 let held
 require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
   const {id,params:{name,arguments:a}}=JSON.parse(line)
   const reply=(value,n=id)=>console.log(JSON.stringify({id:n,result:{content:[{text:JSON.stringify(value)}]}}))
   if(name==='taskflow_open'&&a.snapshot)return console.log(JSON.stringify({id,result:{
     content:[{text:'当前会话任务拓扑'}],_meta:{snapshot:a.snapshot}
   }}))
   if(name==='taskflow_delivery'){held=id;return}
   if(a.op==='release'){reply(info,held);held=null;return reply(info)}
   if(a.op==='history')return reply(a.includeWorkspace?{entries:a.entries||[],root:process.cwd()}:[])
   if(a.op==='status')return reply({...info,id:'work',phase:a.phase,draining:a.draining})
   if(a.op==='propose')return reply({id:a.id,v:2,phase:'approval',plan:a.plan,nodeGrants:a.nodeGrants})
   if(name==='taskflow_approve'){
     approvals.push(a)
     if(a.id==='stale')return console.log(JSON.stringify({id,error:{message:'stale'}}))
     return reply({...a,phase:'running',approvals,usage:[{input:1,output:2}]})
   }
   if(name==='taskflow_status')return reply({id:a.id,v:3,phase:'review',approvals})
   reply({...info,held:!!held,approvals})
 })
 `)
 // Drive the review deadline deterministically, without changing the host's MCP timers.
 const index=join(dir,'index.js')
 writeFileSync(index,readFileSync(index,'utf8')+`
 export let expireReview
 function setTimeout(fn,ms){
   if(ms===16000){expireReview=fn;return}
   return globalThis.setTimeout(fn,ms)
 }
 `)
 const service=await import(pathToFileURL(index))
 let mode='partial',lists=0,hungLists=0,emptyLists=0
 const replies=[],sessions=[]
 const provider={
   listProviders:()=>mode==='partial'?[{id:'hung'},{id:'ok'},{id:'empty'}]:[{id:'ok'}],
   async listModels(id){
     if(id==='hung'){
       if(++hungLists===1)return new Promise(()=>{})
       if(hungLists===2)throw Error('still offline')
       return [{id:'late'}]
     }
     if(id==='empty'){
       if(++emptyLists===1)throw Error('offline')
       return [{id:'text',supportsTools:false}]
     }
     lists++
     if(mode==='offline')throw Error('offline')
     return [{id:'m'}]
   },
   async *stream({sessionId,tools,signal}){
     sessions.push(sessionId)
     assert.deepEqual(tools,[])
     const {text,usage=[],timeout}=replies.shift()
     for(const value of usage)yield {type:'usage',usage:value}
     if(timeout){
       service.expireReview()
       await new Promise(resolve=>signal.addEventListener('abort',resolve,{once:true}))
       return
     }
     yield {type:'block-end',block:{type:'text',text}}
     yield {type:'finish',reason:{kind:'stop'}}
   }
 }
 service.apply({llm:provider,tools:{register(t){tools.set(t.name,t)}},
   webServer:{register(r){route=r;return ()=>{}}},effect(fn){dispose=fn()}})
 let guard
 try{
   const [first,second]=await Promise.race([
     Promise.all([call('partial','open'),call('partial','pm_context')]),
     new Promise((_,reject)=>{guard=setTimeout(()=>reject(Error('startup blocked by hung provider')),5000)})
   ])
   assert.equal(first.pid,second.pid)
   assert.deepEqual(first.models,[{model:'ok/m',efforts:[]}])
   assert.equal(lists,1)
 }finally{clearTimeout(guard)}

 // Retry only unfinished providers. A successful but filtered list adds no routes.
 const partialModels=()=>panel('partial','dsh_models')
 const original=await panel('partial','info')
 assert.deepEqual([lists,hungLists,emptyLists],[1,1,1])
 const unchanged=await call('partial','pm_context')
 assert.equal(unchanged.pid,original.pid)
 assert.deepEqual(unchanged.models,original.models)
 assert.deepEqual([lists,hungLists,emptyLists],[1,2,2])
 await panel('partial','status',{phase:'running'})
 assert.deepEqual(await partialModels(),['ok/m'])
 await panel('partial','status',{phase:'review',draining:['node']})
 assert.equal((await call('partial','pm_context')).pid,original.pid)
 assert.deepEqual([lists,hungLists,emptyLists],[1,2,2])
 await panel('partial','status',{phase:'review',draining:[]})
 const full=['ok/m','hung/late']
 assert.deepEqual(await Promise.all([partialModels(),partialModels()]),[full,full])
 const restored=await call('partial','pm_context')
 assert.notEqual(restored.pid,original.pid)
 assert.deepEqual(restored.models,full.map(model=>({model,efforts:[]})))
 assert.deepEqual(await partialModels(),full)
 assert.equal((await call('partial','open')).pid,restored.pid)
 assert.deepEqual([lists,hungLists,emptyLists],[1,3,2])
 console.log('PASS partial discovery, failed retry, active run protection and stable recovered catalog')

 mode='offline'
 const {pid}=await call('retry','open')
 const models=()=>panel('retry','dsh_models')
 assert.deepEqual(await models(),[])
 assert.equal((await panel('retry','info')).pid,pid)
 const delivery=call('retry','delivery')
 try{
   assert.equal((await panel('retry','info')).held,true)
   mode='online'
   assert.deepEqual(await models(),[])
   assert.equal((await panel('retry','status',{phase:'running'})).pid,pid)
 }finally{await panel('retry','release')}
 assert.equal((await delivery).pid,pid)
 await panel('retry','history')
 assert.deepEqual(await models(),[])
 assert.equal((await panel('retry','status',{phase:'review',draining:['node']})).pid,pid)
 assert.deepEqual(await models(),[])
 assert.equal((await panel('retry','status',{phase:'review',draining:[]})).pid,pid)
 const before=lists
 assert.deepEqual(await Promise.all([models(),models()]),[['ok/m'],['ok/m']])
 const recovered=await call('retry','pm_context')
 assert.deepEqual(recovered.models,[{model:'ok/m',efforts:[]}])
 assert.equal(lists,before+1)
 assert.equal((await call('retry','open')).pid,recovered.pid)
 console.log('PASS bounded discovery, idle recovery, pending delivery and running/draining protection')

 mode='offline'
 await call('snapshot','open')
 await panel('snapshot','status',{phase:'running'})
 mode='online'
 const openBoard=snapshot=>tools.get('taskflow_open').execute({snapshot},{agent:{session:{id:'snapshot',header:{}}}})
 assert.equal(await openBoard([{id:'other',phase:'review'}]),'当前会话任务拓扑')
 assert.deepEqual(await panel('snapshot','dsh_models'),[])
 assert.equal(await openBoard([{id:'work',phase:'review',draining:[]}]),'当前会话任务拓扑')
 assert.deepEqual(await panel('snapshot','dsh_models'),['ok/m'])

 mode='offline'
 await call('wrapped','open')
 await panel('wrapped','status',{phase:'running'})
 mode='online'
 await panel('wrapped','history',{includeWorkspace:true,entries:[{id:'other',phase:'review'}]})
 assert.deepEqual(await panel('wrapped','dsh_models'),[])
 await panel('wrapped','history',{includeWorkspace:true,entries:[{id:'work',phase:'review',draining:[]}]})
 assert.deepEqual(await panel('wrapped','dsh_models'),['ok/m'])

 const plan={nodes:[{id:'a',who:'manager',seconds:1,task:'inspect'}]}
 const propose=(id,args={})=>panel('retry','propose',{id,plan,...args})
 for(const args of [{confirm:true},{preview:true},{execution:'preview'},{plan:{...plan,confirm:true}}]){
   assert.equal((await propose('manual',args)).phase,'approval')
 }
 assert.equal((await propose('plugins',{nodeGrants:{a:['read']}})).autoReview.decision,'manual')
 assert.equal(sessions.length,0)
 const approve='{"decision":"approve","reason":"safe","usage":{"inputTokens":999,"outputTokens":999}}'
 const tokens=(inputTokens,outputTokens)=>({inputTokens,outputTokens})
 replies.push({text:'bad',usage:[tokens(2,1),tokens(10,3)]},{text:approve,usage:[tokens(7,4)]})
 const accepted=await propose('accepted')
 assert.equal(accepted.phase,'running')
 assert.deepEqual(accepted.approvals,[{id:'accepted',v:2}])
 assert.deepEqual(accepted.usage,[{input:1,output:2}])
 assert.deepEqual(accepted.autoReview,{decision:'approve',source:'reviewer',model:'ok/m',attempt:2,
   reviewSession:sessions[1],reason:'safe',usage:tokens(17,7)})
 assert.equal(new Set(sessions).size,2)

 replies.push({timeout:true,usage:[tokens(5,0)]},{text:approve})
 const stale=await propose('stale')
 assert.equal(stale.v,3)
 assert.equal(stale.autoReview.attempt,2)
 assert.deepEqual(stale.autoReview.usage,tokens(5,0))
 assert.deepEqual(stale.approvals,[...accepted.approvals,{id:'stale',v:2}])
 replies.push({text:'{"decision":"reject","reason":"scope"}',usage:[tokens(0,0)]})
 const rejected=await propose('reject')
 assert.equal(rejected.autoReview.decision,'reject')
 assert.deepEqual(rejected.autoReview.usage,tokens(0,0))
 replies.push({text:'',usage:[tokens(1,2)]},{text:'bad',usage:[tokens(3,4)]})
 const invalid=await propose('invalid')
 assert.equal(invalid.autoReview.decision,'unavailable')
 assert.deepEqual(invalid.autoReview.usage,tokens(4,6))
 assert.deepEqual((await panel('retry','info')).approvals,stale.approvals)
 replies.push({text:approve,usage:[tokens('1',2),tokens(-1,3),tokens(3),tokens(2,0.5)]})
 const noUsage=await propose('unknown')
 assert.equal(noUsage.autoReview.decision,'approve')
 assert.ok(!Object.hasOwn(noUsage.autoReview,'usage'))
 assert.deepEqual(noUsage.approvals,[...stale.approvals,{id:'unknown',v:2}])
 console.log('PASS review isolation, usage snapshots, timeout, stale approval and manual boundaries')
}finally{
 dispose?.()
 process.env=env
 rmSync(dir,{recursive:true,force:true,maxRetries:5})
}

// Exercise the real panel request map with a simulated clock and parent window.
const frontend=new URL('../frontend/src/bridge.ts',import.meta.url)
const ts=readFileSync(frontend,'utf8')
const {stripTypeScriptTypes,createRequire}=await import('node:module')
const js=stripTypeScriptTypes?stripTypeScriptTypes(ts):createRequire(frontend)('typescript').transpileModule(ts,{
 compilerOptions:{target:'ES2022',module:'ESNext'}
}).outputText
for(const dsh of [true,false]){
 const sent=[],timers=[]
 let receive
 const parent={postMessage(message){if(message.id)sent.push(message)}}
 const api=runInNewContext(js.replace(/^export /gm,'')+'\n;({init,call})',{
   document:{querySelector:()=>dsh},parent,window:{addEventListener(_,fn){receive=fn}},
   setTimeout(fn,ms){timers.push({fn,ms})}
 })
 const respond=result=>receive({source:parent,data:{id:sent.at(-1).id,result}})
 const ready=api.init()
 respond({})
 await ready
 for(const op of ['propose','revise','recover','approve','history']){
   const count=sent.length
   const request=api.call(op)
   const {fn,ms}=timers.at(-1)
   if(dsh&&['propose','revise','recover'].includes(op)){
     // First reviewer times out at 16s, second approves 15s later.
     if(ms<=31000)fn()
     respond({content:[{text:'{"phase":"running"}'}]})
     assert.equal((await request).phase,'running')
     assert.ok(ms>32000&&ms<=65000)
     fn()
   }else{
     assert.equal(ms,30000)
     fn()
     await assert.rejects(request,/宿主响应超时/)
   }
   assert.equal(sent.length,count+1)
 }
}
console.log('PASS DSH two-round review timeout, single submission and ordinary panel deadlines')
