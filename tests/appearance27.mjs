/** Browser regression against the built board and actual DSH client adapter.
 * Run after frontend npm ci + build + inline: CHROMIUM=/usr/bin/chromium node tests/appearance27.mjs
 * Hosts and tasks are fixtures. No credentials, model requests, or task mutations.
 */
import assert from 'node:assert/strict'
import http from 'node:http'
import {readFileSync} from 'node:fs'
import {createRequire,stripTypeScriptTypes} from 'node:module'
import {dirname} from 'node:path'

const require=createRequire(new URL('../frontend/package.json',import.meta.url))
const {chromium}=require('playwright-core')
const {build}=require('esbuild')
const read=(path)=>readFileSync(new URL(path,import.meta.url),'utf8')
const {arrange}=await import('data:text/javascript;base64,'+Buffer.from(
  stripTypeScriptTypes(read('../frontend/src/topology.ts'))).toString('base64'))
const board=read('../p1/codex/plugins/taskflow/src/board.html')
const client=read('../windows/pack/dsh/client.js')
const nodes=[
  {id:'source_audit_with_an_extremely_long_internal_identifier', title:'核对导入数据', kind:'verify', who:'manager'},
  {id:'extract_invoices', title:'提取单据数据', kind:'research', who:'manager'},
  {id:'check_inventory', title:'核对库存记录', kind:'research', who:'manager'},
  {id:'format_summary', title:'整理差异报表', kind:'research', who:'worker', provider:'chat', model:'gpt-plan'},
  {id:'merge_records', title:'汇总核验结果', kind:'integrate', who:'worker', action:[]},
  {id:'deliver_report', title:'生成报告', kind:'verify', who:'manager'},
].map(n=>({...n,task:'fixture',needs:[]}))
nodes[4].needs=nodes.slice(0,4).map(n=>n.id)
nodes[5].needs=[nodes[4].id]
const state={id:'fixture',v:1,phase:'running',plan:{name:'库存核对演示',nodes,limit:4},
  done:{},refresh:{},awaiting:{},attempts:[{id:'a1',node:nodes[3].id,v:1,model:'gpt-6.2-sol',provider:'chat',effort:'high'}],
  running:[nodes[3].id],
  usage:[{key:'m1',role:'manager',input:1000,cached:700,output:200,credits:1},
    {key:'a1',attempt:'a1',role:'node',input:4000,cached:1000,output:500,credits:2,final:true},
    {key:'r1',role:'route',input:33,cached:null,output:null,credits:null}],
  events:[],mail:[],decision:{},
  meter:{reported:{input:5033,cached:1700,output:700,credits:3},
    byRole:{manager:{input:1000,cached:700,output:200,credits:1},node:{input:4000,cached:1000,output:500,credits:2},
      route:{input:33,cached:null,output:null,credits:null}},
    missing:['pending-worker'],unknownCredits:['r1']},progress:[0,6]}
const stateB={...state,id:'other-fixture',plan:{...state.plan,name:'另一会话示例'},
  usage:[],meter:{reported:{},byRole:{node:{input:null,output:null,credits:null}},missing:['a1']}}
const oldView={x:-5000,y:4000,z:1.1,scroll:0,selected:nodes[0].id,expanded:[false,false,false,false],
  xy:Object.fromEntries([...arrange(nodes,false,()=>false)].map(([id,{x,y}])=>[id,[x,y]]))}
