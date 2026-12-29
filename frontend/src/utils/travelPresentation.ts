import type {Day,Plan,Stop,TravelRecommendation} from '@/data/planner'

const internal = /```|Traceback|\b\w*(?:Error|Exception)\b|\b[A-Za-z_]\w*\[\d+\](?:\.\w+)*|\b[a-z]+(?:_[a-z]+)+(?:\.[\w\[\].]+)?|\bE?[a-fA-F0-9]{24,}\b|\b[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\b|\bK\d+-\d+-v\d+\b|取值字段|资料版本|导入版本|\b[A-Z]+(?:_[A-Z]+)+\b/

export function publicTravelText(value:unknown,fallback='相关信息待确认'):string {
  const text=typeof value==='string'?value.trim():''
  if(!text||internal.test(text)||/\b(?:Reviewer|Planner|Destination|Itinerary|Writer|Reflection)(?:执行失败|模型调用失败|模型调用超时)/.test(text))return fallback
  return text.replace(/pgvector/g,'景点资料库').replace(/LangGraph/g,'规划服务').replace(/ReAct/g,'规划调整').replace(/MCP/g,'查询服务')
}
export const publicTravelError=(value:unknown)=>publicTravelText(value,'规划暂未完成，请稍后重试；如仍失败，请调整日期、景点或预算。')
const money=(value:number)=>'¥'+value.toLocaleString('zh-CN',{maximumFractionDigits:2})

export function travelPhoto(day:Day):Stop|undefined {
  return day.stops.find(stop=>{
    const value=stop.image||''
    if(stop.imageKind==='illustration'||value.includes('place-illustration.svg'))return false
    if(/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value))return true
    if(/^\/(?:images|api\/knowledge\/images)\//.test(value)&&!value.includes('\\'))return true
    if(/^\/api\/community\/contributions\/[1-9]\d*\/image$/.test(value))return true
    try{const url=new URL(value);return url.protocol==='https:'&&!url.username&&!url.password}catch{return false}
  })
}

export function travelJourney(plan:Plan):string {
  const origin=publicTravelText(plan.requirements.origin,''),destination=publicTravelText(plan.requirements.destination,'')
  if(!origin||origin.replace(/市$/,'')===destination.replace(/市$/,''))return ''
  const train=plan.railPlan?.options?.[0]
  if(!plan.budgetPlan?.provenance_stale&&train)return `${origin} → ${destination} · 参考车次 ${publicTravelText(train.train_code)} ${train.departure_time}–${train.arrival_time}；往返票价与余票待确认`
  return `${origin} → ${destination} · 首末日预留往返时间，车次与票价待确认`
}

export function travelBudgetNotice(plan:Plan):string {
  if(plan.budgetNotice&&!plan.budgetPlan?.provenance_stale)return publicTravelText(plan.budgetNotice)
  const total=plan.budgetPlan?.line_items?.length&&!plan.budgetPlan.provenance_stale?plan.budgetPlan.estimated_total_cost:
    plan.days.reduce((sum,day)=>sum+(day.budgetTotal??(day.hotel+day.food+day.transport+(day.other||0)+day.stops.reduce((s,stop)=>s+stop.cost,0))*plan.requirements.people),0)
  return `${plan.requirements.people}人合计预估${money(total)}，人均${money(total/plan.requirements.people)}；人均预算${money(plan.requirements.budget)}。未确认费用及购物另计，以实际支付为准。`
}

export function travelRecommendation(plan:Plan):TravelRecommendation|null {
  if(!plan.days?.length||!plan.requirements||!Number.isFinite(plan.requirements.people)||!Number.isFinite(plan.requirements.budget))return null
  const safe=(value:unknown)=>publicTravelText(value,'')
  const req=plan.requirements,people=req.people,stale=!!plan.budgetPlan?.provenance_stale
  const dayCost=(day:Plan['days'][number])=>day.budgetTotal??(day.hotel+day.food+day.transport+(day.other||0)+day.stops.reduce((sum,stop)=>sum+stop.cost,0))*people
  const total=!stale&&plan.budgetPlan?plan.budgetPlan.estimated_total_cost:plan.days.reduce((sum,day)=>sum+dayCost(day),0)
  const origin=safe(req.origin)
  const overview=[`${safe(req.destination)}${req.days}日游`,`${people}人`,...(origin?['从'+origin+'出发']:[]),...(req.interests||[]).map(safe).filter(Boolean).slice(0,2)].join(' · ')
  const days=plan.days.map((day,index)=>{
    const stops=day.stops,weather=day.weather
    const label=safe(weather.label)
    const weatherNote=stale?'':safe(day.planningNotes?.weather)
    let weatherText='预报待更新，户外安排待确认'
    if(weather.low!=null&&weather.high!=null){
      weatherText=`${label} ${weather.low}–${weather.high}℃`
      if(/雷|暴雨|大雨/.test(label)||/雷暴|预报包含大雨/.test(weatherNote))weatherText+=' · 暂停户外打卡'
      else if(/雨/.test(label)||(weather.rain||0)>=60)weatherText+=' · 户外打卡受雨天影响'
      if(weather.high>=35)weatherText+=' · 避开午间户外'
      if(weatherNote.includes('预报最大风速'))weatherText+=' · 大风，避开临水高处'
      if(weather.low<=0)weatherText+=' · 低温，注意保暖防滑'
    }
    const note=stale?'':safe(day.planningNotes?.transport)
    const margin=/(?:余量约|仍余约)([\d.]+)分钟/.exec(note)
    const plannedTransfers=stops.slice(0,-1).map(stop=>publicTravelText(stop.transportToNext,'')).filter(Boolean)
    const transport=note.includes('不足')?'转场时间不足，需调整':plannedTransfers.length?plannedTransfers.join('；'):margin?'最紧转场余约'+margin[1]+'分钟'+(note.includes('估算')?'（含估算）':'')+(Number(margin[1])<15?' · 衔接偏紧':''):stops.length<=1?'无景点间转场':plannedTransfers.length?plannedTransfers.join('；'):'转场耗时待核实，预留候车时间'
    const restaurants=stale?[]:[...new Set((plan.foodAdvice?.daily_meals||[]).filter(meal=>meal.day===index+1).map(meal=>safe(meal.restaurant_name)).filter(Boolean))].slice(0,2)
    const food=(restaurants.length?restaurants.join('、'):'景点周边就餐')+` · 约${money(day.food)} / 人（参考）`
    const description=stops.map(stop=>safe(stop.description)).find(value=>value&&!['暂无景点简介','景点简介暂无已验证资料。'].includes(value))||''
    const sentence=description.split(/[。；;\n]/)[0]||''
    return {day:index+1,route:stops.length?stops.map(stop=>safe(stop.name)):['休息与自由安排'],highlight:sentence.length>32?sentence.slice(0,31)+'…':sentence,
      weather:weatherText,transport,food,cost:`${money(dayCost(day)/people)} / 人`,total:`${people}人合计${money(dayCost(day))}`}
  })
  const hotel=plan.accommodation,quote=stale?null:hotel?.price_calculation
  let lodging=req.days<=1?'单日行程，无需过夜住宿':(safe(hotel?.area)||'住宿区域待定')+` · 预留${money(plan.days.reduce((sum,day)=>sum+day.hotel,0))} / 人 · 酒店待确认`
  if(req.days>1&&quote?.hotel_name){
    lodging=`${safe(quote.hotel_name)} · ${quote.rooms}间 / ${quote.nights}晚 · 合计${money(quote.group_total_cny)}（参考）`
    if(quote.paid_nights_per_room>quote.nights)lodging+=` · 套餐计费${quote.paid_nights_per_room}晚`
  }
  const labels={ticket:'门票',hotel:'住宿',food:'餐饮',transport:'交通',other:'预留'} as const
  const amounts={ticket:0,hotel:0,food:0,transport:0,other:0}
  if(!stale&&plan.budgetPlan?.line_items?.length){
    for(const row of plan.budgetPlan.line_items)if(row.included_in_total)amounts[row.category]+=(row.amount||0)/people
  }else for(const day of plan.days){amounts.ticket+=day.stops.reduce((sum,stop)=>sum+stop.cost,0);amounts.hotel+=day.hotel;amounts.food+=day.food;amounts.transport+=day.transport;amounts.other+=day.other||0}
  const breakdown=Object.entries(amounts).map(([key,value])=>labels[key as keyof typeof labels]+' '+money(value)).join(' · ')
  const tips=[]
  if(req.dietary_constraints?.length)tips.push('忌口：'+req.dietary_constraints.map(safe).filter(Boolean).join('、')+'，点餐前确认食材')
  const unknown=plan.days.flatMap(day=>day.stops).filter(stop=>stop.costKnown===false).map(stop=>safe(stop.name))
  if(unknown.length)tips.push('门票价格待确认（另计）：'+unknown.slice(0,2).join('、')+(unknown.length>2?`等${unknown.length}处`:''))
  const confirm=[]
  if(plan.days.some(day=>day.stops.some(stop=>!stop.opening_hours)))confirm.push('预约与开放时间')
  if(req.days>1)confirm.push('酒店房态及额外收费')
  if(origin&&origin.replace(/市$/,'')!==req.destination.replace(/市$/,''))confirm.push('往返车次与票价')
  if(plan.review?.semantic_review_status==='unavailable')confirm.push('完整行程需复核')
  if(confirm.length)tips.push('待确认：'+confirm.join('、')+'；未知费用另计')
  return {overview,days,lodging,budget:`人均约${money(total/people)} · ${people}人合计约${money(total)} · 预算${money(req.budget)} / 人`,breakdown,tips}
}

export function travelArticle(plan:Plan):string {
  if(plan.article&&!plan.articleGenerated)return plan.article
  const result=travelRecommendation(plan)
  if(!result)return ''
  const lines=[result.overview,'预算：'+result.budget,result.breakdown,'住宿：'+result.lodging]
  const journey=travelJourney(plan)
  if(journey)lines.push('往返：'+journey)
  for(const day of result.days){
    lines.push('',`第${day.day}天 · ${day.cost}`,day.route.join(' → '))
    if(day.highlight)lines.push('亮点：'+day.highlight)
    lines.push('天气：'+day.weather,'交通：'+day.transport,'用餐：'+day.food)
  }
  lines.push('',...result.tips.map(tip=>'• '+tip))
  return lines.join('\n')
}

export function travelDocument(plan:Plan):string {
  return [publicTravelText(plan.title,'旅行攻略'),travelArticle(plan)].filter(Boolean).join('\n\n')
}

export function travelDocumentHTML(plan:Plan,origin:string):string {
  const escape=(value:unknown)=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]!))
  const result=travelRecommendation(plan)
  const first=plan.days.map(travelPhoto).find(Boolean)
  const photos={...plan.media,scenic:plan.media?.scenic||(first?{url:first.image,name:first.name}:undefined)}
  const gallery=(['scenic','hotel','food'] as const).map(category=>{
    const photo=photos[category],label={scenic:'景点',hotel:'酒店',food:'美食'}[category]
    let src=new URL(`/images/planner/${category}-reference.svg`,origin).href
    const value=photo?.url||''
    if(/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value))src=value
    else if(/^\/(?:images|api\/knowledge\/images)\//.test(value)&&!value.includes('\\'))src=new URL(value,origin).href
    else {try{const url=new URL(value);if(url.protocol==='https:'&&!url.username&&!url.password)src=url.href}catch{}}
    return `<figure><img src="${escape(src)}" alt="${escape(photo?.name||label+'参考插画')}"><figcaption>${escape(label)} · ${escape(publicTravelText(photo?.name,label+'参考'))}</figcaption></figure>`
  }).join('')
  let body=''
  if(plan.article&&!plan.articleGenerated)body=`<div class="custom">${escape(publicTravelText(plan.article,''))}</div>`
  else if(result){
    const journey=travelJourney(plan)
    body=`<p class="meta">${escape(result.overview)}</p><section class="gallery">${gallery}</section><section class="essentials"><strong>${escape(result.budget)}</strong><p>${escape(result.breakdown)}</p><p>${escape(result.lodging)}</p>${journey?`<p>${escape(journey)}</p>`:''}</section>`
    body+=result.days.map((day,index)=>`<section class="day"><header><h2>第${day.day}天</h2><span>${escape(day.cost)}</span></header><p class="route">${plan.days[index].stops.map(stop=>`${escape(stop.time)} ${escape(publicTravelText(stop.name))}`).join(' → ')||'休息与自由安排'}</p>${day.highlight?`<p class="meta">${escape(day.highlight)}</p>`:''}<p>天气 · ${escape(day.weather)}</p><p>交通 · ${escape(day.transport)}</p><p>用餐 · ${escape(day.food)}</p></section>`).join('')
    body+=`<ul>${result.tips.map(tip=>`<li>${escape(tip)}</li>`).join('')}</ul>`
  }
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${escape(publicTravelText(plan.title,'旅行攻略'))}</title><style>*{box-sizing:border-box}body{margin:0;background:#f2f5ee;color:#49624c;font:14px/1.8 system-ui,"Microsoft YaHei",sans-serif}main{max-width:780px;margin:25px auto;padding:28px;background:white;border-radius:16px}h1{font-size:24px;font-weight:550}h2{font-size:16px;margin:0}p{margin:5px 0}.meta{color:#85947e;font-size:12px}.gallery{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:18px 0}figure{margin:0;min-width:0}img{width:100%;height:145px;object-fit:cover;border-radius:10px}figcaption{font-size:11px;color:#7b9075;margin-top:5px}.essentials{background:#f1f6ee;border-radius:10px;padding:16px;margin:15px 0}.essentials p{font-size:12px;color:#7b8a71}.day{border:1px solid #e2e9de;border-radius:10px;padding:16px;margin-top:14px;break-inside:avoid}.day header{display:flex;justify-content:space-between;align-items:center}.day header span{font-size:12px;color:#6c8a60}.day p{font-size:12px}.route{font-weight:500;color:#3b6544}ul{font-size:11px;color:#8a987f;padding-left:18px}.custom{white-space:pre-wrap}@media(max-width:600px){main{margin:0;padding:18px;border-radius:0}img{height:105px}.gallery{gap:7px}}@media print{body{background:white}main{margin:0;padding:0;max-width:none}.gallery{break-inside:avoid}}</style></head><body><main><h1>${escape(publicTravelText(plan.title,'旅行攻略'))}</h1>${body}</main></body></html>`
}


export function publicTicket(stop: {cost?:number;costKnown?:boolean;costStatus?:string}) {
  if (stop.costKnown===false || stop.costStatus==='unknown' || stop.cost==null) return '门票待核实'
  if (stop.costStatus==='estimate') return `门票估算 ¥${stop.cost}`
  if (stop.cost===0 && stop.costStatus==='verified_reference') return '门票免费（资料参考）'
  return `参考门票 ¥${stop.cost}`
}
