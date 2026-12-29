import {readFileSync} from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
import assert from 'node:assert/strict'
const code=readFileSync(new URL('../frontend/src/topology.ts',import.meta.url),'utf8')
const {levels,arrange,restoreLayout,paths}=await import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(code)).toString('base64'))
const make=rows=>rows.map(([id,...needs])=>({id,needs}))
const quote=make([['north'],['west'],['verify','north','west'],['last','west','north','verify']])
const bundles=[
  quote,
  make([['z'],['y'],['x'],['m','x'],['n','y'],['o','z'],['out','o','m','n']]),
  make([['s'],['a','s'],['b','s'],['c','a','b'],['d','c'],['e','c'],['f','e','d']]),
  make([['a'],['b','a'],['c','a','b'],['d','a','b','c']]),
  make([['a'],['b'],['c'],['d'],['merge','a','b','c','d']]),
  make([['s'],['a','s'],['b','s'],['c','s'],['d','s'],['e','s'],['f','s']]),
  make([['solo']]),
  Array.from({length:24},(_,i)=>({id:'p'+i,needs:i?[('p'+Math.floor((i-1)/3))]:[]})),
  Array.from({length:24},(_,i)=>({id:'q'+i,needs:i?['q'+(i-1)]:[]})),
]
function points(d){
  const nums=d.match(/[-+]?\d*\.?\d+(?:e[+-]?\d+)?/gi).map(Number)
  const result=[]
  let i=0
  for(const c of d.match(/[MLQ]/g)){
    const x=nums[i++],y=nums[i++]
    if(c==='M'){result.push([x,y]);continue}
    const [a,b]=result.at(-1)
    const ex=c==='L'?x:nums[i++],ey=c==='L'?y:nums[i++]
    if(c==='L')assert.ok(Math.abs(a-x)<.001||Math.abs(b-y)<.001,'axis alignment')
    const steps=Math.max(10,Math.ceil(Math.hypot(a-ex,b-ey)/4))
    for(let j=1;j<=steps;j++){
      const t=j/steps,s=1-t
      result.push(c==='L'?[a*s+x*t,b*s+y*t]:[a*s*s+2*s*t*x+t*t*ex,b*s*s+2*s*t*y+t*t*ey])
    }
  }
  assert.equal(i,nums.length)
  return result
}
let count=0,total=0
function verify(ns,vert,zoom,reverse,priced){
  const original=JSON.stringify(ns),loc=arrange(ns,vert,priced)
  const boxes=new Map(ns.map(n=>{
    const {x,y}=loc.get(n.id),height=priced(n.id)?147:128
    return [n.id,{x:((reverse&&!vert?-x:x)-106)*zoom+43,y:(reverse&&vert?-y-height:y)*zoom-29,width:212*zoom,height:height*zoom}]
  }))
  const links=ns.flatMap(n=>n.needs.map(from=>({from,to:n.id})))
  const lines=paths(boxes,links,vert)
  assert.equal(lines.length,links.length)
  assert.equal(JSON.stringify(ns),original)
  for(const [i,r] of boxes)for(const [j,s] of boxes){
    if(i!==j)assert.ok(Math.abs(r.x-s.x)>=r.width+36*zoom||Math.max(r.y-s.y-s.height,s.y-r.y-r.height)>=35*zoom)
  }
  const tips=new Set()
  for(const [i,line] of lines.entries()){
    assert.ok(line.length&&!/NaN|Infinity/.test(line))
    const pts=points(line)
    const tip=pts.at(-1).map(x=>x.toFixed(3)).join(',')
    assert.ok(!tips.has(tip),'distinct arrowheads');tips.add(tip)
    for(const [k,b] of boxes){
      if(k===links[i].from||k===links[i].to)continue
      assert.ok(pts.every(([x,y])=>x<=b.x||x>=b.x+b.width||y<=b.y||y>=b.y+b.height),JSON.stringify([links[i],k,line]))
    }
  }
  if(ns===quote){
    assert.equal(links.length,5)
    const [l,r]=lines.slice(-3,-1).map(x=>points(x).at(-1))
    const box=boxes.get('last')
    const axis=vert?0:1
    assert.ok(Math.abs(l[axis]-r[axis])>=(vert?box.width:box.height))
    const gap=(vert?boxes.get('verify').y-boxes.get('north').y-boxes.get('north').height:boxes.get('verify').x-boxes.get('north').x-boxes.get('north').width)/zoom
    assert.ok(Math.abs(gap)>95)
  }
  count++;total+=links.length
}
for(const b of bundles)for(const v of [true,false])for(const z of [.55,1,1.5])for(const m of [false,true])
  for(const cost of [()=>false,()=>true,k=>k.length%2===0])verify(b,v,z,m,cost)