function result(op,id) {
  const active=id==='other-session'?stateB:state
  if(op==='history')return [{id:active.id,v:active.v,phase:active.phase,name:active.plan.name}]
  if(op==='status')return active
  if(op==='view_load')return {sequence:0,position:oldView}
  if(op==='view_save')return {sequence:1}
  throw Error('Unexpected mutation: '+op)
}
const dshStub=(await build({stdin:{contents:`
import React from 'react'
import {createRoot} from 'react-dom/client'
let theme='light',tid='test-session',next={model:'gpt-never-used'}
const slots=new Map(),themeListeners=new Set()
function observable(value){
 const listeners=new Set()
 return {getSnapshot:()=>value,subscribe(fn){listeners.add(fn);return ()=>listeners.delete(fn)},set(v){value=v;listeners.forEach(fn=>fn())},count:()=>listeners.size}
}
const durable={uncachedInputTokens:50000,outputTokens:4100,cacheReadTokens:22000,cacheWriteTokens:3000}
const makeSession=(model,buckets,isBound)=>({
 bound:isBound,retains:observable(1),selection:observable({lastUsed:model?{model}:null,next}),usage:observable(buckets),
})
const sessions=new Map([['test-session',makeSession('deepseek-v4-pro',durable,true)],['other-session',makeSession(null,null,false)]])
window.tailReads=0
const services={
 theme:{getTheme:()=>({active:{colorScheme:theme}})},
 sessions:{
  binding(id){const s=sessions.get(id);return s?.bound?{eventSource:{getSnapshot(){window.tailReads++;return {entries:[{type:'event',event:{type:'assistant/message',data:{usage:{inputTokens:1,outputTokens:1}}}}]}}},
   session:{projections:{faceOf:key=>key==='modelSelection'?s.selection:key==='tokenUsage'?s.usage:undefined}}}:undefined},
  retainInfo:id=>sessions.get(id)?.retains,
  retain(){throw Error('unexpected retain: telemetry must borrow only')},
 }
}
window.setTheme=value=>{theme=value;themeListeners.forEach(fn=>fn())}
window.setModel=(value,id=tid)=>sessions.get(id).selection.set({lastUsed:value?{model:value}:null,next})
window.setNextModel=value=>{next={model:value};const s=sessions.get(tid);s.selection.set({...s.selection.getSnapshot(),next})}
window.setUsage=(value,id=tid)=>sessions.get(id).usage.set(value)
window.setBound=value=>{const s=sessions.get(tid);s.bound=value;s.retains.set(value?1:0)}
window.subscribers=id=>{const s=sessions.get(id);return s.selection.count()+s.usage.count()+s.retains.count()}
let root,App
function render(){root.render(React.createElement(App,{getSession:()=>tid}))}
window.switchSession=id=>{tid=id;render()}
const ctx={
  get:name=>services[name],
  on(name,fn){if(name!=='theme/change')throw Error(name);themeListeners.add(fn);return ()=>themeListeners.delete(fn)},
  effect:fn=>fn(),
  sidebarRightTabs:{register(){}},
  sidebarRight:{commandTarget:()=>({sessionId:tid})},
  slots:{inject:(name,fn)=>fn(),register({name},component){slots.set(name,component)}},
}
window.__ModuleLoader__={load({factory}){factory(name=>{if(name==='react')return React;throw Error(name)}).apply(ctx)
  root=createRoot(document.getElementById('host'));App=slots.get('sidebar.right.pane.tab');render()
}}
`,resolveDir:dirname(require.resolve('react/package.json'))},bundle:true,write:false,platform:'browser'})).outputFiles[0].text
const codexStub=`
const f=document.createElement('iframe')
f.title='任务拓扑';f.sandbox='allow-scripts'
document.querySelector('#host').append(f)
const fixture=window.fixture=location.search==='?recovery'?{starts:0,root:'A'}:null
window.setTheme=theme=>f.contentWindow.postMessage({jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params:{theme}},'*')
window.addEventListener('message',async({source,data})=>{
 if(source!==f.contentWindow||!data?.id)return
 const fail=message=>source.postMessage({jsonrpc:'2.0',id:data.id,error:{message}},'*')
 if(fixture&&data.method==='ui/initialize'&&++fixture.starts===1)return fail('初始化失败')
 let result={}
 if(data.method==='ui/initialize')result={hostContext:{theme:'dark',taskflowSessionModel:'must-not-be-used',taskflowTokenUsage:{uncachedInputTokens:1,outputTokens:2,cacheReadTokens:3,cacheWriteTokens:4}}}
 if(data.method==='tools/call'){
   const args=data.params.arguments
   const {op}=args
   if(fixture&&op==='approve')fixture.approved=args
   if(fixture&&op===fixture.fail)return fail(op+' 失败')
   const run=fixture?.[fixture.root]
   if(run&&op==='history'&&fixture.gate)await fixture.gate
    if(run&&op==='prepare_view'){
      fixture.prepared=(fixture.prepared||[]).concat(args)
      return fail('核验请求已记录')
    }
   if(run&&op==='view_save'&&fixture.rejectNextSave){
     fixture.rejectNextSave=false
     await new Promise(resolve=>{fixture.rejectSave=resolve})
     return fail('view_changed')
   }
   if(run&&op==='status'&&args.id===fixture.delayStatus)
     await new Promise(resolve=>{fixture.releaseStatus=resolve})
   if(run&&op==='view_load'&&args.id===fixture.delayView)
     await new Promise(resolve=>{fixture.releaseView=resolve})
   if(run&&op==='view_save'){
     fixture.saved=args.position
     if(fixture.views)fixture.views[args.id]=args.position
   }
   const runs=[run,fixture?.created].filter(Boolean)
   let text
   if(run&&op==='history')text=JSON.stringify({root:fixture.root,entries:runs.map(r=>({id:r.id,v:r.v,phase:r.phase,name:r.plan.name}))})
   else if(run&&op==='status'&&runs.some(r=>r.id===args.id))text=JSON.stringify(runs.find(r=>r.id===args.id))
   else if(run&&fixture.views&&op==='view_load')text=JSON.stringify({sequence:0,position:fixture.views[args.id]||null})
   else if(run&&op==='view_load'&&(args.id===fixture.created?.id||args.v===2))text=JSON.stringify({sequence:0,position:null})
   else if(run&&op==='send'){
     fixture.sent=args
     await new Promise(resolve=>{fixture.releaseSend=resolve})
     text=JSON.stringify({id:args.id})
   }else if(run&&op==='revise'&&fixture.failAfterRevise){
     run.plan=args.plan
     run.v++
     fixture.fail='status'
     text=JSON.stringify({id:run.id})
   }else if(run&&op==='propose'){
     fixture.proposals=(fixture.proposals||0)+1
     await new Promise(resolve=>{fixture.releaseProposal=resolve})
     fixture.created={...run,id:'created',v:1,plan:args.plan,phase:'approval',running:[],reviewNode:null,progress:[0,args.plan.nodes.length]}
     fixture.fail='status'
     text=JSON.stringify({id:fixture.created.id})
   }else if(run&&op==='pause'){
     await new Promise(resolve=>{fixture.release=resolve})
     text=JSON.stringify({id:args.id})
   }else if(run&&fixture.views&&op==='view_save'){
     text=JSON.stringify({sequence:args.sequence+1})
   }else{
     const resp=await fetch('/mock',{method:'POST',body:JSON.stringify(args)})
     text=await resp.text()
   }
   result={content:[{type:'text',text}]}
 }
 source.postMessage({jsonrpc:'2.0',id:data.id,result,delayedView:!!fixture?.delayView&&data.params?.arguments?.op==='view_load'},'*')
 if(data.params?.arguments?.op==='pause')window.setTheme('light')
})
fetch('/board').then(r=>r.text()).then(html=>{f.srcdoc=html})
`
const hostHtml=kind=>`<!doctype html><meta charset=utf-8><style>body{margin:0}#host{width:819px;height:920px}iframe{border:0;width:100%;height:100%}</style><div id="host"></div><script src="/${kind}-stub"></script>${kind==='dsh'?'<script src="/client"></script>':''}`
const saves=[]
const errors=[]
const server=http.createServer(async(req,res)=>{
  try {
    const assets={
      '/dsh':['text/html',hostHtml('dsh')], '/codex':['text/html',hostHtml('codex')],
      '/codex?recovery':['text/html',hostHtml('codex')],
      '/dsh-stub':['text/javascript',dshStub], '/codex-stub':['text/javascript',codexStub],
      '/client':['text/javascript',client], '/board':['text/html',board],
    }
    if(assets[req.url]){const [type,body]=assets[req.url];res.setHeader('Content-Type',type+'; charset=utf-8');return res.end(body)}
    if(req.url==='/taskflow-local/board'||req.url==='/mock'){
      let body='';for await(const c of req)body+=c
      const x=JSON.parse(body)
      const query=req.url==='/mock'?x:x.query
      if(req.url!=='/mock'){assert.ok(['test-session','other-session'].includes(x.id));assert.equal(req.headers['x-tf'],'sidebar')}
      if(query?.op==='view_save')saves.push(query.position)
      res.setHeader('Content-Type','application/json; charset=utf-8')
      if(req.url==='/taskflow-local/board'&&query?.op==='dsh_models')return res.end('[]')
      if(req.url==='/taskflow-local/board'&&query?.op==='propose')return res.end(JSON.stringify({id:'manager-only'}))
      return res.end(JSON.stringify(query===null?{html:board}:result(query.op,x.id)))
    }
    res.statusCode=404;res.end()
  }catch(e){errors.push(e.message);res.statusCode=500;res.end(JSON.stringify({error:e.message}))}
})
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
let browser
try {
  browser=await chromium.launch({executablePath:process.env.CHROMIUM||'/usr/bin/chromium',args:['--no-sandbox','--disable-dev-shm-usage','--disable-background-networking']})
  const page=await browser.newPage({viewport:{width:1440,height:960},colorScheme:'dark',deviceScaleFactor:Number(process.env.TASKFLOW_TEST_DPR||1)})
  page.on('pageerror',e=>errors.push(e.message))
  const url=kind=>'http://127.0.0.1:'+server.address().port+'/'+kind
  await page.goto(url('dsh'))
  const frame=page.frameLocator('iframe[title="任务拓扑"]')
  const card=id=>frame.locator('[data-node="'+id+'"]')
  await card(nodes[0].id).waitFor()
  async function theme(name) {
    await frame.locator('html[data-taskflow-theme="'+name+'"]').waitFor()
    assert.equal(await frame.locator('body').evaluate(el=>getComputedStyle(el).backgroundColor),
      name==='dark'?'rgb(16, 22, 32)':'rgb(244, 246, 250)')
  }
  async function graph(width,orientation) {
    await page.locator('#host').evaluate((el,w)=>{el.style.width=w+'px'},width)
    // Some Windows Chrome builds scale a sandboxed frame twice at emulated DPR 2.
    // Set the frame's actual CSS viewport before checking the layout breakpoint.
    const viewport=frame.locator('body')
    await viewport.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))))
    const measured=await viewport.evaluate(()=>innerWidth)
    if(Math.abs(measured-width)>1)await page.locator('#host').evaluate((el,w)=>{el.style.width=w+'px'},Math.round(width*width/measured))
    const pane=frame.locator('.board[data-layout="'+orientation+'"]')
    await pane.waitFor()
    assert.ok(Math.abs((await viewport.evaluate(()=>innerWidth))-width)<=1,'unexpected iframe viewport')
    const h=await pane.elementHandle()
    const fh=await h.ownerFrame()
    await fh.waitForFunction(()=>{
      const b=document.querySelector('.board').getBoundingClientRect()
      const cards=Array.from(document.querySelectorAll('[data-node]'))
      return cards.length===6 && cards.every(el=>{
        const r=el.getBoundingClientRect()
        return r.width>0&&r.x>=b.x-3&&r.y>=b.y-3&&r.right<=b.right+3&&r.bottom<=b.bottom+3
      })
    },null,{timeout:5000}).catch(async e=>{
      const geom=await pane.evaluate(el=>({width:el.clientWidth,board:el.getBoundingClientRect().toJSON(),
        cards:Array.from(el.querySelectorAll('[data-node]')).map(x=>x.getBoundingClientRect().toJSON())}))
      throw Error('Unfitted '+width+' '+orientation+' '+JSON.stringify(geom),{cause:e})
    })
    const actual=await pane.evaluate(el=>{
      const ns=Array.from(el.querySelectorAll('[data-node]')).map(e=>e.getBoundingClientRect())
      return {firstX:ns[0].x,firstY:ns[0].y,lastX:ns.at(-1).x,lastY:ns.at(-1).y}
    })
    assert.ok(orientation==='vertical'?actual.firstY+10<actual.lastY:actual.firstX+10<actual.lastX,JSON.stringify(actual))
    assert.equal(await pane.locator('path[data-from][d]:not([d=""])').count(),5)
    console.log('fit',width,orientation)
  }
  const showUsage=async()=>{await frame.locator('.budget-total').click();await frame.locator('.usage-dialog[open]').waitFor()}
  const closeUsage=async()=>frame.locator('.usage-dialog').getByRole('button',{name:'关闭'}).click()
  const waitText=async(sel,re)=>{
    await frame.locator(sel).filter({hasText:re}).first().waitFor()
  }
  async function checkLedger(){
    await waitText('[data-role=aggregate]',/5,733 Tokens/)
    await waitText('[data-role=node]',/4,500 Tokens/)
    await waitText('[data-role=manager]',/1,200 Tokens/)
    await waitText('[data-role=route]',/部分上报/)
    await waitText('[data-role=route]',/输入 33/)
    await waitText('[data-role=route]',/输出 未上报/)
    await waitText('.usage-workers',/尚缺 1 个节点尝试/)
    assert.match(await frame.locator('[data-role=node]').innerText(),/缓存读 1,000/)
  }
  async function nativeTotal(n){
    await frame.locator('.usage-dialog [data-total="'+n+'"]').waitFor()
  }
  await theme('light') // Explicit DSH light beats OS-dark.
  await graph(819,'vertical')
  const bank=card(nodes[0].id)
  assert.equal(await bank.locator('.member-name b').innerText(),'核对导入数据')
  assert.equal(await bank.locator('.member-name small').innerText(),'核验 · 主会话')
  assert.equal(await bank.locator('.member-name small').evaluate(el=>el.scrollWidth<=el.clientWidth+1),true)
  assert.equal(await bank.locator('em').count(),0)
  assert.equal(await bank.locator('.face').getAttribute('data-family'),'deepseek')
  assert.equal(await bank.locator('.node-identity').innerText(),'主会话最近使用 · deepseek-v4-pro')
  assert.equal(await frame.locator('.stack .face[data-lane=host]').count(),1)
  assert.equal(await card(nodes[3].id).locator('.node-identity').innerText(),'节点路由 · gpt-6.2-sol · high')
  assert.equal(await card(nodes[4].id).locator('.face').getAttribute('data-lane'),'local')
  await page.evaluate(()=>setNextModel('gpt-never-used'))
  assert.match(await bank.locator('.node-identity').innerText(),/deepseek-v4-pro/)
  await showUsage()
  await nativeTotal(79100)
  await checkLedger()
  assert.equal(await page.evaluate(()=>tailReads),0)
  assert.match(await frame.locator('[data-bucket=cached]').innerText(),/29.3%/)
  assert.match(await frame.locator('[data-bucket=written]').innerText(),/3,000/)
  await page.evaluate(()=>setUsage({uncachedInputTokens:60000,outputTokens:5000,cacheReadTokens:32000,cacheWriteTokens:2000}))
  await nativeTotal(99000)
  await checkLedger()
  await closeUsage()
  // Reopen: the complete durable projection remains 79,100 even with only a 2-token tail.
  await page.reload()
  await card(nodes[0].id).waitFor()
  await showUsage()
  await nativeTotal(79100)
  await checkLedger()
  await closeUsage()
  // Switching to a different session destroys the old iframe and subscribes only to the new binding.
  await page.evaluate(()=>switchSession('other-session'))
  await frame.getByRole('heading',{name:'另一会话示例'}).waitFor()
  await showUsage()
  await waitText('[data-usage-scope=dsh]',/用量暂未知/)
  await waitText('[data-role=node]',/未上报/)
  await page.evaluate(()=>setUsage({uncachedInputTokens:9,outputTokens:11,cacheReadTokens:8,cacheWriteTokens:7},'test-session'))
  assert.equal(await page.evaluate(()=>subscribers('test-session')),0)
  assert.equal(await frame.locator('[data-total]').count(),0)
  await page.evaluate(()=>{setBound(true);setUsage({uncachedInputTokens:70,outputTokens:5,cacheReadTokens:20,cacheWriteTokens:5})})
  await nativeTotal(100)
  assert.match(await bank.locator('.node-identity').innerText(),/模型未上报/)
  await page.evaluate(()=>setUsage({uncachedInputTokens:70,outputTokens:5,cacheReadTokens:20}))
  await waitText('[data-usage-scope=dsh]',/用量暂未知/)
  await closeUsage()
  // Rebind the original session: its own changed projection is visible, never the other session's.
  await page.evaluate(()=>switchSession('test-session'))
  await frame.getByRole('heading',{name:'库存核对演示'}).waitFor()
  await showUsage()
  await nativeTotal(35)
  assert.equal(await page.evaluate(()=>subscribers('other-session')),0)
  await page.evaluate(()=>setUsage({uncachedInputTokens:50000,outputTokens:4100,cacheReadTokens:22000,cacheWriteTokens:3000}))
  await nativeTotal(79100)
  await closeUsage()
  await page.evaluate(()=>{setTheme('dark');setModel('gpt-test')})
  await theme('dark')
  await bank.locator('.face[data-family=gpt]').waitFor()
  await showUsage()
  assert.equal(await frame.locator('.usage-hero').evaluate(el=>getComputedStyle(el).backgroundColor),'rgb(24, 34, 49)')
  await closeUsage()
  await page.evaluate(()=>setModel('fixture-unknown-provider-model'))
  await bank.locator('.face[data-family=neutral][data-lane=host]').waitFor()
  assert.match(await bank.locator('.node-identity').innerText(),/fixture-unknown-provider-model/)
  await page.evaluate(()=>setModel(null))
  await bank.locator('.face[data-family=neutral][data-lane=host]').waitFor()
  assert.match(await bank.locator('.node-identity').innerText(),/模型未上报/)
  await frame.getByRole('button',{name:'主题：跟随宿主；点击切换'}).click()
  await theme('light')
  await frame.getByRole('button',{name:'主题：浅色；点击切换'}).click()
  await theme('dark')
  await page.evaluate(()=>setTheme('light'))
  await theme('dark') // Override should remain in place.
  await frame.getByRole('button',{name:'主题：深色；点击切换'}).click()
  await theme('light')
  await graph(1250,'horizontal')
  await graph(520,'vertical')
  await graph(1250,'horizontal')
  await graph(360,'vertical')
  await showUsage()
  assert.equal(await frame.locator('.usage-dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+2),true)
  await closeUsage()
  assert.equal(await bank.locator('.cb b').innerText(),'就绪')
  assert.match(await bank.getAttribute('class'),/selected/)
  await frame.getByTitle('适配画布').click()
  await page.waitForTimeout(350)
  assert.ok(saves.length)
  assert.ok(saves.every(view=>!Object.hasOwn(view,'canvas')&&Object.keys(view.xy).length===6))
  if(process.env.TASKFLOW_USAGE_SCREENSHOT){
    await page.locator('#host').evaluate(el=>{el.style.width='819px';el.style.height='1280px'})
    await page.setViewportSize({width:1440,height:1340})
    await page.evaluate(()=>setModel('deepseek-v4-pro'))
    await showUsage()
    await nativeTotal(79100)
    await page.locator('#host').screenshot({path:process.env.TASKFLOW_USAGE_SCREENSHOT})
    await closeUsage()
  }
  // Use the DSH adapter for both the executor choice and the outgoing proposal.
  const button=name=>frame.getByRole('button',{name,exact:true})
  const picker=frame.getByLabel('选择运行或草稿')
  const task=frame.locator('[data-field=task]')
  const modal=frame.getByRole('dialog')
  await page.locator('#host').evaluate(el=>{el.style.width='1250px'})
  await picker.selectOption('new')
  await task.fill('核对库存')
  for(const title of ['核对数量','核对金额']){
    await button('添加任务').click()
    await task.fill(title)
    await frame.locator('aside .fields select').selectOption(':codex')
  }
  const grant=modal.locator('.tf-facts > div').filter({hasText:'允许调用模型'}).locator('span')
  await button('删除节点').click()
  await frame.locator('[data-dep="T2"]').check()
  await button('提交提案').click()
  assert.equal(await grant.innerText(),'是')
  await modal.getByRole('button',{name:'取消',exact:true}).click()
  await card('T2').click()
  await button('删除节点').click()
  assert.equal(await task.inputValue(),'核对库存')
  await button('提交提案').click()
  assert.equal(await grant.innerText(),'否')
  const proposal=page.waitForRequest(req=>req.url()===url('taskflow-local/board')&&
    req.method()==='POST'&&req.postDataJSON().query?.op==='propose')
  await modal.getByRole('button',{name:'确认',exact:true}).click()
  const submittedPlan=(await proposal).postDataJSON().query.plan
  assert.equal(submittedPlan.authorizeModels,false)
  assert.deepEqual(submittedPlan.nodes.map(n=>[n.id,n.who,n.task,n.needs]),[['T1','manager','核对库存',[]]])

  await page.goto(url('codex'))
  await card(nodes[0].id).waitFor()
  await theme('dark')
  await showUsage()
  await waitText('[data-usage-scope=codex]',/未获得 Codex 原生会话用量/)
  assert.equal(await frame.locator('[data-total]').count(),0)
  await checkLedger()
  await closeUsage()
  assert.match(await card(nodes[0].id).locator('.node-identity').innerText(),/模型未上报/)
  assert.equal(await card(nodes[3].id).locator('.face').getAttribute('data-family'),'gpt')
  await graph(1000,'horizontal')
  await graph(819,'vertical')
  await page.evaluate(()=>setTheme('light'))
  await theme('light')

  await page.goto(url('codex')+'?recovery')
  await waitText('.loading',/初始化失败/)
  await page.evaluate(runs=>{Object.assign(window.fixture,runs)},{A:state,B:stateB})
  await page.locator('#host').evaluate(el=>{el.style.width='1250px'})
  await page.evaluate(()=>{window.fixture.fail='history'})
  await button('重新连接').click()
  await waitText('.loading',/history 失败/)
  await page.evaluate(()=>{window.fixture.fail=null})
  await waitText('.heading .meta',/0 \/ 6/)
  assert.equal(await frame.locator('.notice').count(),0)
  assert.equal(await page.evaluate(()=>window.fixture.starts),2)
  await page.evaluate(()=>{window.fixture.A.progress=[1,6]})
  await waitText('.heading .meta',/1 \/ 6/) // Only the next poll can observe this.

  for(const op of ['status','view_load']){
    await page.evaluate(fail=>{Object.assign(window.fixture,{root:'B',fail})},op)
    await frame.locator('button[title="刷新"]').click()
    await waitText('.notice',op+' 失败')
    assert.equal(await frame.locator('.tf-workspace').getAttribute('title'),'A')
    assert.equal(await picker.inputValue(),state.id)
    assert.deepEqual(await picker.locator('option').evaluateAll(xs=>xs.map(x=>x.value)),[state.id,'new'])
    assert.equal(await frame.locator('.heading h1').innerText(),state.plan.name)
  }
  await page.evaluate(()=>{window.fixture.fail=null})
  await frame.locator('button[title="刷新"]').click()
  await waitText('.heading h1',stateB.plan.name)
  assert.equal(await frame.locator('.tf-workspace').getAttribute('title'),'B')
  assert.equal(await picker.inputValue(),stateB.id)

  await button('暂停调度').click()
  await page.waitForFunction(()=>!!window.fixture.release)
  await picker.selectOption('new')
  await task.fill('保留第一项')
  await page.evaluate(()=>window.fixture.release())
  await theme('light') // Sent after the delayed pause response.
  assert.equal(await picker.inputValue(),'new')
  assert.equal(await task.inputValue(),'保留第一项')
  await button('添加任务').click()
  await task.fill('保留第二项')
  await frame.locator('.native-pm').click()
  await task.waitFor({state:'hidden'})
  await frame.locator('.native-pm').click()
  await card('T2').waitFor()
  assert.equal(await task.inputValue(),'保留第二项')
  await card('T1').click()
  assert.equal(await task.inputValue(),'保留第一项')

  // A poll that crosses workspaces must retire the open confirmation and the draft behind it.
  await button('提交提案').click()
  await modal.waitFor()
  await page.evaluate(id=>{
    window.fixture.A.mail=[
      {id:1,at:1,sender:id,to:'manager',text:'节点进度'},
      {id:2,at:2,sender:'manager',to:id,text:'经理回复'},
    ]
    window.fixture.root='A'
  },nodes[1].id)
  await frame.locator('.tf-workspace[title="A"]').waitFor()
  await modal.waitFor({state:'hidden'})
  assert.equal(await picker.inputValue(),state.id)
  await picker.selectOption('new')
  assert.equal(await task.inputValue(),'')
  await button('取消').click()
  await graph(1250,'horizontal')

  // Let the split layout reach the view writer before closing it and remounting the canvas.
  const second=card(nodes[1].id)
  const width=()=>second.evaluate(el=>el.getBoundingClientRect().width)
  const fitted=await width()
  await page.evaluate(()=>{window.fixture.saved=null})
  await frame.getByTitle('缩小').click()
  await page.waitForFunction(()=>!!window.fixture.saved)
  const zoomed=await width()
  assert.ok(zoomed<fitted-1)
  await second.click()
  await page.waitForFunction(()=>window.fixture.saved?.detail===true)
  await button('返回拓扑').click()
  await page.waitForFunction(()=>window.fixture.saved?.detail===false)
  await frame.locator('.native-pm').click()
  await button('回复').click()
  await waitText('.activity-reply',/节点进度/)
  await waitText('.activity-user',/经理回复/)
  assert.equal(await frame.locator('.session-counts strong').nth(1).innerText(),'1')
  await frame.locator('.native-pm').click()
  await second.waitFor()
  const graphFrame=await (await second.elementHandle()).ownerFrame()
  await graphFrame.waitForFunction(({id,zoomed})=>{
    const card=document.querySelector('[data-node="'+id+'"]')
    return card&&Math.abs(card.getBoundingClientRect().width-zoomed)<1
  },{id:nodes[1].id,zoomed},{timeout:5000})

  // Cancelling edits must restore both the original recipient and its unsent reply.
  await second.click()
  await button('交流').click()
  const letter=frame.locator('aside textarea')
  await letter.fill('第一封')
  await button('引用').first().click()
  await button('编辑流程').click()
  await button('取消').click()
  await button('流程交流').click()
  assert.equal(await letter.inputValue(),'第一封')
  await waitText('aside h3','发送给 '+nodes[1].id+' · 引用 #1')

  await page.evaluate(()=>{window.fixture.gate=new Promise(resolve=>{window.fixture.resume=resolve})})
  await frame.getByTitle('刷新',{exact:true}).click()
  await frame.locator('header select:disabled').waitFor()
  assert.ok(await button('暂停调度').isDisabled())
  assert.ok(await button('发送').isDisabled())
  await page.evaluate(()=>{window.fixture.resume();window.fixture.gate=null})
  await button('发送').click()
  await page.waitForFunction(()=>!!window.fixture.releaseSend)
  const sent=await page.evaluate(()=>window.fixture.sent)
  assert.deepEqual([sent.to,sent.text,sent.replyTo],[nodes[1].id,'第一封',1])
  await letter.fill('下一封')
  await button('引用').last().click()
  await page.evaluate(()=>window.fixture.releaseSend())
  await frame.locator('aside button.primary:enabled').waitFor()
  assert.equal(await letter.inputValue(),'下一封')
  await waitText('aside h3',/引用 #2/)
  await button('返回拓扑').click()

  await page.evaluate(id=>{
    Object.assign(window.fixture.A,{phase:'approval',running:[],v:2,
      reviewNode:{id:'review_stage',title:'最终审核',task:'核对交付',systemReview:true,needs:[id],status:'waiting'}})
  },nodes.at(-1).id)
  await frame.getByTitle('刷新',{exact:true}).click()
  await button('确认执行').waitFor()
  const planName=frame.locator('[data-field=name]')
  await button('编辑流程').click()
  await planName.fill('尚未提交的名称')
  await button('当前会话').click()
  await waitText('.current-summary h1',state.plan.name)
  await button('当前会话').click()
  assert.equal(await planName.inputValue(),'尚未提交的名称')
  await button('当前会话').click()
  await button('查看提案').click()
  await button('确认执行').waitFor()
  assert.equal(await frame.locator('.heading h1').innerText(),state.plan.name)
  assert.equal(await planName.count(),0)
  await button('编辑流程').click()
  assert.equal(await planName.inputValue(),'尚未提交的名称')
  await button('取消').click()
  await picker.selectOption('new')
  await frame.locator('.native-pm').click()
  await button('查看提案').click()
  await button('确认执行').waitFor()
  assert.equal(await picker.inputValue(),state.id)
  await card('review_stage').click()
  assert.equal(await frame.getByLabel('更多节点信息').inputValue(),'验收')
  await button('任务').click()
  await waitText('aside h3',/前置任务 → review_stage/)

  // Acknowledged creation is retried by ID even when history lists a different graph first.
  await picker.selectOption('new')
  await task.fill('待提交任务')
  await frame.locator('[data-field=name]').fill('回读恢复提案')
  await button('提交提案').click()
  await modal.getByRole('button',{name:'取消'}).focus()
  for(let i=0;i<5;i++){
    await page.keyboard.press('Shift+Tab')
    assert.ok(await modal.evaluate(el=>el.contains(document.activeElement)))
  }
  await modal.getByRole('button',{name:'确认',exact:true}).click()
  await page.waitForFunction(()=>!!window.fixture.releaseProposal)
  assert.ok(await task.isDisabled())
  assert.ok(await button('添加任务').isDisabled())
  await page.evaluate(()=>window.fixture.releaseProposal())
  await waitText('.notice',/status 失败/)
  assert.ok(await button('提交提案').isDisabled())
  await page.evaluate(()=>{window.fixture.fail=null})
  await button('确认执行').waitFor()
  assert.equal(await picker.inputValue(),'created')
  assert.equal(await frame.locator('.heading h1').innerText(),'回读恢复提案')
  assert.equal(await frame.locator('.notice').count(),0)
  assert.equal(await page.evaluate(()=>window.fixture.proposals),1)
  // Start on the implicit first entry with two independent nodes running.
  await page.goto(url('codex')+'?recovery')
  await waitText('.loading',/初始化失败/)
  await page.evaluate(({a,b})=>{
    a.running.push(a.plan.nodes[0].id)
    a.refresh[a.plan.nodes[0].id]={node:a.plan.nodes[0].id,attempt:'first'}
    Object.assign(window.fixture,{A:a,B:b})
  },{a:state,b:stateB})
  await page.locator('#host').evaluate(el=>{el.style.width='1250px'})
  await button('重新连接').click()
  await graph(1250,'horizontal')
  await waitText('.live-state.active','进行中')

  // Activate the focused session button in the wheel event's turn, before the 65ms debounce.
  await page.evaluate(()=>{window.fixture.saved=null})
  await frame.getByTitle('缩小').click()
  await page.waitForFunction(()=>window.fixture.saved?.z)
  const initialZoom=await page.evaluate(()=>window.fixture.saved.z)
  const initialWidth=await width()
  await frame.locator('.board').evaluate(el=>{
    const session=document.querySelector('.native-pm')
    session.focus()
    const r=el.getBoundingClientRect()
    el.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,deltaY:120,
      clientX:r.left+r.width/2,clientY:r.top+r.height/2}))
    session.click()
  })
  await frame.locator('.session-view').waitFor()
  await page.waitForFunction(z=>window.fixture.saved.z<z,initialZoom,{timeout:5000})
  const savedZoom=await page.evaluate(()=>window.fixture.saved.z)
  assert.ok(Math.abs(savedZoom-initialZoom*Math.exp(-120*.0015))<.001)
  await button('查看拓扑').click()
  await second.waitFor()
  const restoredFrame=await (await second.elementHandle()).ownerFrame()
  await restoredFrame.waitForFunction(({id,w})=>{
    const el=document.querySelector('[data-node="'+id+'"]')
    return el&&Math.abs(el.getBoundingClientRect().width-w)<1
  },{id:nodes[1].id,w:initialWidth*savedZoom/initialZoom},{timeout:5000})

  // Prepending another run must not move the recipient or discard the unsent message.
  await button('流程交流').click()
  await letter.fill('请复核')
  await page.evaluate(()=>{
    const f=window.fixture
    f.created=f.A
    f.A=f.B
  })
  await picker.locator('option[value="'+stateB.id+'"]').waitFor({state:'attached'})
  assert.equal(await picker.inputValue(),state.id)
  assert.equal(await letter.inputValue(),'请复核')
  await waitText('aside h3','发送给 '+nodes[0].id)

  // Completing one node leaves the phase unchanged while its sibling is running.
  const confirmAction=modal.getByRole('button',{name:'确认',exact:true})
  const cancelAction=modal.getByRole('button',{name:'取消',exact:true})
  await button('任务').click()
  await button('输入已更新，重新领取').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(id=>{window.fixture.created.refresh[id].attempt='second'},nodes[0].id)
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  await button('输入已更新，重新领取').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(id=>{delete window.fixture.created.refresh[id]},nodes[0].id)
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  await button('恢复').click()
  assert.ok(await confirmAction.isEnabled())
  await cancelAction.click()
  await button('挂起节点').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(id=>{
    const run=window.fixture.created
    run.done[id]={v:1,attempt:'a2'}
    run.running=run.running.filter(n=>n!==id)
    run.progress=[1,6]
  },nodes[0].id)
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  assert.equal(await button('挂起节点').count(),0)

  // Keep the local text available for copying, including across an open confirmation.
  await button('编辑流程').click()
  await task.fill('核对库存')
  await button('提交提案').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(()=>{
    const run=window.fixture.created
    run.v++
    run.plan.name='其他面板修订的流程'
  })
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  await waitText('.notice','本地草稿已保留')
  assert.ok(await task.isEnabled())
  assert.equal(await task.inputValue(),'核对库存')
  assert.ok(await button('提交提案').isDisabled())
  await button('取消').click()
  await waitText('.heading h1','其他面板修订的流程')
  await waitText('.heading .meta',/v2/)

  // The acknowledgement arrives while another selection is loading, then that read fails.
  async function proposeLater(name){
    await page.evaluate(()=>{window.fixture.releaseProposal=null})
    await picker.selectOption('new')
    await task.fill('核对库存')
    await frame.locator('[data-field=name]').fill(name)
    await button('提交提案').click()
    await confirmAction.click()
    await page.waitForFunction(()=>!!window.fixture.releaseProposal)
  }
  await page.evaluate(()=>{
    const f=window.fixture
    f.A=f.created
    f.created=null
    f.A.attempts=[]
    f.A.running=[]
    f.A.phase='approval'
  })
  await proposeLater('切换失败后回读')
  await page.evaluate(()=>{window.fixture.gate=new Promise(resolve=>{window.fixture.resume=resolve})})
  await picker.selectOption(state.id)
  await frame.locator('header select:disabled').waitFor()
  await page.evaluate(()=>window.fixture.releaseProposal())
  await page.waitForFunction(()=>!!window.fixture.created)
  await page.evaluate(()=>{window.fixture.resume();window.fixture.gate=null})
  await waitText('.notice',/status 失败/)
  assert.ok(await button('提交提案').isDisabled())
  await page.evaluate(()=>{window.fixture.fail=null})
  await frame.getByTitle('刷新',{exact:true}).click()
  await waitText('.heading h1','切换失败后回读')
  await button('确认执行').waitFor()
  assert.equal(await picker.inputValue(),'created')
  assert.equal(await page.evaluate(()=>window.fixture.proposals),1)
  await waitText('.live-state.waiting','等待消息')
  await button('当前会话').click()
  await waitText('.session-view .live-state.waiting','等待消息')
  await waitText('.route-row','计划待确认')
  assert.equal(await frame.locator('.session-counts strong').nth(1).innerText(),'0')
  await button('查看提案').click()

  // A successful choice wins even if the proposal is acknowledged afterwards.
  await proposeLater('留在用户选择的流程')
  await picker.selectOption(state.id)
  await waitText('.heading h1','其他面板修订的流程')
  assert.equal(await picker.inputValue(),state.id)
  await page.evaluate(()=>window.fixture.releaseProposal())
  await page.waitForFunction(()=>window.fixture.created.plan.name==='留在用户选择的流程')
  await page.evaluate(()=>{window.fixture.fail=null;window.fixture.A.phase='stopped'})
  await frame.getByTitle('刷新',{exact:true}).click()
  await waitText('.live-state.stopped','已停止')
  assert.equal(await picker.inputValue(),state.id)
  await page.evaluate(()=>{window.fixture.A.phase='delivered'})
  await frame.getByTitle('刷新',{exact:true}).click()
  await waitText('.live-state.idle','本轮已结束')

  // Two runs in one directory, with a separate stored view for each.
  await page.goto(url('codex')+'?recovery')
  await waitText('.loading',/初始化失败/)
  await page.evaluate(({a,b})=>{
    Object.assign(window.fixture,{A:a,created:b,views:{}})
    document.querySelector('#host').style.width='1250px'
  },{a:state,b:stateB})
  await button('重新连接').click()
  await graph(1250,'horizontal')
  await page.waitForFunction(id=>!!fixture.views[id],state.id)
  await page.evaluate(id=>{fixture.rejectNextSave=true;fixture.delayStatus=id},stateB.id)
  await frame.getByTitle('缩小').click()
  await page.waitForFunction(()=>!!fixture.rejectSave)
  await picker.selectOption(stateB.id)
  await page.waitForFunction(()=>!!fixture.releaseStatus)
  const refreshButton=frame.getByTitle('刷新',{exact:true})
  assert.ok(await refreshButton.isDisabled())
  await refreshButton.evaluate(el=>el.click())
  // The two responses are posted in order. A's conflict must not start
  // another read that invalidates the pending status for B.
  await page.evaluate(()=>{
    fixture.delayStatus=null
    fixture.rejectSave()
    fixture.releaseStatus()
  })
  await waitText('.heading h1',stateB.plan.name)
  assert.equal(await picker.inputValue(),stateB.id)
  assert.ok(await refreshButton.isEnabled())
  await graph(1250,'horizontal')
  await page.waitForFunction(id=>!!fixture.views[id],stateB.id)

  // Dispatch the wheel inside the message turn that releases the next
  // view, so even a slow browser cannot fire the debounce before the reply.
  await page.evaluate(id=>{fixture.delayView=id},state.id)
  const beforeSwitch=await page.evaluate(id=>fixture.views[id].z,stateB.id)
  const beforeWidth=await width()
  await picker.selectOption(state.id)
  await page.waitForFunction(()=>!!fixture.releaseView)
  await frame.locator('.board').evaluate(el=>{
    function zoom(event){
      if(!event.data?.delayedView)return
      window.removeEventListener('message',zoom,true)
      const r=el.getBoundingClientRect()
      el.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,deltaY:160,
        clientX:r.left+r.width/2,clientY:r.top+r.height/2}))
    }
    window.addEventListener('message',zoom,true)
  })
  await page.evaluate(()=>fixture.releaseView())
  await waitText('.heading h1',state.plan.name)
  const scale=Math.exp(-160*.0015)
  await page.waitForFunction(({id,z})=>Math.abs(fixture.views[id].z-z)<.001,
    {id:stateB.id,z:beforeSwitch*scale},{timeout:5000})
  await page.evaluate(()=>{fixture.delayView=null})
  await picker.selectOption(stateB.id)
  await waitText('.heading h1',stateB.plan.name)
  const paneFrame=await (await picker.elementHandle()).ownerFrame()
  async function camera(w,x,y){
    await paneFrame.waitForFunction(({id,w,x,y})=>{
      const r=document.querySelector('[data-node="'+id+'"]')?.getBoundingClientRect()
      return r&&Math.abs(r.width-w)<1&&(x==null||Math.abs(r.x-x)<1&&Math.abs(r.y-y)<1)
    },{id:nodes[1].id,w,x,y},{timeout:5000})
  }
  await camera(beforeWidth*scale)

  // Keep the inspector open through a session round trip. Both the
  // translated camera and its zoom must survive the split canvas save.
  await page.evaluate(()=>{fixture.saved=null})
  await frame.locator('.board').evaluate(el=>{
    el.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true,cancelable:true}))
  })
  await page.waitForFunction(()=>!!fixture.saved)
  const full=await second.evaluate(el=>el.getBoundingClientRect().toJSON())
  const position=await page.evaluate(()=>fixture.saved)
  await second.click()
  await page.waitForFunction(()=>fixture.saved?.detail===true)
  const splitView=await page.evaluate(()=>fixture.saved)
  for(const key of ['x','y','z'])assert.equal(splitView[key],position[key])
  assert.equal(Object.hasOwn(splitView,'canvas'),false)
  assert.equal(Object.keys(splitView.xy).length,6)
  await button('当前会话').click()
  await frame.locator('.session-view').waitFor()
  await button('当前会话').click()
  await second.waitFor()
  await second.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)))))
  await button('返回拓扑').click()
  await camera(full.width,full.x,full.y)

  // Narrow overlay entry and wheel share a turn. Wait for the detail
  // checkpoint before returning, without another input on the canvas.
  await graph(800,'vertical')
  await page.evaluate(()=>{fixture.saved=null})
  await frame.getByTitle('缩小').click()
  await page.waitForFunction(()=>!!fixture.saved)
  const narrowWidth=await width()
  const narrowZoom=await page.evaluate(()=>fixture.saved.z)
  await second.evaluate(el=>{
    const pane=el.closest('.board'),r=pane.getBoundingClientRect()
    pane.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,deltaY:160,
      clientX:r.left+r.width/2,clientY:r.top+r.height/2}))
    el.click()
  })
  await frame.locator('main.node-overlay').waitFor()
  await page.waitForFunction(()=>fixture.saved?.detail===true)
  assert.ok(Math.abs((await page.evaluate(()=>fixture.saved.z))-narrowZoom*scale)<.001)
  await button('返回拓扑').click()
  await page.waitForFunction(()=>fixture.saved?.detail===false)
  await button('当前会话').click()
  await frame.locator('.session-view').waitFor()
  await button('当前会话').click()
  await camera(narrowWidth*scale)

  // A completed node cannot be reclaimed even if its refresh entry lingers.
  await page.evaluate(id=>{fixture.created.refresh[id]={node:id,attempt:'old'}},nodes[1].id)
  await second.click()
  await button('输入已更新，重新领取').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(id=>{
    fixture.created.done[id]={v:1,attempt:'replacement'}
    fixture.created.progress=[1,6]
  },nodes[1].id)
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  assert.equal(await button('输入已更新，重新领取').count(),0)
  await button('返回拓扑').click()

  // The workspace boundary is known before the new snapshot is complete.
  // Let the poll run while the modal prevents any header interaction.
  await graph(1250,'horizontal')
  for(const op of ['status','view_load']){
    await button('编辑流程').click()
    await planName.fill('旧工作区的修改')
    await button('提交提案').click()
    await modal.waitFor()
    await page.evaluate(({op,other})=>{
      Object.assign(fixture,{B:other,root:'B',fail:op})
    },{op,other:state})
    await waitText('.notice',op+' 失败')
    assert.equal(await modal.count(),0)
    assert.equal(await planName.count(),0)
    assert.equal(await frame.locator('.heading h1').innerText(),stateB.plan.name)
    assert.ok(await picker.isDisabled())
    await page.evaluate(()=>{fixture.root='A';fixture.fail=null})
    await frame.getByTitle('刷新',{exact:true}).click()
    await frame.locator('header select:enabled').waitFor()
    assert.equal(await planName.count(),0)
  }
  // Acknowledged edits lock the old running snapshot even after the explicit read ends.
  await picker.selectOption(state.id)
  await waitText('.heading h1',state.plan.name)
  await page.evaluate(()=>{fixture.failAfterRevise=true})
  await button('编辑流程').click()
  await planName.fill('运行中修订')
  await button('提交提案').click()
  await confirmAction.click()
  await waitText('.notice','status 失败')
  await frame.locator('header select:enabled').waitFor()
  assert.equal(await page.evaluate(()=>fixture.A.v),2)
  await button('当前会话').click()
  await button('查看拓扑').click()
  await waitText('.heading .meta',/v1/)
  assert.ok(await button('暂停调度').isDisabled())
  await page.evaluate(()=>{fixture.fail=null})
  await refreshButton.click()
  await waitText('.heading h1','运行中修订')
  await waitText('.heading .meta',/v2/)
  assert.ok(await button('暂停调度').isEnabled())

  // Keep an edit mounted behind the published proposal while another panel revises it.
  await page.goto(url('codex')+'?recovery')
  await waitText('.loading',/初始化失败/)
  await page.evaluate(run=>{
    run.plan={name:'提案甲',limit:2,nodes:run.plan.nodes.slice(0,2).map((n,i)=>({...n,id:'T'+(i+1)}))}
    Object.assign(run,{phase:'approval',running:[],attempts:[],progress:[0,2],
      mail:[{id:1,at:1,sender:'T2',to:'manager',text:'请核对'}]})
    Object.assign(window.fixture,{A:run,views:{},failAfterRevise:true})
    document.querySelector('#host').style.width='1250px'
  },state)
  await button('重新连接').click()
  await card('T2').click()
  await button('交流').click()
  await letter.fill('仅给 T2 的说明')
  await button('引用').click()
  await button('编辑流程').click()
  await task.fill('保留 T2 的本地修改')
  await button('当前会话').click()
  await button('查看提案').click()
  await waitText('aside h3','发送给 T2 · 引用 #1')
  assert.equal(await letter.inputValue(),'仅给 T2 的说明')
  await button('确认执行').click()
  await waitText('dialog p','提案甲 · v1')
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(()=>{
    const run=window.fixture.A
    run.v++
    run.plan.name='提案乙'
    run.plan.nodes.pop()
    run.plan.nodes[0].task='新版任务说明'
    run.progress=[0,1]
    window.fixture.views={}
  })
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  await waitText('.heading h1','提案乙')
  await waitText('aside h3','发送给 T1')
  assert.doesNotMatch(await frame.locator('aside h3').innerText(),/引用/)
  assert.equal(await letter.inputValue(),'')
  assert.ok(await button('发送').isDisabled())
  await letter.fill('新写给 T1')
  await button('发送').click()
  await page.waitForFunction(()=>!!window.fixture.releaseSend)
  const outgoing=await page.evaluate(()=>window.fixture.sent)
  assert.deepEqual([outgoing.to,outgoing.text,outgoing.replyTo],['T1','新写给 T1',undefined])
  await page.evaluate(()=>window.fixture.releaseSend())
  await button('确认执行').click()
  await waitText('dialog p','提案乙 · v2')
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(()=>{window.fixture.A.revision='updated'})
  await waitText('dialog .err','运行已变化')
  assert.ok(await confirmAction.isDisabled())
  await cancelAction.click()
  await button('编辑流程').click()
  assert.equal(await task.inputValue(),'保留 T2 的本地修改')
  assert.ok(await button('提交提案').isDisabled())
  await button('取消').click()

  // Check rendered whitespace, since textContent alone also passes with normal CSS.
  const factText='分别核对「表  一.txt」和「表 一.txt」\n  第二行'
  async function checkFact(scope){
    const value=scope.locator('.tf-facts span').filter({hasText:'表  一.txt'})
    assert.equal(await value.evaluate(el=>{
      for(let p=el.parentElement;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true
      return el.innerText
    }),factText)
  }
  await button('编辑流程').click()
  await task.fill(factText)
  await planName.fill('已提交的变更')
  await button('提交提案').click()
  await checkFact(modal)
  await confirmAction.click()
  await waitText('.notice','status 失败')
  assert.equal(await task.inputValue(),factText)
  assert.ok(await button('提交提案').isDisabled())
  await button('当前会话').click()
  await button('查看提案').click()
  await waitText('.heading h1','提案乙')
  assert.ok(await button('确认执行').isDisabled())
  assert.ok(await button('放弃提案').isDisabled())
  await button('编辑流程').click()
  assert.equal(await task.inputValue(),factText)
  await button('取消').click()
  assert.ok(await button('确认执行').isDisabled())
  await page.evaluate(()=>{window.fixture.fail=null})
  await frame.getByTitle('刷新',{exact:true}).click()
  await waitText('.heading h1','已提交的变更')
  await waitText('.heading .meta',/v3/)
  await button('确认执行').click()
  assert.ok(await confirmAction.isEnabled())
  await cancelAction.click()
  await page.evaluate(text=>{
    const run=window.fixture.A
    run.phase='delivered'
    run.done.T1={v:run.v,files:{'example.json':JSON.stringify({file:text,
      '表  一.txt':1,'表 一.txt':2,'目录  一':{'内  层':3},'目录 一':{}}),
      '表  一.txt':'双空格','表 一.txt':'单空格','array.json':'[]','object.json':'{}'}}
    run.progress=[1,1]
  },factText)
  await frame.getByTitle('刷新',{exact:true}).click()
  await waitText('.heading .meta',/1 \/ 1/)
  await card('T1').click()
  await button('产物').click()
  await checkFact(frame.locator('.tf-art'))
  const facts=frame.locator('.tf-art > .tf-facts')
  assert.deepEqual(await facts.locator(':scope > div > small').allInnerTexts(),['file','表  一.txt','表 一.txt'])
  assert.deepEqual(await facts.locator(':scope > details > summary').allInnerTexts(),['目录  一','目录 一'])
  await facts.locator(':scope > details > summary').first().click()
  assert.equal(await facts.locator('details .tf-facts small').innerText(),'内  层')

  const files=frame.getByLabel('选择文件')
  assert.deepEqual(await files.evaluate(el=>Array.from(el.options,o=>o.label).slice(1,3)),['表  一.txt','表 一.txt'])
  for(const [name,content] of [['表  一.txt','双空格'],['表 一.txt','单空格'],['array.json','[]'],['object.json','{}']]){
    await files.selectOption({value:name})
    assert.equal(await files.inputValue(),name)
    assert.equal(await frame.locator('.tf-art > :last-child').innerText(),content)
  }

  // Verify the live inspection path first, then reach the same tab on a stale snapshot.
  await button('返回拓扑').click()
  await page.evaluate(other=>{
    fixture.B=other
    fixture.A.phase='preview'
    fixture.A.plan.nodes[0].files=['index.html']
    fixture.A.plan.visible={file:'index.html',button:'计数器',watch:'#count',expected:'1'}
    fixture.A.done.T1.files={'index.html':'<button onclick="count.textContent=1">计数器</button><span id="count">0</span>'}
  },stateB)
  await refreshButton.click()
  await button('交互核验').click()
  await button('打开交互核验').click()
  await page.waitForFunction(()=>fixture.prepared?.length===1)
  assert.equal(await page.evaluate(()=>fixture.prepared[0].id),state.id)
  await page.evaluate(()=>{fixture.root='B';fixture.fail='status'})
  await refreshButton.click()
  await waitText('.notice','status 失败')
  assert.ok(await picker.isDisabled())
  assert.ok(await button('交互核验').isDisabled())
  await button('流程交流').click()
  await frame.getByLabel('更多节点信息').selectOption('验收')
  await waitText('aside h3','最终集成检查')
  assert.equal(await button('打开交互核验').count(),0)
  assert.equal(await page.evaluate(()=>fixture.prepared.length),1)
  await page.evaluate(()=>{fixture.fail=null})
  await refreshButton.click()
  await waitText('.heading h1',stateB.plan.name)
  assert.equal(await picker.inputValue(),stateB.id)

  // A failed view read must retire v1 commands without discarding the local edit.
  await page.goto(url('codex')+'?recovery')
  await waitText('.loading',/初始化失败/)
  await page.evaluate(run=>{
    run.plan={name:'提案甲',nodes:run.plan.nodes.slice(0,2).map((n,i)=>({...n,id:'T'+(i+1)}))}
    Object.assign(run,{phase:'approval',running:[],attempts:[],progress:[0,2],
      mail:[{id:1,at:1,sender:'T2',to:'manager',text:'请核对'}]})
    Object.assign(fixture,{A:run,views:{}})
    document.querySelector('#host').style.width='1250px'
  },state)
  await button('重新连接').click()
  await card('T2').click()
  await button('交流').click()
  await letter.fill('核对库存的回复')
  await button('引用').click()
  await button('编辑流程').click()
  await task.fill('库存编辑草稿')
  await button('当前会话').click()
  await button('查看提案').click()
  await waitText('aside h3','发送给 T2 · 引用 #1')
  await button('确认执行').click()
  assert.ok(await confirmAction.isEnabled())
  await page.evaluate(()=>{
    fixture.fail='view_load'
    const run=fixture.A
    run.v++
    run.plan.name='提案乙'
    run.plan.nodes.pop()
    run.progress=[0,1]
  })
  await waitText('.notice','view_load 失败')
  assert.ok(await confirmAction.isDisabled())
  await confirmAction.evaluate(el=>el.click())
  await cancelAction.click()
  assert.ok(await button('确认执行').isDisabled())
  assert.equal(await page.evaluate(()=>fixture.approved),undefined)
  await waitText('aside h3','发送给 T1')
  assert.equal(await letter.inputValue(),'')
  assert.doesNotMatch(await frame.locator('aside h3').innerText(),/引用/)
  await page.evaluate(()=>{fixture.fail=null})
  await refreshButton.click()
  await waitText('.heading .meta',/v2/)
  await waitText('aside h3','发送给 T1')
  assert.equal(await letter.inputValue(),'')
  assert.ok(await button('确认执行').isEnabled())

  // Reuse T2 before any selection or typing resets the old outbox.
  await page.evaluate(()=>{
    const run=fixture.A
    run.v++
    run.plan.nodes.push({id:'T2',title:'撰写公告',task:'撰写公告',who:'manager',needs:[]})
    run.progress=[0,2]
  })
  await refreshButton.click()
  await waitText('.heading .meta',/v3/)
  assert.match(await frame.locator('aside h3').innerText(),/^发送给 T1\s*$/)
  assert.equal(await letter.inputValue(),'')
  assert.ok(await button('发送').isDisabled())
  await button('返回拓扑').click()
  await card('T2').click()
  await button('交流').click()
  assert.doesNotMatch(await frame.locator('aside h3').innerText(),/引用/)
  assert.equal(await letter.inputValue(),'')
  assert.ok(await button('发送').isDisabled())
  await button('编辑流程').click()
  assert.equal(await task.inputValue(),'库存编辑草稿')

  assert.deepEqual(errors,[])
  console.log('Both host adapters passed live/overridden themes, six-node responsive fit, complete-projection usage, role partitions, session switch/reopen and missing identity/usage checks.')
} finally {
  await browser?.close()
  await new Promise(resolve=>server.close(resolve))
}
