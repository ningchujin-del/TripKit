import type { AMapData, AMapPoint } from '@/api/amap'
import type { Stop } from './planner'

// Saved real POIs can render immediately while MCP refreshes route details.
// The decorative x/y positions in demo plans must never become coordinates.
export function restoreMapData(stops:Stop[],destination:string):AMapData|undefined {
  const points:AMapPoint[]=stops.flatMap(stop=>{
    const p=stop.location
    if(!['amap_mcp','database'].includes(stop.locationSource||'')||!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)||Math.abs(p[0])>180||Math.abs(p[1])>85)return []
    return [{id:stop.id,name:stop.name,requested_name:stop.name,address:stop.address,city:destination,poi_id:stop.poiId||'',location:[p[0],p[1]],source:stop.locationSource!}]
  })
  if(!points.length)return undefined
  return {status:'partial',notice:'显示上次获取的高德地点，正在更新路线',points,routes:[],unresolved:stops.filter(s=>!points.some(p=>p.id===s.id)).map(s=>s.id),fetched_at:''}
}

export function selectMapData(data:AMapData|undefined,stops:Stop[]):AMapData|undefined {
  if(!data)return undefined
  const ids=new Set(stops.map(s=>s.id)),pairs=new Set(stops.slice(1).map((s,i)=>`${stops[i].id}\0${s.id}`))
  const points=data.points.filter(p=>ids.has(p.id)&&stops.some(s=>s.id===p.id&&s.name===p.requested_name))
  if(!points.length)return undefined
  return {...data,points,routes:data.routes.filter(r=>pairs.has(`${r.from}\0${r.to}`)),unresolved:stops.filter(s=>!points.some(p=>p.id===s.id)).map(s=>s.id)}
}
