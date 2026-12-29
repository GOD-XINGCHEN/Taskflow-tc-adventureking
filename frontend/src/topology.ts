/** Layout is presentation only. Keep the plan's order, dependencies and saved positions intact. */
type NodeRef = { id:string, needs:string[] }
type XY = { x:number, y:number }
type Bounds = XY & {width:number, height:number}
type Point = [number,number]
const cardWidth=212, maxHeight=147
const clamp=(v:number,min:number,max:number)=>Math.max(min,Math.min(max,v))

export function levels(nodes:NodeRef[]) {
  const rank = new Map<string, number>()
  for (let i = 0; i < nodes.length; i++)
    for (const n of nodes) {
      if (!rank.has(n.id) && n.needs.every((x) => rank.has(x)))
        rank.set(n.id, Math.max(0, ...n.needs.map((x) => rank.get(x)! + 1)))
    }
  return rank
}

// Transitive reduction of the display DAG. A declared input also carries
// results and files, so the plan itself must retain even the redundant edges.
export function reduceTopology(nodes:NodeRef[]):NodeRef[] {
  const rank=levels(nodes)
  // Don't infer shortcuts in an incomplete or cyclic draft.
  if(rank.size!==nodes.length)return nodes
  const ancestors=new Map<string,Set<string>>()
  const visible=new Map<string,string[]>()
  for(const {id,needs} of [...nodes].sort((a,b)=>rank.get(a.id)!-rank.get(b.id)!)){
    // Only ancestors of a parent have a path of length >= 2 to this node.
    const indirect=new Set<string>()
    for(const parent of needs)
      for(const ancestor of ancestors.get(parent)!)indirect.add(ancestor)
    const parents=[...new Set(needs)]
    visible.set(id,parents.filter(parent=>!indirect.has(parent)))
    for(const parent of parents)indirect.add(parent)
    ancestors.set(id,indirect)
  }
  return nodes.map(({id})=>({id,needs:visible.get(id)!}))
}

export function arrange(nodes:NodeRef[],vertical:boolean,cost:(id:string)=>boolean) {
  const rank=levels(nodes)
  const groups=Array.from({length:Math.max(0,...rank.values())+1},()=>[] as NodeRef[])
  for(const n of nodes) groups[rank.get(n.id)??0].push(n)
  const center=new Map<string,number>()
  const locations=new Map<string,XY>()
  let forward=0
  for(const [i,group] of groups.entries()){
    // Sort peers by the middle of their parents, never by task names.
    const parentMean=(n:NodeRef)=>{
      const values=n.needs.map(k=>center.get(k)??0)
      return values.reduce((sum,v)=>sum+v,0)/Math.max(1,values.length)
    }
    group.sort((a,b)=>parentMean(a)-parentMean(b))
    const previous=groups[i-1]||[]
    const bypass=nodes.some(n=>(rank.get(n.id)??0)>i && n.needs.some(k=>(rank.get(k)??0)<i))
    const degree=Math.max(1,...group.map(n=>n.needs.length),
      ...previous.map(a=>nodes.filter(b=>b.needs.includes(a.id)).length))
    const branching=degree>1 || group.length>1 || previous.length>1
    const gap=(branching?108:78)+Math.min(48,Math.max(0,degree-2)*14)+(bypass?14:0)
    if(i)forward+=(vertical?maxHeight:cardWidth)+(vertical?Math.round(gap*.83):gap)
    // Allow the cost row to appear after dispatch without crowding the next card.
    const pitch=(vertical?cardWidth:maxHeight)+(vertical?66:54)+(bypass?14:0)
    for(const [j,n] of group.entries()){
      const side=(j-(group.length-1)/2)*pitch
      center.set(n.id,side)
      const h=cost(n.id)?maxHeight:128
      // FlowGram anchors a node at top center.
      locations.set(n.id,vertical?{x:side,y:forward-h/2}:{x:forward,y:side-h/2})
    }
  }
  return locations
}

/**
 * Restore saved drag offsets in flow coordinates, not raw positions from a
 * different layout direction. Position data without orientation metadata
 * can still be rebased from the nearest automatic arrangement.
 */
