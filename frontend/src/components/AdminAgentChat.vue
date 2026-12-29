<script setup lang="ts">
import {createUUID} from '@/utils/uuid'
import {computed,nextTick,onBeforeUnmount,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {auth,apiError} from '@/stores/access'
import {adminConversations,adminConversation,sendAdminCommand,adminCommandStatus,adminCollectionStatus,
  type AdminAgentRun,type AdminStep,type CollectionStatus} from '@/api/adminAgent'
import AppIcon from './AppIcon.vue'

const props=defineProps<{active:boolean}>()
const route=useRoute(),thread=ref(''),input=ref(''),error=ref(''),loading=ref(false),sending=ref(false)
const runs=ref<AdminAgentRun[]>([])
const jobs=ref<Record<number,CollectionStatus>>({}),messages=ref<HTMLElement>()
const busy=computed(()=>sending.value||runs.value.some(r=>r.status==='running'))
const storageKey=()=>`tripkit.admin-agent.thread.${auth.user?.id}`
const statusName=(value:string)=>({running:'执行中',succeeded:'已完成',needs_input:'待补充',partial:'部分完成',failed:'未完成'}[value]||value)
const fields:Record<string,string>={id:'编号',city:'城市',address:'地址',ticket_price:'门票',opening_hours:'开放时间',description:'简介',
  contact_phone:'电话',longitude:'经度',latitude:'纬度',status:'状态',chunk_count:'文本块数',roles:'角色',permissions:'权限',
  province:'省份',plate_prefix:'城市编号',value:'数量',has_image:'已配图',has_location:'已定位',source:'来源',changes:'本次修改'}
const valueText=(value:unknown):string=>value===null?'未知':typeof value==='boolean'?value?'是':'否':Array.isArray(value)?value.join('、'):typeof value==='object'?JSON.stringify(value):String(value)
const sourceLink=(value:string)=>{try{const url=new URL(value);return url.protocol==='https:'&&!url.username&&!url.password?url.href:''}catch{return ''}}
const displayedFields=(item:Record<string,unknown>)=>Object.entries(item).filter(([key,value])=>key!=='name'&&key!=='before'&&key!=='error'&&value!==''&&key in fields)
let version=0,timer:ReturnType<typeof setTimeout>|undefined,request:AbortController|undefined,requestId=''
const notified=new Set<string>()
function saveThread(){try{if(thread.value)localStorage.setItem(storageKey(),thread.value);else localStorage.removeItem(storageKey())}catch{}}
function updateRun(run:AdminAgentRun){
 const index=runs.value.findIndex(r=>r.id===run.id)
 if(index<0)runs.value.push(run);else runs.value[index]=run
 for(const step of run.steps||[]){
  if(step.collection)jobs.value[step.collection.id]=step.collection
  if(step.status==='succeeded'&&step.changed&&!notified.has(run.id+':'+step.id)){
   notified.add(run.id+':'+step.id);window.dispatchEvent(new CustomEvent('admin-data-changed',{detail:{resource:step.changed}}))
  }
 }
}
async function scroll(){await nextTick();if(messages.value)messages.value.scrollTop=messages.value.scrollHeight}
function stopPolling(){clearTimeout(timer);request?.abort();request=undefined}
async function openConversation(id:string){
 if(sending.value)return
 stopPolling();const current=++version,controller=new AbortController();request=controller;loading.value=true;error.value=''
 try{
  const data=await adminConversation(id,controller.signal)
  if(current!==version)return
  thread.value=data.id;runs.value=[];jobs.value={};for(const run of data.runs)updateRun(run);saveThread();await scroll()
 }catch(e){if(current===version&&!controller.signal.aborted)error.value=apiError(e)}
 finally{if(current===version){loading.value=false;schedule()}}
}
function newConversation(){
 if(busy.value)return
 ++version;stopPolling();loading.value=false;thread.value='';runs.value=[];jobs.value={};input.value='';error.value='';requestId='';saveThread()
}
function schedule(){
 clearTimeout(timer)
 if(props.active&&(runs.value.some(r=>r.status==='running')||Object.values(jobs.value).some(job=>job.working)))timer=setTimeout(poll,1800)
}
async function poll(){
 const current=version,controller=new AbortController();request=controller
 try{
  for(const run of runs.value.filter(r=>r.status==='running')){
   const next=await adminCommandStatus(run.id,controller.signal)
   if(current!==version||controller.signal.aborted)return
   updateRun(next)
  }
  for(const [raw,job] of Object.entries(jobs.value).filter(([,j])=>j.working)){
   const next=await adminCollectionStatus(Number(raw),controller.signal)
   if(current!==version||controller.signal.aborted)return
   jobs.value[next.id]=next
   if(job.working&&!next.working)window.dispatchEvent(new CustomEvent('admin-data-changed',{detail:{resource:'attractions'}}))
  }
  error.value='';await scroll()
 }catch(e){if(current===version&&!controller.signal.aborted)error.value='进度读取暂未完成：'+apiError(e)}
 finally{if(current===version)schedule()}
}
async function send(){
 if(busy.value||!input.value.trim())return
 const current=version;sending.value=true;error.value=''
 requestId ||= createUUID()
 const instruction=input.value.trim()
 try{
  const run=await sendAdminCommand({request_id:requestId,conversation_id:thread.value||undefined,instruction,
   context:{page:route.path}})
  if(current!==version)return
  thread.value=run.conversation_id;updateRun(run);saveThread();input.value='';requestId=''
  await scroll()
 }catch(e){if(current===version)error.value=apiError(e)}
 finally{if(current===version){sending.value=false;schedule()}}
}
watch(input,()=>{if(!sending.value)requestId=''})
watch(()=>props.active,async active=>{
 stopPolling()
 if(!active)return
 const current=version,controller=new AbortController();loading.value=true;error.value='';request=controller
 try{
  let saved=thread.value;try{saved ||= localStorage.getItem(storageKey())||''}catch{}
  if(saved){
   const list=await adminConversations(controller.signal)
   if(current!==version||controller.signal.aborted)return
   if(list.some(c=>c.id===saved))await openConversation(saved)
   else{thread.value='';runs.value=[];jobs.value={};saveThread()}
  }
 }catch(e){if(current===version&&!controller.signal.aborted)error.value=apiError(e)}
 finally{if(current===version){loading.value=false;schedule()}}
},{immediate:true})
watch(()=>auth.user?.id,()=>{++version;stopPolling();thread.value='';runs.value=[];jobs.value={};input.value='';error.value='';loading.value=false;sending.value=false;requestId=''})
onBeforeUnmount(()=>{++version;stopPolling()})
const collection=(step:AdminStep)=>step.collection_id?jobs.value[step.collection_id]:undefined
</script>

<template>
 <section class="agent-chat" aria-label="管理员指令助手">
  <div class="agent-scope"><span>{{auth.user?.region?'管辖城市 · '+auth.user.region:'按账号管理权限执行'}}</span><button type="button" :disabled="busy" @click="newConversation">新对话</button></div>
  <div ref="messages" class="agent-messages" aria-live="polite" :aria-busy="loading">
   <article v-for="run in runs" :key="run.id" class="agent-turn">
    <div class="agent-user">{{run.instruction}}</div>
    <div class="agent-reply"><small>管理助手 <span>{{statusName(run.status)}}</span></small>
     <p v-if="run.status==='running'" class="agent-working"><i/>{{run.phase||'正在处理指令…'}}</p>
     <p v-else class="agent-answer">{{run.response?.reply||run.error||run.phase}}</p>
     <details v-if="run.steps?.length" :open="run.status==='running'" class="agent-steps"><summary>执行步骤 · {{run.steps.length}}</summary><p v-for="step in run.steps" :key="step.id"><span :class="step.status">{{step.status==='succeeded'?'✓':step.status==='running'?'·':'!'}} {{step.label}}</span><small>{{step.summary}}</small></p></details>
     <template v-for="step in run.steps||[]" :key="step.id">
      <div v-if="step.items?.length" class="agent-records"><article v-for="(item,index) in step.items" :key="index"><strong>{{item.name||'记录'}}</strong><dl><template v-for="[field,value] in displayedFields(item)" :key="field"><dt>{{fields[field]}}</dt><dd>{{valueText(value)}}</dd></template></dl><p v-if="item.error" class="record-error">{{item.error}}</p></article></div>
      <section v-if="collection(step)" class="agent-collection"><strong>{{collection(step)?.working?'正在采集与入库':'采集结果'}}</strong><p>{{collection(step)?.error||collection(step)?.report.message}}</p><div><span>新增 {{collection(step)?.report.created?.length||0}}</span><span>跳过已有 {{collection(step)?.report.skipped_existing?.length||0}}</span><span>文字 {{collection(step)?.text_ready}} / {{collection(step)?.text_total}}</span><span>图片 {{collection(step)?.image_ready}} / {{collection(step)?.image_total}}</span></div><ul v-if="collection(step)?.report.created?.length"><li v-for="item in collection(step)?.report.created" :key="item.id">#{{item.id}} {{item.name}}<template v-for="(url,index) in item.source_urls||[]" :key="url"><a v-if="sourceLink(url)" :href="sourceLink(url)" target="_blank" rel="noopener noreferrer">出处 {{index+1}} ↗</a></template></li></ul></section>
     </template>
    </div>
   </article>
  </div>
  <p v-if="error" class="agent-error" role="alert">{{error}}<button v-if="runs.some(r=>r.status==='running')" type="button" @click="poll">重试读取</button></p>
  <form class="agent-composer" @submit.prevent="send"><textarea id="admin-agent-command" v-model="input" :disabled="sending" maxlength="4000" rows="3" aria-label="管理指令" placeholder="输入管理员指令…" @keydown.ctrl.enter.prevent="send"/><button :disabled="busy||!input.trim()||loading"><AppIcon name="spark" :size="15"/>{{busy?'指令执行中…':'发送指令'}}</button></form>
 </section>
</template>

<style scoped>
.agent-chat{display:flex;flex-direction:column;min-height:0;flex:1;color:#776385}.agent-scope{display:flex;align-items:center;justify-content:space-between;margin:16px 0 12px;font-size:12px;color:#a18bb2}.agent-scope button{background:none;color:#9276ad;font-size:12px;padding:5px}.agent-messages{flex:1;min-height:120px;overflow-y:auto;scrollbar-width:thin;padding-right:3px}.agent-turn{margin:0 0 24px}.agent-user{margin:0 0 17px 26px;background:#eee6f7;color:#85649f;border-radius:10px 10px 3px 10px;padding:12px 14px;font-size:13px;line-height:1.8;white-space:pre-wrap;overflow-wrap:anywhere}.agent-reply>small{display:flex;justify-content:space-between;color:#a08aaf;font-size:11px}.agent-reply>small span{color:#b5a3c2}.agent-answer{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.9;font-size:13px;margin:12px 0}.agent-working{display:flex;align-items:center;gap:8px;font-size:12px;line-height:1.8;margin:14px 0;color:#a58cba}.agent-working i{width:8px;height:8px;border-radius:50%;background:#a68abf;animation:pulse 1.2s infinite}.agent-steps{font-size:11px;margin:15px 0;color:#a48fb4}.agent-steps p{margin:10px 0;line-height:1.7}.agent-steps p>span{display:block}.agent-steps p>small{display:block;margin:4px 0;color:#b4a2c0}.agent-steps .succeeded{color:#84a17b}.agent-steps .failed,.agent-steps .needs_input{color:#ba8c7a}.agent-records{display:grid;gap:8px;margin-top:12px}.agent-records article{background:#fff;border:1px solid #eee5f5;border-radius:8px;padding:12px}.agent-records strong{font-size:13px;font-weight:500}.agent-records dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:5px 10px;margin-top:8px;font-size:11px;line-height:1.7}.agent-records dt{color:#b3a0c2}.agent-records dd{margin:0;overflow-wrap:anywhere;white-space:pre-wrap;color:#9781a6}.record-error{color:#b88780;font-size:11px;line-height:1.8}.agent-collection{padding:12px;background:#f2f6ef;border:1px solid #e5ecdf;border-radius:8px;margin-top:12px;color:#91a17f}.agent-collection strong{font-size:12px;font-weight:500}.agent-collection p{font-size:11px;line-height:1.8;margin:8px 0}.agent-collection>div{display:flex;flex-wrap:wrap;gap:8px;font-size:10px}.agent-collection ul{list-style:none;padding:0;margin:10px 0 0;font-size:11px;line-height:1.9}.agent-collection li{padding:6px 0;border-top:1px solid #e1e9da}.agent-collection a{margin-left:8px;text-decoration:underline;color:#839d71}.agent-error{color:#b57687;background:#fff0f4;border-radius:7px;padding:10px;font-size:12px;line-height:1.8;overflow-wrap:anywhere}.agent-error button{background:none;color:inherit;text-decoration:underline;margin-left:8px}.agent-composer{flex-shrink:0;padding-top:15px;border-top:1px solid #eee5f5;margin-top:12px}.agent-composer textarea{width:100%;border:1px solid #e3d7ed;border-radius:9px;background:#fff;resize:vertical;max-height:180px;min-height:82px;font:inherit;font-size:13px;line-height:1.8;padding:11px;color:#816a91}.agent-composer button{width:100%;margin-top:10px;display:flex;align-items:center;justify-content:center;gap:8px;background:#a286c1;border:1px solid #9b7aba;color:#fff;border-radius:8px;padding:11px;font-size:13px}.agent-chat button:disabled{opacity:.5;cursor:not-allowed}.agent-chat button:focus-visible,.agent-chat textarea:focus-visible{outline:2px solid #bba2d3;outline-offset:2px}@keyframes pulse{50%{opacity:.3}}@media(prefers-reduced-motion:reduce){.agent-working i{animation:none}}
</style>
