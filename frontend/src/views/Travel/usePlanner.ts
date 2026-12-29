import {createUUID} from '@/utils/uuid'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import http from '@/api/http'
import { readRunEvents, RunStreamError } from '@/api/agentStream'
import type { RunEvent } from '@/api/agentStream'
import type { HistoryDeletion } from '@/api/plannerHistory'
import { auth, can, apiError } from '@/stores/access'
import { loadRegions, regionTree } from '@/stores/regions'
import { emptyPlan, defaultRequirements, isPlan, planTotal, uid, validateRequirements } from '@/data/planner'
import type { Day, Plan, Requirements, SavedPlan, Stop, ExternalService } from '@/data/planner'
import {publicTravelText,publicTravelError,travelDocumentHTML} from '@/utils/travelPresentation'
import {planningMilestones,type ExecutionEntry} from './planningProgress'
const clone = <T>(value:T):T => JSON.parse(JSON.stringify(value))
export function usePlanner() {
  const draftKey=`tripkit.planner.draft.v3.${auth.user?.id}`
  const conversationId=ref('')
  let backendId:number|null=null
  const route=useRoute()
  let querySignature=JSON.stringify(Object.fromEntries(Object.entries(route.query).sort(([a],[b])=>a.localeCompare(b))))
  const initial=clone(defaultRequirements)
  if (typeof route.query.destination==='string') initial.destination=route.query.destination
  if (Number(route.query.days)>0) initial.days=Math.min(14,Number(route.query.days))
  if (Number(route.query.budget)>0) initial.budget=Number(route.query.budget)
  if (typeof route.query.departure==='string') initial.departure=route.query.departure
  let restored:Plan|undefined
  let restoredForm:Requirements|undefined
  try {
    const draft=JSON.parse(localStorage.getItem(draftKey)||'null')
    if (draft?.querySignature===querySignature || (!Object.keys(route.query).length && !draft?.querySignature)) {
      if(draft?.form && typeof draft.form.destination==='string' && !validateRequirements({...draft.form,destination:draft.form.destination||'待填写'})) restoredForm=draft.form
      if(draft?.conversationId && draft.sessionDestination===draft.form?.destination)conversationId.value=draft.conversationId
      if(isPlan(draft?.plan) && draft.plan.source!=='example' && draft.plan.requirements.destination===draft.form?.destination) {
        restored=draft.plan
        if(typeof draft.backendId==='number') backendId=draft.backendId
      }
    }
  } catch { /* 无效草稿回到空白规划。 */ }
  const form=ref<Requirements>(restoredForm ?? clone(restored?.requirements ?? initial))
  const plan=ref<Plan>(restored ?? emptyPlan(initial))
  const savedPlans=ref<(SavedPlan & {status?:string})[]>([])
  const activeDay=ref(0)
  const activeStop=ref('')
  const activeTab=ref('itinerary')
  const running=ref(false)
  const historyOpening=ref(false)
  let historyRequest:AbortController|undefined,historyVersion=0
  const submittedRequest=ref('')
  const executionLog=ref<ExecutionEntry[]>([])
  const planningStages=computed(()=>planningMilestones(executionLog.value))
  const executionLabels:Record<string,string>={travel_master:'任务分解',requirement:'确认旅行需求',prepare:'检查城市与景点资料',planner:'规划任务调度',knowledge:'检索旅行资料',destination:'筛选景点',weather:'查询天气',transport:'安排交通',accommodation:'推荐住宿',food:'安排餐饮',itinerary:'编排每日行程',route_transport_initial:'查询原始交通线路',route_optimizer:'优化游览路线',route_transport:'核对最终交通线路',budget:'核算旅行费用',event_monitor:'检查出行变更',reviewer:'审核行程',approval:'确认生成结果',writer:'整理攻略回复'}
  const requestSummary=()=>`${form.value.origin?form.value.origin+'出发，':''}去${form.value.destination}旅行${form.value.days}天，${form.value.people}人同行，人均预算${form.value.budget}元。${form.value.interests.length?'想体验'+form.value.interests.join('、')+'。':''}${form.value.notes||''}`
  function addExecution(id:string,text:string,status='running',node?:string){
    if(executionLog.value.some(row=>row.id===id))return
    executionLog.value.push({id,text:publicTravelText(text,'正在核实旅行安排，请稍候。'),status,node,time:new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit'})})
    if(executionLog.value.length>100){
      // Keep the latest node status when trimming diagnostic details, so a
      // long repair cycle cannot make completed milestones appear pending.
      const removable=executionLog.value.findIndex((row,index)=>!row.node||executionLog.value.slice(index+1).some(later=>later.node===row.node))
      executionLog.value.splice(Math.max(0,removable),1)
    }
  }
  const saving=ref(false)
  const activeRunId=ref<number|null>(null)
  const services=ref<ExternalService[]>([])
  const cities=ref<string[]>([])
  const originCities=computed(()=>regionTree.value.flatMap(p=>p.cities.map(c=>c.city)))
  const catalogLoaded=ref(false)
  const catalogError=ref('')
  const attractions=ref<{id:number;city:string;name:string;address:string;ticket_price:number}[]>([])
  const editAttractions=computed(()=>attractions.value.filter(a=>a.city===plan.value.requirements.destination))
  function selectAttraction(stop:Stop){
    const row=editAttractions.value.find(a=>a.id===Number(stop.attractionId))
    if(!row)return
    stop.attractionId=row.id;stop.name=row.name;stop.address=row.address||'';stop.cost=row.ticket_price
    delete stop.location;delete stop.poiId;delete stop.locationSource
  }
    function catalogContainsPlan(value:Plan){
      if(!catalogLoaded.value||!cities.value.includes(value.requirements.destination))return false
      const rows=attractions.value.filter(a=>a.city===value.requirements.destination)
      return value.days.every(day=>day.stops.every(stop=>rows.some(a=>a.id===stop.attractionId&&a.name===stop.name)||(
        typeof stop.attractionId==='string'&&stop.attractionId.startsWith('ext-')&&['douyin_mcp','amap_mcp','web_search'].includes(stop.factsSource||'')
        &&!!stop.citation_ids?.length&&value.knowledgeSources?.some(source=>source.kind==='tool_attraction'
          &&source.source_id===stop.attractionId&&source.region===value.requirements.destination
          &&source.facts?.name===stop.name&&stop.citation_ids?.includes(source.citation)))))
    }
    const hasPlan=computed(()=>plan.value.days.length>0&&catalogContainsPlan(plan.value))
  const phase=ref('填写需求后开始后端规划')
  const reviewIssues=ref<{severity:string;message:string}[]>([])
  const error=ref('')
  const failureStage=ref('')
  const message=ref('')
  const storageWarning=ref('')
  async function fetchSaved() {
    const {data}=await http.get('/api/plans')
    savedPlans.value=data.filter((d:any)=>isPlan(d.payload)&&d.payload.source!=='example').map((d:any)=>({id:String(d.id),savedAt:d.updated_at,plan:d.payload,status:d.status}))
    if(savedPlans.value.some(entry=>JSON.stringify(entry.plan)===JSON.stringify(plan.value))) lastSavedFingerprint.value=JSON.stringify(plan.value)
  }
  onMounted(async()=>{
    const catalogReady=Promise.all([http.get('/api/public/planning-cities'),http.get('/api/public/attractions')]).then(([c,a])=>{
      cities.value=c.data;attractions.value=a.data;catalogLoaded.value=true
      if(restored&&!catalogContainsPlan(restored)){backendId=null;plan.value=emptyPlan(initial)}
      if(form.value.destination&&!cities.value.includes(form.value.destination))form.value.destination=''
      if(!cities.value.length)catalogError.value='暂无可规划城市，请先由有效的地区管理员创建景点。'
    }).catch(()=>{catalogError.value='目的地目录加载失败，请刷新后重试。'})
    void loadRegions().catch(()=>{})
    void http.get('/api/agent-tools/services').then(({data})=>services.value=data).catch(()=>{})
    try {
      await catalogReady
      const untouched=JSON.stringify(form.value)
      if(!restored&&!restoredForm&&!Object.keys(route.query).length&&can('profile.manage')){
        const {data:prefs}=await http.get('/api/auth/profile')
        if(JSON.stringify(form.value)===untouched){form.value.budget=prefs.budget;form.value.pace=({relaxed:'悠闲慢游',balanced:'舒适适中',packed:'充实探索'} as Record<string,string>)[prefs.pace]||'舒适适中';form.value.interests=[...prefs.interests]}
      }
      await fetchSaved()
      if(backendId&&!savedPlans.value.some(entry=>Number(entry.id)===backendId)){
        try{await http.get('/api/plans/'+backendId)}catch(e:any){if(e.response?.status===404){backendId=null;plan.value=emptyPlan(form.value);lastSavedFingerprint.value='';persistDraft()}}
      }
      if(route.query.plan) {
        const {data}=await http.get('/api/plans/'+encodeURIComponent(String(route.query.plan)))
        if(isPlan(data.payload)&&data.payload.source!=='example') load({id:String(data.id),savedAt:data.updated_at,plan:data.payload})
        else error.value='此攻略不是完整的中国境内行程，无法在规划器中打开'
      }
      if(route.query.run&&/^\d+$/.test(String(route.query.run)))await openHistoryRun(Number(route.query.run))
    } catch(e) {error.value=apiError(e)}
  })
  const currentFingerprint=JSON.stringify(plan.value)
  const lastSavedFingerprint=ref(savedPlans.value.some(entry=>JSON.stringify(entry.plan)===currentFingerprint)?currentFingerprint:'')
  const steps=ref([{id:'planner',name:'旅行统筹',detail:'拆解需求并根据审核意见调整安排',icon:'message'},
    {id:'knowledge',name:'旅行资料检索',detail:'检索本地资料，必要时从实时内容补充同城景点',icon:'search'},
    {id:'destination',name:'景点专家智能体',detail:'仅选择带来源且通过地点校验的景点',icon:'pin'},
    {id:'weather',name:'天气智能体',detail:'查询日期预报与出行提醒',icon:'sun'},
    {id:'transport',name:'交通智能体',detail:'整理转场方案与路线约束',icon:'route'},
    {id:'accommodation',name:'住宿智能体',detail:'推荐住宿区域与选择建议',icon:'home'},
    {id:'budget',name:'预算智能体',detail:'汇总人均费用与预算调整',icon:'wallet'},
    {id:'itinerary',name:'行程智能体',detail:'依赖专业结果编排每日游览',icon:'calendar'},
    {id:'reviewer',name:'证据与方案校验',detail:'核对景点来源、预算、时间及路线',icon:'check'},
    {id:'writer',name:'引用式回复生成',detail:'仅整合审核通过且带来源的方案',icon:'edit'}].map(step=>({...step,status:'pending'})))
  const completed=computed(()=>steps.value.filter(step=>['succeeded','cached'].includes(step.status)).length)
  const currentStage=computed(()=>planningStages.value.filter(step=>step.status==='running').map(step=>step.name).join(' · ')||(running.value?'正在整理旅行计划…':phase.value))
  const blankDay:Day={id:'empty',title:'等待生成行程',stops:[],hotel:0,food:0,transport:0,weather:{label:'暂无预报',low:null,high:null,rain:null}}
  const currentDay=computed(()=>hasPlan.value?(plan.value.days[activeDay.value] ?? plan.value.days[0] ?? blankDay):blankDay)
  const selectedStop=computed(()=>currentDay.value.stops.find(s=>s.id===activeStop.value) ?? currentDay.value.stops[0])
  const total=computed(()=>planTotal(plan.value))
  const limit=computed(()=>plan.value.requirements.budget*plan.value.requirements.people)
  const overBudget=computed(()=>total.value>limit.value)
  const saved=computed(()=>lastSavedFingerprint.value===JSON.stringify(plan.value))
  const mismatch=computed(()=>JSON.stringify(form.value)!==JSON.stringify(plan.value.requirements))
  const progress=computed(()=>Math.round(completed.value/steps.value.length*100))
  const budgetRows=computed(()=>{
    const ledger=plan.value.budgetPlan
    const category:Record<string,string>={'景点门票':'ticket','住宿费用':'hotel','餐饮费用':'food','市内交通':'transport','机动预留':'other'}
    return [
    {label:'景点门票',color:'#6e9de5',value:plan.value.days.reduce((s,d)=>s+d.stops.reduce((n,p)=>n+p.cost,0),0)*plan.value.requirements.people},
    {label:'住宿费用',color:'#70bd91',value:plan.value.days.reduce((s,d)=>s+d.hotel,0)*plan.value.requirements.people},
    {label:'餐饮费用',color:'#ebbd6a',value:plan.value.days.reduce((s,d)=>s+d.food,0)*plan.value.requirements.people},
    {label:'市内交通',color:'#b39adb',value:plan.value.days.reduce((s,d)=>s+d.transport,0)*plan.value.requirements.people},
    {label:'机动预留',color:'#a8b7a4',value:plan.value.days.reduce((s,d)=>s+(d.other||0),0)*plan.value.requirements.people},
  ].map(row=>({...row,value:ledger?.line_items?.length&&!ledger.provenance_stale?Math.round(ledger.line_items.filter(i=>i.category===category[row.label]&&i.included_in_total).reduce((s,i)=>s+(i.amount||0),0)*100)/100:row.value}))
  })
  let stream:AbortController|undefined
  let flashTimer:ReturnType<typeof setTimeout>|undefined
  let runVersion=0
  function flash(text:string) {
    message.value=text
    clearTimeout(flashTimer)
    flashTimer=setTimeout(()=>{message.value=''},3500)
  }
  async function afterDelete(id:number){
    if(backendId===id){backendId=null;plan.value=emptyPlan(form.value);lastSavedFingerprint.value='';activeDay.value=0;activeStop.value='';persistDraft()}
    await fetchSaved();flash('攻略已删除')
  }
  function afterHistoryDelete(result:HistoryDeletion){
    const current=!!result.thread_id&&result.thread_id===conversationId.value
      ||activeRunId.value!==null&&result.run_ids.includes(activeRunId.value)
    try{
      if(result.thread_id)localStorage.removeItem(`tripkit.active-run.${auth.user?.id}.${result.thread_id}`)
    }catch{}
    if(current){
      // 只解除已删除运行的关联，保留当前攻略、已存列表和视图。
      storeRun(null);activeRunId.value=null;conversationId.value='';persistDraft()
    }
    flash(result.message)
  }
  function persistDraft() {
    try { localStorage.setItem(draftKey,JSON.stringify({plan:plan.value,form:form.value,querySignature,backendId,conversationId:conversationId.value,sessionDestination:form.value.destination}));storageWarning.value='' }
    catch { storageWarning.value='浏览器存储不可用，请导出攻略备份。' }
  }
  watch([plan,form],persistDraft,{deep:true})
  function chooseDay(index:number) { activeDay.value=Math.max(0,Math.min(index,plan.value.days.length-1));activeStop.value='' }
  // Active tasks are scoped to the trip, never to the account alone.
  const runStorageKey=()=>`tripkit.active-run.${auth.user?.id}.${conversationId.value}`
  function storeRun(value:number|null){if(!conversationId.value)return;try{if(value===null)localStorage.removeItem(runStorageKey());else localStorage.setItem(runStorageKey(),String(value))}catch{}}
  function resetTripState(clearDestination=true){
    ++historyVersion;historyRequest?.abort();historyOpening.value=false
    ++runVersion;stream?.abort();running.value=false
    conversationId.value='';activeRunId.value=null;backendId=null
    if(clearDestination){form.value.destination='';form.value.notes=''}
    plan.value=emptyPlan(form.value);lastSavedFingerprint.value=''
    activeDay.value=0;activeStop.value='';activeTab.value='itinerary'
    error.value='';failureStage.value='';message.value='';submittedRequest.value='';executionLog.value=[];reviewIssues.value=[]
    phase.value='填写新旅行需求';steps.value.forEach(step=>step.status='pending');persistDraft()
  }
  function destinationChanged(){form.value.notes='';resetTripState(false)}
  watch(()=>route.query,query=>{
    const next=JSON.stringify(Object.fromEntries(Object.entries(query).sort(([a],[b])=>a.localeCompare(b))))
    if(next===querySignature)return
    querySignature=next
    resetTripState()
    if(typeof query.destination==='string')form.value.destination=query.destination
    if(Number(query.days)>0)form.value.days=Math.min(14,Number(query.days))
    if(Number(query.budget)>0)form.value.budget=Number(query.budget)
    if(typeof query.departure==='string')form.value.departure=query.departure
    if(query.plan)void http.get('/api/plans/'+encodeURIComponent(String(query.plan))).then(({data})=>{
      if(querySignature===next&&isPlan(data.payload))load({id:String(data.id),savedAt:data.updated_at,plan:data.payload})
    }).catch(e=>{if(querySignature===next)error.value=apiError(e)})
  },{deep:true})
  function applyResult(data:any){
    if(!isPlan(data.plan))throw new Error('后端攻略结构不完整，请查看运行记录')
    plan.value=data.plan;form.value=clone(data.plan.requirements);backendId=data.document_id;chooseDay(0);activeTab.value='itinerary'
    if(data.plan.agentRunId)activeRunId.value=data.plan.agentRunId
    if(data.plan.conversationId)conversationId.value=data.plan.conversationId
    lastSavedFingerprint.value=JSON.stringify(plan.value);persistDraft();storeRun(null)
    reviewIssues.value=data.plan.review?.issues||[]
    flash(data.quality==='degraded'?'攻略已保存，部分资料待核实':'攻略已生成并保存到个人账号')
  }
  async function cancelGeneration() {
    if(!activeRunId.value)return
    const runId=activeRunId.value,version=runVersion
    try{
      const {data}=await http.post(`/api/agent-runs/${runId}/cancel`)
      if(version!==runVersion)return
      ++runVersion;stream?.abort();running.value=false
      if(data.status==='succeeded'){applyResult(data);phase.value='已生成并保存';return}
      if(data.status==='failed'){storeRun(null);error.value=publicTravelError(data.error);phase.value=error.value;return}
      storeRun(null);phase.value='已停止生成'
      for(const step of steps.value)if(step.status==='running')step.status='cancelled'
      flash(hasPlan.value?'已停止生成，保留原有攻略':'已停止本次生成')
    }
    catch(e){if(version===runVersion)error.value=apiError(e)}
  }
  async function openHistoryRun(id:number):Promise<'result'|'progress'|null>{
    if(saving.value)return null
    historyRequest?.abort();const request=new AbortController();historyRequest=request
    const version=++historyVersion;historyOpening.value=true
    try{
      const {data}=await http.get(`/api/agent-runs/${id}`,{signal:request.signal})
      if(version!==historyVersion)return null
      if(data.guide_document_id===null){flash('攻略已删除，无法打开这条生成历史');return null}
      if(data.plan&&(!isPlan(data.plan)||!catalogContainsPlan(data.plan))){
        flash('该记录的景点资料暂不可用，无法打开攻略');return null
      }
      // Detach only the current browser stream. Other trips keep running on
      // the server; their short-term memory is restored solely by thread_id.
      ++runVersion;stream?.abort();running.value=false
      conversationId.value=data.thread_id||'';activeRunId.value=id;backendId=null
      error.value='';failureStage.value='';executionLog.value=[];reviewIssues.value=[]
      if(data.requirements?.destination)form.value=clone({...defaultRequirements,...data.requirements})
      plan.value=emptyPlan(form.value);lastSavedFingerprint.value=''
      activeDay.value=0;activeStop.value='';activeTab.value='itinerary'
      submittedRequest.value=data.user_input||requestSummary()
      steps.value.forEach(step=>step.status='pending')
      if(data.plan){
        applyResult(data)
        addExecution(`history-result-${id}`,'已打开历史生成攻略','succeeded','result')
        persistDraft();return 'result'
      }
      persistDraft()
      if(['pending','running'].includes(data.status)){
        void followRun(id);return 'progress'
      }
      phase.value=({failed:'该次生成未完成',cancelled:'该次生成已停止',awaiting_input:'该次旅行需要补充需求',awaiting_approval:'该次旅行等待确认'} as Record<string,string>)[data.status]||'历史生成记录'
      if(data.error){
        error.value=publicTravelError(data.error);failureStage.value=executionLabels[data.failure_details?.stage]||''
        addExecution(`history-failure-${id}`,data.error,'failed',data.failure_details?.stage||'writer')
      }else addExecution(`history-${id}`,phase.value,'notice')
      return 'progress'
    }catch(e){if(!request.signal.aborted&&version===historyVersion)flash(apiError(e));return null}
    finally{if(version===historyVersion)historyOpening.value=false}
  }
  async function followRun(runId:number){
    const version=++runVersion;stream?.abort();stream=new AbortController();const signal=stream.signal
    running.value=true;activeRunId.value=runId;storeRun(runId)
    if(!submittedRequest.value)submittedRequest.value=requestSummary()
    let after=0,finished=false
    const receive=({id,event,data}:RunEvent)=>{
      if(version!==runVersion)return
      if(finished||(id&&id<=after))return
      const step=steps.value.find(row=>row.id===data.node)
      const eventKey=String(id||`${event}-${data.node||data.service||executionLog.value.length}-${data.revision||0}`)
      if(event==='started')addExecution(eventKey,'规划任务已开始','running')
      if(event==='node_start')addExecution(eventKey,`正在${executionLabels[data.node]||'执行规划任务'}`,'running',data.node)
      if(event==='node_end')addExecution(eventKey,`${executionLabels[data.node]||'规划步骤'}${data.status==='succeeded'?'已完成':data.status==='failed'?'执行失败':data.status==='interrupted'?'等待补充':'已结束'}${data.duration_ms?' · '+(data.duration_ms/1000).toFixed(1)+' 秒':''}`,data.status,data.node)
      if(event==='node_cached'||event==='node_skipped')addExecution(eventKey,`${executionLabels[data.node]||'规划步骤'}：${event==='node_cached'?'复用本次已有结果':'本次无需查询'}`,'notice',data.node)
      if(event==='tool_status')addExecution(eventKey,`${data.label||'资料查询'}：${data.notice||data.status}`,['available','connected'].includes(data.status)?'succeeded':'notice')
      if(event==='knowledge_retrieval')addExecution(eventKey,`已检索 ${data.count||0} 条可引用资料`,'succeeded')
      if(event==='knowledge_retry'||event==='node_retry'){addExecution(eventKey,data.message||'正在重试暂未完成的查询','running',data.node);if(step)step.status='running'}
      if(event==='node_reflection'){
        addExecution(eventKey,'正在核对问题并调整当前步骤','running',data.node)
        if(step)step.status='running'
      }
      if(event==='node_start'&&step)step.status='running'
      if(event==='node_end'&&step)step.status=data.status
      if(event==='node_cached'&&step)step.status='cached'
      if(event==='decision'){
        phase.value=data.message
        addExecution(eventKey,data.message,'notice')
        if(data.decision==='repair'){for(const row of steps.value)if([...(data.repair_nodes||[]),'reviewer','writer'].includes(row.id))row.status='pending'}
      }
      if(event==='tool_status'){const current=services.value.find(row=>row.service===data.service);if(current)Object.assign(current,data);else services.value.push(data as ExternalService)}
      if(event==='review'){reviewIssues.value=data.issues;addExecution(eventKey,data.passed?'行程审核通过，正在整理回复':'发现待修正项，正在调整行程',data.passed?'succeeded':'running','reviewer')}
      if(event==='result'){applyResult(data);addExecution(eventKey,'攻略已完成并保存','succeeded','result');finished=true;running.value=false;phase.value=data.quality==='degraded'?'已保存 · 部分资料待核实':'已生成并保存'}
      if(['failure','cancelled','auth_error'].includes(event)){const text=publicTravelError(data.message);addExecution(eventKey,text,'failed',data.stage||'writer');failureStage.value=executionLabels[data.stage]||'';if(data.issues)reviewIssues.value=data.issues;error.value=text;finished=true;running.value=false;phase.value=text;storeRun(null)}
      if(event==='awaiting_input'){
        phase.value=data.kind==='approval'?'该次旅行等待确认':'该次旅行需要补充需求'
        addExecution(eventKey,phase.value,'notice');finished=true;running.value=false
      }
      if(id)after=id
    }
    try{
      for(let retry=0;retry<5&&!finished&&!signal.aborted;retry++){
        try{await readRunEvents(runId,after,signal,receive)}catch(e){
          if(signal.aborted)return
          if(e instanceof RunStreamError&&[401,403,404,409,422].includes(e.status))throw e
        }
        if(!finished&&!signal.aborted){
          let data
          try{({data}=await http.get(`/api/agent-runs/${runId}`,{signal}))}
          catch(e:any){
            if(signal.aborted)return
            if([401,403,404,409,422].includes(e.response?.status))throw e
          }
          if(signal.aborted||version!==runVersion)return
          if(data&&data.thread_id!==conversationId.value)throw new Error('旅行会话不匹配，请重新打开对应攻略')
          if(data?.status==='succeeded')receive({id:0,event:'result',data})
          else if(['failed','cancelled'].includes(data?.status))receive({id:0,event:data.status==='failed'?'failure':'cancelled',data:{...data.failure_details,message:data.error||'生成已结束'}})
          else if(['awaiting_input','awaiting_approval'].includes(data?.status))receive({id:0,event:'awaiting_input',data:{kind:data.status==='awaiting_approval'?'approval':'clarification'}})
          else if(retry<4){
            phase.value='进度连接中断，正在恢复…'
            await new Promise<void>(resolve=>{
              const finish=()=>{clearTimeout(timer);signal.removeEventListener('abort',finish);resolve()}
              const timer=setTimeout(finish,1000*(retry+1))
              signal.addEventListener('abort',finish,{once:true})
            })
          }
        }
      }
      if(finished){
        // Refreshing history is ancillary; its timeout must not turn a saved
        // guide into a generation failure or overwrite the actual failure reason.
        try{await fetchSaved()}catch{if(!error.value)flash('攻略已保存，历史列表暂时未能刷新')}
      }
      else if(!signal.aborted)throw new Error('进度连接中断，任务仍可能在后台运行；刷新页面可恢复')
    }catch(e:any){if(!signal.aborted&&version===runVersion){running.value=false;error.value=e.response?apiError(e):e.message||'进度连接失败'}}
    finally{if(version===runVersion)running.value=false}
  }
  async function generate() {
    failureStage.value=''
    error.value=validateRequirements(form.value)
    if(error.value||running.value||saving.value) return
    if(!catalogLoaded.value||!cities.value.some(city=>city.replace(/市$/,'')===form.value.destination.trim().replace(/市$/,''))){error.value='请选择已有景点且已分配有效地区管理员的城市';return}
    if(!can('plan.generate')) {error.value='当前账号没有生成攻略权限';return}
    const req=clone(form.value)
    req.destination=cities.value.find(city=>city.replace(/市$/,'')===req.destination.trim().replace(/市$/,''))||req.destination.trim()
    req.origin=req.origin?.trim()||''
    form.value.destination=req.destination
    submittedRequest.value=requestSummary();executionLog.value=[]
    addExecution('submit','正在提交旅行需求','running')
    running.value=true
    reviewIssues.value=[];phase.value='正在创建后端规划任务';steps.value.forEach(step=>step.status='pending')
    // A submit is a new trip. Only adjustJourney continues an existing one.
    conversationId.value=createUUID();activeRunId.value=null;backendId=null
    plan.value=emptyPlan(req);lastSavedFingerprint.value='';persistDraft()
    const version=++runVersion
    try{const {data}=await http.post('/api/agent-runs',{requirements:req,request_id:createUUID(),conversation_id:conversationId.value});if(version!==runVersion)return;conversationId.value=data.thread_id;persistDraft();await followRun(data.id)}
    catch(e){if(version===runVersion){running.value=false;error.value=apiError(e)}}
  }

  async function adjustJourney(instruction:string){
    if(running.value||saving.value||!instruction.trim())return false
    const version=++runVersion
    error.value=''
    failureStage.value=''
    submittedRequest.value=instruction.trim();executionLog.value=[]
    addExecution('submit','正在恢复本次旅行记忆，处理调整要求','running')
    running.value=true
    try{
      let runId=plan.value.agentRunId
      if(!runId&&backendId){const {data}=await http.get(`/api/agent-runs/for-guide/${backendId}`);if(version!==runVersion)return false;runId=data.id}
      if(!runId){error.value='此攻略尚无可恢复的会话，请先重新生成一次';running.value=false;return false}
      const {data}=await http.post(`/api/agent-runs/${runId}/adjust`,{instruction:instruction.trim(),request_id:createUUID()})
      if(version!==runVersion)return false
      conversationId.value=data.thread_id;persistDraft()
      await followRun(data.id)
      return !error.value
    }catch(e){if(version===runVersion){error.value=apiError(e);running.value=false}return false}
  }
  function touch() {delete plan.value.recommendation;if(plan.value.articleGenerated)delete plan.value.article;delete plan.value.budgetNotice;for(const day of plan.value.days)delete day.planningNotes;plan.value.updatedAt=new Date().toISOString();if(plan.value.source==='agents'){plan.value.quality='degraded';plan.value.warnings=['行程已手动编辑，原智能体审核结论仅适用于生成时的版本。',...(plan.value.warnings||[]).filter(row=>!row.startsWith('行程已手动编辑'))]}}
  async function save() {
    if(running.value||saving.value) return
    if(!isPlan(plan.value)) {error.value='攻略数据不完整，请检查或重新生成后保存';return}
    if(!can('plan.own')) {error.value='当前账号没有保存攻略权限';return}
    saving.value=true
    error.value=''
    const fingerprintBeforeSave=JSON.stringify(plan.value)
    // The server-derived guide duplicates the canonical days/sources. Do not
    // send a second full copy during manual saves; keep all primary evidence.
    const snapshot=clone(plan.value) as Plan&{guide?:unknown}
    delete snapshot.guide
    // The server restores full geometry from its immutable tool snapshot. Keep
    // the request small without discarding the roads stored in the final guide.
    if(snapshot.mapData?.snapshot_id)snapshot.mapData={...snapshot.mapData,points:[],routes:[]}
    for(const day of snapshot.days)if(day.mapData?.snapshot_id)day.mapData={...day.mapData,points:[],routes:[]}
    for(const day of snapshot.days)for(const stop of day.stops){
      if(typeof stop.attractionId==='number'&&stop.image.startsWith('data:')&&!stop.photo){
        stop.image='';stop.imageKind='illustration' // Rehydrated from the database by the server.
      }
    }
    try {
      const {data}=await (backendId?http.put('/api/plans/'+backendId,{payload:snapshot}):http.post('/api/plans',{payload:snapshot}))
      backendId=data.id
      const untouched=JSON.stringify(form.value)
      if(!restored&&!restoredForm&&!Object.keys(route.query).length&&can('profile.manage')){
        const {data:prefs}=await http.get('/api/auth/profile')
        if(JSON.stringify(form.value)===untouched){form.value.budget=prefs.budget;form.value.pace=({relaxed:'悠闲慢游',balanced:'舒适适中',packed:'充实探索'} as Record<string,string>)[prefs.pace]||'舒适适中';form.value.interests=[...prefs.interests]}
      }
      await fetchSaved()
      lastSavedFingerprint.value=fingerprintBeforeSave
      persistDraft()
      flash('攻略已保存')
    } catch(e) { error.value=apiError(e) } finally {saving.value=false}
  }
  async function submit(entry:SavedPlan) {
    if(saving.value) return
    saving.value=true
    error.value=''
    try {await http.post('/api/plans/'+entry.id+'/submit');await fetchSaved();flash('已提交审核')}
    catch(e){error.value=apiError(e)} finally {saving.value=false}
  }
    function load(entry:SavedPlan) {
      if(running.value||saving.value) return
      if(!catalogContainsPlan(entry.plan)){error.value='此攻略的城市尚未开放，或景点缺少可核验的来源，请确认地区管理员与资料状态';return}
    plan.value=clone(entry.plan);form.value=clone(entry.plan.requirements);chooseDay(0)
    ++runVersion;stream?.abort()
    conversationId.value=entry.plan.conversationId||'';activeRunId.value=entry.plan.agentRunId||null
    error.value='';submittedRequest.value='';executionLog.value=[]
    backendId=Number(entry.id)
    lastSavedFingerprint.value=JSON.stringify(plan.value)
  }
  function exportPlan() {
    if(!hasPlan.value)return
    const url=URL.createObjectURL(new Blob([travelDocumentHTML(plan.value,window.location.origin)],{type:'text/html;charset=utf-8'}))
    const a=document.createElement('a');a.href=url;a.download=`${plan.value.requirements.destination}-旅行攻略.html`;a.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  function toggleInterest(value:string) {form.value.interests=form.value.interests.includes(value)?form.value.interests.filter(i=>i!==value):[...form.value.interests,value]}
  const editing=ref(false)
  const editDay=ref<Day|null>(null)
  const editError=ref('')
  function openEdit() {if(!hasPlan.value)return;editDay.value=clone(currentDay.value);editError.value='';editing.value=true}
  function addStop() {
    if(!editDay.value) return
    if(editDay.value.stops.length>=8) {editError.value='每天最多安排 8 个活动';return}
    const row=editAttractions.value[0]
    if(!row){editError.value='该目的地暂无可用的系统景点';return}
    editDay.value.stops.push({id:uid(),attractionId:row.id,name:row.name,description:'',time:'18:00',duration:60,cost:row.ticket_price,image:'/images/planner/place-illustration.svg',address:row.address||'',x:45,y:55})
  }
  function applyEdit() {
    const day=editDay.value
    if(!day) return
    if(!day.title.trim()||(!day.stops.length&&!day.freeDay)||day.stops.some(s=>!s.name.trim())) {editError.value='请填写每日主题和活动名称，每天至少保留一个活动';return}
    if(day.stops.some(s=>!editAttractions.value.some(a=>a.id===s.attractionId&&a.name===s.name)&&!plan.value.days.some(d=>d.stops.some(original=>
      typeof original.attractionId==='string'&&original.attractionId.startsWith('ext-')&&original.attractionId===s.attractionId
      &&original.name===s.name&&original.description===s.description&&original.cost===s.cost&&original.address===s.address)))){
      editError.value='请选择已维护景点，或保留已核验的实时景点；实时事实不能手动改写';return}
    if([day.hotel,day.food,day.transport,...day.stops.flatMap(s=>[s.cost,s.duration])].some(n=>typeof n!=='number'||!Number.isFinite(n)||n<0)) {editError.value='费用和停留时长需为有效的非负数';return}
    if(day.stops.some(s=>!/^([01]\d|2[0-3]):[0-5]\d$/.test(s.time))) {editError.value='请填写有效的活动时间';return}
    if(day.stops.some(s=>{const [h,m]=s.time.split(':').map(Number);return h*60+m+s.duration>1440})) {editError.value='活动结束时间不能超出当天，请调整时间或时长';return}
    const sorted=[...day.stops].sort((a,b)=>a.time.localeCompare(b.time))
    for(let i=0;i<sorted.length-1;i++) {
      const [h,m]=sorted[i].time.split(':').map(Number)
      const [nextH,nextM]=sorted[i+1].time.split(':').map(Number)
      if(h*60+m+sorted[i].duration>nextH*60+nextM) {editError.value='活动时间重叠，请调整开始时间或停留时长';return}
    }
    day.stops=sorted
    if(sorted.length){day.freeDay=false;day.notice=''}
    day.routes=undefined
    day.mapData=undefined
    plan.value.mapData=undefined
    for(const stop of day.stops){delete stop.location;delete stop.poiId;delete stop.locationSource}
    if(plan.value.budgetPlan){
      plan.value.budgetPlan.provenance_stale=true
      delete day.budgetTotal
      day.other=Math.round((day.hotel+day.food+day.transport+day.stops.reduce((s,p)=>s+p.cost,0))*.1*100)/100
    }
    plan.value.days[activeDay.value]=clone(day)
    touch();editing.value=false;activeStop.value='';flash('行程已更新，预算已重新计算')
  }
  function moveStop(index:number,offset:number) {
    const stops=editDay.value?.stops
    if(!stops||index+offset<0||index+offset>=stops.length) return
    const time=stops[index].time
    stops[index].time=stops[index+offset].time
    stops[index+offset].time=time
    ;[stops[index],stops[index+offset]]=[stops[index+offset],stops[index]]
  }
  onMounted(async()=>{
    if(!conversationId.value||route.query.plan)return
    const thread=conversationId.value, destination=form.value.destination
    try{const stored=Number(localStorage.getItem(runStorageKey()));if(!Number.isSafeInteger(stored)||stored<=0)return
      const {data}=await http.get(`/api/agent-runs/${stored}`)
      if(conversationId.value!==thread||form.value.destination!==destination)return
      if(data.thread_id===thread&&data.region===destination)await followRun(stored)
      else storeRun(null)
    }catch{}
  })
  onBeforeUnmount(()=>{++runVersion;++historyVersion;historyRequest?.abort();stream?.abort();clearTimeout(flashTimer)})
  return {conversationId,historyOpening,openHistoryRun,afterHistoryDelete,planningStages,failureStage,destinationChanged,submittedRequest,executionLog,adjustJourney,afterDelete,cities,originCities,catalogLoaded,catalogError,editAttractions,selectAttraction,hasPlan,services,form,plan,savedPlans,submit,saving,activeDay,activeStop,activeTab,running,completed,error:computed(()=>error.value?publicTravelError(error.value):''),message,storageWarning,steps,currentStage:computed(()=>publicTravelText(currentStage.value,'正在整理旅行安排…')),phase:computed(()=>publicTravelText(phase.value)),reviewIssues,currentDay,selectedStop,total,limit,overBudget,saved,mismatch,progress,budgetRows,chooseDay,generate,cancelGeneration,save,load,exportPlan,toggleInterest,editing,editDay,editError,openEdit,addStop,applyEdit,moveStop}
}
