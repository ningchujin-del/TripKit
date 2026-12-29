import http from './http'
import type {RegionHeatData} from '@/data/regionHeatmap'
export type Dimension='province'|'city'|'scenic'|'grid'
export interface HeatFilters {dimension:Dimension;timeRange:string;category:string;region:string;minHeat:number;maxHeat:number;zoom:number;startDate?:string;endDate?:string}
export interface HeatPoint {id:number;name:string;lng:number;lat:number;count:number;spotCount:number;level?:string;city?:string;category?:string;west?:number;south?:number;east?:number;north?:number}
export interface HeatData {points:HeatPoint[];max:number;total:number;dimension:Dimension;requestedDimension:Dimension;totalSpots:number;unmappedSpots:number;gridSize:number|null;updateTime:string}
export interface Activity {id:number;name:string;action:string;time:string}
export interface Overview {stats:{key:string;label:string;value:number;change:number|null}[];ranks:{id:number;name:string;lng:number|null;lat:number|null;score:number;city:string}[];categories:{name:string;value:number}[];origins:{name:string;value:number}[];trends:{date:string;events:number;score:number}[];activity:Activity[];regions:{city:string;province:string}[];scope:string|null;updateTime:string}
export async function getHeatmap(params:HeatFilters,signal:AbortSignal) {return (await http.get<{data:RegionHeatData}>('/api/admin/heatmap/regions',{params,signal,timeout:20000})).data.data}
export async function getPublicHeatmap(params:{days:number;dimension:'province'|'city'},signal:AbortSignal) {return (await http.get<{data:RegionHeatData}>('/api/public/heatmap/regions',{params,signal,timeout:20000})).data.data}
export async function getRegionDetails(params:HeatFilters,signal:AbortSignal) {return (await http.get('/api/admin/heatmap/region-details',{params,signal})).data.data as {items:any[];total:number}}
export async function getOverview(params:HeatFilters,signal:AbortSignal) {return (await http.get<{data:Overview}>('/api/admin/heatmap/overview',{params,signal,timeout:20000})).data.data}
export async function getDetails(params:HeatFilters & {lng:number;lat:number;radius:number;aggregate?:boolean;west?:number;south?:number;east?:number;north?:number},signal:AbortSignal) {return (await http.get('/api/admin/heatmap/details',{params,signal})).data.data as {items:any[];total:number}}

/** Fetch streaming supports Authorization; native EventSource would expose a URL token. */
export async function watchActivity(params:HeatFilters,signal:AbortSignal,onRows:(rows:Activity[])=>void) {
  const query=new URLSearchParams(Object.entries(params).filter(([,v])=>v!==undefined).map(([k,v])=>[k,String(v)]))
  const response=await fetch((http.defaults.baseURL||'')+'/api/admin/heatmap/activity-stream?'+query,{signal,headers:{Authorization:'Bearer '+sessionStorage.getItem('tripkit.token')}})
  if(!response.ok||!response.body) throw new Error('动态连接中断')
  onRows([])
  const reader=response.body.getReader(),decoder=new TextDecoder()
  let pending=''
  try {while(!signal.aborted){const {value,done}=await reader.read();if(done)break;pending+=decoder.decode(value,{stream:true});let end:number
    while((end=pending.indexOf('\n\n'))>=0){const event=pending.slice(0,end);pending=pending.slice(end+2);if(event.startsWith('event: revoked'))throw new Error('权限已变更');const data=event.split('\n').find(line=>line.startsWith('data: '));if(data)onRows(JSON.parse(data.slice(6)))}}
  } finally {await reader.cancel().catch(()=>{});reader.releaseLock()}
}
