<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import PlannerMap from '@/components/PlannerMap.vue'
import GuideArticle from '@/components/GuideArticle.vue'
import {publicTravelText} from '@/utils/travelPresentation'
import PlannerHistory from './PlannerHistory.vue'
import DeleteAction from '@/components/DeleteAction.vue'
import DestinationSelect from '@/components/DestinationSelect.vue'
import type { AMapData } from '@/api/amap'
import { selectMapData } from '@/data/amapData'
import type { HistoryDeletion } from '@/api/plannerHistory'
import { usePlanner } from './usePlanner'
const {conversationId,historyOpening,openHistoryRun,afterHistoryDelete,planningStages,failureStage,destinationChanged,submittedRequest,executionLog,adjustJourney,afterDelete,cities,originCities,catalogLoaded,catalogError,editAttractions,selectAttraction,hasPlan,services,form,plan,savedPlans,submit,saving,activeDay,activeStop,running,error,message,storageWarning,currentStage,currentDay,selectedStop,total,saved,mismatch,progress,chooseDay,generate,cancelGeneration,save,load,exportPlan,toggleInterest,editing,editDay,editError,openEdit,addStop,applyEdit,moveStop}=usePlanner()
const historyOpen=ref(false)
const historyPanel=ref<InstanceType<typeof PlannerHistory>>()
async function chooseHistory(id:number){const view=await openHistoryRun(id);if(view){panelView.value=view;historyOpen.value=false}}
function historyDeleted(result:HistoryDeletion){afterHistoryDelete(result)}
watch(running,(value,old)=>{if(old&&!value)historyPanel.value?.refresh()})
const transportMode=ref('公共交通')
watch(()=>plan.value.id,()=>{
  const mode=plan.value.mapData?.mode||plan.value.days.find(d=>d.mapData)?.mapData?.mode
  transportMode.value=mode==='步行'?'步行':'公共交通'
},{immediate:true})
const panelView=ref<'requirements'|'progress'|'result'>('requirements')
const mobileView=ref<'plan'|'map'>('plan')
// Keep the map mounted when switching phone panes so its viewport is retained.
watch(panelView,()=>{mobileView.value='plan'})
const previewExpanded=ref(false)
const showProgress=computed({get:()=>panelView.value==='progress',set:value=>{panelView.value=value?'progress':'requirements'}})
const adjustment=ref('')
const showWholeRoute=ref(true)
function showItineraryDay(index:number){chooseDay(index);showWholeRoute.value=false}
function editItineraryDay(index:number){chooseDay(index);openEdit()}
function showItineraryOverview(){showWholeRoute.value=true}
watch(()=>plan.value.id,showItineraryOverview)
const mapStops=computed(()=>showWholeRoute.value&&hasPlan.value?plan.value.days.flatMap(day=>day.stops):currentDay.value.stops)
const savedMap=computed(()=>showWholeRoute.value?plan.value.mapData:([currentDay.value.mapData,selectMapData(plan.value.mapData,currentDay.value.stops)].find(m=>m?.mode===transportMode.value)))
const estimatedTripBudget=computed(()=>{
  const people=Number(form.value.people),budget=Number(form.value.budget)
  return Number.isInteger(people)&&people>=1&&people<=20&&Number.isFinite(budget)&&budget>0
    ? (people*budget).toLocaleString('zh-CN',{maximumFractionDigits:2}):null
})
function adjustTravelCount(field:'days'|'people',change:number){
  const current=Number(form.value[field])
  form.value[field]=Math.min(field==='days'?14:20,Math.max(1,(Number.isFinite(current)?Math.trunc(current):1)+change))
}
const requirementScroll=ref<HTMLElement|null>(null)
const chatScroll=ref<HTMLElement|null>(null)
watch(()=>executionLog.value.length,async()=>{await nextTick();const el=chatScroll.value;if(el)el.scrollTop=el.scrollHeight})
const requirementsForm=ref<HTMLFormElement|null>(null)
const savedDialog=ref<HTMLDialogElement|null>(null)
const editDialog=ref<HTMLDialogElement|null>(null)
const money=(value:number)=>value.toLocaleString('zh-CN',{maximumFractionDigits:2})
watch(showProgress,async()=>{await nextTick();requirementScroll.value?.scrollTo({top:0})})
let planBeforeRun=''
watch(running,value=>{if(value){planBeforeRun=plan.value.id;panelView.value='progress'}else if(hasPlan.value&&!error.value&&plan.value.id!==planBeforeRun)panelView.value='result'})
watch(()=>plan.value.id,()=>{if(hasPlan.value&&!running.value)panelView.value='result'})
watch(hasPlan,value=>{if(value&&!running.value)panelView.value='result';else if(!value&&panelView.value==='result')panelView.value='requirements'})
function submitRequirements(){void generate()}
async function requestGeneration(){showProgress.value=false;await nextTick();requirementsForm.value?.requestSubmit()}
watch(editing,value=>{if(value)editDialog.value?.showModal();else editDialog.value?.close()},{flush:'post'})
async function sendAdjustment(){if(await adjustJourney(adjustment.value))adjustment.value=''}
function selectMapStop(id:string){const index=plan.value.days.findIndex(day=>day.stops.some(stop=>stop.id===id));if(index>=0)showItineraryDay(index);activeStop.value=id}
function applyMapData(data:AMapData){
  if(!hasPlan.value)return
  const previous=plan.value.externalServices?.amap_metro
  const report={...previous,service:'amap_metro',label:'地点与路线',status:data.status,notice:data.notice,fetched_at:data.fetched_at}
  plan.value.externalServices={...plan.value.externalServices,amap_metro:report}
  const service=services.value.find(row=>row.service==='amap_metro')
  if(service)Object.assign(service,report)
  if(showWholeRoute.value)plan.value.mapData=data
  else currentDay.value.mapData=data
  for(const stop of mapStops.value){
    const point=data.points.find(p=>p.id===stop.id)
    if(point){stop.location=point.location;stop.poiId=point.poi_id;stop.locationSource=point.source==='database'?'database':'amap_mcp'}
    else {delete stop.location;delete stop.poiId;delete stop.locationSource}
  }
}
</script>

