import type { AMapData } from '@/api/amap'
export interface BudgetEvidence {provider:string;label:string;tool:string;record_id:string;field:string;quoted_amount:number|null;fetched_at?:string|null;url?:string|null;citation_id?:string|null;note:string}
export interface BudgetLineItem {id:string;category:'hotel'|'food'|'ticket'|'transport'|'other';day:number;date:string;item_name:string;amount:number|null;source:'verified_reference'|'estimate'|'mixed'|'unknown';included_in_total:boolean;formula:string;evidence:BudgetEvidence[];notice:string}
export interface BudgetPlan {estimated_total_cost:number;line_items?:BudgetLineItem[];provenance_stale?:boolean;calculation_notes?:string[];advice_notice?:string|null}
export interface Requirements { dietary_constraints?:string[]; origin?:string; destination:string; departure:string; days:number; people:number; budget:number; pace:string; interests:string[]; notes:string }
export interface Stop { photo?:{author?:string;taken_on?:string|null;contribution_id?:number;id:string;url:string;source_url:string;caption:string;provider:string;fetched_at:string}; citation_ids?:string[];opening_hours?:string;contact_phone?:string;factsSource?:string;durationSource?:string;transportToNext?:string;area?:string; id:string; attractionId?:number|string; name:string; description:string; time:string; duration:number; cost:number; costKnown?:boolean;costStatus?:'verified_reference'|'estimate'|'unknown'; image:string;imageKind?:string;imageSource?:string;sourceUrl?:string; x:number; y:number; address:string; location?:[number,number]; poiId?:string; locationSource?:'amap_mcp'|'database' }
export interface Day { planningNotes?:{weather:string;transport:string;food:string;budget:string}; journey?:{activity_name:string;start_time:string;end_time:string;location:string;notes:string}[]; freeDay?:boolean; notice?:string; id:string; title:string; stops:Stop[]; hotel:number; food:number; transport:number; other?:number; budgetTotal?:number; weather:{ label:string; low:number|null; high:number|null; rain:number|null; wind_kmh?:number|null; source?:string }; routes?:{from:string;to:string;minutes:number;mode:string;estimated:boolean}[]; mapData?:AMapData }
export interface ExternalService { service:string;label:string;status:string;notice:string;fetched_at:string;transport?:string;tools?:string[];responses?:{tool:string;text:string}[] }
export interface KnowledgeEvidence { kind?:string;url?:string;provider?:string;verified_at?:string; facts?:{video_description?:string;name:string;address:string;description:string;opening_hours?:string;ticket_price?:number|null};filename?:string;provenance?:{author?:string;contribution_id?:number;kind?:string;filename?:string;document_title?:string;document_revision?:number;excerpt?:string;sources?:{provider:string;url:string;fetched_at?:string}[];collected_at?:string;photo?:{source_url:string}}; channel?:'text'|'image';model?:string;image_id?:number;page?:number|null; citation:string;source_id:number|string;title:string;region:string;revision:number;text:string;similarity?:number;cited:boolean }
export interface RailPlan {status:string;origin:string;destination:string;date:string;fetched_at?:string;notice:string;sale_window_notice?:string;booking_url:string;options:{train_code:string;origin:string;destination:string;departure_time:string;arrival_time:string;seats:Record<string,unknown>|unknown[];date:string}[]}
export interface HotelRecommendation {id:string;name:string;city:string;package_name:string;price_cny:number;price_kind:'package_reference'|'nightly_reference';package_nights:number|null;valid_until:string;source:string;fetched_at:string;date_verified:boolean;notice:string}
export interface HotelCalculation {hotel_id:string;hotel_name:string;rooms:number;nights:number;units_per_room:number;paid_nights_per_room:number;group_total_cny:number;per_person_total_cny:number;per_person_night_cny:number;notice:string}
export interface AccommodationAdvice {area:string;type:string;reasons:string[];advice:string;hotels?:HotelRecommendation[];selected_hotel_id?:string;price_calculation?:HotelCalculation|null}
export interface TravelRecommendation {overview:string;days:{day:number;route:string[];highlight:string;weather:string;transport:string;food:string;cost:string;total:string}[];lodging:string;budget:string;breakdown:string;tips:string[]}
export interface GuideMediaPhoto {id?:string;category?:string;name:string;url:string;source_url?:string;reference?:boolean;fetched_at?:string}
export interface Plan { degraded?:string[]; media?:Partial<Record<'scenic'|'hotel'|'food',GuideMediaPhoto>>; recommendation?:TravelRecommendation; article?:string;articleGenerated?:boolean; budgetNotice?:string; mapData?:AMapData; budgetPlan?:BudgetPlan; agentRunId?:number;conversationId?:string; railPlan?:RailPlan;foodAdvice?:{data_notice?:string;daily_meals?:{day:number;meal_type:string;restaurant_name?:string;estimated_cost_per_person?:number|null;meal_guidance?:string;recommended_reason?:string;notes?:string[];source?:string;cost_source?:'verified_record'|'budget_estimate'|'unknown';query_status?:string}[]}; grounding?:{mode:string;storage:string;notice:string}; knowledgeRetrieval?:{status:string;notice:string};knowledgeSources?:KnowledgeEvidence[]; externalServices?:Record<string,ExternalService>; id:string; title:string; requirements:Requirements; days:Day[]; updatedAt:string; source:'example'|'local'|'agents';summary?:string;quality?:'passed'|'degraded';warnings?:string[];accommodation?:AccommodationAdvice;transportAdvice?:{mode:string;advice:string[]};budgetAdvice?:{assumptions:string[];adjustments:string[]};weatherSource?:{notice:string;source:string;status:string}; review?:{semantic_review_status?:'completed'|'unavailable';issues:{code:string;severity:string;message:string;nodes:string[]}[]} }
export interface SavedPlan { id:string; savedAt:string; plan:Plan }
export function uid() { return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}` }
export function dayDate(departure:string, index:number) {
  const date = new Date(`${departure}T12:00:00`)
  date.setDate(date.getDate()+index)
  return date.toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'})
}
export const defaultRequirements:Requirements={origin:'',destination:'',departure:new Date(Date.now()+86400000).toLocaleDateString('sv-SE'),days:3,people:2,budget:5000,pace:'舒适适中',interests:[],notes:''}
export function emptyPlan(requirements:Requirements):Plan {return {id:uid(),title:'开启你的中国之旅',requirements:JSON.parse(JSON.stringify(requirements)),days:[],updatedAt:new Date().toISOString(),source:'local'}}
export function dayTotal(day:Day) { return day.stops.reduce((sum,s)=>sum+s.cost,0)+day.hotel+day.food+day.transport+(day.other||0) }
export function planTotal(plan:Plan) {
  if(plan.budgetPlan&&!plan.budgetPlan.provenance_stale&&Number.isFinite(plan.budgetPlan.estimated_total_cost))return plan.budgetPlan.estimated_total_cost
  return Math.round(plan.days.reduce((sum,d)=>sum+(d.budgetTotal??dayTotal(d)*plan.requirements.people),0)*100)/100
}
export function validateRequirements(req:Requirements):string {
  if (req.origin!==undefined&&(typeof req.origin!=='string'||req.origin.length>100)) return '出发城市最多 100 字'
  if (typeof req.destination!=='string'||!req.destination.trim()) return '请填写想去的目的地'
  const date=new Date(`${req.departure}T12:00:00Z`)
  if (typeof req.departure!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(req.departure)||Number.isNaN(date.getTime())||date.toISOString().slice(0,10)!==req.departure) return '请选择有效的出发日期'
  if (!Number.isInteger(req.days)||req.days<1||req.days>14) return '出行天数请填写 1–14 天'
  if (!Number.isInteger(req.people)||req.people<1||req.people>20) return '出行人数请填写 1–20 人'
  if (!Number.isFinite(req.budget)||req.budget<=0) return '请填写大于 0 的每人预算'
  if (!Array.isArray(req.interests)||req.interests.some(item=>typeof item!=='string')||typeof req.notes!=='string'||typeof req.pace!=='string') return '旅行偏好格式有误'
  return ''
}
export function isPlan(value:unknown):value is Plan {
  if (!value || typeof value!=='object') return false
  const p = value as Plan
  return typeof p.id==='string' && typeof p.title==='string' && !!p.requirements && !validateRequirements(p.requirements) && Array.isArray(p.days) && p.days.length===p.requirements.days && p.days.some(d=>Array.isArray(d?.stops)&&d.stops.length>0) && p.days.every(d=>!!d && typeof d.id==='string' && typeof d.title==='string' && [d.hotel,d.food,d.transport].every(n=>Number.isFinite(n)&&n>=0) && !!d.weather && typeof d.weather.label==='string' && [d.weather.low,d.weather.high,d.weather.rain].every(n=>Number.isFinite(n)||(p.source==='agents'&&n===null)) && Array.isArray(d.stops) && (d.stops.length>0||(p.source==='agents'&&d.freeDay===true&&typeof d.notice==='string'&&d.notice.length>0)) && d.stops.every(s=>!!s && typeof s.id==='string' && typeof s.name==='string' && typeof s.description==='string' && typeof s.time==='string' && typeof s.image==='string' && [s.cost,s.duration,s.x,s.y].every(n=>Number.isFinite(n)&&n>=0)))
}
