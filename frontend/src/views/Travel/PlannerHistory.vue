<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,ref,watch} from 'vue'
import {publicTravelError,publicTravelText} from '@/utils/travelPresentation'
import AppIcon from '@/components/AppIcon.vue'
import http from '@/api/http'
import {apiError} from '@/stores/access'
import {deletePlanningHistory,type HistoryDeletion} from '@/api/plannerHistory'
interface Entry {id:number;thread_id:string|null;title:string;region:string|null;status:string;started_at:string;document_id:number|null;guide_document_id:number|null;error:string}
const props=defineProps<{open:boolean;activeThread?:string;busy?:boolean}>()
const emit=defineEmits<{close:[];select:[id:number];deleted:[result:HistoryDeletion]}>()
const entries=ref<Entry[]>([]),loading=ref(false),error=ref(''),cursor=ref<number|null>(null)
const deleteDialog=ref<HTMLDialogElement>(),deleteTarget=ref<Entry>(),deleting=ref(false),deleteError=ref('')
const isGenerating=(entry:Entry)=>['pending','running','queued','cancelling'].includes(entry.status)
async function confirmDelete(entry:Entry){
  deleteTarget.value=entry;deleteError.value='';await nextTick();deleteDialog.value?.showModal()
}
async function remove(){
  if(deleting.value||!deleteTarget.value)return
  deleting.value=true;deleteError.value=''
  // 先取消旧请求，避免已删除的历史被轮询结果恢复。
  ++revision;request?.abort();loading.value=false
  try{
    const result=await deletePlanningHistory(deleteTarget.value.id)
    entries.value=entries.value.filter(entry=>!result.run_ids.includes(entry.id))
    deleteDialog.value?.close();emit('deleted',result)
    if(props.open)void load()
  }catch(e){deleteError.value=apiError(e)}
  finally{deleting.value=false}
}
const names:Record<string,string>={pending:'待生成',running:'生成中',succeeded:'已生成',failed:'未完成',cancelled:'已停止',awaiting_input:'待补充',awaiting_approval:'待确认'}
let request:AbortController|undefined,revision=0,timer:ReturnType<typeof setInterval>|undefined
const date=(stamp:string)=>new Date(stamp).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit'})
const groups=computed(()=>{
  const today=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'}),yesterday=new Date(Date.now()-86400000).toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})
  const buckets=new Map<string,Entry[]>()
  for(const entry of entries.value){
    const day=new Date(entry.started_at).toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})
    const label=day===today?'今天':day===yesterday?'昨天':Date.now()-new Date(entry.started_at).getTime()<7*86400000?'近7天':'更早'
    buckets.set(label,[...(buckets.get(label)||[]),entry])
  }
  return [...buckets].map(([label,rows])=>({label,rows}))
})
async function load(more=false){
  request?.abort();const current=++revision,controller=new AbortController();request=controller;loading.value=true;error.value=''
  try{
    const {data}=await http.get<{items:Entry[];next_cursor:number|null}>('/api/agent-runs/history',{params:{limit:30,...(more&&cursor.value?{before:cursor.value}:{})},signal:controller.signal})
    if(current!==revision)return
    entries.value=more?[...new Map([...entries.value,...data.items].map(row=>[row.id,row])).values()]:data.items
    cursor.value=data.next_cursor
  }catch(e){if(!controller.signal.aborted&&current===revision)error.value=apiError(e)}
  finally{if(current===revision)loading.value=false}
}
function refresh(){if(props.open)void load()}
defineExpose({refresh})
watch(()=>props.open,open=>{
  clearInterval(timer)
  if(open){void load();timer=setInterval(()=>{if(entries.value.some(isGenerating)&&!loading.value&&!deleting.value)void load()},10000)}
  else {++revision;request?.abort();loading.value=false}
}, {immediate:true})
onBeforeUnmount(()=>{++revision;request?.abort();clearInterval(timer)})
</script>
<template><template v-if="open"><button class="history-backdrop" aria-label="关闭生成历史" @click="emit('close')"/><aside id="planner-generation-history" class="generation-history" aria-label="最近生成记录" @keydown.esc="emit('close')">
  <header><h2>最近生成</h2><div><button aria-label="收起生成历史" @click="emit('close')"><AppIcon name="close" :size="17"/></button></div></header>
  <div class="history-scroll"><p v-if="error" class="history-error" role="alert">{{publicTravelError(error)}} <button @click="load()">重试</button></p><p v-if="loading&&!entries.length" class="history-empty" role="status">正在读取记录…</p><p v-else-if="!entries.length&&!error" class="history-empty">生成过的旅行计划会出现在这里</p>
    <section v-for="group in groups" :key="group.label"><h3>{{group.label}}</h3><div v-for="entry in group.rows" :key="entry.id" class="history-row" :class="{active:!!activeThread&&entry.thread_id===activeThread}"><button class="history-entry" :disabled="busy||deleting||entry.guide_document_id===null" :title="entry.guide_document_id===null?'攻略已删除':publicTravelText(entry.title)" :aria-current="entry.thread_id===activeThread?'page':undefined" @click="entry.guide_document_id!==null&&emit('select',entry.id)"><strong>{{publicTravelText(entry.title)}}</strong><span><i :class="entry.guide_document_id===null?'deleted':entry.status"/>{{entry.guide_document_id===null?'攻略已删除':names[entry.status]||'待确认'}}<time>{{date(entry.started_at)}}</time></span></button><button type="button" class="history-delete" :disabled="busy||deleting||isGenerating(entry)" :aria-label="'删除'+entry.title" :title="isGenerating(entry)?'请先停止生成后再删除':'删除生成历史'" @click="confirmDelete(entry)"><AppIcon name="trash" :size="15"/></button></div></section>
    <button v-if="cursor" class="history-more" :disabled="loading" @click="load(true)">{{loading?'正在加载…':'查看更多'}}</button>
  </div>