export function restoreLayout(nodes:NodeRef[], vertical:boolean, cost:(id:string)=>boolean,
    saved?:Record<string,number[]>, savedVertical?:boolean) {
  const target=arrange(nodes,vertical,cost)
  if(!saved)return {positions:target,sameDirection:false}
  function residual(layout:Map<string,XY>) {
    return nodes.reduce((score,{id})=>{
      if(!Object.hasOwn(saved!,id))return score
      const p=layout.get(id)!, [x,y]=saved![id]
      return score+Math.abs(x-p.x)+Math.abs(y-p.y)
    },0)
  }
  const other=arrange(nodes,!vertical,cost)
  const sourceVertical=savedVertical??(residual(other)<residual(target)?!vertical:vertical)
  for(const {id} of nodes){
    if(!Object.hasOwn(saved,id))continue
    const [x,y]=saved[id]
    if(sourceVertical===vertical)target.set(id,{x,y})
    else{
      const a=other.get(id)!,b=target.get(id)!
      target.set(id,{x:b.x+y-a.y,y:b.y+x-a.x})
    }
  }
  return {positions:target,sameDirection:sourceVertical===vertical}
}

type Box={x:number,y:number,w:number,h:number}
type Link={from:string,to:string}
type Face='left'|'right'|'top'|'bottom'
type Port={node:string,side:Face,angle:number,pos:number}
const horizontal=(f:Face)=>f==='left'||f==='right'

function blocked(pts:Point[],cards:Box[],a:Box,b:Box){
  for(let i=1;i<pts.length;i++){
    const [x,y]=pts[i-1],[s,t]=pts[i]
    const left=Math.min(x,s),right=Math.max(x,s),top=Math.min(y,t),bottom=Math.max(y,t)
    for(const r of cards)
      if(r!==a&&r!==b&&left<r.x+r.w&&right>r.x-r.w&&top<r.y+r.h&&bottom>r.y-r.h)return true
  }
  return false
}

// Keep the detours disjoint even in narrow gaps. Compute once, only if a
// finished route hits a card, so clear layouts need no pairwise search.
function paddedCards(cards:Box[],z:number){
  const padded=new Map<Box,Box>()
  for(const r of cards){
    let margin=12*z
    for(const s of cards)if(s!==r){
      const gap=Math.max(Math.abs(r.x-s.x)-r.w-s.w,Math.abs(r.y-s.y)-r.h-s.h)
      margin=Math.min(margin,Math.max(0,gap/3))
    }
    padded.set(r,{...r,w:r.w+margin,h:r.h+margin})
  }
  return padded
}

// A touching neighbour can erase the padding on every face. Measure the
// free segment on the actual port normal before placing the last turn.
function portRoom(edge:Point,across:boolean,dir:number,padded:Map<Box,Box>,z:number){
  const along=across?edge[0]:edge[1],cross=across?edge[1]:edge[0]
  let room=12*z
  for(const r of padded.values()){
    if(Math.abs(cross-(across?r.y:r.x))>=(across?r.h:r.w))continue
    const gap=dir*((across?r.x:r.y)-along)-(across?r.w:r.h)
    if(gap>=0)room=Math.min(room,gap/2)
  }
  return room
}

// Walk one leg of an L from each port towards the common elbow. Each
// bypass stays on the perimeter of a single padded card.
function detourLeg(from:Point,to:Point,across:boolean,padded:Map<Box,Box>){
  const x=from[across?0:1],y=from[across?1:0]
  const end=to[across?0:1],other=to[across?1:0]
  const at=(u:number,v:number):Point=>across?[u,v]:[v,u]
  const hits:{near:number,far:number,low:number,high:number}[]=[]
  for(const r of padded.values()){
    const u=across?r.x:r.y,v=across?r.y:r.x,w=across?r.w:r.h,h=across?r.h:r.w
    if(y<=v-h||y>=v+h||Math.max(x,end)<=u-w||Math.min(x,end)>=u+w)continue
    hits.push({near:x<end?u-w:u+w,far:x<end?u+w:u-w,low:v-h,high:v+h})
  }
  hits.sort((a,b)=>x<end?a.near-b.near:b.near-a.near)
  const pts=[from]
  for(const {near,far,low,high} of hits){
    pts.push(at(near,y))
    if(x<end?end<far:end>far){
      // The elbow is inside this card. Both legs meet at the same corner.
      pts.push(at(near,other<=low?low:high))
      return pts
    }
    const lane=y-low<high-y?low:high
    pts.push(at(near,lane),at(far,lane),at(far,y))
  }
  pts.push(at(end,y))
  return pts
}

