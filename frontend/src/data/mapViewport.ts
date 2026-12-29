import type { AMapPoint, AMapRoute } from '@/api/amap'

export interface ViewBounds { west:number; south:number; east:number; north:number }
export interface VisiblePoint extends AMapPoint { style:number; order:number }
export const inBounds=(p:AMapPoint,b:ViewBounds)=>p.location[1]>=b.south&&p.location[1]<=b.north&&
  (b.west<=b.east?p.location[0]>=b.west&&p.location[0]<=b.east:p.location[0]>=b.west||p.location[0]<=b.east)

/** A fixed grid avoids rescanning the full catalogue for every settled viewport. */
export class PointIndex {
  private cells=new Map<string,AMapPoint[]>()
  constructor(points:AMapPoint[]) {
    for(const p of points){
      if(!p.location.every(Number.isFinite)||Math.abs(p.location[0])>180||Math.abs(p.location[1])>85)continue
      const key=this.key(p.location[0],p.location[1]),bucket=this.cells.get(key)||[]
      bucket.push(p);this.cells.set(key,bucket)
    }
  }
  private key(lng:number,lat:number){return `${Math.floor(lng*4)}:${Math.floor(lat*4)}`}
  query(b:ViewBounds):AMapPoint[] {
    const ranges=b.west<=b.east?[[b.west,b.east]]:[[b.west,180],[-180,b.east]]
    // Wide world views are cheaper as a single pass over occupied cells.
    const count=ranges.reduce((n,[w,e])=>n+(Math.floor(e*4)-Math.floor(w*4)+1)*(Math.floor(b.north*4)-Math.floor(b.south*4)+1),0)
    if(count>this.cells.size*2)return [...this.cells.values()].flat().filter(p=>inBounds(p,b))
    const result:AMapPoint[]=[]
    for(const [west,east] of ranges)for(let x=Math.floor(west*4);x<=Math.floor(east*4);x++)
      for(let y=Math.floor(b.south*4);y<=Math.floor(b.north*4);y++)
        for(const p of this.cells.get(`${x}:${y}`)||[])if(inBounds(p,b))result.push(p)
    return result
  }
}

/** Low zoom keeps one point per geographic screen cell plus the selected point. */
export function visiblePoints(index:PointIndex,bounds:ViewBounds,zoom:number,ids:string[],selected:string):VisiblePoint[] {
  const order=new Map(ids.map((id,i)=>[id,i+1])),used=new Set<string>()
  const cell=360/(256*2**zoom)*52
  const rows=index.query(bounds)
  // Full-detail zooms do not need a density priority sort at all.
  if(zoom<14)rows.sort((a,b)=>Number(b.id===selected)-Number(a.id===selected)||
    Number(order.has(b.id))-Number(order.has(a.id))||a.id.localeCompare(b.id))
  return rows.filter(p=>{
    if(zoom>=14||p.id===selected)return true
    const key=`${Math.floor(p.location[0]/cell)}:${Math.floor(p.location[1]/cell)}`
    if(used.has(key))return false
    used.add(key);return true
  }).map(p=>({...p,style:p.id===selected?2:order.has(p.id)?1:0,order:order.get(p.id)||0}))
}

export function pointDiff(previous:Map<string,VisiblePoint>,next:VisiblePoint[]) {
  const nextMap=new Map(next.map(p=>[p.id,p])),added:VisiblePoint[]=[],removed:string[]=[],updated:VisiblePoint[]=[]
  for(const [id,p] of previous)if(!nextMap.has(id))removed.push(id)
  for(const p of next){
    const old=previous.get(p.id)
    if(!old)added.push(p)
    else if(p.style!==old.style||p.order!==old.order||p.name!==old.name||p.address!==old.address||p.location[0]!==old.location[0]||p.location[1]!==old.location[1])updated.push(p)
    else nextMap.set(p.id,old) // Preserve data object identity for unchanged points.
  }
  return {next:nextMap,added,removed,updated,changed:!!(added.length||removed.length||updated.length)}
}

export function itineraryLines(points:AMapPoint[],routes:AMapRoute[],ids:string[]) {
  const byId=new Map(points.map(p=>[p.id,p])),byRoute=new Map(routes.map(r=>[`${r.from}\0${r.to}`,r]))
  return ids.slice(1).flatMap((id,i)=>{
    const a=byId.get(ids[i]),b=byId.get(id)
    if(!a||!b)return []
    const route=byRoute.get(`${a.id}\0${b.id}`)
    if(!route||route.source!=='amap_mcp')return []
    // A pair of POIs is not a road. Never substitute endpoint-to-endpoint
    // lines when the provider omitted navigation geometry.
    return (route.paths||[]).filter(path=>path.length>=2&&path.every(point=>
      point.length===2&&point.every(Number.isFinite))).map((path,j)=>({key:`${a.id}\0${b.id}\0${j}`,path,dashed:false}))
  })
}
