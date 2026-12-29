<script setup lang="ts">
import {createUUID} from '@/utils/uuid'
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import http from '@/api/http'
import {apiError,can} from '@/stores/access'
import {getItineraryMap} from '@/api/amap'
import GuideCover from './GuideCover.vue'
import type {Cover} from './GuideCover.vue'
import GuidePhoto from './GuidePhoto.vue'
import GuideRouteMap from './GuideRouteMap.vue'
import GuideFood from './GuideFood.vue'
import TouristPhotoGallery from './TouristPhotoGallery.vue'
import {travelArticle} from '@/utils/travelPresentation'
import type {Contribution} from '@/api/contributions'

const props=defineProps<{id:number}>(),emit=defineEmits<{close:[];saved:[]}>()
const dialog=ref<HTMLDialogElement>(),draft=ref<any>(),choices=ref<Cover[]>([]),catalog=ref<any[]>([]),adding=ref<Record<number,number|''>>({})
const loading=ref(true),busy=ref(false),mapping=ref(false),error=ref(''),originalSchedule=ref(''),originalArticle=ref('')
const cover=computed(()=>choices.value.find(c=>c.key===draft.value?.cover_selection)||choices.value.find(c=>!c.pending)||null)
const articleOnly=computed(()=>draft.value?.format==='article')
let request:AbortController|undefined,version=0
const clone=<T,>(value:T):T=>JSON.parse(JSON.stringify(value))
const schedule=(p:any)=>JSON.stringify((p.days||[]).map((d:any)=>d.stops?.map((s:any)=>[s.id,s.attractionId,s.time,s.duration])))
async function load(){
 const current=++version;request?.abort();const controller=new AbortController();request=controller;loading.value=true;error.value=''
 try{
  const {data}=await http.get(`/api/plans/${props.id}`,{signal:controller.signal})
  if(current!==version)return
  draft.value=clone(data.payload);draft.value.cover_selection ||= '';if(!draft.value.article){draft.value.article=travelArticle(draft.value);draft.value.articleGenerated=!!draft.value.article}originalArticle.value=draft.value.article
  choices.value=data.cover_choices||[]
  if(draft.value.cover_selection&&!choices.value.some(c=>c.key===draft.value.cover_selection))draft.value.cover_selection=''
  originalSchedule.value=schedule(draft.value)
  const response=await http.get('/api/public/attractions',{params:{q:data.region},signal:controller.signal})
  if(current===version)catalog.value=response.data.filter((a:any)=>a.city===data.region)
 }catch(e){if(current===version&&!controller.signal.aborted)error.value=apiError(e)}
 finally{if(current===version)loading.value=false}
}
async function refreshChoices(){try{const {data}=await http.get(`/api/plans/${props.id}`);choices.value=data.cover_choices||[];if(draft.value.cover_selection&&!choices.value.some(c=>c.key===draft.value.cover_selection))draft.value.cover_selection=''}catch(e){error.value=apiError(e)}}
function usePhoto(row:Contribution){
 const option:Cover={key:`tourist:${row.id}`,url:row.image_url,name:row.attraction_name,kind:'tourist_photo',attraction_id:row.attraction_id,
  author:row.author,taken_on:row.taken_on,pending:row.status==='pending',source_url:row.source_url}
 choices.value=[option,...choices.value.filter(c=>c.key!==option.key)];draft.value.cover_selection=option.key
}
function invalidateMap(){
 delete draft.value.mapData
 for(const day of draft.value.days||[]){delete day.mapData;delete day.routes;delete day.budgetTotal}
 const ids=new Set<number>(draft.value.days.flatMap((d:any)=>d.stops||[]).filter((s:any)=>typeof s.attractionId==='number').map((s:any)=>s.attractionId))
 draft.value.attraction_ids=[...ids];choices.value=choices.value.filter(c=>typeof c.attraction_id!=='number'||ids.has(c.attraction_id))
 if(draft.value.cover_selection&&!choices.value.some(c=>c.key===draft.value.cover_selection))draft.value.cover_selection=''
}
const available=()=>catalog.value.filter(a=>!draft.value.days.some((d:any)=>d.stops?.some((s:any)=>s.attractionId===a.id)))
function addStop(day:any,index:number){
 const row=catalog.value.find(a=>a.id===adding.value[index]);if(!row)return
 if(day.stops.length>=8){error.value='每天最多安排8个景点';return}
 day.stops.push({id:createUUID(),attractionId:row.id,name:row.name,address:row.address||'',description:row.description||'',
  opening_hours:row.opening_hours||'',time:'18:00',duration:60,cost:row.ticket_price||0,costKnown:row.ticket_price_known!==false,
  image:row.cover_image||'/images/planner/place-illustration.svg',imageKind:row.cover_image?'source_photo':'illustration',imageSource:'regional_database',x:50,y:50,
  ...(row.longitude!=null&&row.latitude!=null?{location:[row.longitude,row.latitude],locationSource:'database'}:{})})
 day.freeDay=false;day.notice='';adding.value[index]='';invalidateMap()
 if(row.cover_image&&!row.cover_image.endsWith('.svg'))choices.value.push({key:`attraction:${row.id}`,url:row.cover_image,name:row.name,attraction_id:row.id,kind:'source_photo'})
}
function removeStop(day:any,index:number){day.stops.splice(index,1);if(!day.stops.length){day.freeDay=true;day.notice='自由安排'}invalidateMap()}
function moveStop(day:any,index:number,offset:number){
 const target=index+offset;if(target<0||target>=day.stops.length)return
 const left=day.stops[index],right=day.stops[target];[left.time,right.time]=[right.time,left.time]
 day.stops.splice(index,1);day.stops.splice(target,0,left);invalidateMap()
}
function validate(){
 if(!draft.value.title?.trim())return '请填写攻略标题'
 if(articleOnly.value)return draft.value.article.trim().length<20?'攻略正文至少20字':''
 if(!draft.value.days.some((d:any)=>d.stops?.length))return '攻略至少保留一个景点'
 for(const day of draft.value.days){
  if(!day.title?.trim())return '请填写每日主题'
  const ids=day.stops.map((s:any)=>s.id).join(',')
  day.stops.sort((a:any,b:any)=>String(a.time).localeCompare(String(b.time)))
  if(ids!==day.stops.map((s:any)=>s.id).join(','))invalidateMap()
  let end=0
  for(const stop of day.stops){
   if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(stop.time)||!Number.isFinite(stop.duration)||stop.duration<1)return '请填写有效的游览时间和时长'
   const [h,m]=stop.time.split(':').map(Number),start=h*60+m
   if(start<end||start+stop.duration>1440)return '行程时间重叠或超出当天，请调整时间'
   end=start+stop.duration
  }
 }
 return ''
}
async function updateRoutes(){
 if(mapping.value||busy.value)return
 const stops=draft.value.days.flatMap((d:any)=>d.stops||[]);if(!stops.length)return
 mapping.value=true;error.value='';const controller=new AbortController();request=controller
 try{draft.value.mapData=await getItineraryMap(draft.value.requirements.destination,stops.map((s:any)=>({id:s.id,name:s.name,address:s.address||'',attraction_id:s.attractionId})),draft.value.mapData?.mode==='步行'?'步行':'公共交通',controller.signal)}catch(e){if(!controller.signal.aborted)error.value=apiError(e)}finally{mapping.value=false}
}
async function save(){
 if(busy.value||mapping.value||!draft.value)return
 error.value=validate();if(error.value)return
 busy.value=true
 try{
  const payload=clone(draft.value)
  if(payload.article!==originalArticle.value)payload.articleGenerated=false
  if(schedule(payload)!==originalSchedule.value){
   if(payload.budgetPlan)payload.budgetPlan.provenance_stale=true
   delete payload.recommendation
   if(payload.articleGenerated)delete payload.article
   delete payload.budgetNotice;for(const day of payload.days||[])delete day.planningNotes
   for(const day of payload.days)delete day.budgetTotal
   payload.quality='degraded'
  }
  payload.title=payload.title.trim();payload.updatedAt=new Date().toISOString();delete payload.guide
  if(payload.mapData?.snapshot_id)payload.mapData={...payload.mapData,points:[],routes:[]}
  for(const day of payload.days||[]){
   if(day.mapData?.snapshot_id)day.mapData={...day.mapData,points:[],routes:[]}
   for(const stop of day.stops||[])if(typeof stop.attractionId==='number'&&stop.image?.startsWith('data:')&&!stop.photo){stop.image='';stop.imageKind='illustration'}
  }
  await http.put(`/api/plans/${props.id}`,{payload});emit('saved');emit('close')
 }catch(e){error.value=apiError(e)}finally{busy.value=false}
}
function close(){if(!busy.value&&!mapping.value)emit('close')}
onMounted(async()=>{await nextTick();dialog.value?.showModal();void load()})
watch(()=>props.id,()=>void load())
onBeforeUnmount(()=>{++version;request?.abort()})
</script>
<template><Teleport to="body"><dialog ref="dialog" class="guide-editor" aria-label="编辑攻略" @cancel.prevent="close"><header><h2>编辑攻略</h2><button type="button" aria-label="关闭攻略编辑" :disabled="busy||mapping" @click="close">×</button></header><p v-if="loading" class="editor-loading">加载中…</p><form v-else-if="draft" @submit.prevent="save"><div class="guide-editor-scroll"><div class="editor-cover"><GuideCover :cover="cover" :alt="draft.title"/></div><div class="editor-fields"><label>攻略标题<input v-model="draft.title" maxlength="150" required :disabled="busy"/></label><label>实景封面<select v-model="draft.cover_selection" :disabled="busy"><option value="">自动选择实景照片</option><option v-for="choice in choices" :key="choice.key" :value="choice.key">{{choice.name}}{{choice.author?' · '+choice.author+'实拍':''}}{{choice.pending?' · 待审核':''}}</option></select></label></div><label>{{articleOnly?'攻略正文':'攻略补充（选填）'}}<textarea v-model="draft.article" :rows="articleOnly?10:3" maxlength="50000" :required="articleOnly" :disabled="busy"/></label><section v-for="(day,index) in (articleOnly?[]:draft.days)" :key="day.id||index" class="editor-day"><header><h3>第 {{Number(index)+1}} 天</h3><input v-model="day.title" aria-label="每日主题" maxlength="150" :disabled="busy"/></header><article v-for="(stop,stopIndex) in day.stops" :key="stop.id" class="editor-stop"><div class="editor-stop-info"><GuidePhoto :stop="stop"/><div><strong>{{stop.name}}</strong><p>{{stop.address}}</p><div class="editor-stop-controls"><label>开始时间<input v-model="stop.time" type="time" required :disabled="busy"/></label><label>游览分钟<input v-model.number="stop.duration" type="number" min="1" max="1440" required :disabled="busy"/></label></div><div class="editor-order"><button type="button" :disabled="busy||Number(stopIndex)===0" @click="moveStop(day,Number(stopIndex),-1)">上移</button><button type="button" :disabled="busy||Number(stopIndex)===day.stops.length-1" @click="moveStop(day,Number(stopIndex),1)">下移</button><button type="button" :disabled="busy" @click="removeStop(day,Number(stopIndex))">移除</button></div></div></div><label>游览笔记（选填）<textarea v-model="stop.notes" rows="2" maxlength="2000" :disabled="busy"/></label><TouristPhotoGallery v-if="typeof stop.attractionId==='number'" selectable :attraction-id="stop.attractionId" :name="stop.name" @select="usePhoto" @changed="refreshChoices"/></article><div v-if="day.stops.length<8&&available().length" class="editor-add"><select v-model="adding[Number(index)]" aria-label="选择新增景点" :disabled="busy"><option value="">选择景点</option><option v-for="spot in available()" :key="spot.id" :value="spot.id">{{spot.name}}</option></select><button type="button" :disabled="busy||!adding[Number(index)]" @click="addStop(day,Number(index))">添加景点</button></div><label>当日备注（选填）<textarea v-model="day.notes" rows="2" maxlength="2000" :disabled="busy"/></label></section><GuideFood :guide-id="id" :plan="draft"/><div v-if="!articleOnly" class="editor-route-actions"><button v-if="can('plan.generate')" type="button" :disabled="busy||mapping" @click="updateRoutes">{{mapping?'查询线路中…':'更新路线'}}</button></div><GuideRouteMap v-if="!articleOnly" :plan="draft"/></div><p v-if="error" class="editor-error" role="alert">{{error}}</p><footer><button type="button" :disabled="busy||mapping" @click="close">关闭</button><button :disabled="busy||mapping">{{busy?'保存中…':'保存攻略'}}</button></footer></form><p v-else-if="error" class="editor-error" role="alert">{{error}}</p></dialog></Teleport></template>
<style scoped>.guide-editor{width:min(1000px,calc(100vw - 28px));max-height:94dvh;margin:auto;border:1px solid #dee6d5;border-radius:13px;padding:0;background:#fafbf7;color:#789064;overflow:hidden}.guide-editor::backdrop{background:#23332b66}.guide-editor>header{display:flex;align-items:center;justify-content:space-between;padding:17px 22px;border-bottom:1px solid #e5ebdf;background:#fff}.guide-editor h2{font-size:21px;font-weight:500}.guide-editor>header button{font-size:26px;background:none;color:#a1b092}.guide-editor>form{display:flex;flex-direction:column;max-height:calc(94dvh - 65px)}.guide-editor-scroll{overflow:auto;padding:18px 22px;min-height:0}.editor-cover{height:145px;border-radius:10px;overflow:hidden;margin-bottom:16px}.guide-editor label{display:grid;gap:7px;font-size:13px;margin-bottom:13px}.guide-editor input,.guide-editor textarea,.guide-editor select{width:100%;min-width:0;box-sizing:border-box;padding:10px;border:1px solid #dfe7d7;border-radius:7px;background:#fff;font:inherit;font-size:14px;color:#718762}.guide-editor textarea{resize:vertical}.editor-fields{display:grid;grid-template-columns:1.5fr 1fr;gap:14px}.editor-day{padding:16px;border:1px solid #e3e9db;border-radius:10px;margin:18px 0;background:#fff}.editor-day>header{display:flex;align-items:center;gap:14px;margin-bottom:13px}.editor-day h3{font-size:16px;font-weight:500;white-space:nowrap}.editor-stop{padding:14px 0;border-top:1px solid #edf1e6}.editor-stop-info{display:flex;gap:16px;align-items:flex-start}.editor-stop-info>div{flex:1;min-width:0}.editor-stop-info strong{font-size:15px;font-weight:500}.editor-stop-info p{font-size:12px;color:#9baa8e;line-height:1.8;margin:5px 0}.editor-stop-controls{display:flex;gap:12px;margin-top:9px}.editor-stop-controls label{max-width:160px;flex:1}.editor-order{display:flex;gap:15px;margin-bottom:12px}.editor-order button,.editor-route-actions button{background:none;color:#8ba176;font-size:12px}.editor-add{display:flex;gap:10px;margin:10px 0 15px}.editor-add button{white-space:nowrap;color:#819c6c;background:#f1f6e9;border:1px solid #dfe8d2;border-radius:7px;padding:8px 14px}.guide-editor button:disabled{opacity:.45;cursor:not-allowed}.guide-editor>form>footer{display:flex;justify-content:flex-end;gap:10px;padding:14px 22px;border-top:1px solid #e2e9d9;background:#fff;flex-shrink:0}.guide-editor>form>footer button{border:1px solid #dfe7d5;border-radius:7px;padding:10px 18px;background:#f5f8ef;color:#8b9f79;font-size:13px}.guide-editor>form>footer button:last-child{color:#fff;background:#8aa273;border-color:#819a6a}.editor-error{padding:10px 22px;color:#b4747a;font-size:13px;line-height:1.8}.editor-loading{padding:24px;font-size:14px;color:#9bab90}.editor-route-actions{text-align:right;margin:12px 0}@media(max-width:600px){.editor-fields{grid-template-columns:1fr;gap:0}.guide-editor-scroll{padding:14px}.editor-stop-info{flex-wrap:wrap}.editor-stop-info>div{width:100%;flex-basis:100%}.editor-day{padding:12px}.editor-day>header{align-items:flex-start;flex-direction:column;gap:8px}.guide-editor>header{padding:14px 17px}.editor-cover{height:115px}}</style>