// Reserve distinct ports on each side, ordered geometrically after zoom or dragging.
export function paths(rects:Map<string,Bounds>,links:Link[],vertical:boolean) {
  const boxes=new Map<string,Box>()
  for(const [key,r] of rects)boxes.set(key,{x:r.x+r.width/2,y:r.y+r.height/2,w:r.width/2,h:r.height/2})
  const z=(rects.values().next().value?.width||cardWidth)/cardWidth
  const epsilon=1e-7*z
  const sides=new Map<string,Port[]>()
  function port(node:string,side:Face,angle:number){
    const key=node+':'+side,group=sides.get(key)??[]
    const p={node,side,angle,pos:0}
    group.push(p);sides.set(key,group)
    return p
  }
  const cards=[...boxes.values()]
  const routes=links.map(({from,to})=>{
    const a=boxes.get(from),b=boxes.get(to)
    if(!a||!b)return
    const dx=b.x-a.x,dy=b.y-a.y
    const gx=Math.abs(dx)-a.w-b.w,gy=Math.abs(dy)-a.h-b.h
    let across=vertical ? gy<24*z && gx>gy : gx>=24*z || gx>=gy
    // If a card spans the entire gap, use the other pair of faces before reserving ports.
    if(gx>0&&gy>0&&cards.some(r=>across?
      (r.y-a.y)*(r.y-b.y)<0&&Math.abs(r.x-a.x)<=r.w+a.w&&Math.abs(r.x-b.x)<=r.w+b.w:
      (r.x-a.x)*(r.x-b.x)<0&&Math.abs(r.y-a.y)<=r.h+a.h&&Math.abs(r.y-b.y)<=r.h+b.h))across=!across
    const du=across?dx:dy,dv=across?dy:dx,dir=du<0?-1:1
    const u=(r:Box)=>dir*(across?r.x:r.y),v=(r:Box)=>across?r.y:r.x
    const w=(r:Box)=>across?r.w:r.h,h=(r:Box)=>across?r.h:r.w
    const start=u(a)+w(a),end=u(b)-w(b)
    // Touching faces have no room for a turn or an arrow. Reserve both
    // ports on the same outer side, preferring the clearer of the two.
    if(end-start<=epsilon){
      const clearance=(s:Box,side:number)=>{
        let room=24*z
        for(const r of cards){
          if(r===a||r===b||Math.abs(u(s)-u(r))>=w(s)+w(r)-epsilon)continue
          const gap=side*(v(r)-v(s))-h(r)-h(s)
          if(gap>=-epsilon)room=Math.min(room,Math.max(0,gap)/2)
        }
        return room
      }
      const room=(side:number)=>Math.min(clearance(a,side),clearance(b,side))
      const low=room(-1),high=room(1),side=low>=high?-1:1
      if(Math.max(low,high)<=epsilon){
        // Neither common side is usable. Go around the row using its two ends.
        const p=port(from,across?(dir>0?'left':'right'):(dir>0?'top':'bottom'),dv)
        const q=port(to,across?(dir>0?'right':'left'):(dir>0?'bottom':'top'),-dv)
        return {a,b,across,dir,u,v,w,h,p,q,outer:'wrap' as const}
      }
      const face:Face=across?(side<0?'top':'bottom'):(side<0?'left':'right')
      const p=port(from,face,du),q=port(to,face,-du)
      return {a,b,across,dir,u,v,w,h,p,q,start,outer:true as const,side,gap:Math.max(low,high)}
    }
    const obstacles=cards.filter(r=>r!==a&&r!==b&&u(r)+w(r)>start&&u(r)-w(r)<end)
    const skip=obstacles.some(r=>u(r)-w(r)>start && u(r)+w(r)<end)
    // A clear bypass goes straight to the near top/bottom (or left/right) edge.
    // This avoids squeezing long and short links into the same final elbow.
    const sideEntry=skip && Math.abs(dv)>h(b)+24*z &&
      obstacles.every(r=>Math.abs(v(a)-v(r))>h(r)+22*z)
    const source:Face=across?(dir>0?'right':'left'):(dir>0?'bottom':'top')
    const target:Face=sideEntry?(across?(dv>0?'top':'bottom'):(dv>0?'left':'right')):
      (across?(dir>0?'left':'right'):(dir>0?'top':'bottom'))
    const p=port(from,source,sideEntry?0:Math.atan2(dv,Math.abs(du)))
    const q=port(to,target,sideEntry?-du:Math.atan2(-dv,Math.abs(du)))
    return {a,b,across,dir,u,v,w,h,start,end,p,q,obstacles,sideEntry,skip,outer:false as const}
  })
  for(const group of sides.values()){
    group.sort((a,b)=>a.angle-b.angle)
    const r=boxes.get(group[0].node)!
    const space=horizontal(group[0].side)?r.h:r.w
    const step=Math.min(26*z,1.42*space/Math.max(1,group.length-1))
    group.forEach((p,i)=>p.pos=step*(i-(group.length-1)/2))
  }

  const busy:{u0:number,u1:number,y:number}[]=[]
  const draw=(pts:Point[])=>pts.map(([x,y],i)=>(i?'L':'M')+x+' '+y).join(' ')
  let padded:Map<Box,Box>|undefined
  return routes.map(route=>{
    if(!route)return ''
    const {a,b,across,dir,u,v,w,h,p,q}=route
    const at=(x:number,y:number):Point=>across?[x*dir,y]:[y,x*dir]
    const pad=clamp(5*z,3,8)
    if(route.outer==='wrap'){
      padded??=paddedCards(cards,z)
      const x0=u(a)-w(a),x1=u(b)+w(b),y0=v(a)+p.pos,y1=v(b)+q.pos
      const start=at(x0,y0),end=at(x1,y1)
      const l=x0-portRoom(start,across,-dir,padded,z),gap=portRoom(end,across,dir,padded,z)
      const r=x1+gap
      const low=Math.min(...cards.map(o=>v(o)-h(o)))-24*z
      const high=Math.max(...cards.map(o=>v(o)+h(o)))+24*z
      const lane=y0+y1<=low+high?low:high
      const head=detourLeg(at(l,y0),at(l,lane),!across,padded)
      const tail=detourLeg(at(r,y1),at(r,lane),!across,padded)
      return draw([start,...head,...tail.reverse(),at(x1+Math.min(pad,gap/2),y1)])
    }
    if(route.outer){
      const {side,gap}=route
      const x0=u(a)+p.pos*dir,x1=u(b)+q.pos*dir
      const y0=v(a)+side*h(a),y1=v(b)+side*h(b)
      const lane=side*(Math.max(side*y0,side*y1)+gap)
      const tip=y1+side*Math.min(pad,gap/2)
      const pts=[at(x0,y0),at(x0,lane),at(x1,lane),at(x1,tip)]
      if(!blocked(pts,cards,a,b))return draw(pts)
      // Staggered obstacles can leave separate clearances but no shared lane.
      const l=y0+side*gap,r=y1+side*gap
      return draw([pts[0],at(x0,l),at(route.start,l),at(route.start,r),at(x1,r),pts[3]])
    }
    const {start,end,obstacles,sideEntry,skip}=route
    const y0=v(a)+p.pos,y1=v(b)+q.pos
    const sign=Math.sign(v(a)-v(b))
    const sideX=u(b)+q.pos*dir
    let pts:Point[]
    let track:typeof busy[number]|undefined
    if(sideEntry){
      const y=v(b)+sign*(h(b)+pad)
      pts=[at(start,y0),at(sideX,y0),at(sideX,y)]
      // Fan-out can move the source port level with or past the arrow tip.
      if(sign*(y0-y)>0&&!blocked(pts,cards,a,b))return draw(pts)
      // Turn before the target column and approach the same port along its edge.
      const turn=end-24*z,near=y+sign*24*z
      pts=[at(start,y0),at(turn,y0),at(turn,near),at(sideX,near),at(sideX,y)]
    }else{
      // Leave room for the last turn even when a dragged card is closer than the arrow inset.
      const inset=obstacles.reduce((space,o)=>{
        const gap=end-u(o)-w(o)
        // A flush obstacle needs the same offset turn as one extending past the port.
        return gap>epsilon?Math.min(space,gap/2):space
      },Math.min(pad,(end-start)/2))
      const x1=end-inset,mid=(start+x1)/2
      // Neighbouring links share a clear gutter. Fan-in/fan-out use separate tracks.
      const swing=clamp((p.pos-q.pos)*.42,-18*z,18*z)
      const room=Math.max(0,(x1-start)/4)
      const bend=mid+Math.sign(y1-y0)*clamp(swing,-room,room)
      const clear=obstacles.every(o=>{
        const lo=u(o)-w(o)-10*z,hi=u(o)+w(o)+10*z
        if(hi<bend)return Math.abs(v(o)-y0)>h(o)+12*z
        if(lo>bend)return Math.abs(v(o)-y1)>h(o)+12*z
        return v(o)+h(o)+12*z<Math.min(y0,y1) || v(o)-h(o)-12*z>Math.max(y0,y1)
      })
      if(clear && !skip && y1===y0)pts=[at(start,y0),at(x1,y1)]
      else if(clear && !skip)pts=[at(start,y0),at(bend,y0),at(bend,y1),at(x1,y1)]
      else{
        // Search between ranks first. If every internal track is occupied, use an outer lane.
        const padY=24*z
        const choices=new Set([y0,y1,(y0+y1)/2,...obstacles.flatMap(o=>[v(o)-h(o)-padY,v(o)+h(o)+padY])])
        const used=busy.filter(l=>l.u0<x1&&l.u1>start)
        for(const l of used)choices.add(l.y-12*z).add(l.y+12*z)
        const enter=Math.min(38*z,(Math.min(x1,...obstacles.map(o=>u(o)-w(o)))-start)/2)
        const exit=Math.min(38*z,(x1-Math.max(start,...obstacles.map(o=>u(o)+w(o))))/2)
        // Keep both turns inside the available gap when a card straddles a port.
        const l=enter>=0?start+enter:Math.min(mid,start+8*z)
        const t=exit>=0?x1-exit:Math.max(mid,x1-8*z)
        // A card extending past a port can block the turn even when the lane is clear.
        const crosses=(o:Box,x:number,from:number,to:number)=>Math.abs(u(o)-x)<w(o)&&
          Math.min(from,to)<v(o)+h(o)&&Math.max(from,to)>v(o)-h(o)
        // Expanded graphs revisit many of the same lanes. Score each only once.
        let lane=y0,best=Infinity
        for(const y of choices){
          const length=Math.abs(y-y0)+Math.abs(y-y1)+.15*Math.abs(y-y0)
          if(length>=best||obstacles.some(o=>Math.abs(v(o)-y)<h(o)+18*z||
            enter<0&&crosses(o,l,y0,y)||exit<0&&crosses(o,t,y,y1)))continue
          const score=length+(used.some(l=>Math.abs(l.y-y)<10*z)?10000*z:0)
          if(score<best){best=score;lane=y}
        }
        track={u0:start,u1:x1,y:lane}
        pts=[at(start,y0),at(l,y0),at(l,lane),at(t,lane),at(t,y1),at(x1,y1)]
      }
    }
    // Port offsets and side entries can put segments outside the rank gap.
    if(blocked(pts,cards,a,b)){
      padded??=paddedCards(cards,z)
      const from=at(start+portRoom(pts[0],across,dir,padded,z),y0)
      const edge=sideEntry?at(sideX,v(b)+sign*h(b)):at(end,y1)
      const room=portRoom(edge,sideEntry?!across:across,sideEntry?sign:-dir,padded,z)
      const to=sideEntry?at(sideX,v(b)+sign*(h(b)+room)):at(end-room,y1)
      const inset=Math.min(pad,room/2)
      const tip=sideEntry?at(sideX,v(b)+sign*(h(b)+inset)):at(end-inset,y1)
      const head=detourLeg(from,to,across,padded)
      const tail=detourLeg(to,from,!across,padded)
      pts=[pts[0],...head,...tail.reverse().slice(1),tip]
    }else if(track)busy.push(track)
    return draw(pts)
  })
}

