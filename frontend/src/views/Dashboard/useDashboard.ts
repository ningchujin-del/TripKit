import { computed,onBeforeUnmount,onMounted,ref,watch } from 'vue'
import http from '@/api/http'
import { apiError, can } from '@/stores/access'
import { DEFAULT_HEAT_DAYS } from '@/data/regionHeatmap'
import type { DashboardStats } from './types'
export function useDashboard(source:'public'|'authorized'='authorized'){
  const province=ref(''),city=ref('')
  const data=ref<DashboardStats|null>(null),days=ref(DEFAULT_HEAT_DAYS),timezone=ref('Asia/Shanghai'),loading=ref(false),error=ref(''),auto=ref(true),now=ref(new Date()),lastFetch=ref(0),definitionsOpen=ref(false),nodeMode=ref<'real'|'demo'>('real'),fullscreen=ref(false)
  let request:AbortController|undefined,version=0,timer:ReturnType<typeof setInterval>|undefined
  const countdown=computed(()=>Math.max(0,30-Math.floor((now.value.getTime()-lastFetch.value)/1000)))
  const clock=computed(()=>new Intl.DateTimeFormat('zh-CN',{timeZone:timezone.value,hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}).format(now.value))
  async function load(){
    const current=++version;request?.abort();request=new AbortController();loading.value=true;lastFetch.value=Date.now();now.value=new Date()
    try{const response=await http.get<DashboardStats>(source==='authorized'&&can('stats.read')?'/api/dashboard/stats':'/api/public/dashboard',{params:{days:days.value,timezone:timezone.value,...(source==='authorized'?{province:province.value,city:city.value}:{})},signal:request.signal});if(current!==version)return;data.value=response.data;error.value='';lastFetch.value=Date.now();now.value=new Date()}
    catch(e:any){if(current===version&&e.code!=='ERR_CANCELED')error.value=apiError(e)}
    finally{if(current===version)loading.value=false}
  }
  function visibility(){if(!document.hidden&&auto.value&&!loading.value&&countdown.value===0)void load()}
  function fullChange(){fullscreen.value=!!document.fullscreenElement}
  async function toggleFullscreen(){try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}catch{error.value='当前环境不支持全屏，可使用浏览器的全屏功能。'}}
  watch([days,timezone,province,city],()=>void load())
  onMounted(()=>{void load();timer=setInterval(()=>{now.value=new Date();if(auto.value&&!document.hidden&&!loading.value&&Date.now()-lastFetch.value>=30000)void load()},1000);document.addEventListener('visibilitychange',visibility);document.addEventListener('fullscreenchange',fullChange)})
  onBeforeUnmount(()=>{++version;request?.abort();clearInterval(timer);document.removeEventListener('visibilitychange',visibility);document.removeEventListener('fullscreenchange',fullChange)})
  const number=(value:number|null|undefined,digits=0)=>value===null||value===undefined?'—':value.toLocaleString('zh-CN',{maximumFractionDigits:digits})
  const rate=(value:number|null|undefined)=>value===null||value===undefined?'—':number(value,1)+'%'
  const duration=(value:number|null|undefined)=>value===null||value===undefined?'—':value<1000?number(value,0)+' ms':value<60000?number(value/1000,2)+' s':number(value/60000,2)+' min'
  const colors=['#24d9c1','#528bf5','#a78aee','#e9b665','#ee869c']
  const donut=computed(()=>{
    const rows=data.value?.budget.cost_breakdown||[];let cursor=0
    if(!rows.some(r=>(r.share_pct||0)>0))return '#162c43'
    return 'conic-gradient('+rows.map((row,i)=>{const from=cursor;cursor+=row.share_pct||0;return `${colors[i]} ${from}% ${cursor}%`}).join(',')+')'
  })
  const stateName=(s:string)=>({succeeded:'成功',failed:'失败',pending:'待执行',running:'运行中',unknown:'未知'}[s]||'未知')
  function exportReport(){
    if(!data.value||!can('stats.read'))return
    const url=URL.createObjectURL(new Blob([JSON.stringify(data.value,null,2)],{type:'application/json'})),link=document.createElement('a')
    link.href=url;link.download=`tripkit-statistics-${data.value.meta.to}.json`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  return {province,city,data,days,timezone,loading,error,auto,clock,countdown,definitionsOpen,nodeMode,fullscreen,load,toggleFullscreen,number,rate,duration,colors,donut,stateName,exportReport}
}
