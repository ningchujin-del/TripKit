<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '@/components/AppIcon.vue'
import CityArtwork from '@/components/CityArtwork.vue'
import http from '@/api/http'

interface Attraction {
  id: number
  city: string
  name: string
  description: string
  address: string
  latitude: number | null
  longitude: number | null
  ticket_price: number
  ticket_price_known: boolean
  opening_hours: string
  contact_phone: string
  cover_image: string
  category: string
  level: string
  image_source: string
  image_kind: string
}
interface Guide {id:number;title:string;region:string;payload?:{article?:string}}
interface City {id:number;city:string;name:string;province:string;area:string;description:string;heat:number;image_url:string}

const route=useRoute(),router=useRouter()
const city=computed(()=>String(route.params.city||''))
const destination=ref<City|null>(null)
const attractions=ref<Attraction[]>([])
const guides=ref<Guide[]>([])
const selected=ref<Attraction|null>(null)
const loading=ref(true),error=ref(''),failedCover=ref(false)
const failedAttractions=ref(new Set<number>())
const days=ref(2)
const cityImage=computed(()=>destination.value?.image_url||'')
const mapUrl=computed(()=>{
  if(selected.value?.longitude==null||selected.value.latitude==null)return ''
  const query=new URLSearchParams({position:`${selected.value.longitude},${selected.value.latitude}`,name:selected.value.name})
  return 'https://uri.amap.com/marker?'+query.toString()
})
let version=0
async function load(){
  const current=++version,name=city.value
  loading.value=true;error.value='';selected.value=null;failedCover.value=false;failedAttractions.value=new Set()
  try{
    const [destinations,spots,stories,hot]=await Promise.all([
      http.get<City[]>('/api/public/destinations'),
      http.get<Attraction[]>('/api/public/attractions',{params:{q:name}}),
      http.get<Guide[]>('/api/public/guides',{params:{q:name}}).catch(()=>({data:[]})),
      http.get('/api/public/destinations/hot').catch(()=>({data:{items:[]}})),
    ])
    if(current!==version)return
    const row=destinations.data.find(item=>item.city===name)
    if(!row){error.value='暂未找到该城市的公开资料';return}
    const hotRow=hot.data.items?.find((item:City)=>item.city===name)
    destination.value={...row,heat:hotRow?.heat??row.heat??0}
    attractions.value=spots.data.filter(item=>item.city===name)
    guides.value=stories.data.filter(item=>item.region===name).slice(0,5)
  }catch{
    if(current===version)error.value='城市资料暂时无法加载'
  }finally{if(current===version)loading.value=false}
}
function openSpot(spot:Attraction){
  if(selected.value?.id===spot.id)return
  selected.value=spot
  void http.post('/api/tourism/observations',{spot_id:spot.id,action:'view'}).catch(()=>{})
}
function planWith(spot?:Attraction){
  const query:Record<string,string>={destination:city.value,region:city.value,days:String(days.value)}
  if(spot){query.attraction=spot.name}
  void router.push({path:'/travel/create',query})
}
watch(city,()=>void load())
onMounted(()=>void load())
onBeforeUnmount(()=>{version++})
</script>

