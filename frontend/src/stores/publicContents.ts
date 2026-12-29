import {onBeforeUnmount,onMounted,readonly,ref} from 'vue'
import http from '@/api/http'

export interface PublicContent {id:number;region:string;kind:string;title:string;body:string;updated_at:string}
const contents=ref<PublicContent[]>([]),connected=ref(false),loaded=ref(false)
let consumers=0,source:EventSource|undefined,poll:ReturnType<typeof setInterval>|undefined,request:AbortController|undefined,version=0

async function refresh(){
 request?.abort();const controller=new AbortController(),current=++version;request=controller
 try{const {data}=await http.get<PublicContent[]>('/api/public/local-contents',{signal:controller.signal});if(current===version){contents.value=data;loaded.value=true}}catch{/* Keep the last received snapshot while reconnecting. */}
}
function start(){
 void refresh()
 if(typeof EventSource!=='undefined'){
  source=new EventSource((http.defaults.baseURL||'').replace(/\/$/,'')+'/api/public/local-contents/events')
  source.addEventListener('local-contents',event=>{
   try{const rows=JSON.parse((event as MessageEvent).data);if(!Array.isArray(rows))return
    ++version;request?.abort();contents.value=rows;loaded.value=true;connected.value=true
   }catch{/* An incomplete frame is replaced by the next complete snapshot. */}
  })
  source.onopen=()=>{connected.value=true}
  source.onerror=()=>{connected.value=false} // EventSource reconnects automatically.
 }
 poll=setInterval(()=>{if(!connected.value)void refresh()},5000)
 window.addEventListener('online',refreshAfterSleep)
 document.addEventListener('visibilitychange',refreshAfterSleep)
}
function refreshAfterSleep(){if(document.visibilityState==='visible')void refresh()}
function stop(){
 source?.close();source=undefined;connected.value=false
 if(poll)clearInterval(poll);poll=undefined
 ++version;request?.abort()
 window.removeEventListener('online',refreshAfterSleep);document.removeEventListener('visibilitychange',refreshAfterSleep)
}
/** One connection per tab; every public content section receives the same snapshot. */
export function usePublicContents(){
 onMounted(()=>{if(++consumers===1)start()})
 onBeforeUnmount(()=>{if(--consumers===0)stop()})
 return {contents:readonly(contents),loaded:readonly(loaded)}
}