function checkSegments(line,obstacles){
  const pts=line.slice(1).split(' L').map(p=>p.split(' ').map(Number))
  assert.ok(line.startsWith('M')&&pts.length>=2&&pts.every(p=>p.length===2&&p.every(Number.isFinite)),line)
  for(let i=1;i<pts.length;i++){
    const [a,b]=pts[i-1],[x,y]=pts[i]
    assert.ok(a===x||b===y,line)
    // Test whole segments against the open rectangle, including between samples.
    for(const obstacle of obstacles)
      assert.ok(Math.max(a,x)<=obstacle.x||Math.min(a,x)>=obstacle.x+obstacle.width||
        Math.max(b,y)<=obstacle.y||Math.min(b,y)>=obstacle.y+obstacle.height,JSON.stringify({line,obstacle}))
  }
  return pts
}
// A dragged card can extend past the target port, or span both port positions.
for(const vert of [false,true])for(const dir of [1,-1])for(const z of [.55,1,1.5]){
  const box=(u,v)=>({x:((vert?v:dir*u)-106)*z,y:((vert?dir*u:v)-73.5)*z,width:212*z,height:147*z})
  const end=vert?280:400,side=vert?500:400
  for(const offset of [vert?180:250,end/2,end-(vert?147:212)-2]){
    const obstacle=box(offset,side/2)
    const boxes=new Map([['T1',box(0,0)],['T2',box(end,side)],['T3',obstacle]])
    const [line]=paths(boxes,[{from:'T1',to:'T2'}],vert)
    checkSegments(line,[obstacle])
  }
}
// Keep the arrow pointing forward when fan-out offsets exceed a narrow gap.
{
  const box=(x,y)=>({x,y,width:212,height:147})
  const boxes=new Map([['T1',box(0,0)],['T2',box(216,50)],['T3',box(250,250)]])
  const [line]=paths(boxes,[{from:'T1',to:'T2'},{from:'T1',to:'T3'}],false)
  const xs=line.slice(1).split(' L').map(p=>Number(p.split(' ')[0]))
  assert.ok(xs.every((x,i)=>x>=212&&x<=216&&(!i||x>=xs[i-1])),line)
  assert.ok(xs.at(-1)>xs.at(-2),line)
}
// No gap between faces: leave and return on the outside, including when
// another card blocks the nearer lane. Check the endpoint cards as well.
for(const vert of [false,true])for(const dir of [1,-1])for(const z of [.5,1,1.5]){
  const axis=vert?1:0,cross=1-axis,length=vert?147:212,span=vert?212:147
  const box=(u,v)=>{
    const along=dir>0?u:-u-length
    return {x:(vert?v:along)*z,y:(vert?along:v)*z,width:212*z,height:147*z}
  }
  const a=box(0,0)
  for(const offset of [0,50,-50])for(const obstacles of [
    [],[box(0,-span-8)],[box(length,offset+span+8)],
    [box(0,span+8),box(length,offset-span-8)],
  ]){
    const b=box(length,offset)
    const boxes=new Map([['A',a],['B',b]])
    obstacles.forEach((r,i)=>boxes.set('C'+i,r))
    const [line]=paths(boxes,[{from:'A',to:'B'}],vert)
    const pts=checkSegments(line,[...boxes.values()])
    const first=pts[0],turn=pts.at(-2),tip=pts.at(-1)
    assert.equal(first[axis]*dir,length*z/2,line)
    assert.equal(tip[axis]*dir,1.5*length*z,line)
    const side=first[cross]===0?-1:1
    assert.equal(first[cross],side<0?0:span*z,line)
    assert.ok((pts[1][cross]-first[cross])*side>0,line)
    assert.equal(turn[axis],tip[axis],line)
    assert.ok((turn[cross]-tip[cross])*side>0,line)
    const inset=(tip[cross]-(offset+(side<0?0:span))*z)*side
    assert.ok(inset>=0&&inset<=8,line)
  }
  // Both cross faces of B are flush with neighbours. Its far end is the only entry.
  {
    const b=box(length,0),c=box(length,-span),d=box(length,span)
    const boxes=new Map([['A',a],['B',b],['C',c],['D',d]])
    const [line]=paths(boxes,[{from:'A',to:'B'}],vert)
    const pts=checkSegments(line,[a,b,c,d])
    const turn=pts.at(-2),tip=pts.at(-1)
    assert.ok(pts.some(p=>p[cross]<-span*z||p[cross]>2*span*z),line)
    assert.equal(turn[cross],tip[cross],line)
    assert.ok(tip[cross]>0&&tip[cross]<span*z,line)
    assert.ok(turn[axis]*dir>tip[axis]*dir,line)
    assert.ok(tip[axis]*dir>2*length*z&&tip[axis]*dir<=2*length*z+8,line)
  }
  // C touches B on a different face, while D blocks the other turn.
  {
    const end=2*length+76
    const b=box(end,span),c=box(length+88,0),d=box(50,span+3)
    const boxes=new Map([['A',a],['B',b],['C',c],['D',d]])
    const [line]=paths(boxes,[{from:'A',to:'B'}],vert)
    const pts=checkSegments(line,[a,b,c,d])
    const turn=pts.at(-2),tip=pts.at(-1)
    assert.equal(turn[cross],tip[cross],line)
    assert.equal(tip[cross],1.5*span*z,line)
    assert.ok(turn[axis]*dir<tip[axis]*dir,line)
    assert.ok(tip[axis]*dir<end*z&&tip[axis]*dir>=end*z-8,line)
  }
  // C ends exactly at B's incoming edge but is clear of its port.
  const end=2*length+76,offset=span+53
  const b=box(end,offset),c=box(end-length,0)
  const boxes=new Map([['A',a],['B',b],['C',c]])
  const [line]=paths(boxes,[{from:'A',to:'B'}],vert)
  const pts=checkSegments(line,[a,b,c])
  const turn=pts.at(-2),tip=pts.at(-1)
  assert.deepEqual(pts[0],vert?[span*z/2,dir*length*z]:[dir*length*z,span*z/2])
  assert.equal(tip[cross],(offset+span/2)*z,line)
  assert.equal(turn[cross],tip[cross],line)
  assert.ok((tip[axis]-turn[axis])*dir>0,line)
  assert.ok(end*z-tip[axis]*dir>=0&&end*z-tip[axis]*dir<=8,line)
}
// In a four-pixel gap the usual eight-pixel turn would run behind A or B.
for(const vert of [false,true])for(const dir of [1,-1])for(const z of [.5,1,1.5]){
  const length=vert?147:212,offset=vert?165:100,axis=vert?1:0
  const box=(u,v)=>{
    const along=dir>0?u:-u-length
    return {x:(vert?v:along)*z,y:(vert?along:v)*z,width:212*z,height:147*z}
  }
  const a=box(0,0),b=box(length+4,offset)
  for(const c of [box(length+2,-57),box(2,offset+57)]){
    const boxes=new Map([['A',a],['B',b],['C',c]])
    const [line]=paths(boxes,[{from:'A',to:'B'}],vert)
    const pts=checkSegments(line,[a,b,c])
    const along=pts.map(p=>p[axis]*dir)
    assert.equal(along[0],length*z,line)
    assert.ok(along.every((x,i)=>!i||x>=along[i-1]),line)
    assert.ok(along.at(-1)>along.at(-2)&&along.at(-1)<=(length+4)*z,line)
  }
}
// The outer fan-out port can pass B's edge, pass just the tip, or land on the tip.
for(const vert of [false,true])for(const dir of [1,-1])for(const side of [1,-1])for(const z of [1,.55,1.5]){
  const box=(u,v)=>({x:(vert?side*v:dir*u)*z,y:(vert?dir*u:side*v)*z,width:212*z,height:147*z})
  const axis=vert?0:1,spacing=vert?250:200
  const c=box(300,-spacing),d=box(300,-2*spacing)
  for(const gap of [24.5,28,31]){
    const b=box(600,(vert?106:73.5)+gap)
    const boxes=new Map([['A',box(0,0)],['B',b],['C',c],['D',d]])
    const [line]=paths(boxes,['B','C','D'].map(to=>({from:'A',to})),vert)
    const pts=checkSegments(line,[b,c,d])
    const turn=pts.at(-2),tip=pts.at(-1)
    assert.equal(turn[1-axis],tip[1-axis],line)
    assert.ok((tip[axis]-turn[axis])*side>0,line)
    const edge=vert?b.x+(side<0?b.width:0):b.y+(side<0?b.height:0)
    const inset=(edge-tip[axis])*side
    assert.ok(inset>=0&&inset<=8,line)
    assert.ok(Math.abs(tip[1-axis]-(vert?b.y+b.height/2:b.x+b.width/2))<.001,line)
  }
}
// B triggers side entry, but D sits beyond the gap in C's column.
// Also cover a blocked elbow and a gap smaller than the usual arrow inset.
for(const vert of [false,true])for(const dir of [1,-1])for(const z of [1,.55,1.5])for(const height of [147,128]){
  const box=(u,v)=>({x:((vert?v:dir*u)-106)*z,y:((vert?dir*u:v)-height/2)*z,width:212*z,height:height*z})
  const a=box(130,90),b=box(490,390),c=box(930,490)
  const links=[{from:'A',to:'C'}]
  const base=new Map([['A',a],['B',b],['C',c]])
  const [clear]=paths(base,links,vert)
  const original=checkSegments(clear,[b])
  assert.equal(original.length,3,'keep clear side entry')
  for(const offset of [215,490-(vert?212:height)-2,90]){
    const boxes=new Map(base).set('D',box(950,offset))
    // Block the earlier turn too, so the two legs must meet around D's corner.
    if(offset===90)boxes.set('E',box(780,260))
    const [line]=paths(boxes,links,vert)
    const pts=checkSegments(line,[...boxes.values()].filter(r=>r!==a&&r!==c))
    assert.deepEqual(pts[0],original[0])
    const tip=pts.at(-1)
    assert.equal(tip[vert?1:0],original.at(-1)[vert?1:0])
    const gap=(vert?c.x:c.y)-tip[vert?0:1]
    assert.ok(gap>=0&&gap<=8,line)
  }
}
// Both turns out of A are blocked. Falling back to the centre lane would cross B.
{
  const box=(x,y)=>({x:x-106,y:y-73.5,width:212,height:147})
  const obstacles=[box(118,-160),box(118,160),box(365,0)]
  const boxes=new Map([['A',box(0,0)],['C',box(700,0)],['U',obstacles[0]],['L',obstacles[1]],['B',obstacles[2]]])
  const [line]=paths(boxes,[{from:'A',to:'C'}],false)
  checkSegments(line,obstacles)
}
// A saved wide layout uses a narrow baseline while retaining intentional drag offsets.
const wide=arrange(quote,false,()=>false),narrow=arrange(quote,true,()=>false)
const saved=Object.fromEntries([...wide].map(([id,p])=>[id,[p.x,p.y]]))
saved.north[0]+=11;saved.north[1]-=7
const adapted=restoreLayout(quote,true,()=>false,saved)
assert.equal(adapted.sameDirection,false)
assert.deepEqual(adapted.positions.get('north'),{x:narrow.get('north').x-7,y:narrow.get('north').y+11})
const roundTrip=restoreLayout(quote,false,()=>false,Object.fromEntries([...adapted.positions].map(([id,p])=>[id,[p.x,p.y]])),true)
assert.deepEqual(roundTrip.positions.get('north'),{x:saved.north[0],y:saved.north[1]})
assert.equal(restoreLayout(quote,false,()=>false,saved,false).sameDirection,true)
assert.equal(levels(make([['a','b'],['b','a']])).size,0)
assert.deepEqual(paths(new Map(),[{from:'s',to:'t'}],false),[''])
console.log(count,'layouts,',total,'edges. Orientation, reverse direction, zoom, status, obstacle, immutable links and cycle checks passed.')