</aside></template><Teleport to="body"><dialog ref="deleteDialog" class="history-delete-dialog" aria-labelledby="history-delete-title" @cancel="deleting&&$event.preventDefault()"><form @submit.prevent="remove"><h2 id="history-delete-title">删除生成历史？</h2><p class="delete-title">{{deleteTarget?.title}}</p><p>将删除本次生成的完整过程记录与中间数据，已生成的攻略会保留在「已存攻略」和攻略广场。过程记录删除后无法恢复。</p><p v-if="deleteError" class="history-delete-error" role="alert">{{publicTravelError(deleteError)}}</p><footer><button type="button" :disabled="deleting" @click="deleteDialog?.close()">取消</button><button class="confirm-delete" :disabled="deleting">{{deleting?'正在删除…':'确认删除'}}</button></footer></form></dialog></Teleport></template>
<style scoped>
.history-backdrop{position:absolute;inset:0;z-index:25;background:#243c301a;border:0;cursor:default}.generation-history{position:absolute;z-index:26;left:44px;top:0;bottom:0;width:270px;max-width:calc(100% - 44px);display:flex;flex-direction:column;background:#fafcf9;border-right:1px solid #dfe8dc;box-shadow:10px 0 25px #29423012;border-radius:0 12px 12px 0;color:#536a59}.generation-history header{display:flex;align-items:center;justify-content:space-between;padding:20px 17px 12px}.generation-history h2{font-size:16px;font-weight:550;margin:0}.generation-history header>div{display:flex;gap:7px}.generation-history header button{display:grid;place-items:center;background:none;color:#8b9c8b;padding:4px}.history-scroll{min-height:0;flex:1;overflow-y:auto;padding:0 10px 15px;scrollbar-width:thin;scrollbar-color:#dce5d7 transparent}.history-scroll h3{margin:15px 9px 7px;font-size:11px;font-weight:400;color:#a2af9a}.history-entry{display:block;text-align:left;width:100%;border:0;background:none;padding:12px 10px;border-radius:7px;margin-bottom:3px;color:#496047}.history-entry:hover,.history-entry.active{background:#eaf1e4}.history-entry strong{display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:13px;font-weight:450;line-height:1.6}.history-entry>span{display:flex;align-items:center;gap:5px;font-size:10px;color:#a0ac97;margin-top:6px}.history-entry time{margin-left:auto}.history-entry i{width:4px;height:4px;border-radius:50%;background:#a5b0a0}.history-entry .succeeded{background:#91b378}.history-entry .running{background:#cfac61}.history-entry .failed{background:#cc9684}.history-more{display:block;margin:15px auto 0;background:none;color:#83a06d;font-size:12px}.history-empty,.history-error{padding:20px 9px;font-size:12px;line-height:1.8;color:#9bab91}.history-error{color:#bb826a}.history-error button{background:none;color:inherit;text-decoration:underline}.generation-history button:focus-visible{outline:2px solid #99b386;outline-offset:1px}.generation-history button:disabled{opacity:.5;cursor:wait}@media(max-width:1000px) and (min-width:701px){.generation-history{left:36px}}@media(max-width:700px){.generation-history{left:10px;top:56px;bottom:10px;width:280px;max-width:calc(100% - 20px);border-radius:10px}.generation-history header{padding-top:16px}}
</style>
<style scoped>
.history-row{display:flex;align-items:center;border-radius:7px;margin-bottom:3px}.history-row:hover,.history-row:focus-within,.history-row.active{background:#eaf1e4}.history-row .history-entry{flex:1;min-width:0;margin:0}.history-delete{flex-shrink:0;display:grid;place-items:center;width:29px;height:30px;margin-right:5px;padding:0;border:0;border-radius:5px;background:transparent;color:#98a78f;cursor:pointer;opacity:0}.history-row:hover .history-delete,.history-row:focus-within .history-delete{opacity:1}.history-delete:hover{background:#fbece6;color:#b47160}.history-delete:disabled{cursor:not-allowed}.history-delete-dialog{width:min(400px,calc(100vw - 36px));padding:24px;border:1px solid #dfe8dc;border-radius:14px;color:#536a59;margin:auto;box-shadow:0 20px 60px #243c3030}.history-delete-dialog::backdrop{background:#243c3055}.history-delete-dialog h2{font-size:18px;font-weight:550;margin:0 0 16px}.history-delete-dialog p{font-size:13px;line-height:1.9;margin:12px 0;color:#84947b}.history-delete-dialog .delete-title{font-size:14px;color:#496047;overflow-wrap:anywhere}.history-delete-dialog footer{display:flex;justify-content:flex-end;gap:10px;margin-top:22px}.history-delete-dialog footer button{padding:9px 14px;border:1px solid #dfe8dc;border-radius:7px;background:white;color:#708365;font:inherit;font-size:13px;cursor:pointer}.history-delete-dialog footer .confirm-delete{color:white;background:#b97165;border-color:#b97165}.history-delete-dialog button:disabled{opacity:.5;cursor:wait}.history-delete-dialog .history-delete-error{color:#b46c60}@media(hover:none){.history-delete{opacity:1}}
</style>
