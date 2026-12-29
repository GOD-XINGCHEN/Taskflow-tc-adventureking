import assert from 'node:assert/strict'
import {cpSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {Readable} from 'node:stream'
import {pathToFileURL} from 'node:url'
import {runInNewContext} from 'node:vm'
import {setImmediate as tick} from 'node:timers/promises'

const source=new URL('../windows/pack/dsh/',import.meta.url)
const dir=mkdtempSync(join(tmpdir(),'dsh-p1-'))
const tools=new Map()
let route,dispose
const call=(id,name,args={})=>tools.get('taskflow_'+name).execute(args,{agent:{session:{id,header:{}}}})
const open=(id,mode)=>call(id,'open',{mode})
async function panel(id,query={op:'history'}){
 const req=Object.assign(Readable.from([JSON.stringify({id,query})]),{
   method:'POST',socket:{remoteAddress:'127.0.0.1'},
   headers:{host:'localhost',origin:'dsh-app://app','content-type':'application/json','x-tf':'sidebar'}
 })
 const res={statusCode:200,setHeader(){},end(body){this.body=body}}
 await route.handler(req,res)
 assert.equal(res.statusCode,200,res.body)
 return JSON.parse(res.body)
}
try{
 cpSync(source,dir,{recursive:true})
 writeFileSync(join(dir,'runtime.json'),JSON.stringify({command:process.execPath,args:['mock.cjs']}))
 writeFileSync(join(dir,'model-bridge.js'),`export async function createBridge(){return {models:['mock/reviewer'],close(){}}}`)
 writeFileSync(join(dir,'mock.cjs'),`
 let delivery
 require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
   const {id,params}=JSON.parse(line)
   const {name,arguments:args}=params
   const reply=(data,n=id)=>console.log(JSON.stringify({id:n,result:{content:[{text:JSON.stringify(data)}]}}))
   if(name==='taskflow_delivery'){delivery=id;return}
   if(args.mode==='waiting')return reply(delivery?process.pid:null)
   if(args.mode==='release'&&delivery){reply(process.pid,delivery);delivery=null;return reply(process.pid)}
   if(name==='taskflow_pm_propose'||(name==='taskflow_panel'&&args.op==='propose')){
      return reply({id:args.plan.nodes[0].id,v:1,phase:'approval',plan:args.plan})
   }
   if(name==='taskflow_approve'&&args.id==='run-1')return reply({...args,pid:process.pid,phase:'running'})
   if(name==='taskflow_approve'||name==='taskflow_status')return console.log(JSON.stringify({id,error:{message:name+' failed'}}))
   console.log('startup noise')
   console.log('null')
   console.log('{}')
   const replies={bad:{result:{}},error:{error:{}},failed:{result:{isError:true}},
     running:{result:{content:[{text:JSON.stringify({id:'run-1',pid:process.pid,phase:'running',running:['n1']})}]}},
     review_other:{result:{content:[{text:JSON.stringify({id:'run-2',pid:process.pid,phase:'review',running:[]})}]}},
     review:{result:{content:[{text:JSON.stringify({id:'run-1',pid:process.pid,phase:'review',running:[]})}]}},
     ok:{result:{content:[{text:String(process.pid)}]}}}
   console.log(JSON.stringify({id,...replies[params.arguments.mode||'ok']}))
 })
 `)
 const {apply}=await import(pathToFileURL(join(dir,'index.js')))
 const ctx={tools:{register(t){tools.set(t.name,t)}},webServer:{register(r){route=r;return ()=>{}}},
   effect(fn){dispose=fn()}}
 apply(ctx)
 await assert.rejects(open('a','bad'),/MCP 响应格式无效/)
 for(const mode of ['error','failed'])await assert.rejects(open('a',mode),/MCP 错误/)
 const first=Number(await open('a')),second=Number(await open('b'))
 for(const id of 'cdefgh')await open(id)
 assert.equal(await panel('a'),first)
 await open('i')
 assert.equal(await panel('a'),first)
 assert.notEqual(await panel('b'),second)
 // A session with active running workers must not be evicted by LRU trim,
 // even after inspecting a different finished run in the same session.
 const activeSession=JSON.parse(await open('busy','running')).pid
 assert.equal(JSON.parse(await open('busy','review_other')).pid,activeSession)
 for(const id of 'jklmnopqrs')await open(id)
 assert.equal(JSON.parse(await open('busy','review')).pid,activeSession)
 // Once run-1 itself returns to review (idle), it becomes eligible for eviction again.
 for(const id of 'tuvwxyz01')await open(id)
 assert.notEqual(Number(await open('busy')),activeSession)
 console.log('DSH host passed: malformed responses, LRU eviction, active-run protection and sidebar reconnect')

 // Keep seven requests outstanding. Only the reviewing session looks idle to the old LRU.
 const held=Array.from({length:7},(_,i)=>'delivery-'+i)
 const deliveries=Promise.allSettled(held.map(id=>call(id,'delivery')))
 const env=process.env
 try{
   const pids=await Promise.all(held.map(id=>open(id,'waiting')))
   assert(pids.every(pid=>Number(pid)>0))
   process.env={...env,TF_ENABLE_AGENT_WORKER:'1',TF_AGENT_ENDPOINT:''}
   ctx.llm={}
   const pid=Number(await open('approval'))
   const plan=id=>({nodes:[{id,who:'manager',seconds:1,task:'inspect'}]})
   async function underPressure(propose){
      let started,resume
      const waiting=new Promise(resolve=>started=resolve),gate=new Promise(resolve=>resume=resolve)
      ctx.llm.stream=async function*(){
         started()
         await gate
         yield {type:'block-end',block:{type:'text',text:'{"decision":"approve","reason":"safe"}'}}
         yield {type:'finish',reason:{kind:'stop'}}
      }
      const result=propose()
      try{
         await Promise.race([waiting,result.then(()=>assert.fail('review skipped'))])
         assert.equal(Number(await open('approval')),pid)
         await call('pressure','pm_context')
      }finally{resume()}
      return result
   }
   const approved=JSON.parse(await underPressure(()=>call('approval','pm_propose',{plan:plan('run-1')})))
   assert.equal(approved.autoReview.decision,'approve')
   assert.deepEqual([approved.id,approved.v,approved.phase,approved.pid],['run-1',1,'running',pid])
   assert.equal(JSON.parse(await open('approval','review')).pid,pid)
   await assert.rejects(underPressure(()=>panel('approval',{op:'propose',plan:plan('fail')})),/taskflow_status failed/)
   await call('pressure','pm_context')
   const next=Number(await open('approval'))
   assert.notEqual(next,pid)
   const cyclic={}
   cyclic.self=cyclic
   await assert.rejects(call('approval','pm_context',cyclic),TypeError)
   await Promise.all(['pressure','extra'].map(id=>call(id,'pm_context')))
   assert.notEqual(Number(await open('approval')),next)
   assert.deepEqual(await Promise.all(held.map(id=>open(id,'release'))),pids)
   assert.deepEqual(await deliveries,pids.map(value=>({status:'fulfilled',value})))
   console.log('DSH host passed: concurrent deliveries, approval under LRU pressure and failure cleanup')
 }finally{process.env=env}
}finally{
 dispose?.()
 rmSync(dir,{recursive:true,force:true,maxRetries:5})
}

// Run the registered component with persistent hook slots and effect cleanup.
let App,cursor,requests=0
const hooks=[],effects=[],frame=new EventTarget()
const React={
 createElement:(type,props,...children)=>({type,props,children}),
 useRef(){return hooks[cursor++]??={current:frame}},
 useState(initial){
   const i=cursor++
   return [hooks[i]??=initial,v=>{hooks[i]=typeof v==='function'?v(hooks[i]):v}]
 },
 useEffect(fn,deps){
   const i=cursor++,prev=effects[i]
   if(prev&&deps.every((d,j)=>d===prev.deps[j]))return
   prev?.cleanup()
   effects[i]={deps,cleanup:fn()}
 }
}
const window=Object.assign(new EventTarget(),{setInterval:()=>0,__ModuleLoader__:{load({factory}){
 factory(()=>React).apply({effect:fn=>fn(),get:()=>undefined,on:()=>()=>{},sidebarRightTabs:{register(){}},
   sidebarRight:{commandTarget:()=>({sessionId:'a'})},
   slots:{inject:(_,fn)=>fn(),register:({name},component)=>{if(name==='sidebar.right.pane.tab')App=component}}})
}}})
runInNewContext(readFileSync(new URL('client.js',source),'utf8'),{
 window,AbortController,clearInterval,location:{protocol:'dsh-app:'},
 async fetch(){
   const ok=++requests===2
   return {ok,status:ok?200:403,json:async()=>ok?{html:'<head></head>'}:{error:'请先在此会话调用 taskflow_open'}}
 }
})
function render(){
 cursor=0
 return App({getSession:()=>'a'}).children[0]
}
try{
 render()
 await tick()
 const {children:[message,button]}=render()
 assert.match(message,/taskflow_open/)
 assert.equal(button.type,'button')
 assert.equal(button.children[0],'重新加载')
 button.props.onClick()
 render()
 await tick()
 assert.equal(render(),'')
 assert.equal(requests,2)
 assert.equal(frame.srcdoc,'<head><meta name="taskflow-dsh"></head>')
 console.log('DSH sidebar passed: 403, retry and iframe load')
}finally{effects.forEach(e=>e.cleanup())}
