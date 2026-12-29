import http from './http'

export interface AttractionStat {id:number;name:string;city:string;favorites:number;recent_visitors:number}
export interface StatsSnapshot {items:AttractionStat[];synced_at:string}
export class StatsAccessRevoked extends Error {}

/** Authenticated SSE: credentials stay in the header, never in a URL. */
export async function watchAttractionStats(signal:AbortSignal,onSnapshot:(snapshot:StatsSnapshot)=>void,onHeartbeat:()=>void){
  const token=sessionStorage.getItem('tripkit.token')
  if(!token)throw new StatsAccessRevoked('请先登录')
  const response=await fetch((http.defaults.baseURL||'')+'/api/admin/attraction-stats/events',{
    signal,cache:'no-store',headers:{Authorization:'Bearer '+token,Accept:'text/event-stream'},
  })
  if(response.status===401||response.status===403)throw new StatsAccessRevoked('登录或权限已变更，请刷新页面')
  if(!response.ok||!response.body)throw new Error('实时连接中断')
  const reader=response.body.getReader(),decoder=new TextDecoder()
  let pending=''
  try{
    while(!signal.aborted){
      const {value,done}=await reader.read()
      if(done)break
      pending=(pending+decoder.decode(value,{stream:true})).replace(/\r\n/g,'\n')
      let end:number
      while((end=pending.indexOf('\n\n'))>=0){
        const event=pending.slice(0,end);pending=pending.slice(end+2)
        const lines=event.split('\n'),kind=lines.find(line=>line.startsWith('event:'))?.slice(6).trim()
        if(kind==='revoked')throw new StatsAccessRevoked('登录或授权地区已变更，请刷新页面')
        if(kind==='stats'){
          const snapshot=JSON.parse(lines.filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trimStart()).join('\n')) as StatsSnapshot
          if(!Array.isArray(snapshot.items))throw new Error('统计数据格式错误')
          onSnapshot(snapshot)
        }
        onHeartbeat()
      }
    }
  }finally{await reader.cancel().catch(()=>{});reader.releaseLock()}
}
