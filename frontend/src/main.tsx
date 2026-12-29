import 'reflect-metadata'
import React, { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  EditorRenderer,
  FreeLayoutEditorProvider,
  WorkflowNodeRenderer,
  type FreeLayoutProps,
  type FreeLayoutPluginContext,
  type WorkflowNodeProps,
} from '@flowgram.ai/free-layout-editor'
import '@flowgram.ai/free-layout-editor/index.css'
import {
  ArrowLeft,
  Workflow,
  Play,
  Check,
  Clock,
  Pause,
  Lock,
  RefreshCw,
  Plus,
  Minus,
  Maximize2,
  SunMoon,
  LayoutGrid,
  Undo2,
  FileText,
  CircleStop,
  Trash2,
  GitMerge,
  SquarePen,
  LoaderCircle,
  Download,
  Clipboard,
  RotateCcw,
  X,
  History,
  Box,
} from 'lucide-react'
import { MessageCircle, ShieldCheck, CornerDownRight } from 'lucide-react'
import { host, call, init, present, titles, checkpoint, cmd, clock, watchHostContext, type HostContext, type Row, type Run, type Plan, type Task, type State, type View } from './bridge'
import { Inspection } from './inspection'
import taskflowIcon from './avatars/taskflow.png?inline'
import './style.css'
import { NodeCost, countTokens } from './budget'
import { SessionLine, SessionView } from './session'
import { NodeAvatar, Roster, executionLabel, identity, progress, role, taskTitle } from './team'
import './team.css'
import './panel.css'
import { UsageDialog, usageSummary } from './usage'
import { levels } from './topology'
import { layoutBoard, restore, project, type Geometry, type BoardLayout, type Link } from './layered'
import {Reader, Facts, Artifacts, More} from './reader'
function saveFile(name: string, text: string) {
  const u = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = u
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(u), 2000)
}
function ends(ns: Task[]) {
  return ns.filter((n) => !ns.some((d) => d.needs.includes(n.id)))
}
function formatElapsed(start?: number, end?: number, now = Date.now()/1000) {
  if (start == null) return '—'
  const seconds = Math.max(0, Math.floor((end ?? now) - start))
  return seconds < 60 ? seconds+'s' : Math.floor(seconds/60)+'m '+String(seconds%60).padStart(2,'0')+'s'
}

function WorkerSummary({n,t,now}:{n:Task,t:Row,now:number}) {
  const meta = t.workerMeta || {}
  const ignored: string[] = meta.ignoredChanges || []
  const blocked: string[] = meta.blockedWrites || []
  const model = t.model || n.model || t.defaultModel || '未上报'
  const effort = t.effort || n.effort || t.defaultEffort
  return <section className="worker-summary">
    <h3>并行会话状态</h3>
    <dl>
      <dt>模型 / 推理强度</dt><dd>{model}{effort && ' · '+effort}</dd>
      <dt>执行模式</dt><dd>{n.provider==='codex'?'独立会话并行':n.provider==='agent'?'多轮工具代理':'模型执行'}</dd>
      <dt>耗时</dt><dd>{formatElapsed(t.startedAt,t.endedAt,now)}</dd>
      {t.pid != null && <><dt>进程 PID</dt><dd>{t.pid}</dd></>}
      {t.threadId && <><dt>会话线程</dt><dd title={t.threadId}>{t.threadId.length>18?t.threadId.slice(0,18)+'…':t.threadId}</dd></>}
      {t.turnId && <><dt>轮次标识</dt><dd title={t.turnId}>{t.turnId}</dd></>}
      {meta.turns != null && <><dt>轮次</dt><dd>{meta.turns} 轮</dd></>}
      {meta.toolCalls != null && <><dt>工具调用</dt><dd>{meta.toolCalls} 次工具</dd></>}
      {meta.tokensUsed != null && <><dt>总用量</dt><dd>{meta.tokensUsed} Tokens</dd></>}
      {!!(blocked.length || ignored.length) && <><dt>沙箱回收</dt><dd>忽略 {ignored.length} 项 · 拦截 {blocked.length} 次写入</dd></>}
    </dl>
    {blocked.slice(0,5).map((path,i)=><div key={'b'+i} title={path}>拦截 · {path}</div>)}
    {ignored.slice(0,Math.max(0,5-blocked.length)).map((path,i)=><div key={'i'+i} title={path}>忽略 · {path}</div>)}
  </section>
}

type CaptureRef={current:((pendingOnly?:boolean)=>void)|null}
const ui = createContext({
  now: 0,
  run: null as Run | null,
  ns: [] as Task[],
  rows: {} as Record<string, Row>,
  pick: (x: string) => {},
  selected: '',
  final: '',
  edit: false,
  view: null as View | null,
  capture: null as CaptureRef | null,
  persist: (change: any) => {},
})
function Card({ node }: WorkflowNodeProps) {
  const { ns, rows, pick, selected, run, edit, now } = useContext(ui)
  const n = ns.find((t) => t.id === node.id)
  if (!n) return null
  const t = rows[n.id],
    cost = !edit && t?.budget?.tokens != null ? t.budget : null,
    state = t?.status || 'draft',
    done = n.needs.filter((d) => rows[d]?.status === 'done').length
  function detail() {
    if (n?.mode === 'pm') return ''
    if (edit) return '新节点'
    if (t?.reused) return '复用交付'
    if(n?.systemReview)return 'output.md'
    if (t?.local) return '本地执行'
    if (cost) return (cost.partial ? '≥ ' : '') + countTokens(cost.tokens) + ' Tokens'
    if (t?.tokens != null) return countTokens(t.tokens) + ' Tokens'
    if (t?.provider === 'codex' || t?.provider === 'agent') {
      if (state === 'running' && t.startedAt) return formatElapsed(t.startedAt, undefined, now)
      if (state !== 'running' && t.workerMeta?.turns) return t.workerMeta.turns + ' 轮'
    }
    if (state === 'done') return '用量未上报'
    if (t?.pid) return 'PID ' + t.pid
    if (t?.attempt) return '第 ' + t.attempt + ' 次'
    if (n?.needs.length) return done + ' / ' + n.needs.length
    return ['ready', 'waiting'].includes(state) ? '等待启动' : ''
  }
  const Icon =
    state === 'running'
      ? LoaderCircle
      : state === 'done'
        ? Check
        : state === 'blocked' || state === 'waiting'
          ? Lock
          : state === 'failed'
            ? X
            : n.needs.length > 1
              ? GitMerge
              : Box
  return (
    <WorkflowNodeRenderer node={node} className="wrap">
      <button
        data-node={n.id}
        className={'card ' + (n.systemReview?'tf-review ':'') + state + (cost ? ' has-cost' : '') + (selected === n.id ? ' selected' : '')}
        onClick={() => pick(n.id)}
      >
        <div className="ct">
          <NodeAvatar node={n} run={run} />
          <span className="member-name" title={taskTitle(n)+' · '+n.id}>
            <b>{taskTitle(n)}</b>
            <small>{role(n)} · {executionLabel(n,run)}</small>
          </span>
          <i>
            <Icon size={15} />
          </i>
        </div>
        <span className="node-identity" title={identity(n,run)}>{identity(n,run)}</span>
        <div className="cb">
          <b>{edit ? (n.needs.length ? n.needs.length + ' 个前置' : '可先执行') : progress(n, rows)}</b>
          {detail()&&<span>{detail()}</span>}
        </div>
        {cost &&
          (n.mode === 'pm' ? (
            <div className="node-cost">
              <span>项目经理</span>
              <span>用量另计</span>
            </div>
          ) : (
            <NodeCost b={cost} />
          ))}
      </button>
    </WorkflowNodeRenderer>
  )
}
const edgeColors = ['#8192aa', '#16877e', '#3979ed','#ad44ce']