<template>
  <main class="city-detail">
    <router-link to="/destinations" class="city-back"><AppIcon name="chevron" :size="15"/>全部城市</router-link>
    <p v-if="loading" class="city-state">正在加载城市资料…</p>
    <section v-else-if="error" class="city-state city-error" role="alert">{{error}} <button @click="load">重试</button></section>
    <template v-else-if="destination">
      <header class="city-hero">
        <img v-if="cityImage&&!failedCover" :src="cityImage" :alt="city+'实景照片'" @error="failedCover=true"/>
        <CityArtwork v-else :city="city" :area="destination.area"/>
        <div class="city-hero-shade"/>
        <div class="city-hero-copy"><span>{{destination.province}} · {{destination.area}}</span><h1>{{city}}</h1><p v-if="destination.description">{{destination.description}}</p><div><span><AppIcon name="pin" :size="15"/>{{attractions.length}} 处景点</span><span><AppIcon name="trend" :size="15"/>热度 {{destination.heat}}</span></div></div>
        <span class="city-hero-rank">{{String(destination.heat).padStart(2,'0')}}<small>热度</small></span>
      </header>

      <section class="city-section" aria-labelledby="attractions-title">
        <header class="city-section-head"><div><span>EXPLORE THE CITY</span><h2 id="attractions-title">景点总览</h2></div><p>{{attractions.length}} 个景点</p></header>
        <p v-if="!attractions.length" class="city-state">暂无公开景点资料</p>
        <div v-else class="city-attraction-grid">
          <button v-for="spot in attractions" :key="spot.id" type="button" class="city-attraction" @click="openSpot(spot)">
            <div class="spot-cover"><img v-if="spot.cover_image&&!failedAttractions.has(spot.id)" :src="spot.cover_image" :alt="spot.name+'实景照片'" loading="lazy" decoding="async" referrerpolicy="no-referrer" @error="failedAttractions.add(spot.id)"/><CityArtwork v-else :city="spot.city" :area="destination.area"/><span v-if="spot.level" class="spot-level">{{spot.level}}</span></div>
            <div class="spot-copy"><h3>{{spot.name}}</h3><div class="spot-tags"><span v-if="spot.category">{{spot.category}}</span><span>{{spot.ticket_price_known?`¥${spot.ticket_price} 起`:'门票待核实'}}</span></div><p><AppIcon name="sun" :size="14"/>{{spot.opening_hours||'开放时间待核实'}}</p><p><AppIcon name="pin" :size="14"/>{{spot.address||'地址待补充'}}</p></div>
            <span class="spot-more">查看详情 <AppIcon name="chevron" :size="14"/></span>
          </button>
        </div>
      </section>

      <section class="city-section city-guides" aria-labelledby="guides-title">
        <header class="city-section-head"><div><span>TRAVEL STORIES</span><h2 id="guides-title">相关攻略</h2></div><router-link :to="{path:'/guides',query:{q:city}}">更多攻略<AppIcon name="chevron" :size="14"/></router-link></header>
        <div v-if="guides.length" class="city-guide-grid"><router-link v-for="guide in guides" :key="guide.id" :to="'/guides/'+guide.id" class="city-guide"><span>{{guide.region}} · 旅行攻略</span><h3>{{guide.title}}</h3><p v-if="guide.payload?.article">{{guide.payload.article}}</p><span class="guide-open">阅读攻略 ↗</span></router-link></div>
        <p v-else class="city-state">暂无相关公开攻略</p>
      </section>
    </template>
    <dialog class="spot-dialog" :open="!!selected" aria-label="景点详情" @click="event=>{if(event.target===event.currentTarget)selected=null}">
      <template v-if="selected"><button class="spot-dialog-close" aria-label="关闭" @click="selected=null">×</button><span class="spot-dialog-kicker">{{city}} · {{selected.category||'景点'}}</span><h2>{{selected.name}}</h2><p class="spot-description">{{selected.description||'暂无景点简介'}}</p><dl><div><dt>门票</dt><dd>{{selected.ticket_price_known?`¥${selected.ticket_price} 起`:'待核实'}}</dd></div><div><dt>开放时间</dt><dd>{{selected.opening_hours||'待核实'}}</dd></div><div><dt>地址</dt><dd>{{selected.address||'待补充'}}</dd></div><div><dt>联系电话</dt><dd>{{selected.contact_phone||'待补充'}}</dd></div><div><dt>坐标</dt><dd>{{selected.longitude??'—'}}, {{selected.latitude??'—'}}</dd></div></dl><a v-if="mapUrl" class="spot-map-link" :href="mapUrl" target="_blank" rel="noopener noreferrer">在地图中查看 ↗</a><button class="spot-plan-button" @click="planWith(selected||undefined)">加入行程<AppIcon name="chevron" :size="15"/></button></template>
    </dialog>
    <div v-if="destination" class="city-bottom-cta"><label><span>{{city}}</span><select v-model.number="days" aria-label="行程天数"><option v-for="n in 14" :key="n" :value="n">{{n}} 天</option></select></label><button @click="planWith()"><AppIcon name="spark" :size="17"/>规划行程<AppIcon name="chevron" :size="16"/></button></div>
  </main>
