<script setup lang="ts">
import {createUUID} from '@/utils/uuid'
import { computed,onBeforeUnmount,onMounted,ref } from 'vue'
import http from '@/api/http'
import {apiError} from '@/stores/access'
import AppIcon from '@/components/AppIcon.vue'
const props=defineProps<{city:string}>()
const emit=defineEmits<{refresh:[]}>()
interface Job {id:number;city:string;status:string;import_status:string;error:string;working:boolean;text_ready:number;text_total:number;image_ready:number;image_total:number;indexing_failed:number;report:{phase?:string;message?:string;plan?:{keywords:string[];providers:string[]};events?:{phase:string;message:string;time:string}[];created?:{id:number;name:string;source_urls:string[]}[];skipped_existing?:unknown[];rejected?:{name:string;reason:string}[]}}
const instruction=ref(`帮我导入${props.city}的特色旅游景点`),amount=ref(5),job=ref<Job>(),busy=ref(false),error=ref('')
const working=computed(()=>busy.value||!!job.value?.working)
let timer:ReturnType<typeof setTimeout>|undefined,disposed=false,signature='',requestId=''
const providerName=(value:string)=>({amap:'高德地图',web_search:'搜索引擎',douyin:'抖音内容',crawler:'公开网页采集'}[value]||value)
function apply(value:Job){
  job.value=value
  const current=JSON.stringify([value.report.created,value.text_ready,value.image_ready,value.status])
  if(signature&&signature!==current)emit('refresh')
  signature=current
}
async function poll(){
  clearTimeout(timer)
  if(disposed||!job.value)return
  try{const {data}=await http.get(`/api/admin/attractions/collection/${job.value.id}`);if(!disposed){apply(data);error.value=''}}
  catch(e:any){if(!disposed){error.value=apiError(e);if([401,403,404].includes(e.response?.status)&&job.value)job.value.working=false}}
  if(!disposed&&job.value?.working)timer=setTimeout(poll,3000)
}
async function start(){
  if(working.value||!instruction.value.trim())return
  busy.value=true;error.value='';requestId||=createUUID()
  try{
    const {data}=await http.post('/api/admin/attractions/collection',{instruction:instruction.value,max_attractions:amount.value,request_id:requestId})
    apply(data);requestId='';void poll()
  }catch(e){error.value=apiError(e)}finally{busy.value=false}
}
async function retry(){
  if(!job.value||working.value)return
  busy.value=true;error.value=''
  try{apply((await http.post(`/api/admin/attractions/collection/${job.value.id}/retry`)).data);void poll()}
  catch(e){error.value=apiError(e)}finally{busy.value=false}
}
onMounted(async()=>{
  try{const {data}=await http.get('/api/admin/attractions/collection/latest');if(data&&!disposed){apply(data);void poll()}}
  catch(e){if(!disposed)error.value=apiError(e)}
})
onBeforeUnmount(()=>{disposed=true;clearTimeout(timer)})
</script>

