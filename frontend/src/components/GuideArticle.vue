<script setup lang="ts">
import {computed,ref} from 'vue'
import type {Plan} from '@/data/planner'
import {dayDate} from '@/data/planner'
import {publicTicket,publicTravelText,travelJourney,travelPhoto,travelRecommendation} from '@/utils/travelPresentation'
import GuidePhoto from '@/components/GuidePhoto.vue'
import GuideMedia from '@/components/GuideMedia.vue'
import CityArtwork from '@/components/CityArtwork.vue'
import AppIcon from '@/components/AppIcon.vue'
import {mediaSourceURL} from '@/utils/media'
const props=defineProps<{plan:Plan;selectable?:boolean;editable?:boolean;busy?:boolean}>()
const emit=defineEmits<{selectDay:[index:number];editDay:[index:number]}>()
const custom=computed(()=>!!props.plan.article&&!props.plan.articleGenerated)
const paragraphs=computed(()=>custom.value?(props.plan.article||'').split(/\n\s*\n/).map(value=>publicTravelText(value,'')).filter(Boolean):[])
const recommendation=computed(()=>custom.value?null:travelRecommendation(props.plan))
const journey=computed(()=>recommendation.value?travelJourney(props.plan):'')
const scenicPhoto=computed(()=>{
  if(props.plan.media?.scenic)return props.plan.media.scenic
  const stop=props.plan.days.map(travelPhoto).find(Boolean)
  return stop?{url:stop.image,name:stop.name,source_url:stop.photo?.source_url||stop.imageSource}:undefined
})
const weatherNumber=(value:number)=>Number.isInteger(value)?String(value):String(Number(value.toFixed(1)))
const weatherDetails=(index:number,planningNote='')=>{
  const weather=props.plan.days[index]?.weather
  if(!weather)return '预报资料待核实'
  const temperature=weather.low!=null&&weather.high!=null?` · ${weatherNumber(weather.low)}–${weatherNumber(weather.high)}℃`:''
  const rain=weather.rain!=null?` · 降雨概率 ${weatherNumber(weather.rain)}%`:''
  const wind=weather.wind_kmh!=null?` · 最大风速 ${weatherNumber(weather.wind_kmh)} km/h`:''
  const source=weather.source==='weather_mcp'?'阿里云天气预报 MCP':weather.source==='openweather_fallback'?'备用天气预报':'天气预报'
  const advisories=planningNote.match(/暂停户外打卡|户外打卡受雨天影响|避开午间户外|大风，避开临水高处|低温，注意保暖防滑/g)||[]
  const safety=advisories.length?` · ${[...new Set(advisories)].join('；')}`:''
  return `${publicTravelText(weather.label,'暂无预报')}${temperature}${rain}${wind} · ${source}${safety}`
}
const days=computed(()=>recommendation.value?.days.map((day,index)=>({...day,
  date:dayDate(props.plan.requirements.departure,index),photo:travelPhoto(props.plan.days[index]),
  stops:props.plan.days[index].stops,
  weather:weatherDetails(index,day.weather),
  transport:day.transport,
  food:degraded.value.some(value=>value.includes('美食'))?'暂未取得实时美食数据，餐厅与价格待核实':day.food,
  journey:(props.plan.days[index].journey||[]).map(leg=>`${leg.start_time}–${leg.end_time} ${publicTravelText(leg.activity_name)}`).join(' · '),
}))||[])
const degraded=computed(()=>props.plan.degraded||[])
const visibleDegraded=computed(()=>degraded.value.filter(value=>value!=='景点图片查询暂不可用，已使用城市插画兜底'))
const expandedDescriptions=ref<Record<string,boolean>>({})
function descriptionKey(stop:{id?:string|number;name:string}){return String(stop.id||stop.name)}
function toggleDescription(key:string){
  expandedDescriptions.value={...expandedDescriptions.value,[key]:!expandedDescriptions.value[key]}
}
const budgetRows=computed(()=>{
  const labels={transport:'交通',hotel:'住宿',ticket:'门票',food:'餐饮',other:'预留'}
  const amounts:Record<string,number>={transport:0,hotel:0,ticket:0,food:0,other:0}
  const lines=props.plan.budgetPlan?.line_items||[]
  if(lines.length&&!props.plan.budgetPlan?.provenance_stale){for(const row of lines)if(row.included_in_total&&row.amount!=null)amounts[row.category]+=row.amount}
  else for(const day of props.plan.days){amounts.hotel+=day.hotel*props.plan.requirements.people;amounts.food+=day.food*props.plan.requirements.people;amounts.transport+=day.transport*props.plan.requirements.people;amounts.other+=(day.other||0)*props.plan.requirements.people;amounts.ticket+=day.stops.reduce((sum,stop)=>sum+stop.cost*props.plan.requirements.people,0)}
  const rows:{key:string;label:string;amount:number|null}[]=Object.entries(labels).map(([key,label])=>({key,label,amount:amounts[key]}))
  const knownTransport=!props.plan.budgetPlan?.provenance_stale&&lines.some(row=>row.category==='transport'&&row.included_in_total&&row.amount!=null)
  if(!knownTransport&&!amounts.transport&&degraded.value.some(value=>value.includes('交通')))rows.find(row=>row.key==='transport')!.amount=null
  if(degraded.value.some(value=>value.includes('住宿')))rows.find(row=>row.key==='hotel')!.amount=null
  return rows.filter(row=>row.amount==null||row.amount>0||row.key==='ticket')
})
const foodCards=computed(()=>props.plan.foodAdvice?.daily_meals||[])
const sourceRows=computed(()=>((props.plan as any).knowledgeSources||[]).filter((row:any)=>row.cited&&row.url&&mediaSourceURL(row.url)).slice(0,12))
const currency=(value:number|null)=>value==null?'待核实':'¥'+value.toLocaleString('zh-CN',{maximumFractionDigits:2})
const realStop=(stop:any)=>stop.imageKind!=='illustration'&&!!travelPhoto({stops:[stop]} as any)
const groundingNotice=computed(()=>publicTravelText(props.plan.grounding?.notice,'景点事实以景点资料库及已核验来源为准；缺失信息待核实。'))
</script>
<template>
  <article v-if="custom||recommendation" class="guide-article-body" aria-label="攻略正文">
    <template v-if="custom"><p v-for="(paragraph,index) in paragraphs" :key="index" class="custom-paragraph">{{paragraph}}</p></template>
    <template v-else-if="recommendation">
      <p v-if="visibleDegraded.length||plan.quality==='degraded'&&!degraded.length" class="degraded-note" role="status">部分实时数据暂缺<span v-if="visibleDegraded.length"> · {{visibleDegraded.slice(0,3).map(value=>publicTravelText(value,'部分数据暂缺')).join('；')}}</span></p>
      <section class="guide-cover" aria-label="行程封面">
        <GuideMedia v-if="scenicPhoto" category="scenic" :photo="scenicPhoto"/>
        <CityArtwork v-else :city="plan.requirements.destination" :area="plan.days[0]?.stops[0]?.name"/>
        <div class="cover-caption"><span>{{publicTravelText(plan.requirements.destination)}}</span><strong>{{plan.requirements.days}} 日 · {{plan.requirements.people}} 人</strong></div>
      </section>
      <section class="quick-strip" aria-label="行程速览"><b>{{plan.requirements.days}} 天</b><span>人均 {{recommendation.budget.split('·')[0]?.replace('人均约','').trim()||'待核实'}}</span><span v-for="item in plan.requirements.interests.slice(0,3)" :key="item" class="highlight-tag">{{publicTravelText(item)}}</span><span v-if="!plan.requirements.interests.length" class="highlight-tag">{{publicTravelText(plan.requirements.pace,'舒适适中')}}</span></section>
      <section v-for="(day,index) in days" :key="day.day" class="recommendation-day">
        <header><div class="day-identity"><b>{{String(day.day).padStart(2,'0')}}</b><h3>第{{day.day}}天<small>{{day.date}}</small></h3></div><span class="day-cost">{{day.cost}}</span></header>
        <p v-if="day.highlight" class="recommendation-highlight">{{publicTravelText(day.highlight)}}</p>
        <div v-if="day.stops.length" class="stop-list"><article v-for="stop in day.stops" :key="stop.id||stop.name" class="stop-card">
          <div class="stop-visual"><GuidePhoto v-if="realStop(stop)" :stop="stop"/><div v-else class="art-wrap"><CityArtwork :city="plan.requirements.destination" :area="stop.area||stop.name"/><small>CityArtwork 城市插画</small></div></div>
          <div class="stop-copy"><small class="stop-time">{{publicTravelText(stop.time,'时段待核实')}} · {{stop.duration?`约 ${stop.duration} 分钟`:'时长待核实'}}</small><h4>{{publicTravelText(stop.name)}}</h4><p>{{publicTravelText(stop.description,'景点介绍待核实')}}</p><button v-if="(stop.description||'').length>30" type="button" class="description-toggle" :aria-expanded="!!expandedDescriptions[descriptionKey(stop)]" @click="toggleDescription(descriptionKey(stop))">{{expandedDescriptions[descriptionKey(stop)]?'收起':'展开详情'}}</button><div class="fact-badges"><span>{{publicTicket(stop)}}</span><span>停留 {{stop.duration||'待核实'}} 分钟</span><span>{{publicTravelText(stop.transportToNext,'交通待核实')}}</span></div></div>
          <p v-if="expandedDescriptions[descriptionKey(stop)]" class="expanded-description">{{publicTravelText(stop.description,'景点介绍待核实')}}</p>
        </article></div><div v-else class="empty-day"><CityArtwork :city="plan.requirements.destination"/><p>休息与自由安排</p></div>
        <div class="recommendation-facts"><p><AppIcon name="cloud" :size="13"/><span>{{publicTravelText(day.weather)}}</span></p><p><AppIcon name="route" :size="13"/><span>{{publicTravelText(day.transport)}}</span></p><p><AppIcon name="meal" :size="13"/><span>{{publicTravelText(day.food)}}</span></p><p v-if="day.journey"><AppIcon name="plane" :size="13"/><span>{{day.journey}}</span></p></div>
        <footer v-if="selectable||editable"><button v-if="selectable" type="button" :aria-label="`查看第${day.day}天路线`" @click="emit('selectDay',index)"><AppIcon name="route" :size="12"/>查看路线</button><button v-if="editable" type="button" :disabled="busy" :aria-label="`编辑第${day.day}天行程`" @click="emit('editDay',index)"><AppIcon name="edit" :size="12"/>编辑</button></footer>
      </section>
      <section class="structured-section budget-section" aria-label="预算明细"><h3>预算明细</h3><table><thead><tr><th>项目</th><th>团队参考金额</th><th>人均参考</th></tr></thead><tbody><tr v-for="row in budgetRows" :key="row.key"><th>{{row.label}}</th><td>{{currency(row.amount)}}</td><td>{{currency(row.amount==null?null:row.amount/plan.requirements.people)}}</td></tr><tr class="budget-total"><th>合计</th><td>{{plan.budgetPlan?currency(plan.budgetPlan.estimated_total_cost):recommendation.budget.split('·')[1]?.trim()||'待核实'}}</td><td>{{publicTravelText(recommendation.budget.split('·')[0])}}</td></tr></tbody></table><p>{{publicTravelText(recommendation.breakdown)}}</p></section>
      <section class="small-cards" aria-label="美食与住宿建议"><article class="structured-section"><h3>美食</h3><div v-for="(meal,index) in foodCards.slice(0,6)" :key="index" class="small-card"><b>{{publicTravelText(meal.restaurant_name||meal.meal_guidance||meal.meal_type,'餐饮信息待核实')}}</b><span>{{publicTravelText(meal.meal_type,'餐次待核实')}}</span><small>{{meal.estimated_cost_per_person!=null?`人均参考 ¥${meal.estimated_cost_per_person}`:'价格待核实'}}</small></div><p v-if="!foodCards.length">{{degraded.some(value=>value.includes('美食'))?'暂未取得实时数据':'餐厅与菜品待核实'}}</p></article><article class="structured-section"><h3>住宿</h3><GuideMedia v-if="plan.media?.hotel" category="hotel" :photo="plan.media.hotel"/><p>{{degraded.some(value=>value.includes('住宿'))?'暂未取得实时住宿数据，酒店与价格待核实':publicTravelText(recommendation.lodging)}}</p></article></section>
      <section class="structured-section tips-section" aria-label="出行贴士"><h3>出行贴士</h3><ul><li v-for="(tip,index) in recommendation.tips" :key="index">{{publicTravelText(tip)}}</li><li v-if="journey">{{journey}}</li></ul></section>
      <section v-if="sourceRows.length" class="source-section" aria-label="资料来源"><h3>资料来源</h3><a v-for="source in sourceRows" :key="source.citation" :href="mediaSourceURL(source.url)" target="_blank" rel="noopener noreferrer">{{publicTravelText(source.title,'已核验资料')}} ↗</a><p>{{groundingNotice}}</p></section>
    </template>
  </article>
