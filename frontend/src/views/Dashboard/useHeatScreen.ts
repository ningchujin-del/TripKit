import {ref,shallowRef,onMounted,onBeforeUnmount,watch} from 'vue'
import {getHeatmap,getOverview,watchActivity,type HeatFilters,type Overview,type Activity} from '@/api/heatmap'
import {DEFAULT_HEAT_DAYS,type RegionHeatData} from '@/data/regionHeatmap'
import {apiError} from '@/stores/access'
export function useHeatScreen(){
  const filters=ref<HeatFilters>({dimension:'city',timeRange:`${DEFAULT_HEAT_DAYS}d`,category:'',region:'',minHeat:0,maxHeat:1e12,zoom:6}),data=shallowRef<RegionHeatData>(),overview=shallowRef<Overview>()
  const loading=ref(false),error=ref(''),activity=shallowRef<Activity[]>([]),live=ref(false)
  let heatRequest:AbortController|undefined,summaryRequest:AbortController|undefined,streamRequest:AbortController|undefined
  let revision=0,summaryRevision=0,timer:ReturnType<typeof setTimeout>|undefined,reconnect:ReturnType<typeof setTimeout>|undefined,heatTimer:ReturnType<typeof setInterval>,statsTimer:ReturnType<typeof setInterval>,disposed=false
  function valid(){return filters.value.minHeat<=filters.value.maxHeat&&(filters.value.timeRange!=='custom'||!!filters.value.startDate&&!!filters.value.endDate)}
  async function loadHeat(){if(!valid()){error.value='请填写有效的筛选范围';return}heatRequest?.abort();const request=new AbortController();heatRequest=request;const version=++revision;loading.value=true
    try{const result=await getHeatmap({...filters.value},request.signal);if(version===revision&&!disposed){data.value=result;error.value=''}}catch(e:any){if(!request.signal.aborted&&version===revision)error.value=apiError(e)}finally{if(version===revision)loading.value=false}}
  async function loadSummary(){if(!valid())return;summaryRequest?.abort();const request=new AbortController();summaryRequest=request;const version=++summaryRevision
    try{const result=await getOverview({...filters.value},request.signal);if(version===summaryRevision&&!disposed){overview.value=result;if(!live.value)activity.value=result.activity}}catch(e:any){if(!request.signal.aborted&&version===summaryRevision)error.value=apiError(e)}}
  async function stream(){streamRequest?.abort();clearTimeout(reconnect);if(disposed||!valid())return;const request=new AbortController();streamRequest=request
    try{await watchActivity({...filters.value},request.signal,rows=>{if(request.signal.aborted||disposed)return;live.value=true;activity.value=[...new Map([...rows,...activity.value].sort((a,b)=>b.id-a.id).map(r=>[r.id,r])).values()].slice(0,20)})}
    catch{/* Overview polling remains available if streaming is disconnected. */}
    finally{if(!request.signal.aborted&&!disposed){live.value=false;reconnect=setTimeout(stream,5000)}}}
  function refresh(){void loadHeat();void loadSummary()}
  watch(filters,(_value,old)=>{clearTimeout(timer);heatRequest?.abort();summaryRequest?.abort();++revision;++summaryRevision;loading.value=false
    if(old.timeRange!==filters.value.timeRange||old.category!==filters.value.category||old.region!==filters.value.region){activity.value=[];streamRequest?.abort();timer=setTimeout(()=>{refresh();void stream()},250)}
    else timer=setTimeout(refresh,250)
  })
  onMounted(()=>{refresh();void stream();heatTimer=setInterval(loadHeat,300000);statsTimer=setInterval(loadSummary,30000)})
  onBeforeUnmount(()=>{disposed=true;clearTimeout(timer);clearTimeout(reconnect);clearInterval(heatTimer);clearInterval(statsTimer);heatRequest?.abort();summaryRequest?.abort();streamRequest?.abort()})
  return {filters,data,overview,activity,live,loading,error,refresh}
}