function Edges({ host, vertical, geometry, links }: { geometry:Geometry, links:Link[], host: React.RefObject<HTMLDivElement | null>, vertical:boolean }) {
  const { rows, selected } = useContext(ui)
  const [hover,setHover]=useState<string|null>(null)
  const prefix='tfArrow'+React.useId().replace(/[^a-zA-Z0-9_-]/g,'')
  const focus=hover||selected
  const paths = useRef<SVGSVGElement>(null)
  useEffect(() => {
    const panel = host.current,
      svg = paths.current
    if (!panel || !svg) return
    let frame = 0
    const list=Array.from(svg.querySelectorAll<SVGPathElement>('[data-from]'))
    const markers=Array.from(svg.querySelectorAll('marker'))
    let scale=0
    const paint = () => {
      const base = svg.getBoundingClientRect()
      const map = new Map<string, {x:number,y:number,width:number,height:number}>()
      for(const el of panel.querySelectorAll<HTMLElement>('[data-node]')){
        const box=el.getBoundingClientRect()
        map.set(el.dataset.node!,{x:box.left-base.left,y:box.top-base.top,width:box.width,height:box.height})
      }
      // SVG sits outside the transformed editor. Shrink its arrowheads with
      // the cards so neighbouring inputs stay distinct in a fitted overview.
      const zoom=(map.values().next().value?.width??212)/212
      const size=Math.min(1,Math.max(.32,zoom**.7))
      if(size!==scale){
        scale=size
        markers.forEach((marker,i)=>{
          const length=String((i>1?14:11)*scale)
          marker.setAttribute('markerWidth',length)
          marker.setAttribute('markerHeight',length)
        })
        svg.style.setProperty('--edge-weight',String(Math.max(.6,scale)))
      }
      const lines=project(geometry,map,links,vertical)
      list.forEach((el,i)=>{
        if(el.getAttribute('d')!==lines[i])el.setAttribute('d',lines[i])
      })
    }
    const update = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(paint)
    }
    const over=(e:PointerEvent)=>setHover((e.target as Element).closest<HTMLElement>('[data-node]')?.dataset.node??null)
    const leave=()=>setHover(null)
    panel.addEventListener('pointerover',over)
    panel.addEventListener('pointerleave',leave)
    const observer = new MutationObserver(update)
    observer.observe(panel.querySelector('.editor') || panel, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['style'],
    })
    const ro = new ResizeObserver(update)
    ro.observe(panel)
    panel.querySelectorAll<HTMLElement>('[data-node]').forEach(el=>ro.observe(el))
    update()
    return () => {
      panel.removeEventListener('pointerover',over)
      panel.removeEventListener('pointerleave',leave)
      observer.disconnect()
      ro.disconnect()
      cancelAnimationFrame(frame)
    }
  }, [host, geometry, vertical, links])
  return (
    <svg className="edges" ref={paths}>
      {edgeColors.map((c, i) => (
        <defs key={i}>
          <marker id={prefix + i} markerUnits="userSpaceOnUse" viewBox="0 0 7 7" markerWidth={i>1?14:11} markerHeight={i>1?14:11} refX="6" refY="3.5" orient="auto">
            <path d="M0,0 L7,3.5 L0,7 L1.7,3.5Z" fill={c} />
          </marker>
        </defs>
      ))}
      {links.map(({from,to}) => {
          const i = to===focus?2:from===focus?3:rows[from]?.status==='done'?1:0
          return (
            <path
              key={JSON.stringify([from,to])}
              data-from={from}
              data-to={to}
              fill="none"
              stroke={edgeColors[i]}
              strokeWidth={`calc(${i>1 ? 2.6 : 1.7}px * var(--edge-weight, 1))`}
              strokeLinejoin="round" strokeLinecap="round"
              opacity={hover&&i<2 ? .3 : i===0 ? .85 : 1}
              markerEnd={'url(#' + prefix + i + ')'}
            />
          )
        })}
    </svg>
  )
}
function Canvas({ vertical, split }: { vertical: boolean; split: boolean }) {
  // Board keys this component by the dependency graph and orientation.
  const {ns,view}=useContext(ui)
  const [layout,setLayout]=useState<BoardLayout>()
  useEffect(()=>{
    let live=true
    const graph=ns.map(n=>({id:n.id,needs:[...new Set(n.needs)]}))
    layoutBoard(graph,vertical,view?.xy,view?.canvas?.vertical)
      .then(result=>{if(live)setLayout(result)})
    return ()=>{live=false}
  },[])
  if(!layout)return <div className="board" role="status">正在排列任务…</div>
  return <Diagram {...layout} vertical={vertical} split={split}/>
}
function Diagram({vertical,split,geometry,other,all,reset}:BoardLayout & {vertical:boolean,split:boolean}){
  const { ns, view, persist, capture: activeCapture } = useContext(ui)
  const [expanded,setExpanded]=useState(false)
  const hidden=all.length-geometry.links.length
  const root = useRef<HTMLDivElement>(null),
    ctx = useRef<FreeLayoutPluginContext | null>(null)
  // The inspector resizes the wide canvas. Save the user's transform only
  // on entry, never on polling or while moving between team members.
  const saved = useRef<{ scrollX: number; scrollY: number; zoom: number } | null>(
    split && !reset && view && view.canvas?.vertical===vertical ? {scrollX:view.x,scrollY:view.y,zoom:view.z} : null)
  React.useLayoutEffect(() => {
    const config = ctx.current?.playground.config
    if (split && config && !saved.current) saved.current = { ...config.scrollData, zoom: config.zoom }
  }, [split])
  const [previous,setPrevious]=useState<Map<string,{x:number,y:number}>|null>(null)
  function autoPositions(){return new Map(geometry.positions)}
  function reflow(undo=false){
    const c=ctx.current
    if(!c)return
    const before=new Map(c.document.toJSON().nodes.map(n=>[n.id,{...n.meta!.position!}]))
    const next=undo&&previous?previous:autoPositions()
    for(const [key,point] of next)c.operation.updateNodePosition(key,point)
    setPrevious(undo?null:before)
    saved.current=null
    requestAnimationFrame(()=>{if(ctx.current===c)c.document.fitView(false)})
  }
  const props = useMemo<FreeLayoutProps>(() => {
    const initial=restore(geometry,other,reset?undefined:view?.xy,view?.canvas?.vertical,vertical)
    const nodes=ns.map(n=>({
      id:n.id,type:'task',data:{},
      meta:{position:initial.positions.get(n.id)!}
    }))
    return {
      readonly: true,
      enableReadonlyNodeDragging: true,
      // FlowGram spells this option "ineractiveType" in its public API.
      playground: { ineractiveType: 'MOUSE' },
      scroll: { disableScrollBar: true },
      background: false,
      nodeRegistries: [
        {
          type: 'task',
          meta: { defaultExpanded: true, inputDisable: true, outputDisable: true, deleteDisable: true },
        },
      ],
      getNodeDefaultRegistry: (type) => ({ type, meta: { defaultExpanded: true } }),
      initialData: { nodes, edges: [] },
      materials: { renderDefaultNode: Card },
      canAddLine: () => false,
      canDeleteNode: () => false,
      onAllLayersRendered(c) {
        ctx.current = c
        // Match the view store's lower zoom bound even on narrow sidebars.
        c.playground.config.updateConfig({minZoom:.1})
        requestAnimationFrame(() => {
          if (ctx.current!==c) return
          const panel=root.current
          if (!panel || !view || !initial.sameDirection ||
              (view.canvas && (Math.abs(view.canvas.width-panel.clientWidth)>=2 ||
                               Math.abs(view.canvas.height-panel.clientHeight)>=2))) {
            void c.document.fitView(false)
            return
          }
          void c.playground.config.scroll({scrollX:view.x,scrollY:view.y,zoom:view.z},false).then(()=>{
            if(view.canvas)return
            // Legacy on-disk views have no size. Restore the camera only when
            // it still shows the graph; otherwise use the current canvas size.
            requestAnimationFrame(()=>{
              if(ctx.current!==c||!panel.clientWidth||!panel.clientHeight)return
              const box=panel.querySelector('.tf-viewport')!.getBoundingClientRect()
              if([...panel.querySelectorAll('[data-node]')].some(el=>{
                const r=el.getBoundingClientRect()
                return r.left<box.left-2||r.right>box.right+2||r.top<box.top-2||r.bottom>box.bottom+2
              }))void c.document.fitView(false)
            })
          })
        })
      },
    }
  }, [])
  React.useLayoutEffect(() => {
    const board = root.current!
    let timer = 0
    let inputSize:{width:number,height:number}|undefined
    const capture = () => {
      const c = ctx.current
      if (!c) return
      const config = c.playground.config
      const xy = Object.fromEntries(c.document.toJSON().nodes.map(n=>{
        const p = n.meta!.position!
        return [n.id,[p.x,p.y]]
      }))
      const {width,height}=inputSize??{width:board.clientWidth,height:board.clientHeight}
      if (!width || !height || board.closest('.node-overlay')) return
      // The writer keeps the full camera across session switches. Drags in
      // the inspector still change the shared node positions.
      if(saved.current){persist({xy});return}
      persist({
        x:config.scrollData.scrollX,y:config.scrollData.scrollY,z:Math.min(2, Math.max(0.1, config.zoom)),xy,
        canvas:{vertical,width,height},
      })
    }
    if(activeCapture)activeCapture.current=pendingOnly=>{if(!pendingOnly||timer)capture()}
    const later=()=>{
      // During unmount the incoming session view can already be sharing the grid.
      // Remember the size that the user's transform was actually made against.
      inputSize={width:board.clientWidth,height:board.clientHeight}
      clearTimeout(timer)
      timer=window.setTimeout(()=>{timer=0;inputSize=undefined;capture()},65)
    }
    const events=['wheel','pointerup','pointercancel','click','keydown']
    events.forEach(k=>board.addEventListener(k,later,true))
    // Capture before FlowGram handles the release. A drag that returns to its
    // origin is still a drag. Keyboard clicks (detail=0) are never suppressed.
    let dragging=false,blocked=false
    let press:{id:number,x:number,y:number}|null=null
    const down=(e:PointerEvent)=>{
      if(!e.isPrimary)return
      dragging=true
      blocked=false
      press=e.button===0&&(e.target as Element).closest('[data-node]')?
        {id:e.pointerId,x:e.clientX,y:e.clientY}:null
    }
    const move=(e:PointerEvent)=>{
      if(press&&press.id===e.pointerId&&Math.hypot(e.clientX-press.x,e.clientY-press.y)>=4)blocked=true
    }
    const guard=(e:MouseEvent)=>{
      if(blocked&&e.detail!==0&&(e.target as Element).closest('[data-node]')){
        e.preventDefault()
        e.stopImmediatePropagation()
        blocked=false
      }
    }
    const up = (e:Event) => {
      if(e instanceof PointerEvent){
        if(press&&e.pointerId!==press.id)return
        move(e)
      }
      if(press&&e.type!=='pointerup')blocked=true
      press=null
      delete board.dataset.panning
      if (dragging) later()
      dragging = false
    }
    board.addEventListener('pointerdown',down,true)
    window.addEventListener('pointermove',move,true)
    board.addEventListener('click',guard,true)
    window.addEventListener('pointerup', up, true)
    window.addEventListener('pointercancel', up, true)
    window.addEventListener('blur', up)
    const firstCapture=view&&!reset?0:window.setTimeout(capture,400)
    window.addEventListener('pagehide',capture)
    const outside = (e: Event) =>
      !(e.target instanceof Element) || !board.contains(e.target) ||
      !!e.target.closest('input, textarea, select, [contenteditable=true], dialog, [role=dialog], .zoom, .tf-direction')
    const wheel = (e: WheelEvent) => {
      const config = ctx.current?.playground.config
      if (!config || outside(e) || e.defaultPrevented || e.ctrlKey || e.metaKey ||
          e.shiftKey || !e.deltaY || Math.abs(e.deltaX) > Math.abs(e.deltaY) || config.zoomDisable) return
      e.preventDefault()
      e.stopPropagation()
      const { zoom, minZoom, maxZoom, scrollX, scrollY } = config.config
      const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? board.clientHeight : 1)
      const scale = Math.min(maxZoom, Math.max(minZoom, zoom * Math.exp(-pixels * 0.0015)))
      const anchor = config.getPosFromMouseEvent(e, true)
      void config.scroll({
        zoom: scale,
        scrollX: scrollX + anchor.x * (scale - zoom),
        scrollY: scrollY + anchor.y * (scale - zoom),
      }, false)
    }
    const keys = (e: KeyboardEvent) => {
      const config = ctx.current?.playground.config
      if (!config || outside(e) || e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey ||
          e.shiftKey || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp')) return
      e.preventDefault()
      e.stopPropagation()
      void config.scroll({ scrollY: config.scrollData.scrollY + (e.key === 'ArrowUp' ? -64 : 64) }, false)
    }
    const focusCanvas = (e: PointerEvent) => {
      if (outside(e) || (e.target as Element).closest('button, a, [role=button], summary')) return
      if (e.button === 0 || e.button === 1) board.dataset.panning = '1'
      board.focus({ preventScroll: true })
    }
    board.addEventListener('wheel', wheel, { capture: true, passive: false })
    board.addEventListener('keydown', keys, true)
    board.addEventListener('pointerdown', focusCanvas, true)
    return () => {
      events.forEach(k=>board.removeEventListener(k,later,true))
      board.removeEventListener('pointerdown',down,true)
      window.removeEventListener('pointermove',move,true)
      board.removeEventListener('click',guard,true)
      window.removeEventListener('pointerup', up, true)
      window.removeEventListener('pointercancel', up, true)
      window.removeEventListener('blur', up)
      delete board.dataset.panning
      window.removeEventListener('pagehide',capture)
      clearTimeout(timer)
      clearTimeout(firstCapture)
      // Read a pending transform while the canvas is still mounted and measurable.
      if(timer)capture()
      if(activeCapture)activeCapture.current=null
      ctx.current=null
      board.removeEventListener('wheel', wheel, true)
      board.removeEventListener('keydown', keys, true)
      board.removeEventListener('pointerdown', focusCanvas, true)
    }
  }, [])
  useEffect(() => {
    let first = true
    const ro = new ResizeObserver(() => {
      if (first) { first=false;return }
      const c = ctx.current
      if (!c || !root.current?.clientWidth) return
      if (saved.current && !root.current.closest('main.inspect')) {
        const {scrollX:x,scrollY:y,zoom:z}=saved.current
        void c.playground.config.scroll(saved.current, false)
        persist({x,y,z,canvas:{vertical,width:root.current.clientWidth,height:root.current.clientHeight}})
        saved.current = null
      } else if (!root.current.closest('.node-overlay')) c.document.fitView(false)
    })
    ro.observe(root.current!)
    return () => ro.disconnect()
  }, [])
  return (
    <div ref={root} className="board" data-engine={geometry.engine} data-layout={vertical?"vertical":"horizontal"} tabIndex={0} aria-label="任务拓扑，拖动空白处平移，滚轮缩放，上下方向键移动">
      <div className="tf-viewport">
        <FreeLayoutEditorProvider {...props}>
          <EditorRenderer className="editor" />
        </FreeLayoutEditorProvider>
        <Edges host={root} vertical={vertical} geometry={geometry} links={expanded?all:geometry.links} />
      </div>
      <div className="tf-direction">
        <div><span>前置 →</span> 当前 <b>→ 下游</b>{geometry.engine==='fallback'?' · 备用布局':''}</div>
        {hidden>0&&<button type="button" aria-pressed={expanded}
          title={`有 ${hidden} 条依赖可经其他节点到达。仅切换连线显示，所有前置仍参与执行。`}
          onClick={()=>setExpanded(value=>!value)}>
          {expanded?'精简连线':`展开 ${hidden} 条连线`}
        </button>}
      </div>
      <div className="zoom">
        {previous&&<button title="撤销排布" aria-label="撤销排布" onClick={()=>reflow(true)}><Undo2/></button>}
        <button title="自动排布" aria-label="自动排布" onClick={()=>reflow()}><LayoutGrid/><span>自动排布</span></button>
        <button title="缩小" onClick={() => ctx.current?.playground.config.zoomout(false)}>
          <Minus />
        </button>
        <button title="放大" onClick={() => ctx.current?.playground.config.zoomin(false)}>
          <Plus />
        </button>
        <button title="适配画布" onClick={() => ctx.current?.document.fitView(false)}>
          <Maximize2 />
        </button>
      </div>
    </div>
  )
}
function Editor({
  disabled,
  p,
  hasTargetCredits,
  k,
  change,
  select,
  notify,
}: {
  disabled: boolean
  p: Plan
  hasTargetCredits: boolean
  k: string
  change: (p: Plan) => void
  select: (s: string) => void
  notify: (s: string) => void
}) {
  const n = p.nodes.find((x) => x.id === k)!
  const [models,setModels]=useState<string[]>([])
  useEffect(()=>{
    if(host!=='DSH')return
    let active=true
    call('dsh_models').then(list=>{if(active&&Array.isArray(list))setModels(list)}).catch(()=>{})
    return ()=>{active=false}
  },[])
  function chooseWorker(value:string){
    const {model,provider,effort,routing,fallbacks,maxTurns,...rest}=n
    const node:Task=value===':manager'?{...rest,who:'manager'}:
      value===':codex'?{...rest,who:'worker',provider:'codex'}:
      {...rest,who:'worker',provider:'agent',model:value,...(maxTurns?{maxTurns}:{})}
    const nodes=p.nodes.map(t=>t.id===k?node:t)
    change({...p,nodes,authorizeModels:nodes.some(t=>!!t.provider)})
  }
  function patch(fields: Partial<Task>) {
    const nodes = p.nodes.map((t) => (t.id === k ? { ...t, ...fields } : t))
    if (levels(nodes).size !== nodes.length) {
      notify('无法连接，这条前置依赖会形成循环。')
      return
    }
    change({ ...p, nodes })
  }
  function remove() {
    const nodes: Task[] = p.nodes
      .filter((t) => t.id !== k)
      .map((t) => ({ ...t, needs: (t.needs||[]).filter((d) => d !== k) }))
    // Deleting a worker can retire a grant, but must never grant model access.
    const revoke = n.provider && p.authorizeModels && !nodes.some(t=>t.provider)
    change({ ...p, nodes, ...(revoke ? {authorizeModels:false} : {}) })
    select(nodes[0].id)
  }
  return (
    <div className="scroll fields">
      <label>
        流程名称
        <input
          disabled={disabled} data-field="name"
          maxLength={80}
          value={p.name ?? ''}
          onChange={(e) => change({ ...p, name: e.target.value })}
        />
      </label>
      <label>
        任务标题 · {k}
        <input
          disabled={disabled} data-field="title"
          maxLength={48}
          value={n.title ?? ''}
          onChange={(e) => patch({ title: e.target.value })}
        />
      </label>
      <label>
        任务说明
        <textarea
          disabled={disabled} data-field="task"
          rows={4}
          maxLength={5000}
          value={n.task ?? ''}
          onChange={(e) => patch({ task: e.target.value })}
          placeholder="说明目标、范围和期望的输出"
        />
      </label>
      <div className="sub">
        前置任务 <span>全部通过后启动</span>
      </div>
      {p.nodes.length === 1 && <small>这是第一个任务。添加后续任务可形成依赖。</small>}
      {p.nodes
        .filter((x) => x !== n)
        .map((t) => (
          <label key={t.id} className="checkbox">
            <input
              type="checkbox"
              disabled={disabled} data-dep={t.id}
              checked={(n.needs||[]).includes(t.id)}
              onChange={(e) =>
                patch({
                  needs: e.target.checked ? [...(n.needs||[]), t.id] : (n.needs||[]).filter((x) => x !== t.id),
                })
              }
            />
            {t.id}　{t.title}
          </label>
        ))}

      {host==='DSH' && !n.action && !n.workspace && !n.tools?.length && <label>
        执行者与模型
        <select disabled={disabled} value={n.provider==='codex'?':codex':n.provider?n.model:':manager'} onChange={e=>chooseWorker(e.target.value)}>
          <option value=":manager">当前主会话</option>
          <option value=":codex">Codex Worker · 默认配置</option>
          {n.provider && n.provider!=='codex' && !models.includes(n.model||'') && <option disabled value={n.model}>{n.model} · 当前配置</option>}
          {models.map(m=><option key={m} value={m}>{m}</option>)}
        </select>
        <small>{models.length?'切换会重置推理强度和备选路由。提交后需批准，模型调用可能收费。':'未发现 DSH 模型。请检查登录和供应商配置后新建会话。'}</small>
      </label>}
      <label>并发上限<input disabled={disabled} value={p.limit ?? ''} placeholder="4" type="number" min="1" max="4" onChange={e=>{
        const limit = e.target.value === '' ? undefined : e.target.valueAsNumber
        if (limit === undefined || (Number.isInteger(limit) && limit >= 1 && limit <= 4)) change({...p, limit})
      }}/></label>
      <label>预算上限（积分）<input disabled={disabled} value={p.targetCredits??p.budget??''} type="number" min="0" step="any" placeholder="未指定" onChange={e=>{
        const budget = e.target.value === '' ? undefined : Number(e.target.value)
        change({...p, budget, targetCredits: hasTargetCredits ? budget : undefined})
      }}/></label>
      <small>新增任务由当前经理会话提交。已有动作和必测原样保留，修改说明不会更换执行动作。</small>
      <button className="danger" disabled={disabled||p.nodes.length===1} onClick={remove}><Trash2/>删除节点</button>
    </div>
  )
}