</template>

<style scoped>
.city-detail{max-width:1380px;margin:0 auto;padding:24px 28px 112px;color:#294338}.city-back{display:inline-flex;align-items:center;gap:7px;color:#718a76;font-size:13px;margin:0 0 16px}.city-back :deep(svg){transform:rotate(180deg)}.city-state{padding:30px 10px;text-align:center;color:#87968a;font-size:14px}.city-error button{margin-left:12px;color:#507656;background:none;text-decoration:underline}.city-hero{position:relative;isolation:isolate;overflow:hidden;height:340px;border-radius:20px;background:#e8eee4}.city-hero>img,.city-hero>:deep(.city-artwork){position:absolute;inset:0;width:100%;height:100%;object-fit:cover}.city-hero>:deep(.art-city){display:none}.city-hero-shade{position:absolute;inset:0;background:linear-gradient(90deg,#15382fe8 0%,#24463c9c 45%,#243c3020 100%)}.city-hero-copy{position:absolute;left:clamp(24px,5vw,70px);bottom:35px;color:white;max-width:min(670px,80%)}.city-hero-copy>span,.city-hero-copy>div{font-size:13px;color:#e1e9df}.city-hero-copy h1{font-size:clamp(36px,5vw,58px);font-weight:600;letter-spacing:3px;margin:10px 0}.city-hero-copy>p{font-size:14px;line-height:1.8;margin:0 0 16px;color:#eef3ec}.city-hero-copy>div{display:flex;gap:22px}.city-hero-copy>div span{display:flex;align-items:center;gap:6px}.city-hero-rank{position:absolute;right:34px;top:24px;color:#fff;font-size:34px;font-weight:650;text-shadow:0 2px 12px #16382b66}.city-hero-rank small{font-size:11px;display:block;text-align:center;font-weight:400}.city-section{margin-top:32px}.city-section-head{display:flex;align-items:end;justify-content:space-between;gap:16px;margin-bottom:17px}.city-section-head>div>span{font-size:10px;letter-spacing:1.7px;color:#9aaa98}.city-section-head h2{font-size:22px;font-weight:600;margin:6px 0 0}.city-section-head>p{font-size:12px;color:#8e9c8e;margin:0}.city-section-head>a{display:flex;align-items:center;gap:4px;color:#718c70;font-size:13px}.city-attraction-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.city-attraction{position:relative;display:flex;flex-direction:column;text-align:left;min-width:0;padding:0;overflow:hidden;border:1px solid #e4ebe2;border-radius:13px;background:white;color:inherit;cursor:pointer;transition:transform .2s,box-shadow .2s}.city-attraction:hover{transform:translateY(-3px);box-shadow:0 12px 30px #29433812}.spot-cover{position:relative;width:100%;height:190px;overflow:hidden;background:#edf2e8}.spot-cover>img,.spot-cover>:deep(.city-artwork){width:100%;height:100%;object-fit:cover;display:block}.spot-cover>:deep(.art-city){font-size:22px}.spot-level{position:absolute;top:12px;right:12px;border-radius:20px;padding:5px 9px;background:#ffffffd9;color:#536f55;font-size:11px}.spot-copy{padding:15px 16px 38px;min-width:0}.spot-copy h3{font-size:17px;margin:0 0 10px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.spot-tags{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:12px}.spot-tags span{font-size:11px;color:#68816a;background:#f2f6ef;border-radius:5px;padding:5px 8px}.spot-copy>p{display:flex;align-items:flex-start;gap:7px;font-size:12px;color:#849386;line-height:1.6;margin:7px 0}.spot-copy>p :deep(svg){flex:none;margin-top:2px}.spot-more{position:absolute;right:15px;bottom:13px;display:flex;align-items:center;gap:3px;font-size:11px;color:#7d947b}.city-guide-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}.city-guide{display:flex;flex-direction:column;min-width:0;padding:19px;border:1px solid #e5ebe2;border-radius:12px;background:#fff;transition:transform .2s,box-shadow .2s}.city-guide:hover{transform:translateY(-2px);box-shadow:0 10px 24px #29433810}.city-guide>span:first-child{font-size:11px;color:#94a392}.city-guide h3{font-size:16px;color:#365545;margin:12px 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.city-guide p{font-size:12px;line-height:1.8;color:#89988a;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin:0;min-height:65px}.city-guide .guide-open{margin-top:15px;font-size:12px;color:#708d6e}.spot-dialog{position:fixed;inset:0;margin:auto;width:min(620px,calc(100% - 28px));max-height:min(82vh,760px);overflow:auto;border:1px solid #e4ebe2;border-radius:17px;padding:32px;background:#fff;color:#30493b;box-shadow:0 24px 80px #1e322755}.spot-dialog::backdrop{background:#15271f80;backdrop-filter:blur(3px)}.spot-dialog-close{position:absolute;right:15px;top:12px;width:32px;height:32px;border:0;border-radius:50%;background:#f1f5ef;color:#637b66;font-size:23px;cursor:pointer}.spot-dialog-kicker{font-size:12px;color:#93a393}.spot-dialog h2{font-size:25px;margin:10px 0 14px}.spot-description{font-size:14px;line-height:1.9;color:#647669;white-space:pre-wrap}.spot-dialog dl{margin:21px 0;border-top:1px solid #edf1eb}.spot-dialog dl>div{display:grid;grid-template-columns:96px minmax(0,1fr);gap:12px;padding:11px 0;border-bottom:1px solid #edf1eb;font-size:13px;line-height:1.7}.spot-dialog dt{color:#98a598}.spot-dialog dd{margin:0;color:#526a58;overflow-wrap:anywhere}.spot-map-link{display:inline-block;color:#567f59;font-size:13px;margin:0 17px 2px 0}.spot-plan-button{display:inline-flex;align-items:center;gap:8px;border:0;border-radius:7px;padding:11px 16px;background:#385d46;color:white;font-size:13px;cursor:pointer}.city-bottom-cta{position:fixed;z-index:30;left:0;right:0;bottom:0;display:flex;justify-content:center;padding:12px 18px calc(12px + env(safe-area-inset-bottom));background:#fffffff0;border-top:1px solid #e4ebe2;backdrop-filter:blur(10px)}.city-bottom-cta label{display:flex;align-items:center;gap:8px;color:#526b58;font-size:13px;margin-right:14px}.city-bottom-cta select{border:1px solid #dfe8dc;border-radius:7px;background:white;padding:9px 10px;color:#526b58}.city-bottom-cta button{display:flex;align-items:center;justify-content:center;gap:8px;width:min(520px,100%);border:0;border-radius:9px;padding:14px 18px;background:#365c44;color:white;font-size:14px;font-weight:600;cursor:pointer}.city-bottom-cta button span{margin-left:0}@media(max-width:850px){.city-attraction-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.city-guide-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.city-detail{padding:18px 12px 100px}.city-hero{height:285px;border-radius:14px}.city-hero-copy{left:20px;bottom:23px;max-width:calc(100% - 40px)}.city-hero-copy h1{font-size:36px}.city-hero-copy>p{font-size:12px}.city-hero-copy>div{gap:14px}.city-hero-copy>div span{font-size:11px}.city-hero-rank{right:18px;top:17px;font-size:25px}.city-section{margin-top:25px}.city-section-head h2{font-size:19px}.city-attraction-grid{grid-template-columns:1fr;gap:13px}.spot-cover{height:190px}.city-guide-grid{grid-template-columns:1fr}.city-guide p{min-height:unset}.spot-dialog{padding:28px 20px}.spot-dialog h2{font-size:21px}}
</style>
