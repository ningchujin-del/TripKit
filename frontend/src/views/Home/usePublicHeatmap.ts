import {ref,shallowRef,watch,onMounted,onBeforeUnmount,type Ref} from 'vue'
import {getPublicHeatmap} from '@/api/heatmap'
import type {RegionHeatData} from '@/data/regionHeatmap'
import {apiError} from '@/stores/access'

export function usePublicHeatmap(days:Ref<number>){
  const data=shallowRef<RegionHeatData>(),loading=ref(false),error=ref('')
  const grain=ref<'province'|'city'>('city')
  let request:AbortController|undefined,version=0,disposed=false
  let debounce:ReturnType<typeof setTimeout>|undefined,timer:ReturnType<typeof setInterval>|undefined
  async function load(){
    request?.abort();const current=++version,controller=new AbortController();request=controller;loading.value=true
    try{const result=await getPublicHeatmap({days:days.value,dimension:grain.value},controller.signal)
      if(current===version&&!disposed){data.value=result;error.value=''}}
    catch(e){if(!controller.signal.aborted&&current===version&&!disposed)error.value=apiError(e)}
    finally{if(current===version&&!disposed)loading.value=false}
  }
  function refresh(){clearTimeout(debounce);void load()}
  watch([days,grain],()=>{request?.abort();++version;loading.value=false;clearTimeout(debounce);debounce=setTimeout(load,200)})
  onMounted(()=>{refresh();timer=setInterval(load,300000)})
  onBeforeUnmount(()=>{disposed=true;++version;request?.abort();clearTimeout(debounce);clearInterval(timer)})
  return {data,loading,error,grain,refresh}
}