type Writer=ReturnType<typeof checkpoint>
type Entry={id:string,v:number,phase:string,name?:string}
const blank=(id:string):Task=>({id,title:'',task:'',needs:[],who:'manager'})
function App(){
 const [snapshot,display]=useState<{workspace?:string|null,rows:Entry[],data:{s:State,w:Writer}|null}|null>(null)
 const {workspace,rows=[],data}=snapshot||{}
 const [warning,warn]=useState(''),[readError,reportRead]=useState(''),[session,watch]=useState(false)
 const error=readError||warning
 const [hostContext,setHostContext]=useState<HostContext>({})
 const [appearance,setAppearance]=useState<'auto'|'light'|'dark'>(()=>{
   const value=document.querySelector<HTMLMetaElement>('meta[name=taskflow-appearance]')?.content
   return value==='light'||value==='dark'?value:'auto'
 })
 const changeAppearance=()=>{
   const value=appearance==='auto'?'light':appearance==='light'?'dark':'auto'
   setAppearance(value)
   if(host==='DSH')parent.postMessage({method:'taskflow/appearance',params:{value}},'*')
 }
 const themeLabel={auto:'跟随宿主',light:'浅色',dark:'深色'}
 React.useLayoutEffect(()=>{
   const media=matchMedia('(prefers-color-scheme: dark)')
   const sync=()=>{document.documentElement.dataset.taskflowTheme=appearance==='auto'?
     hostContext.theme||document.querySelector<HTMLMetaElement>('meta[name=taskflow-host-theme]')?.content||(media.matches?'dark':'light'):appearance}
   sync()
   media.addEventListener('change',sync)
   return ()=>media.removeEventListener('change',sync)
 },[appearance,hostContext.theme])
 const ref=useRef(snapshot),selected=useRef(''),serial=useRef(0),reading=useRef(false)
 const navigation=useRef(0),opening=useRef('')
 const capture=useRef<CaptureRef['current']>(null),retryView=useRef<Writer|null>(null)
 const [graphRequest,openRun]=useState(0)
 const [unavailable,setUnavailable]=useState(false)
 const [stale,setStale]=useState<{status?:State}|null>(null)
 const [fresh,create]=useState(false),[loading,load]=useState(false)
 function leaveDraft(){
   navigation.current++;opening.current='';create(false)
 }
 async function refresh(id?:string,selecting=false){
   if(id===undefined&&reading.current)return
   if(id!==undefined)load(true)
   const token=++serial.current;reading.current=true
   try{
     const history=await call('history',host==='Codex'?{includeWorkspace:true}:{})
     if(token!==serial.current)return
     const entries:Entry[]=Array.isArray(history)?history:history.entries
     const directory=Array.isArray(history)?undefined:history.root
     const previous=ref.current?.data
     const switched=directory!==ref.current?.workspace
     // Keep the last complete snapshot on a partial read, but retire its draft immediately.
     if(switched&&ref.current){
       leaveDraft();warn('');setUnavailable(true)
     }
     // Keep the editor mounted, but retire old commands before a later read can fail.
     const listed=previous&&entries.find(e=>e.id===previous.s.id)
     if(!switched&&previous&&listed&&(listed.v!==previous.s.v||listed.phase!==previous.s.phase))setStale(old=>old??{})
     // An explicit selection takes priority until it succeeds or fails.
     const pending=selecting?'':opening.current
     let choice=switched?'':pending||(id??selected.current)
     if(!Array.isArray(history)&&!entries.some(e=>e.id===choice))choice=''
     const key=choice||entries[0]?.id
     const s:State|undefined=key?await call('status',{id:key}):undefined
     if(token!==serial.current)return
     let next=null
     if(s){
       // Valid graph IDs include constructor and toString. Only stored entries count.
       for(const k of ['done','refresh','awaiting'])s[k]=Object.assign(Object.create(null),s[k])
       if(!switched&&previous&&previous.s.id===s.id&&
          (previous.s.v!==s.v||previous.s.revision!==s.revision||previous.s.phase!==s.phase))setStale({status:s})
       let w=previous?.w
       if(switched||!w||retryView.current===w||previous?.s.id!==s.id||previous?.s.v!==s.v){
         const state=await call('view_load',{id:s.id,v:s.v})
         if(token!==serial.current)return
         w=checkpoint(s,state,msg=>{
           if(!w||ref.current?.data?.w!==w)return
           // Never supersede a selection in flight. If it fails, the next
           // read of this graph will replace its disabled writer.
           if(['view_changed','stale'].includes(msg)){
             retryView.current=w
             if(reading.current)return
             void refresh()
           }
           warn('未保存布局 · '+msg)
         })
       }
       next={s,w}
     }
     if(pending&&pending!==opening.current)return
     if(!switched&&previous&&previous.w!==next?.w){
       if(previous.s.id!==s?.id)capture.current?.(true)
       void previous.w.flush()
     }
     if(previous?.w!==next?.w)retryView.current=null
     selected.current=s?.id||''
     ref.current={workspace:directory,rows:entries,data:next}
     display(ref.current)
     setUnavailable(false);setStale(null);reportRead('')
     if(s&&((pending&&s.id===pending)||(selecting&&fresh&&s.id===id)))leaveDraft()
   }catch(e:any){if(token===serial.current)reportRead(e.message)}
   finally{if(token===serial.current){reading.current=false;load(false)}}
 }
 const [connected,setConnected]=useState(false),connecting=useRef(false)
 async function connect(){
   if(connecting.current)return
   warn('');reportRead('')
   if(connected)return refresh(selected.current)
   connecting.current=true
   try{await init();setConnected(true)}
   catch(e:any){warn(e.message)}
   finally{connecting.current=false}
 }
 useEffect(()=>{
   if(!connected)return
   void refresh()
   const timer=window.setInterval(()=>void refresh(),2400)
   return ()=>clearInterval(timer)
 },[connected])
 useEffect(()=>{
   const unwatch=watchHostContext(setHostContext)
   void connect()
   const flush=()=>queueMicrotask(()=>void ref.current?.data?.w.flush())
   addEventListener('pagehide',flush)
   return ()=>{unwatch();removeEventListener('pagehide',flush)}
 },[])
 const s=data?.s,m=s?.meter.reported
 const active=s?{state:['running','applying'].includes(s.phase)?'active':
    ['stopped','rejected'].includes(s.phase)?'stopped':['delivered','rolled_back'].includes(s.phase)?'idle':'waiting',
    model:hostContext.sessionModel?'主会话最近使用 · '+hostContext.sessionModel:host+' · Taskflow',turns:s.v,tools:s.attempts.length,
    tokens:m.input!=null&&m.output!=null?m.input+m.output:undefined,question:String(s.plan.name||s.id),
    events:[...s.events.map(e=>({kind:'tool',body:[e.event,e.node,e.phase,e.error].filter(Boolean).join(' · '),at:new Date(e.at*1000).toISOString()})),
    ...s.mail.map(e=>({kind:e.sender==='manager'?'user':'reply',body:e.sender+' → '+e.to+'  '+e.text,at:new Date(e.at*1000).toISOString()}))].sort((a,b)=>a.at.localeCompare(b.at))}:undefined
 const newState:State={id:'',v:0,phase:'draft',plan:{name:'新工作流',nodes:[blank('T1')],limit:2},done:{},refresh:{},attempts:[],running:[],usage:[],events:[],mail:[],decision:{},meter:{reported:{}}}
 const work=fresh?{s:newState,w:null}:data
 // Ignore late replies from a previous board or workspace.
 const origin=navigation.current
 const current=()=>origin===navigation.current&&workspace===ref.current?.workspace&&(!work?.w||work.w===ref.current?.data?.w)
 return <>
 <header><span className="mark"><img src={taskflowIcon} alt="任务拓扑" draggable={false}/></span><b>任务拓扑</b><small>{host}</small>
 <button className="native-pm" aria-pressed={session} onClick={()=>watch(!session)}><MessageCircle size={14}/>当前会话</button>
 <div className="grow"/>
 <button type="button" className="appearance" title={'主题：'+themeLabel[appearance]+'；点击切换'} aria-label={'主题：'+themeLabel[appearance]+'；点击切换'}
   onClick={changeAppearance}><SunMoon size={14}/></button>
 <button title="刷新" disabled={loading} onClick={()=>void connect()}><RefreshCw/></button>
 <select aria-label="选择运行或草稿" disabled={!snapshot||loading||unavailable||workspace===null} value={fresh?'new':s?.id||''} onChange={e=>{
    const id=e.target.value;watch(false);warn('');reportRead('')
    // A failed selection leaves the new proposal mounted, including its acknowledgement.
    if(!fresh)navigation.current++
    if(id==='new')create(true)
    else void refresh(id,true)
 }}>
 {!s&&<option value="">流程与草稿</option>}
 {rows.map(r=><option key={r.id} value={r.id}>{String(r.name||r.id.slice(0,7))} · v{r.v} · {titles[r.phase]||r.phase}</option>)}
 <option value="new">新建流程</option></select></header>
 {workspace!==undefined&&<div className="tf-workspace" title={workspace??undefined} dir="ltr">
    {workspace?'工作区 · '+workspace:'未绑定工作区，请在当前会话指定项目目录'}
 </div>}
 {!snapshot?<div className="loading">{error||'正在连接本机调度器…'}<button onClick={()=>void connect()}>重新连接</button></div>:
 <>
 {(session||!work)&&<SessionView data={active} hasOffer={s?.phase==='approval'} hasRun={!!work} issue={error} openGraph={()=>{
   if(fresh&&s){leaveDraft();warn('')}
   else if(s)openRun(value=>value+1)
   watch(false)
 }}/>}
 {!session&&active&&!fresh&&<SessionLine data={active} open={()=>watch(true)}/>}
 {work&&<WorkflowBoard hidden={session} capture={capture} graphRequest={graphRequest} nativeUsage={hostContext.nativeUsage} sessionModel={hostContext.sessionModel} key={JSON.stringify([workspace,work.s.id,unavailable])} {...work} stale={fresh?null:stale} loading={loading||unavailable} error={error}
   persist={v=>{
     const latest=ref.current
     if(unavailable||workspace!==latest?.workspace)return
     if(work.w===latest?.data?.w)work.w?.update(v)
     else if(work.s.id!==latest?.data?.s.id){
       // The old canvas can still receive input before React unmounts it.
       // Flush only to its own run, never to a different workspace or revision.
       work.w?.update(v)
       void work.w?.flush()
     }
   }}
   warn={msg=>{if(current()){if(!msg)reportRead('');warn(msg)}}}
   refresh={id=>{
     if(!current())return
     // The interval keeps its first render's closure. Retry the acknowledged ID until it loads.
     if(fresh){
       if(id)opening.current=id
       if(reading.current)return
     }
     void refresh(id??selected.current)
   }}
   cancel={leaveDraft}/>}
 </>}
 </>
}
type BoardProps={sessionModel?:string,nativeUsage?:HostContext['nativeUsage'],s:State,w:Writer|null,capture:CaptureRef,graphRequest:number,persist:(v:Partial<View>)=>void,error:string,warn:(e:string)=>void,refresh:(id?:string)=>void,cancel:()=>void,loading:boolean,stale:{status?:State}|null,hidden:boolean}
function WorkflowBoard(props:BoardProps){
 const {s,w}=props
 // Keep the editor mounted across polls. Cancel restores the latest version's own view.
 const [base,setBase]=useState<{generation:number,v:number,revision?:string}|null>(null)
 const conflict=!!base&&(base.v!==s.v||base.revision!==s.revision)
 return <Board key={base?.generation??w?.generation??'draft'} {...props} conflict={conflict}
   editing={on=>setBase(on&&w?{generation:w.generation,v:s.v,revision:s.revision}:null)}/>
}
function Board({s,w,capture,graphRequest,persist,error,warn,refresh,cancel,loading,stale,hidden,sessionModel,nativeUsage,conflict,editing}:BoardProps&{conflict:boolean,editing:(on:boolean)=>void}){
 const start=w?.current
 const [selected,pick]=useState(start?.selected||s.plan.nodes[0].id),[detail,inspect]=useState(start?.detail||false)
 const [tab,show]=useState(start?.tab||'任务'),[all,whole]=useState(start?.all||false)
 const [local,edit]=useState<Plan|null>(!w?s.plan:null),[busy,setBusy]=useState(false)
 // The session's explicit graph link shows the published plan. Keep an
 // existing edit (and its original revision) available on re-entering edit.
 const [editRequest,resume]=useState(graphRequest)
 const draft=w&&editRequest!==graphRequest?null:local
 const [draftNode,selectDraft]=useState(selected),[submitted,setSubmitted]=useState(false)
 const [vert,vertical]=useState(innerWidth<860)
 const [outbox,compose]=useState<{to:string,letter:string,reply?:number}>({to:selected,letter:''})
 const locked=busy||loading||!!stale||submitted
 const confirm=useRef<HTMLDialogElement>(null)
 const [dialog,ask]=useState<{op:string,label:string,args:any,phase:string,v:number,revision?:string,claimNode?:string}|null>(null)
 const [expanded,expand]=useState(start?.expanded||[false,false,false,false])
 const scroll=useRef<HTMLDivElement>(null),back=useRef<HTMLButtonElement>(null),budget=useRef<HTMLDialogElement>(null)
 const running=s.running.length>0
 const [now,setNow]=useState(()=>Date.now()/1000)
 useEffect(()=>{
   if(!running)return
   const tick=()=>setNow(Date.now()/1000)
   tick()
   const timer=setInterval(tick,1000)
   return ()=>clearInterval(timer)
 },[running])
 const run=useMemo(()=>present(s,draft||s.plan,!!draft,sessionModel),[s,draft,sessionModel]),p=run.plan,ns=p.nodes,rows=run.tasks,phase=s.phase
 const n=ns.find(x=>x.id===(draft?draftNode:selected))||ns[0],t=rows[n.id],preview=phase==='approval',final=ends(ns).at(-1)?.id||n.id
 // Retire a removed recipient even behind the local editor. IDs can be reused.
 // A newer status counts even if its view fails and the next poll skips that version.
 const published=stale?.status??s
 React.useLayoutEffect(()=>{
   if(!w)return
   const exists=(id:string)=>published.plan.nodes.some(x=>x.id===id)||published.reviewNode?.id===id
   const fallback=published.plan.nodes[0].id
   if(!exists(selected))pick(fallback)
   if(!exists(outbox.to))compose({to:fallback,letter:''})
 },[published,w,selected,outbox.to])
 const message:typeof outbox=outbox.to===n.id?outbox:{to:n.id,letter:''}
 const {letter,reply}=message
 const attempts=s.attempts.filter(a=>a.node===n.id)
 useEffect(()=>{
   const resize=()=>vertical(innerWidth<860)
   addEventListener('resize',resize);return ()=>removeEventListener('resize',resize)
 },[])
 React.useLayoutEffect(()=>{
   if(!draft&&scroll.current)scroll.current.scrollTop=w?.current?.scroll||0
   if(detail&&!draft)back.current?.focus({preventScroll:true})
 },[n.id,detail,tab,!!draft,hidden])
 React.useLayoutEffect(()=>{
   if(dialog&&!hidden)confirm.current?.showModal()
 },[dialog,hidden])
 if(hidden)return null
 function choose(id:string,page?:string,full=false){
   if(draft){selectDraft(id);return}
   if(!detail)capture.current?.()
   page??=id===s.reviewNode?.id?(s.report?'产物':'验收'):'任务'
   pick(id);inspect(true);show(page);whole(full)
   if(id!==outbox.to)compose({to:id,letter:''})
   persist({selected:id,tab:page,detail:true,scroll:0,all:full})
 }
 function close(){
   inspect(false);persist({detail:false})
   requestAnimationFrame(()=>document.querySelector<HTMLButtonElement>('[data-node="'+n.id+'"]')?.focus({preventScroll:true}))
 }
 const open=(op:string,label:string,args:object={},claimNode?:string)=>ask({op,label,phase,v:s.v,revision:s.revision,claimNode,args:{...cmd(s),...args}})
 async function runOp(op:string,args:any){
   if(locked)return
   warn('');setBusy(true);ask(null)
   try{
     const result=await call(op,args)
     if(op==='send')compose(next=>next===message?{to:message.to,letter:''}:next)
     if(op==='propose'||op==='revise')setSubmitted(true)
     if(op==='revise')editing(false)
     // Keep the editor until the server snapshot replaces it. A failed write preserves the draft.
     refresh(result.id||s.id)
   }catch(e:any){warn(e.message);refresh()}finally{setBusy(false)}
 }
 function add(){
   let i=1;while(ns.some(x=>x.id==='T'+i))i++
   const node=blank('T'+i);edit({...draft!,nodes:[...draft!.nodes,node]});choose(node.id)
 }
 function submit(){
   if(draft!.nodes.some(x=>!x.task?.trim()&&!x.action&&!x.workspace&&!('action' in x)))return warn('请补充手动节点的任务说明')
   open(w?'revise':'propose',w?'确认任务图变更':'提交新提案',{plan:draft})
 }
 const signature=JSON.stringify([draft?null:w?.generation,vert,ns.map(x=>[x.id,x.needs])])
 const msg=error||(conflict?'流程已更新，本地草稿已保留。请复制修改后取消编辑，再基于最新版本编辑。':'')||(submitted?'提案已提交，正在读取最新状态…':'')||s.error||s.decision.block||(s.draining?.length?'旧进程退出前仍占用工位':s.decision.overrideEvidence?.accepted===false?'覆盖依据未通过，沿用自主选择':'')
 const info=(index:number,title:string,value:any)=><details open={expanded[index]} onToggle={e=>{
   const on=e.currentTarget.open;if(expanded[index]===on)return
   const next=expanded.map((x,i)=>i===index?on:x);expand(next);persist({expanded:next})
 }}><summary>{title}</summary><Facts value={value}/></details>
 const hold=s.held?.includes(n.id)
 const nodeOp=['running','paused','held'].includes(phase)&&!n.systemReview&&!s.done[n.id]?(hold?'release':'hold'):null
 const claim=phase==='running'&&!s.done[n.id]&&s.refresh[n.id]
 const changed=dialog&&(!!stale||dialog.phase!==phase||dialog.v!==s.v||dialog.revision!==s.revision||(dialog.op==='revise'&&conflict)||
   (dialog.claimNode!==undefined&&(dialog.claimNode!==n.id||!claim||JSON.stringify(dialog.args)!==JSON.stringify({...cmd(s),...claim})))||
   (dialog.op==='hold'||dialog.op==='release')&&(dialog.args.node!==n.id||dialog.op!==nodeOp))
 return <ui.Provider value={{now,ns,rows,run,pick:(id:string)=>choose(id,!draft&&s.done[id]?'产物':undefined),selected:n.id,edit:!!draft,final,view:draft?null:w?.current||null,capture:draft?null:capture,persist:draft?()=>{}:persist}}>
 <section className="heading"><div><h1>{String(p.name||'未命名流程')}</h1>
 <div className="meta"><span className={'status '+phase}>{draft?'编辑中':titles[phase]||phase}</span>
 {!draft&&<span>{s.progress.join(' / ')} 已通过 · v{s.v}</span>}
 <span>并发上限 {p.limit??4}</span>
 {preview&&!draft&&<span className="delta">{s.v===1?'产品经理提案':'变更预览'} · {ns.length} 个任务</span>}</div>
 {!draft&&<button className="budget-total" onClick={()=>budget.current?.showModal()}>{usageSummary(host,nativeUsage,s.meter)}</button>}
 <UsageDialog dialog={budget} source={host} nativeUsage={nativeUsage} sessionModel={sessionModel} meter={s.meter} plan={p} decision={s.decision}/></div>
 <div className="actions">
 {draft?<><button disabled={busy||loading} onClick={()=>{if(!w)cancel();else{editing(false);edit(null);inspect(false);if(!conflict)persist({detail:false})}}}>取消</button>
 <button disabled={locked||ns.length>=24} onClick={add}><Plus/>添加任务</button>
 <button className="primary" disabled={locked||conflict} onClick={submit}><Check/>提交提案</button></>:<>
 {preview&&<button className="primary" disabled={locked} onClick={()=>open('approve','确认执行')}><Play/>确认执行</button>}
 {phase==='review'&&s.report&&<button onClick={()=>choose(final,'产物')}><FileText/>预览报告</button>}
 {phase==='review'&&<button className="primary" disabled={locked} onClick={()=>open('merge','合并并交付')}><GitMerge/>合并并交付</button>}
 {phase==='preview'&&<button className="primary" disabled={locked} onClick={()=>choose(final,'验收')}><ShieldCheck/>交互核验</button>}
 {['approval','review','repair','conflict'].includes(phase)&&<button disabled={locked} onClick={()=>open('reject',preview?'放弃提案':'拒绝交付')}>{preview?'放弃提案':'拒绝交付'}</button>}
 {phase==='running'&&<><button disabled={locked} onClick={()=>runOp('pause',cmd(s))}><Pause/>暂停调度</button><button disabled={locked} onClick={()=>open('recover','撤销在途任务并恢复')}>恢复</button></>}
 {['paused','blocked','budget'].includes(phase)&&<button disabled={locked} onClick={()=>open('resume','继续调度')}><Play/>继续</button>}
 {['running','paused','held','repair','budget','blocked'].includes(phase)&&<button className="danger" disabled={locked} onClick={()=>open('stop','停止执行',{confirm:true})}><CircleStop/>停止</button>}
 {phase==='repair'&&<button disabled={locked} onClick={()=>open('retry','重试未完成')}><RotateCcw/>重试未完成</button>}
 {phase==='interrupted'&&<button disabled={locked} onClick={()=>open('recover','恢复写入')}>恢复写入</button>}
 {['delivered','interrupted'].includes(phase)&&<button disabled={locked} onClick={()=>open('rollback','回滚交付')}>回滚</button>}
 {phase==='delivered'&&<button className="primary" onClick={()=>choose(final,'产物')}><FileText/>查看报告</button>}
 <button disabled={busy||loading||(submitted&&!local)} onClick={()=>{
   if(!local){editing(true);selectDraft(n.id);edit(structuredClone(s.plan))}
   resume(graphRequest)
 }}><SquarePen/>编辑流程</button>
 </>}
 </div></section>
 {msg&&<div role="status" className="notice">{String(msg)}<button onClick={()=>warn('')}><X/></button></div>}
 <main className={(detail&&!draft&&tab==='产物'?'reading ':'')+(detail||draft?'inspect ':'')+(vert&&detail&&!draft?'node-overlay':'')}>
 <section className="left">
 {draft||preview?<div className="line"><b>并行 · 任务拓扑</b><span>{ns.length} 个任务 · {ns.reduce((t,x)=>t+x.needs.length,0)} 条依赖</span><div className="grow"/><small>全部前置通过才启动</small></div>:<Roster run={run} pick={choose} selected={n.id}/>}
 <Canvas key={signature} vertical={vert} split={detail&&!vert&&!draft}/>
 <div className="bottom">{draft||preview?<span>{draft?'选中任务，勾选前置依赖。':'点击节点核对任务与依赖，确认前不会执行。'}</span>:<>
 <span><i/>已满足</span><span className="legend-optional"><i className="pending"/>等待中</span><div className="grow"/>
 <button onClick={()=>choose(n.id,'交流',true)}><MessageCircle/>流程交流</button><button onClick={()=>choose(n.id,'事件')}><History/>运行事件</button></>}</div>
 </section>
 <aside aria-label={draft?'编辑任务':'节点详情'} onKeyDown={e=>{if(e.key==='Escape'&&!draft&&!dialog&&!(e.target as Element).closest('input,textarea,select'))close()}}>
 {!draft&&<div className="node-nav"><button ref={back} title="关闭详情" onClick={close}><ArrowLeft/>返回拓扑</button>
 <span className={'status '+t.status}>{preview?'待确认':progress(n,rows)}</span></div>}
 <div className="head"><NodeAvatar size={48} node={n} run={run}/><div className="node-title"><small title={n.id}>{n.id} · {role(n)}</small><strong title={taskTitle(n)}>{taskTitle(n)}</strong><small>{identity(n,run)}</small></div></div>
 {draft?<Editor disabled={locked} p={draft} hasTargetCredits={s.plan.targetCredits != null} k={n.id} change={edit} select={choose} notify={warn}/>:<>
 <div className="tabs">{['任务','交流','产物'].map(x=><button key={x} aria-pressed={tab===x} onClick={()=>choose(n.id,x)}>{x}</button>)}
 <select aria-label="更多节点信息" value={['任务','交流','产物'].includes(tab)?'':tab} onChange={e=>choose(n.id,e.target.value)}>
 <option value="" disabled>更多</option>{['用量','验收','记录','事件'].map(x=><option key={x}>{x}</option>)}</select></div>
 {msg&&<div className="node-alert" role="alert">{String(msg)}</div>}
 <div className="scroll" ref={scroll} key={tab+n.id} onScroll={e=>detail&&persist({scroll:Math.max(0,e.currentTarget.scrollTop)})}>
 {tab==='任务'&&<>
 {t.error&&<p className="err">{String(t.error)}</p>}<Reader text={n.task||'任务由执行定义指定'}/>
 {s.nodeGrants?.[n.id]&&<section aria-label="节点能力">
   <h3>本节点可用</h3>
   {!!n.skills?.length&&<p>技能 · {n.skills.join('、')}</p>}
   {!!n.plugins?.length&&<p>按需调用 · {n.plugins.join('、')}</p>}
   {!!n.pluginCalls?.length&&<p>固定调用 · {n.pluginCalls.map((c:any)=>c.plugin+' → '+c.id).join('、')}</p>}
   {s.attempts.filter(a=>a.node===n.id&&a.v===s.v).flatMap(a=>a.pluginCalls||[]).map((c,i)=>
     <p className={c.ok?'':'err'} key={i}>{c.plugin} · {c.ok?'已返回 '+c.bytes+' 字节':'调用失败'}</p>)}
 </section>}
 {(n.provider==='codex'||n.provider==='agent'||t.workerMeta)&&<WorkerSummary n={n} t={t} now={now}/>}
 <h3 style={{color:'#3979ed'}}>前置任务 → {n.id}</h3>{n.needs.length?n.needs.map(k=><button key={k} className="link" onClick={()=>choose(k)}>{k} · {progress(ns.find(x=>x.id===k)!,rows)}</button>):<small>无前置依赖</small>}
 <h3 style={{color:'#b853d5'}}>{n.id} → 下游任务</h3>{ns.filter(x=>x.needs.includes(n.id)).map(x=><button key={x.id} className="link" onClick={()=>choose(x.id)}>{x.id} · {taskTitle(x)}</button>)}
 {s.awaiting?.[n.id]&&<p>等待经理在当前宿主提交 · {s.awaiting[n.id]}</p>}
 {claim&&<button disabled={locked} onClick={()=>open('recover','重新领取 '+n.id,claim,n.id)}>输入已更新，重新领取</button>}
 {nodeOp&&<button disabled={locked} onClick={()=>open(nodeOp,(hold?'继续 ':'挂起 ')+n.id,{node:n.id,confirm:true})}>{hold?'继续节点':'挂起节点'}</button>}
 {info(0,'执行定义与权限',n.systemReview?s.reviewNode:s.plan.nodes.find(x=>x.id===n.id))}{info(1,'共享验收要求',s.plan.contract||{})}
 {info(2,'调度方案',s.decision)}{info(3,'版本与核验',{versions:s.versions,checks:s.checks})}
 </>}
 {tab==='交流'&&<>
 <button onClick={()=>choose(n.id,'交流',!all)}>{all?'只看当前节点':'查看流程交流'}</button>
 {s.mail.filter(x=>all||x.to===n.id||x.sender===n.id).map(x=><article key={x.id}><small>#{x.id} · {clock(x.at)} · {x.sender} → {x.to} {x.replyTo?'回复 #'+x.replyTo:''}</small><Reader text={x.text}/><button onClick={()=>compose({...message,reply:x.id})}>引用</button></article>)}
 <h3>发送给 {n.id} {reply?'· 引用 #'+reply:''}</h3><textarea rows={3} maxLength={4096} value={letter} onChange={e=>compose({...message,letter:e.target.value})}/>
 <button className="primary" disabled={locked||!letter.trim()} onClick={()=>runOp('send',{...cmd(s),to:message.to,text:letter,...(reply?{replyTo:reply}:{})})}>发送</button>
 </>}
 {tab==='产物'&&<Artifacts key={n.id} s={s} n={n} save={saveFile}/>}
 {tab==='验收'&&phase==='preview'&&!locked&&<Inspection key={s.revision} s={s} refresh={refresh} warn={warn}/>}
 {['用量','验收','记录','事件'].includes(tab)&&<More tab={tab} s={s} attempts={n.systemReview&&s.reviewNode?.end?[s.reviewNode]:attempts} n={n}/>}
 </div></>}</aside></main>
 {dialog&&<dialog ref={confirm} className="shade" aria-modal="true" aria-label={dialog.label} onCancel={()=>ask(null)}
   style={{padding:0,border:0,margin:0,width:'100%',height:'100%',maxWidth:'none',maxHeight:'none',color:'inherit'}}
   onKeyDown={e=>{
     if(e.key!=='Tab')return
     const controls=[...e.currentTarget.querySelectorAll<HTMLElement>('button,summary,a[href],[tabindex]')]
       .filter(el=>el.tabIndex>=0&&!el.matches(':disabled')&&el.getClientRects().length)
     if(e.shiftKey)controls.reverse()
     if(e.target===controls.at(-1)){e.preventDefault();controls[0].focus()}
   }}>
 <section className="confirm"><h2>{dialog.label}</h2>
 <p>{String(p.name||s.id)} · v{s.v} · {ns.length} 个任务 · 积分上限 {p.budget??'未指定'}</p>
 {changed&&<p className="err">运行已变化，请重新核对。</p>}
 {dialog.op==='revise'?<p>撤销旧版在途执行，保留有效结果。新图需要重新批准。</p>:dialog.op==='propose'?<p>只提交提案，等待批准。</p>:<>
 {p.authorizeModels&&<p className="err">允许模型调用，可能产生实际费用。</p>}
 {p.authorizePlugins&&<p className="err">此计划允许节点读取指定技能或运行本机插件。请核对节点、工具和输入。回滚文件不会撤销插件的外部操作。</p>}
 {p.authorizeWorkspace&&<p>工作区节点将运行已授权的本地工具。</p>}</>}
 {['merge','rollback','recover'].includes(dialog.op)&&<p>请核对目标文件、在途任务与当前版本。</p>}
  {dialog.op==='merge'&&s.report?<><p>将写入项目根目录 output.md。已有同名报告会被替换，可回滚。</p><Reader text={s.report}/></>:<Facts value={dialog.args.plan||s.plan}/>}
 <div className="actions"><button autoFocus onClick={()=>ask(null)}>取消</button><button className="primary" disabled={locked||!!changed} onClick={()=>runOp(dialog.op,dialog.args)}>确认</button></div></section></dialog>}
 </ui.Provider>
}
createRoot(document.getElementById('root')!).render(<App/>)