<template>
  <div class="planner-workspace" @keydown.esc="historyOpen=false" :class="{'without-itinerary':!hasPlan,'preview-expanded':previewExpanded&&panelView!=='requirements','mobile-map-view':mobileView==='map'}">
    <aside class="planner-rail" aria-label="规划工具"><div><button :class="{'rail-active':panelView==='requirements'}" :disabled="running" aria-label="填写旅行需求" @click="showProgress=false"><AppIcon name="edit" :size="17"/></button><button :class="{'rail-active':historyOpen}" aria-label="查看历史生成记录" title="历史生成记录" aria-controls="planner-generation-history" :aria-expanded="historyOpen" @click="historyOpen=!historyOpen"><AppIcon name="clock" :size="17"/></button></div><div><button aria-label="打开已存攻略" :disabled="running" @click="savedDialog?.showModal()"><AppIcon name="folder" :size="17"/></button><router-link to="/" aria-label="返回首页"><AppIcon name="left" :size="17"/></router-link></div><nav class="mobile-planner-tabs" aria-label="规划与地图视图"><button type="button" :aria-pressed="mobileView==='plan'" :class="{active:mobileView==='plan'}" @click="mobileView='plan'"><AppIcon name="calendar" :size="16"/>{{panelView==='progress'?'生成进度':panelView==='result'?'旅行攻略':'行程规划'}}</button><button type="button" :aria-pressed="mobileView==='map'" :class="{active:mobileView==='map'}" @click="mobileView='map'"><AppIcon name="route" :size="16"/>路线地图</button></nav></aside>

    <PlannerHistory ref="historyPanel" :open="historyOpen" :active-thread="conversationId" :busy="saving||historyOpening" @close="historyOpen=false" @select="chooseHistory" @deleted="historyDeleted"/>



    <section v-show="panelView==='requirements'" class="requirements-panel" aria-label="旅行规划设置">
      <header class="planner-panel-header">
        <div class="planner-brand"><div><span>AI 旅行规划</span><h1>下一站，由你决定</h1></div></div>
        <button class="planner-history" aria-label="打开已存攻略" title="已存攻略" :disabled="running" @click="savedDialog?.showModal()"><AppIcon name="folder" :size="18"/></button>
      </header>
      <div ref="requirementScroll" class="requirements-scroll">
        <form ref="requirementsForm" id="travel-requirements" v-show="!showProgress" class="requirements-form" @submit.prevent="submitRequirements">
          <fieldset :disabled="running||saving">
            <section class="requirements-group" aria-labelledby="destination-heading">
              <div class="form-section-title"><h2 id="destination-heading">行程信息</h2></div>
              <label class="destination-field"><span>目的地</span><DestinationSelect v-model="form.destination" :cities="cities" :loading="!catalogLoaded" :disabled="!catalogLoaded||!cities.length||running||saving" @change="destinationChanged"/></label>
              <p v-if="catalogError" class="destination-availability unavailable" role="status">{{catalogError}}</p>
              <div class="field-grid departure-fields">
                <label><span>出发城市 <small>选填</small></span><input v-model="form.origin" aria-label="出发城市" list="origin-cities" maxlength="100" placeholder="从哪座城市出发"/></label>
                <label><span>出发日期</span><input v-model="form.departure" aria-label="出发日期" type="date" required/></label>
              </div>
              <datalist id="origin-cities"><option v-for="city in originCities" :key="city" :value="city"/></datalist>
            </section>
            <section class="requirements-group" aria-label="出行人数与预算">
              <div class="field-grid traveler-fields">
                <div><label for="travel-days"><span>出行天数</span></label><div class="travel-stepper"><button type="button" aria-label="减少出行天数" :disabled="Number(form.days)<=1" @click="adjustTravelCount('days',-1)"><AppIcon name="minus" :size="14"/></button><div><input id="travel-days" v-model.number="form.days" aria-label="出行天数" type="number" min="1" max="14" required/><span>天</span></div><button type="button" aria-label="增加出行天数" :disabled="Number(form.days)>=14" @click="adjustTravelCount('days',1)"><AppIcon name="plus" :size="14"/></button></div></div>
                <div><label for="travel-people"><span>同行人数</span></label><div class="travel-stepper"><button type="button" aria-label="减少同行人数" :disabled="Number(form.people)<=1" @click="adjustTravelCount('people',-1)"><AppIcon name="minus" :size="14"/></button><div><input id="travel-people" v-model.number="form.people" aria-label="同行人数" type="number" min="1" max="20" required/><span>人</span></div><button type="button" aria-label="增加同行人数" :disabled="Number(form.people)>=20" @click="adjustTravelCount('people',1)"><AppIcon name="plus" :size="14"/></button></div></div>
              </div>
              <label class="budget-field"><span>人均预算<small>元 / 全程</small></span><div class="input-unit budget-input"><span>¥</span><input v-model.number="form.budget" aria-label="人均预算" type="number" min="1" max="10000000" required/></div></label>
              <p v-if="estimatedTripBudget" class="trip-budget-summary">{{form.people}} 人总预算 <strong>¥{{estimatedTripBudget}}</strong></p>
            </section>
            <details class="travel-preferences">
              <summary>旅行偏好<small>选填</small><AppIcon name="chevron" :size="14"/></summary>
              <label class="full-field"><span>旅行节奏</span><select v-model="form.pace" aria-label="旅行节奏"><option>悠闲慢游</option><option>舒适适中</option><option>充实探索</option></select></label>
              <div class="interest-field"><span>想体验什么 <small>可多选</small></span><div><button v-for="interest in ['历史文化','城市漫步','自然风光','当地美食','亲子旅行','艺术展览']" :key="interest" type="button" :aria-pressed="form.interests.includes(interest)" :class="{selected:form.interests.includes(interest)}" @click="toggleInterest(interest)"><AppIcon :name="form.interests.includes(interest)?'check':'plus'" :size="12"/>{{interest}}</button></div></div>
              <label class="note-field"><span>补充需求</span><textarea v-model="form.notes" aria-label="补充需求" rows="3" maxlength="500" placeholder="例如：少走路、不吃辣…"/></label>
            </details>
          </fieldset>
        </form>

      </div>
      <footer class="requirements-bottom">
        <p v-if="error" class="footer-validation" role="alert">{{error}}</p>
        <p v-if="storageWarning" class="footer-validation" role="alert">{{storageWarning}}</p>
        <p v-if="hasPlan&&mismatch&&!running" class="changes-hint">需求已调整，重新生成后更新行程。</p>
        <div class="generate-actions"><button v-if="running" class="cancel-plan" @click="cancelGeneration">停止</button><button type="button" class="generate-plan" :disabled="running||saving||!catalogLoaded||!cities.length" @click="requestGeneration"><AppIcon :name="running?'clock':'spark'" :size="17"/>{{running?`正在规划 · ${progress}%`:hasPlan?'重新生成攻略':'生成我的旅行攻略'}}<AppIcon v-if="!running" name="plane" :size="16"/></button></div>
        
      </footer>
    </section>

    <section v-if="panelView==='progress'" class="planner-chat-panel" aria-label="旅行助手实时回复">
      <header class="chat-header"><span><AppIcon name="spark" :size="17"/>旅行助手</span><div class="preview-actions"><button :aria-pressed="previewExpanded" @click="previewExpanded=!previewExpanded">{{previewExpanded?'还原布局':'放大预览'}}</button><button :disabled="running" @click="panelView='requirements'">修改需求</button></div></header>
      <div ref="chatScroll" class="chat-scroll" aria-live="polite" aria-relevant="additions text">
        <div v-if="submittedRequest" class="chat-user-message">{{submittedRequest}}</div>
        <div class="chat-assistant-label"><AppIcon name="spark" :size="18"/><strong>TripKit</strong></div>
        <ol class="planning-milestones" aria-label="规划进度"><li v-for="stage in planningStages" :key="stage.id" :class="stage.status"><i>{{stage.status==='succeeded'?'✓':stage.status==='failed'?'!':stage.status==='running'?'·':'○'}}</i><span>{{stage.name}}</span><small>{{({pending:'等待',running:'进行中',succeeded:'完成',failed:'需处理'} as Record<string,string>)[stage.status]}}</small></li></ol>
        <details class="chat-execution"><summary>查看执行详情</summary>
          <ol><li v-for="entry in executionLog" :key="entry.id" :class="entry.status"><time>{{entry.time}}</time><span>{{entry.text}}</span></li></ol>
        </details>
        <p v-if="running" class="chat-working"><span class="chat-cursor"/>{{currentStage||'正在处理旅行需求…'}}</p>
        <p v-if="error" class="chat-error" role="alert"><strong v-if="failureStage">{{failureStage}}未完成<br/></strong>{{error}}</p>
        <button v-if="!running&&hasPlan" class="chat-show-result" @click="panelView='result'">查看已有攻略</button>
      </div>
      <footer class="chat-composer"><span>{{running?'规划中，可随时停止':'需求与执行记录已保留'}}</span><button v-if="running" @click="cancelGeneration"><AppIcon name="close" :size="13"/>停止生成</button><button v-else @click="panelView='requirements'">重新编辑</button></footer>
    </section>

    <section v-if="hasPlan" v-show="panelView==='result'" class="itinerary-panel" aria-label="攻略建议">
      <template v-if="hasPlan">
      <header class="chat-header"><span><AppIcon name="spark" :size="17"/>旅行助手</span><div class="preview-actions"><button :aria-pressed="previewExpanded" @click="previewExpanded=!previewExpanded">{{previewExpanded?'还原布局':'放大预览'}}</button><button @click="panelView='requirements'">修改需求</button></div></header>
      <div class="itinerary-intro compact-result-heading">
        <div class="result-identity"><h1>{{publicTravelText(plan.title)}}</h1><div class="plan-meta"><span><AppIcon name="calendar" :size="11"/>{{plan.requirements.days}} 天</span><span>{{plan.requirements.people}} 位旅行者</span><span>¥{{money(total)}} 预估</span></div></div>
        <div class="plan-actions"><button :disabled="running||saving" class="save-plan" @click="save"><AppIcon :name="saved?'check':'save'" :size="12"/>{{saved?'已保存':'保存'}}</button><button :disabled="running" aria-label="导出旅行攻略" title="导出攻略" @click="exportPlan"><AppIcon name="download" :size="13"/>导出</button><button :disabled="running" aria-label="打开已存攻略" title="已存攻略" @click="savedDialog?.showModal()"><AppIcon name="folder" :size="13"/><span v-if="savedPlans.length">{{savedPlans.length}}</span></button></div>
      </div>
      <div class="results-scroll" :aria-busy="running">
        <GuideArticle :plan="plan" selectable editable :busy="running" @select-day="showItineraryDay" @edit-day="editItineraryDay"/>
      </div>
      <div class="itinerary-conversation"><p v-if="error" class="footer-validation" role="alert">{{error}}</p><form @submit.prevent="sendAdjustment"><label for="trip-adjustment" class="composer-label">继续调整这次旅程</label><div><textarea id="trip-adjustment" v-model="adjustment" rows="1" maxlength="2000" placeholder="输入调整要求…" :disabled="running||saving"/><button type="submit" :disabled="running||saving||!adjustment.trim()" aria-label="发送行程调整"><AppIcon name="plane" :size="17"/></button></div></form><div class="conversation-footer"><button :disabled="running" @click="panelView='requirements'">修改出行条件</button></div></div>
      </template>
    </section>

    <div class="map-column"><div v-if="hasPlan" class="route-view-switch"><button :class="{active:showWholeRoute}" @click="showWholeRoute=true">全程路线</button><button :class="{active:!showWholeRoute}" @click="showWholeRoute=false">第 {{activeDay+1}} 天</button></div><PlannerMap :saved-data="savedMap" :stops="mapStops" :selected="selectedStop?.id ?? ''" :day="showWholeRoute?-1:activeDay" :destination="hasPlan?plan.requirements.destination:''" :mode="transportMode" @select="selectMapStop" @updated="applyMapData" @previous="showItineraryDay(activeDay-1)" @next="showItineraryDay(activeDay+1)"/><div v-if="running" class="map-generating"><span class="assistant-orb">✧</span><div><strong>{{currentStage}}</strong><span>为你整理更完整的旅行建议…</span></div><b>{{progress}}%</b></div></div>
  </div>

  <div v-if="message" class="planner-toast" role="status"><AppIcon name="check" :size="16"/>{{message}}</div>

  <dialog ref="editDialog" class="planner-dialog edit-dialog" aria-label="编辑每日行程" @cancel="editing=false" @close="editing=false"><template v-if="editDay"><div class="dialog-heading"><div><span>打造你的专属行程</span><h2>编辑 第 {{activeDay+1}} 天 行程</h2></div><button aria-label="关闭编辑" @click="editing=false"><AppIcon name="close" :size="18"/></button></div><form @submit.prevent="applyEdit"><label class="edit-day-title">当天主题<input v-model="editDay.title" maxlength="80" required/></label><div class="edit-activities"><div v-for="(stop,i) in editDay.stops" :key="stop.id" class="edit-activity"><div class="edit-activity-head"><b>活动 {{i+1}}</b><div><button type="button" :disabled="i===0" :aria-label="`上移活动 ${i+1}`" @click="moveStop(i,-1)">↑</button><button type="button" :disabled="i===editDay.stops.length-1" :aria-label="`下移活动 ${i+1}`" @click="moveStop(i,1)">↓</button><button type="button" :disabled="editDay.stops.length===1" :aria-label="`删除活动 ${i+1}`" @click="editDay.stops.splice(i,1)"><AppIcon name="trash" :size="13"/></button></div></div><label>系统景点<select v-model.number="stop.attractionId" required @change="selectAttraction(stop)"><option :value="undefined" disabled>请选择已维护的景点</option><option v-if="typeof stop.attractionId==='string'&&stop.attractionId.startsWith('ext-')" :value="stop.attractionId">{{publicTravelText(stop.name)}} · 实时来源</option><option v-for="a in editAttractions" :key="a.id" :value="a.id">{{a.name}}</option></select></label><div class="edit-grid"><label>开始时间<input v-model="stop.time" type="time" required/></label><label>停留时长 / 分钟<input v-model.number="stop.duration" type="number" min="0" max="1440" required/></label><label>费用 / 元 / 人<input :readonly="String(stop.attractionId||'').startsWith('ext-')" v-model.number="stop.cost" type="number" min="0" max="1000000" required/></label></div><label>活动说明<textarea :readonly="String(stop.attractionId||'').startsWith('ext-')" v-model="stop.description" rows="2" maxlength="400"/></label><label>系统登记地址<input :value="stop.address" readonly/></label></div></div><button type="button" class="add-activity" @click="addStop"><AppIcon name="plus" :size="14"/>添加活动</button><div class="edit-day-costs"><h3>当天其他费用 · 元 / 人</h3><div class="edit-grid"><label>住宿<input v-model.number="editDay.hotel" type="number" min="0" max="1000000" required/></label><label>餐饮<input v-model.number="editDay.food" type="number" min="0" max="1000000" required/></label><label>市内交通<input v-model.number="editDay.transport" type="number" min="0" max="1000000" required/></label></div></div><p v-if="editError" class="planner-error" role="alert">{{editError}}</p><div class="edit-footer"><button type="button" @click="editing=false">取消</button><button type="submit" class="apply-edit"><AppIcon name="check" :size="14"/>应用修改</button></div></form></template></dialog>

  <dialog ref="savedDialog" class="planner-dialog saved-dialog" aria-label="已存攻略"><div class="dialog-heading"><div><span>我的旅行计划</span><h2>已存攻略</h2></div><button aria-label="关闭已存攻略" @click="savedDialog?.close()"><AppIcon name="close" :size="18"/></button></div><p v-if="error" class="planner-error" role="alert">{{error}}</p><div v-if="savedPlans.length" class="saved-submit-list"><div v-for="entry in savedPlans" :key="entry.id"><span>{{entry.plan.title}} · {{({draft:"草稿",pending:"待审核",published:"已公开",rejected:"已退回"} as Record<string,string>)[entry.status||"draft"]}}</span><button v-if="['draft','rejected'].includes(entry.status||'draft')" @click="submit(entry)" :disabled="saving">提交公开审核</button><DeleteAction kind="guides" :id="Number(entry.id)" :title="entry.plan.title" personal :disabled="running||saving" @completed="afterDelete(Number(entry.id))"/></div></div><div v-if="savedPlans.length" class="saved-list"><button v-for="entry in savedPlans" :key="entry.id" :disabled="running" @click="load(entry);savedDialog?.close()"><span class="saved-icon"><AppIcon name="route" :size="22"/></span><span><strong>{{entry.plan.title}}</strong><small>{{entry.plan.requirements.people}} 人 · {{new Date(entry.savedAt).toLocaleString('zh-CN')}}</small></span><AppIcon name="chevron" :size="15"/></button></div><div v-else class="saved-empty"><AppIcon name="folder" :size="36"/><h3>收藏下一段旅程</h3></div></dialog>

</template>
<style scoped src="./planner.css"></style>
<style scoped>
.planner-workspace{position:relative}.planning-milestones{list-style:none;margin:12px 0 20px;padding:0;max-width:560px}.planning-milestones li{display:flex;align-items:center;gap:11px;padding:13px 0;color:#a7b0a4;font-size:13px}.planning-milestones i{display:grid;place-items:center;width:22px;height:22px;border:1px solid #e0e7dc;border-radius:50%;font-style:normal;font-size:12px}.planning-milestones small{margin-left:auto;font-size:11px;color:inherit}.planning-milestones .running{color:#71975e}.planning-milestones .running i{background:#edf4e6;border-color:#b8cfa7;font-size:24px}.planning-milestones .succeeded{color:#7c9270}.planning-milestones .succeeded i{border-color:#c7d8bc;background:#f1f6ec}.planning-milestones .failed{color:#bd7463}.planning-milestones .failed i{border-color:#edcdbf}
</style>
