import assert from 'node:assert/strict'
import {spawn as spawnProcess} from 'node:child_process'
import {randomUUID} from 'node:crypto'
import {register} from 'node:module'
import {join,resolve} from 'node:path'
import {test} from 'node:test'
import {fileURLToPath,pathToFileURL} from 'node:url'

const plugin=process.env.DSH_TF_PLUGIN||fileURLToPath(new URL('../',import.meta.url))
const local=resolve(plugin,'windows/pack/dsh')
const index=pathToFileURL(join(local,'index.js')).href
const runtime=resolve(plugin,'p1/codex/plugins/taskflow/src')
const workspace=resolve('tests','项目 one & two')
const python=process.platform==='win32'?'python.exe':'python3'
const missing=resolve('tests','missing Python '+randomUUID(),python)
const profile={
 HOME:resolve('tests','user home'),XDG_DATA_HOME:resolve('tests','user data'),TMPDIR:resolve('tests','temp dir'),
 LANG:'zh_CN.UTF-8',LANGUAGE:'zh_CN:en',LC_ALL:'C',LC_CTYPE:'C.UTF-8',LC_MESSAGES:'zh_CN.UTF-8'
}

// Supply the missing package files and intercept only this plugin's spawn.
// The module under test runs from its original URL without source rewriting.
register('data:text/javascript,'+encodeURIComponent(`
 export function resolve(name,context,next){
   if(context.parentURL?.startsWith(${JSON.stringify(index+'?')}) &&
      ['node:fs','node:child_process','./model-bridge.js'].includes(name))
     return {url:${JSON.stringify(import.meta.url)},shortCircuit:true}
   return next(name,context)
 }
`))
const bundle={command:resolve('tests','offline Python',python),args:['-B','../offline src/server.py','--plugin']}
let offline=false
export const createBridge=()=>assert.fail('unexpected model bridge')
export const existsSync=file=>offline&&file===join(local,'runtime.json')
export function readFileSync(file){
 if(file===join(local,'tools.json'))return JSON.stringify([{name:'taskflow_pm_context',description:'Auth',inputSchema:{type:'object'}}])
 if(existsSync(file))return JSON.stringify(bundle)
 assert.fail('unexpected read '+file)
}

// A real stdio peer echoes argv, selected environment variables and the MCP request.
const peer=`
 import {createInterface} from 'node:readline'
 const env={}
 for(const key of ${JSON.stringify([...Object.keys(profile),'PYTHONPATH','TASKFLOW_PYTHON','UNRELATED_SECRET'])})
    env[key]=process.env[key]
 createInterface({input:process.stdin}).on('line',line=>{
    const request=JSON.parse(line)
    const text=JSON.stringify({argv:process.argv.slice(1),env,request})
    console.log(JSON.stringify({jsonrpc:'2.0',id:request.id,result:{content:[{type:'text',text}]}}))
 })
`
export function spawn(command,args,options){
 assert.equal(options.shell,false)
 assert.equal(options.windowsHide,true)
 assert.deepEqual(options.stdio,['pipe','pipe','ignore'])
 // The snapshot has no Python source directory. Keep the real cwd valid for ENOENT.
 const opts={...options,cwd:process.cwd()}
 if(command===missing)return spawnProcess(command,args,opts)
 return spawnProcess(process.execPath,['--input-type=module','-e',peer,'--',command,options.cwd,...args],opts)
}

async function start(t,override,bundled=false){
 const vars={...profile,TASKFLOW_PYTHON:override,PYTHONPATH:'untrusted',UNRELATED_SECRET:'private'}
 for(const [key,value] of Object.entries(vars)){
    const previous=process.env[key]
    const set=v=>{if(v===undefined)delete process.env[key];else process.env[key]=v}
    set(value)
    t.after(()=>set(previous))
 }
 offline=bundled
 const {apply}=await import(index+(offline?'?offline':'?source'))
 const tools=new Map()
 apply({tools:{register(tool){tools.set(tool.name,tool)}},webServer:{register(){return ()=>{}}},effect(fn){t.after(fn())}})
 return async cwd=>JSON.parse(await tools.get('taskflow_pm_context').execute({},{agent:{session:{id:'one',header:{cwd}}}}))
}

for(const [mode,override] of [['default',undefined],['absolute path with spaces',resolve('tests','Python 3.13 & tools',python)]]){
 test(`DSH ${process.platform} Python ${mode}`,async t=>{
    const call=await start(t,override)
    const {argv,env,request}=await call(workspace)
    assert.deepEqual(argv,[override??python,runtime,'-I','-B','-X','utf8',join(runtime,'server.py'),'--plugin','--root',workspace,'--session','dsh/one'])
    assert.deepEqual(env,profile)
    assert.deepEqual(request,{id:1,jsonrpc:'2.0',method:'tools/call',params:{name:'taskflow_pm_context',arguments:{}}})
    await assert.rejects(call(join(workspace,'other')),/固定的 DSH 项目目录/)
 })
}

test('DSH rejects a relative TASKFLOW_PYTHON',async t=>{
 const call=await start(t,join('relative path',python))
 await assert.rejects(call(workspace),/TASKFLOW_PYTHON.*绝对路径/)
})

test('DSH reports a missing Python executable instead of losing the spawn error',async t=>{
 const call=await start(t,missing)
 await assert.rejects(call(workspace),err=>{
    assert.equal(err.cause?.code,'ENOENT')
    assert.ok(err.message.includes(missing))
    assert.match(err.message,/未找到 Python.*TASKFLOW_PYTHON/)
    return true
 })
})

test('DSH offline runtime.json takes precedence over TASKFLOW_PYTHON',async t=>{
 const call=await start(t,'ignored relative path',true)
 const {argv}=await call()
 assert.deepEqual(argv,[bundle.command,resolve(local,'../offline src'),...bundle.args,'--session','dsh/one'])
})