</template>
<style scoped>
.guide-article-body{padding:3px 0 14px;color:#52695c;font-size:14px;line-height:1.65;overflow-wrap:anywhere;container-type:inline-size}.guide-article-body p{margin:0}.recommendation-overview{color:#84978a;font-size:13px;margin-bottom:12px!important}.trip-gallery{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px;margin:0 0 16px}.trip-essentials{padding:15px;background:#f1f6f0;border:1px solid #e0e9df;border-radius:12px;margin-bottom:18px;display:grid;gap:9px}.trip-essentials>p,.trip-budget{display:flex;gap:9px;align-items:flex-start}.trip-essentials svg{flex-shrink:0;color:#72917b;margin-top:3px}.trip-budget h3{font-size:15px;color:#315f46;font-weight:600;line-height:1.65;margin:0}.trip-budget p{font-size:12px;color:#829381;margin-top:4px}.trip-essentials>p{font-size:13px;color:#71826e}.recommendation-day{border:1px solid #e4eae3;border-radius:12px;padding:14px;margin-bottom:12px;background:#fff}.recommendation-day>header{display:flex;justify-content:space-between;gap:10px;align-items:center;margin-bottom:13px}.day-identity{display:flex;gap:10px;align-items:center}.day-identity>b{font-size:28px;font-weight:400;letter-spacing:-1px;color:#9eb49b;line-height:1}.day-identity h3{font-size:14px;font-weight:600;color:#35543e;margin:0}.day-identity h3 small{display:block;font-size:12px;color:#96a28f;font-weight:400}.day-cost{font-size:13px;color:#658361;white-space:nowrap}.day-story{display:grid;gap:14px;align-items:start}.day-story.with-photo{grid-template-columns:112px minmax(0,1fr)}.day-story :deep(.guide-photo){width:100%;min-width:0}.day-story :deep(.guide-photo img){height:112px;border-radius:8px}.day-story :deep(figcaption){font-size:11px;gap:3px;padding-top:4px;line-height:1.45}.day-route{min-width:0}.recommendation-route{margin:0;padding:0;list-style:none;display:grid;gap:9px}.recommendation-route li{display:flex;gap:9px;align-items:baseline;position:relative}.recommendation-route li+li:before{content:'';position:absolute;height:8px;width:1px;background:#d9e5d6;left:15px;top:-9px}.recommendation-route time{font-size:12px;color:#94a18a;flex:0 0 32px;font-variant-numeric:tabular-nums}.recommendation-route strong{font-weight:500;color:#3d5f45;font-size:14px;line-height:1.6}.recommendation-highlight{color:#8b9987;font-size:12px;margin-top:8px!important}.free-day{color:#879780;font-size:14px}.recommendation-facts{margin-top:12px;padding-top:10px;border-top:1px solid #f0f3ee;display:grid;gap:5px;font-size:13px;color:#83917d}.recommendation-facts p{display:flex;gap:8px;align-items:flex-start}.recommendation-facts svg{flex-shrink:0;margin-top:2px;color:#9bac93}.recommendation-day footer{display:flex;justify-content:flex-end;gap:15px;margin-top:10px}.recommendation-day footer button{display:flex;gap:4px;align-items:center;font:inherit;font-size:12px;color:#72916c;background:none;border:0;padding:3px 0;cursor:pointer}.recommendation-day footer button:disabled{opacity:.5;cursor:wait}.recommendation-day footer button:focus-visible{outline:2px solid #6b9872;outline-offset:4px}.recommendation-tips{margin:14px 0 0;padding-left:15px;display:grid;gap:5px;color:#93a08b;font-size:12px}.custom-paragraph{margin-bottom:16px!important;white-space:pre-wrap}@container(min-width:700px){.day-story.with-photo{grid-template-columns:180px minmax(0,1fr)}.day-story :deep(.guide-photo img){height:130px}.recommendation-facts{grid-template-columns:1fr 1fr;column-gap:20px}.recommendation-day{padding:18px}}@container(max-width:330px){.day-story.with-photo{grid-template-columns:86px minmax(0,1fr);gap:10px}.day-story :deep(.guide-photo img){height:94px}.recommendation-route li{gap:5px}.recommendation-route time{flex-basis:29px;font-size:11px}.recommendation-day{padding:11px}.trip-essentials{padding:12px}}
</style>
<style scoped>
.degraded-note{padding:9px 12px;margin:0 0 14px!important;border-radius:9px;background:#fff8e8;color:#98723c;font-size:13px}
.guide-cover{height:clamp(190px,34vw,310px);position:relative;overflow:hidden;border-radius:16px;margin-bottom:14px;background:#e8efe4}
.guide-cover :deep(.trip-photo){height:100%}.guide-cover :deep(.trip-photo>div){height:100%;aspect-ratio:auto;border-radius:0}.guide-cover :deep(.trip-photo figcaption){position:absolute;right:14px;top:10px;background:#fffE;padding:4px 8px;border-radius:8px}
.guide-cover :deep(.city-artwork){height:100%}.cover-caption{position:absolute;left:0;right:0;bottom:0;display:flex;justify-content:space-between;align-items:end;padding:32px 18px 14px;color:#fff;background:linear-gradient(transparent,#1d3029b8);pointer-events:none}.cover-caption span{font-size:22px;font-weight:600}.cover-caption strong{font-size:13px}
.quick-strip{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 14px;margin-bottom:18px;border:1px solid #e6ece2;border-radius:12px;background:#f9fbf7;color:#667866}.quick-strip>b{font-size:17px;color:#345f43}.highlight-tag{border-radius:999px;background:#edf4ea;padding:3px 9px;font-size:12px}
.stop-list{display:grid;gap:10px}.stop-card{display:grid;grid-template-columns:minmax(0,34%) minmax(0,1fr);gap:13px;align-items:center;padding:10px;border:1px solid #eef1eb;border-radius:11px;background:#fff;min-height:148px;box-sizing:border-box}.stop-visual{position:relative;min-width:0;width:100%;overflow:hidden;border-radius:8px;aspect-ratio:4/3;background:#edf2e7}.stop-visual :deep(.guide-photo){display:block;position:absolute;inset:0;width:100%;max-width:none;height:100%;margin:0;overflow:hidden}.stop-visual :deep(.guide-photo img){display:block;width:100%;max-width:100%;height:100%;min-height:0;object-fit:cover;border-radius:0}.stop-visual :deep(.guide-photo figcaption){position:absolute;left:5px;right:5px;bottom:5px;padding:3px 6px;border-radius:5px;background:#ffffffdf;font-size:11px}.stop-visual :deep(.city-artwork){position:absolute;inset:0;width:100%;height:100%;min-height:0}.art-wrap{position:absolute;inset:0;min-width:0;overflow:hidden}.art-wrap>small{position:absolute;left:5px;bottom:5px;padding:2px 5px;border-radius:4px;background:#ffffffdf;font-size:10px;color:#73816f}.stop-copy{min-width:0;padding-left:7px;display:flex;flex-direction:column;justify-content:center}.stop-time{font-size:12px;color:#899887}.stop-copy h4{margin:4px 0;font-size:15px;color:#365a41}.stop-copy>p{font-size:13px;color:#788578;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.expanded-description{grid-column:1/-1;margin:0!important;padding:9px 8px 2px;border-top:1px solid #eef1eb;color:#788578;font-size:13px;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere}.description-toggle{align-self:flex-start;margin-top:3px;padding:0;background:none;color:#688b6c;font:inherit;font-size:12px;line-height:1.4;cursor:pointer}.description-toggle:focus-visible{outline:2px solid #6b9872;outline-offset:3px;border-radius:2px}.fact-badges{display:flex;gap:5px;flex-wrap:wrap;margin-top:8px}.fact-badges span{padding:3px 6px;border-radius:5px;background:#f2f6ef;color:#778b70;font-size:11px}
.empty-day{display:grid;grid-template-columns:130px 1fr;align-items:center;gap:14px}.empty-day :deep(.city-artwork){height:95px;border-radius:8px}.structured-section{min-width:0;border:1px solid #e6ece4;border-radius:12px;padding:15px;background:#fff}.structured-section h3,.source-section h3{margin:0 0 10px;font-size:15px;color:#385a40}.budget-section{margin-top:16px}.budget-section table{width:100%;border-collapse:collapse;text-align:left;font-size:13px}.budget-section th,.budget-section td{padding:8px 5px;border-bottom:1px solid #edf1eb}.budget-section td{text-align:right;font-variant-numeric:tabular-nums}.budget-total{font-weight:600;color:#41694b}.budget-section>p,.structured-section>p{font-size:12px;color:#829080;margin-top:9px!important}.small-cards{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}.small-card{display:grid;grid-template-columns:1fr auto;gap:3px 7px;padding:8px 0;border-top:1px solid #eff2ed;font-size:12px}.small-card b{color:#4c684f}.small-card span,.small-card small{color:#899588}.small-card small{grid-column:1/-1}.structured-section :deep(.trip-photo>div){aspect-ratio:4/3}.tips-section{margin-top:12px}.tips-section ul{margin:0;padding-left:18px;display:grid;gap:6px;color:#71816f;font-size:13px}.source-section{display:grid;gap:7px;margin-top:15px;padding:12px 3px;border-top:1px solid #e8ede5}.source-section h3{margin:0}.source-section a{width:fit-content;color:#6d8b70;text-decoration:underline;font-size:12px}.source-section p{margin:0!important;color:#94a091;font-size:11px}
@media(max-width:600px){.trip-gallery{grid-template-columns:1fr 1fr}.guide-cover{height:210px;border-radius:12px}.cover-caption span{font-size:19px}.stop-card{grid-template-columns:minmax(0,34%) minmax(0,1fr);gap:9px;padding:8px;min-height:136px}.stop-copy{padding-left:4px}.stop-copy>p{-webkit-line-clamp:2}.fact-badges{gap:4px}.fact-badges span{font-size:10px}.small-cards{grid-template-columns:1fr}.empty-day{grid-template-columns:105px 1fr}}
</style>
