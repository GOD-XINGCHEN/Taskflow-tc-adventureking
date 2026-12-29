import assert from 'node:assert/strict'
import {existsSync,mkdirSync,mkdtempSync,readFileSync,realpathSync,rmSync,statSync} from 'node:fs'
import {join} from 'node:path'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {Readable} from 'node:stream'
import {tmpdir} from 'node:os'
const plugin=process.env.DSH_TF_PLUGIN||fileURLToPath(new URL('../',import.meta.url))
const base=realpathSync(mkdtempSync(join(tmpdir(),'tf-dsh-check-')))
process.env.LOCALAPPDATA=base
process.env.XDG_DATA_HOME=base
process.env.HOME=base
delete process.env.TASKFLOW_DSH_STORE
for(const key of Object.keys(process.env))if(key.startsWith('TF_'))delete process.env[key]
process.env.TF_ENABLE_CODEX_WORKER='0'
process.env.TF_ENABLE_AGENT_WORKER='0'
const [a,b]=['项目一','项目二'].map(dir=>{const p=join(base,dir);mkdirSync(p);return p})
// Windows may supply an 8.3 TEMP path while Python resolves its long spelling.
// Compare the directories themselves, including the volume and full file ID.
function directoryId(path){
 const stat=statSync(path,{bigint:true})
 assert.ok(stat.isDirectory())
 return [stat.dev,stat.ino]
}
const {apply}=await import(pathToFileURL(join(plugin,'windows/pack/dsh/index.js')).href)
const tools=new Map()
let route,dispose
function start(){
 apply({tools:{register(t){tools.set(t.name,t)}},webServer:{register(r){route=r;return ()=>{}}},effect(fn){dispose=fn()}})
}
start()
const call=async(id,cwd,op,args={})=>JSON.parse(await tools.get('taskflow_'+op).execute(args,{agent:{session:{id,header:{cwd}}}}))
async function board(id,query){
 const req=Object.assign(Readable.from([JSON.stringify({id,query})]),{method:'POST',socket:{remoteAddress:'127.0.0.1'},headers:{host:'localhost',origin:'dsh-app://app','content-type':'application/json','x-tf':'sidebar'}})
 const res={statusCode:200,setHeader(){},end(s){this.body=s}}
 await route.handler(req,res)
 assert.equal(res.statusCode,200,res.body)
 return JSON.parse(res.body)
}
try{
 const modelPrompt=JSON.parse(readFileSync(join(plugin,'windows/pack/dsh/tools.json'),'utf8'))
   .find(tool=>tool.name==='taskflow_pm_context').description.split('\n')[0]
 assert.ok(modelPrompt.includes('主动询问一次模型授权'))
 assert.match(tools.get('taskflow_open').description,/先查 taskflow_pm_context 并询问模型授权/)
 assert.match(tools.get('taskflow_pm_propose').description,/禁止调用额外模型时传 confirm=true/)
 for(const op of ['pm_context','pm_start','pm_propose']){
   assert.ok(tools.get('taskflow_'+op).description.includes(modelPrompt),op)
 }
 for(const op of ['pm_propose','revise']){
   const props=tools.get('taskflow_'+op).parameters.properties.plan.properties
   for(const key of ['authorizeModels','authorizePlugins','hostTools'])assert.ok(props[key],key)
   for(const key of ['provider','model','task','plugins','pluginCalls','skills'])assert.ok(props.nodes.items.properties[key],key)
 }
 assert.ok(tools.has('taskflow_pm_reply')&&tools.has('taskflow_pm_use'))
 assert.notDeepEqual(directoryId(a),directoryId(b))
 const context=await call('one',a,'pm_context')
 assert.equal(context.modelPrompt,modelPrompt)
 assert.deepEqual(directoryId(context.root),directoryId(a))
 assert.deepEqual(directoryId((await call('two',b,'pm_context')).root),directoryId(b))
 await assert.rejects(call('one',b,'pm_context'),/固定的 DSH 项目目录/)
 await assert.rejects(call('no-root',undefined,'pm_context'),/需要 DSH 项目目录/)
 const plan={name:'fixture',nodes:[{id:'a',who:'manager',seconds:1,action:1}],required:['check'],tests:[{id:'check',checks:[{expr:{op:'read',key:'a'},expected:1}]}]}
 const run=await call('one',a,'pm_propose',{plan,confirm:true})
 assert.equal(run.phase,'approval')
 assert.equal((await board('one',{op:'history'}))[0].id,run.id)
 assert.deepEqual(await board('two',{op:'history'}),[])
 const {html}=await board('two',null)
 assert.equal(html,readFileSync(join(plugin,'p1/codex/plugins/taskflow/src/board.html'),'utf8'))
 dispose()
 const store=[join(base,'TaskFlow/v1/dsh'),join(base,'Library/Application Support/TaskFlow/v1/dsh')].find(p=>existsSync(join(p,'ledger.db')))
 assert.ok(store)
 process.env.TASKFLOW_DSH_STORE=store
 process.env.LOCALAPPDATA=process.env.XDG_DATA_HOME=process.env.HOME=join(base,'another-profile')
 start()
 assert.equal((await call('one',a,'history'))[0].id,run.id)
 assert.deepEqual(await call('two',b,'history'),[])
 assert.equal(existsSync(join(base,'another-profile')),false)
 console.log('PASS project roots, missing/changed cwd, isolated history, DSH route',html.includes('elk-layered')?'ELK':'legacy',html.length)
}finally{
 dispose()
 rmSync(base,{recursive:true,force:true,maxRetries:5})
}
