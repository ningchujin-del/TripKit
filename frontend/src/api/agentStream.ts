import http from './http'

export interface RunEvent { id:number; event:string; data:any }
export class RunStreamError extends Error {
  constructor(message:string, readonly status:number) { super(message) }
}

export async function readRunEvents(runId:number,after:number,signal:AbortSignal,onEvent:(event:RunEvent)=>void) {
  const base=(http.defaults.baseURL||'').replace(/\/$/,'')
  const response=await fetch(`${base}/api/agent-runs/${runId}/events?after=${after}`,{
    headers:{Authorization:`Bearer ${sessionStorage.getItem('tripkit.token')||''}`},signal})
  if(!response.ok){
    let detail='进度连接失败'
    try{const body=await response.json();if(typeof body.detail==='string')detail=body.detail}catch{}
    throw new RunStreamError(detail,response.status)
  }
  if(!response.body)throw new Error('当前浏览器无法读取进度流')
  const reader=response.body.getReader(),decoder=new TextDecoder()
  let buffer=''
  function consume(block:string){
    let event='message',id=0;const data:string[]=[]
    for(const line of block.split('\n')){
      if(line.startsWith('event:'))event=line.slice(6).trim()
      else if(line.startsWith('id:'))id=Number(line.slice(3).trim())
      else if(line.startsWith('data:'))data.push(line.slice(5).trimStart())
    }
    if(id && (!Number.isSafeInteger(id)||id<0))throw new Error('无效的进度事件编号')
    if(data.length)onEvent({id,event,data:JSON.parse(data.join('\n'))})
  }
  try{
    while(true){
      const {value,done}=await reader.read();buffer+=decoder.decode(value,{stream:!done});buffer=buffer.replace(/\r\n/g,'\n')
      let boundary:number
      while((boundary=buffer.indexOf('\n\n'))>=0){
        if(boundary>2_000_000)throw new Error('进度消息过大，连接已关闭')
        consume(buffer.slice(0,boundary));buffer=buffer.slice(boundary+2)
      }
      if(buffer.length>2_000_000)throw new Error('进度消息过大，连接已关闭')
      if(done)break
    }
  }finally{await reader.cancel().catch(()=>{});reader.releaseLock()}
}
