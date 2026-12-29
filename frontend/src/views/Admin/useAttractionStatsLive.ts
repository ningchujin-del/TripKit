import {ref,onMounted,onBeforeUnmount} from 'vue'
import {StatsAccessRevoked,watchAttractionStats,type StatsSnapshot} from '@/api/attractionStats'

export function useAttractionStatsLive(callbacks:{onSnapshot:(snapshot:StatsSnapshot)=>void;onFallback:()=>void;onRevoked:(message:string)=>void}){
  const state=ref('connecting'),updatedAt=ref('')
  let request:AbortController|undefined,retry:ReturnType<typeof setTimeout>|undefined
  let timer:ReturnType<typeof setInterval>|undefined,disposed=false,revoked=false,lastMessage=0
  function stop(){request?.abort();request=undefined;clearTimeout(retry);retry=undefined}
  function connect(){
    if(disposed||revoked||document.visibilityState!=='visible'||request)return
    const controller=new AbortController();request=controller;state.value='connecting';lastMessage=Date.now()
    void watchAttractionStats(controller.signal,snapshot=>{
      if(disposed||controller.signal.aborted||request!==controller)return
      state.value='live';updatedAt.value=snapshot.synced_at;callbacks.onSnapshot(snapshot)
    },()=>{if(request===controller){lastMessage=Date.now();state.value='live'}}).catch(error=>{
      if(controller.signal.aborted||disposed)return
      if(error instanceof StatsAccessRevoked){revoked=true;state.value='revoked';callbacks.onRevoked(error.message)}
    }).finally(()=>{
      if(request!==controller)return
      request=undefined
      if(disposed||revoked||document.visibilityState!=='visible')return
      state.value='retrying'
      retry=setTimeout(connect,2000)
    })
  }
  function visibility(){
    if(document.visibilityState!=='visible'){stop();state.value='paused';return}
    if(!disposed&&!revoked){callbacks.onFallback();connect()}
  }
  function focus(){if(document.visibilityState==='visible'&&!revoked){callbacks.onFallback();connect()}}
  onMounted(()=>{
    connect()
    timer=setInterval(()=>{
      if(disposed||revoked||document.visibilityState!=='visible')return
      if(request&&Date.now()-lastMessage>35000){stop();state.value='retrying';connect()}
      if(state.value!=='live')callbacks.onFallback()
    },5000)
    window.addEventListener('focus',focus)
    document.addEventListener('visibilitychange',visibility)
  })
  onBeforeUnmount(()=>{
    disposed=true;stop();clearInterval(timer)
    window.removeEventListener('focus',focus)
    document.removeEventListener('visibilitychange',visibility)
  })
  return {state,updatedAt}
}
