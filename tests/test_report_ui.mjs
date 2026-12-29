import assert from 'node:assert/strict'
import {readFileSync, existsSync} from 'node:fs'
import {createRequire} from 'node:module'
import {join} from 'node:path'

const read = path => readFileSync(new URL('../'+path, import.meta.url),'utf8')
const plugin = 'p1/codex/plugins/taskflow/'
const required = 'TF_ENABLE_CODEX_WORKER TF_CODEX_BIN CODEX_HOME TF_ENABLE_AGENT_WORKER TF_AGENT_ENDPOINT TF_AGENT_MODEL TF_AGENT_MODELS TF_AGENT_API_KEY HTTP_PROXY HTTPS_PROXY NO_PROXY ALL_PROXY SSL_CERT_FILE'.split(' ')
const mcp = JSON.parse(read(plugin+'.mcp.json')).mcpServers.taskflow.env_vars
const offline = read('windows/install.py').match(/env_vars=\[([^\]]+)\]/)[1].replace(/['"\s]/g,'').split(',')
const dsh = read('windows/pack/dsh/index.js').match(/const allowed=new Set\('([^']+)'/)[1].split(' ')
for (const [host,vars] of Object.entries({mcp,offline,dsh})) {
  for (const key of required) assert.ok(vars.includes(key),host+' missing '+key)
}
for (const key of ['HOMEDRIVE','HOMEPATH','PROGRAMFILES(X86)']) assert.ok(dsh.includes(key))
const board = read(plugin+'src/board.html')
for (const label of ['并行会话状态','模型节点','独立会话并行','多轮工具代理']) assert.ok(board.includes(label),label)
assert.ok(!board.includes('Codex 会话') && !board.includes('Codex 独立会话'),'card must show model+effort, not Codex session branding')

const require = createRequire(new URL('../frontend/package.json',import.meta.url))
const {chromium} = require('playwright-core')
const roots = [process.env.ProgramFiles,process.env['ProgramFiles(x86)'],process.env.LOCALAPPDATA].filter(Boolean)
const executablePath = process.env.CHROMIUM || roots.flatMap(root =>
  ['Google/Chrome/Application/chrome.exe','Microsoft/Edge/Application/msedge.exe'].map(p=>join(root,p))
).find(p=>existsSync(p))
assert.ok(executablePath,'Set CHROMIUM to a Chrome or Edge executable')
const nodes = [
  {id:'cli',provider:'codex',effort:'high'},
  {id:'api',provider:'agent',model:'deepseek-v4-pro',effort:'medium'},
  {id:'paid',provider:'agent',model:'gpt-6.3-astra'},
  {id:'total',provider:'codex',needs:['paid']},
  {id:'turns',provider:'agent',model:'deepseek-chat',needs:['paid']},
  {id:'merge',who:'manager',needs:['cli','api','total','turns']},
].map(n=>({who:'worker',task:'fixture',needs:[],...n}))
const browser = await chromium.launch({executablePath,args:['--disable-background-networking']})
try {
  for (const theme of ['light','dark']) {
    const page = await browser.newPage({viewport:{width:theme==='light'?1180:410,height:840}})
    page.setDefaultTimeout(8000)
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    const start = Date.now()/1000-125
    const state = {id:'fixture',v:1,phase:'running',plan:{name:'并行验收',limit:4,nodes},
      running:['cli','api'],done:{paid:{v:1},total:{v:1},turns:{v:1}},refresh:{},awaiting:{},events:[],mail:[],decision:{},
      workerDefaults:{codex:{model:'gpt-6.3-astra',effort:'low'}},
      progress:[3,6],meter:{reported:{},byRole:{},missing:[]},
      attempts:[
        {node:'cli',id:'c',v:1,start,provider:'codex',pid:1234,workerPid:999,threadId:'01a2-thread-fixture',turnId:'turn-1',observedModel:'gpt-6.3-astra',observedEffort:'high'},
        {node:'api',id:'a',v:1,start,provider:'agent',model:'deepseek-v4-pro',effort:'medium',workerPid:4321,
          workerMeta:{turns:3,toolCalls:7,ignoredChanges:['tmp.log'],blockedWrites:['secret.txt']}},
        {node:'total',id:'t',v:1,start,end:start+12,provider:'codex',observedModel:'gpt-6.3-astra',observedEffort:'low',workerMeta:{tokensUsed:345}},
        {node:'turns',id:'r',v:1,start,end:start+12,provider:'agent',model:'deepseek-chat',workerMeta:{turns:4}},
        {node:'paid',id:'p',v:1,start,end:start+12,provider:'agent',model:'gpt-6.3-astra',workerMeta:{tokensUsed:999}},
      ],usage:[{attempt:'p',key:'p',role:'node',input:100,output:20,credits:1}]}
    const report='# 验收报告\n\n两个分支已完成 **独立验证**。\n\n| 任务 | 结果 |\n|---|---|\n| 格式校验 | 通过 |\n| 输入验证 | 通过 |\n\n## 结论\n\n- [x] 全部检查通过\n\n<script>alert(1)</script>'
    Object.assign(state,{phase:'delivered',report,reviewNode:{id:'final_review',title:'最终审核',task:'验证报告',needs:['cli','api'],kind:'verify',systemReview:true,status:'done',end:start+12},running:[],progress:[2,2],checks:[{test:'集成检查',ok:true}],events:[{at:start,event:'integration',v:1}],done:{cli:{v:1,value:{summary:'完成'},files:{'note.md':'# 中间产物\n\n**已验证**','a.py':'print(1)'}},api:{v:1,files:{},value:{summary:'结果'}}}})
    state.done.cli.files['nullable.json']=JSON.stringify({status:null,more:[null,'done']})
    state.done.cli.files['big.json']='{"id":9007199254740993}'
    state.done.cli.files['safe.json']=JSON.stringify({price:12.5,note:'"9007199254740993" and 1e20'})
    const rawFiles={
      'example.txt':'[{"enabled":false}]',
      'formatted.txt':'  {\n\t"note": "a  b",\n\t"value": null\n}\n',
      'data.py':'{"enabled":false}',
      'price.json':'{"price":123456789.123456789}',
      'amounts.JSON':'[\n  {"amount":-12345678.12345678}\n]',
      'exponent.json':'{"sum":1.23e+40}',
    }
    Object.assign(state.done.cli.files,rawFiles)
    state.done.cli.files['表  一.txt']='two spaces'
    state.meter.missing=['c']
    state.meter.reported.credits=.0004
    state.usage.push({attempt:'c',role:'node',input:80,output:10,credits:.0004})
    state.plan.nodes=nodes.slice(0,2)
    state.plan.nodes[0].title='格式校验'
    state.plan.nodes[1].title='输入验证'
    await page.route('http://fixture.test/',route=>route.fulfill({contentType:'text/html',body:'<style>body{margin:0}iframe{width:100%;height:100vh;border:none;display:block}</style><iframe sandbox="allow-scripts"></iframe>'}))
    await page.goto('http://fixture.test/')

    const client=read('windows/pack/dsh/client.js')
    const mount=async()=>page.evaluate(({board,state,theme,client})=>{
      window.cleanup?.()
      let App,notify,selected=theme
      const old=document.querySelector('iframe'),f=document.createElement('iframe')
      f.setAttribute('sandbox','allow-scripts');old.replaceWith(f)
      window.addEventRow=()=>state.events.push({at:Date.now()/1000,event:'delivery',v:1})
      const replies={history:[{id:state.id,v:1,phase:state.phase,name:state.plan.name}],status:state,view_load:{sequence:0,position:null},view_save:{sequence:1},dsh_models:[]}
      window.fetch=async(_,opt)=>{
        const {query}=JSON.parse(opt.body)
        return {ok:true,json:async()=>query===null?{html:board}:replies[query.op]}
      }
      const React={createElement(){},useState:v=>[v,()=>{}],useRef:()=>({current:f}),useEffect(fn){window.cleanup=fn()}}
      window.__ModuleLoader__={load({factory}){factory(()=>React).apply({
        get:name=>name==='theme'?{getTheme:()=>({active:{colorScheme:selected}})}:undefined,
        effect:fn=>fn(),on:(name,fn)=>{notify=fn;return ()=>{}},
        sidebarRightTabs:{register(){}},sidebarRight:{commandTarget:()=>({sessionId:'a'})},
        slots:{inject:(_,fn)=>fn(),register:({name},component)=>{if(name==='sidebar.right.pane.tab')App=component}}
      })}}
      Function(client)()
      App({getSession:()=>'a'})
      window.changeTheme=value=>{selected=value;notify()}
    },{board,state,theme,client})
    const frame=page.frameLocator('iframe')
    const check=async(value,label)=>{
      await frame.locator('html[data-taskflow-theme="'+value+'"] .appearance[title*="'+label+'"]').waitFor()
    }
    const click=async value=>{
      await frame.locator('.appearance').click()
      await page.waitForFunction(v=>localStorage.getItem('taskflow-local.appearance.v1')===v,value)
    }
    await page.emulateMedia({colorScheme:theme==='light'?'dark':'light'})
    await mount();await check(theme,'跟随宿主')
    await frame.locator('[data-node="final_review"]').waitFor()
    await frame.locator('.live-line').getByText('5 次执行尝试',{exact:true}).waitFor()
    await frame.locator('.budget-total').click()
    await frame.locator('[data-role="aggregate"]').getByText('0.0004',{exact:true}).waitFor()
    await frame.locator('.usage-dialog[open]').getByRole('button',{name:'关闭'}).click()
    await frame.locator('path[data-to="final_review"][d]').first().waitFor({state:'attached'})
    assert.equal(await frame.locator('path[data-to="final_review"][d]').count(),2)
    if(process.env.TF_SHOTS)await page.screenshot({path:'work/graph-'+theme+'.png'})
    await frame.locator('[data-node="cli"]').click()
    await frame.locator('.md-reader strong').waitFor()
    await frame.locator('select[aria-label="选择文件"]').selectOption('a.py')
    await frame.locator('.tf-code').waitFor()
    await frame.locator('select[aria-label="选择文件"]').selectOption('nullable.json')
    await frame.locator('.tf-facts').getByText('status',{exact:true}).waitFor()
    assert.equal(await frame.locator('.tf-facts').getByText('null',{exact:true}).count(),2)
    await frame.locator('select[aria-label="选择文件"]').selectOption('big.json')
    await frame.locator('.tf-code').filter({hasText:'9007199254740993'}).waitFor()
    for(const [name,text] of Object.entries(rawFiles)){
      await frame.locator('select[aria-label="选择文件"]').selectOption(name)
      assert.equal(await frame.locator('pre.tf-code code').textContent(),text,name)
    }
    await frame.locator('select[aria-label="选择文件"]').selectOption('safe.json')
    await frame.locator('.tf-facts').getByText('12.5',{exact:true}).waitFor()
    await frame.locator('.tf-facts').getByText('"9007199254740993" and 1e20',{exact:true}).waitFor()
    await frame.locator('select[aria-label="选择文件"]').selectOption('表  一.txt')
    await frame.locator('.tf-code').filter({hasText:'two spaces'}).waitFor()
    for(const name of ['用量','验收','记录','事件']){
      await frame.locator('select[aria-label="更多节点信息"]').selectOption(name)
      if(name==='用量')assert.deepEqual(await frame.locator('.tf-stats b').allTextContents(),['—','—','—'])
      assert.equal(await frame.locator('aside pre').count(),0)
    }
    const items=frame.locator('.tf-timeline > details')
    await items.first().locator(':scope > summary').click()
    await page.evaluate(()=>window.addEventRow())
    await items.nth(1).waitFor()
    assert.deepEqual(await items.evaluateAll(xs=>xs.map(x=>x.open)),[false,true])
    await frame.getByText('返回拓扑',{exact:true}).click()
    await frame.locator('[data-node="final_review"]').click()
    await frame.locator('.md-reader table').waitFor()
    assert.equal(await frame.locator('.md-reader script').count(),0)
    if(process.env.TF_SHOTS)await page.screenshot({path:'work/report-'+theme+'.png'})
    assert.deepEqual(errors,[])
    console.log('PASS',theme,'two edges, previews, tabs, GFM')
    await page.close()
  }
} finally {await browser.close()}