<template>
  <section class="scenic-collection" aria-label="景点采集 Agent">
    <header><AppIcon name="spark" :size="21"/><div><h3>景点采集 Agent</h3></div></header>
    <form @submit.prevent="start">
      <label>采集需求<textarea v-model="instruction" :disabled="working" rows="3" maxlength="2000" required @input="requestId=''"/></label>
      <div class="collection-options"><label>本次最多新增<select v-model.number="amount" :disabled="working" @change="requestId=''"><option v-for="n in 10" :key="n" :value="n">{{n}} 个景点</option></select></label><button class="admin-primary" :disabled="working||!instruction.trim()"><AppIcon name="spark" :size="15"/>{{working?'采集与入库中…':'开始采集并导入'}}</button></div>
    </form>
    
    <p v-if="error" class="collection-error" role="alert">{{error}}</p>
    <section v-if="job" class="collection-result" aria-live="polite">
      <h4>{{job.status==='failed'?'本次采集未完成':job.working?'正在执行采集任务':'采集任务已完成'}}</h4>
      <p>{{job.error||job.report.message}}</p>
      <p v-if="job.report.plan" class="collection-plan">检索主题：{{job.report.plan.keywords.join('、')}}<br/>来源策略：{{job.report.plan.providers.map(providerName).join(' · ')}}</p>
      <ol v-if="job.report.events?.length" class="collection-events"><li v-for="(event,index) in job.report.events" :key="index"><time>{{new Date(event.time).toLocaleTimeString('zh-CN',{hour12:false})}}</time>{{event.message}}</li></ol>
      <div v-if="job.import_status==='ready'" class="collection-counts"><span>新增 {{job.report.created?.length||0}}</span><span>跳过已有 {{job.report.skipped_existing?.length||0}}</span><span>文字向量 {{job.text_ready}} / {{job.text_total}}</span><span>图片向量 {{job.image_ready}} / {{job.image_total}}</span></div>
      <ul v-if="job.report.created?.length" class="collection-created"><li v-for="item in job.report.created" :key="item.id"><AppIcon name="check" :size="14"/><b>{{item.name}}</b><a v-for="(url,index) in item.source_urls.slice(0,3)" :key="url" :href="url" target="_blank" rel="noopener noreferrer">来源 {{index+1}} ↗</a></li></ul>
      <details v-if="job.report.rejected?.length"><summary>未导入的候选景点 · {{job.report.rejected.length}}</summary><p v-for="item in job.report.rejected" :key="item.name">{{item.name}}：{{item.reason}}</p></details>
      <p v-if="job.indexing_failed" class="collection-error">部分向量索引失败，景点资料已保留，可重试入库。</p>
      <button v-if="!working&&(job.status==='failed'||job.indexing_failed)" type="button" class="admin-secondary" @click="retry">重试失败步骤</button>
    </section>
  </section>
</template>

<style scoped>
.scenic-collection{color:#9179a3}.scenic-collection>header{display:flex;align-items:center;gap:12px;border:0;padding:5px 0 15px}.scenic-collection h3{margin:0;font-size:17px;color:#816497}.scenic-collection header p{font-size:12px;margin-top:6px;line-height:1.8;color:#b09cbe}
.scenic-collection form>label{display:block;font-size:13px}.scenic-collection textarea{width:100%;margin-top:10px;border:1px solid #e7dcef;border-radius:8px;padding:12px;font:inherit;font-size:13px;color:#8e729d;line-height:1.9;resize:vertical;background:#fff}.collection-options{display:flex;align-items:flex-end;gap:18px;margin:15px 0}.collection-options label{display:flex;flex-direction:column;gap:8px;font-size:12px}.collection-options select{border:1px solid #e3d7ec;border-radius:7px;padding:9px;background:#fff;color:#9579a5;font-size:13px}.collection-options button{margin-left:auto}
.collection-note{font-size:12px;line-height:1.9;color:#ac99ba;padding:12px;background:#f8f4fc;border-radius:8px}.collection-error{font-size:12px;line-height:1.9;color:#bd7e96;padding:12px;background:#fff3f6;border-radius:7px;margin:12px 0}.collection-result{border-top:1px solid #ede3f4;margin-top:22px;padding-top:20px}.collection-result h4{font-size:15px;font-weight:500}.collection-result>p{font-size:12px;line-height:1.9;margin:10px 0}.collection-plan{color:#af9bbe}.collection-events{list-style:none;margin:14px 0;padding:0;max-height:220px;overflow:auto}.collection-events li{font-size:12px;line-height:1.8;padding:7px 0;color:#a18bb0}.collection-events time{font-size:10px;color:#bfb0ca;margin-right:10px}.collection-counts{display:flex;flex-wrap:wrap;gap:12px;font-size:11px;padding:12px 0;color:#9b82ac}.collection-created{padding:0;list-style:none}.collection-created li{display:flex;align-items:center;gap:8px;padding:10px 0;border-bottom:1px solid #f0e8f5;font-size:12px}.collection-created b{font-weight:500}.collection-created a{color:#a78cc2;font-size:10px}.collection-result details{font-size:12px;line-height:1.9;margin-top:12px}.collection-result details p{margin:8px 0}
@media(max-width:500px){.collection-options{align-items:stretch;flex-direction:column}.collection-options button{margin-left:0}.collection-created li{flex-wrap:wrap}}
</style>
