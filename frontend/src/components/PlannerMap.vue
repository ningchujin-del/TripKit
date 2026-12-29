<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import AMapStaticMap from './AMapStaticMap.vue'
import type { Stop } from '@/data/planner'
import { restoreMapData, selectMapData } from '@/data/amapData'
import { project } from '@/data/mapProjection'
import { itineraryLines } from '@/data/mapViewport'
import { getItineraryMap, getMapConfig, loadAMap } from '@/api/amap'
import { AMapPointLayer, preloadMassIcons } from '@/data/amapPointLayer'
import type { AMapData, AMapSDK, BaseMap } from '@/api/amap'

const props=defineProps<{stops:Stop[];selected:string;day:number;destination:string;mode:string;savedData?:AMapData;readOnly?:boolean}>()
const emit=defineEmits<{select:[id:string];previous:[];next:[];updated:[data:AMapData]}>()
const container=ref<HTMLElement>()
const data=shallowRef<AMapData>()
const loading=ref(false)
const sdkLoading=ref(false)
const mapReady=ref(false)
const staticEnabled=ref(false)
const staticMap=ref<InstanceType<typeof AMapStaticMap>>()
const baseMap=ref<BaseMap>()
const mapError=ref('')
const queryError=ref('')
let sdk:AMapSDK|undefined
let map:InstanceType<AMapSDK['Map']>|undefined
let observer:ResizeObserver|undefined
let pointLayer:AMapPointLayer|undefined
let controller:AbortController|undefined
let version=0
let initVersion=0
const rendererKey=ref(0)
let contentKey=''
let disposed=false
const point=computed(()=>data.value?.points.find(p=>p.id===props.selected)||data.value?.points[0])
const route=computed(()=>data.value?.routes.find(r=>r.from===point.value?.id))
const missingRoutes=computed(()=>{
  const routes=data.value?.routes||[]
  return props.stops.slice(1).filter((stop,index)=>!routes.some(route=>
    route.from===props.stops[index].id&&route.to===stop.id&&route.paths?.some(path=>path.length>=2))).length
})
const placeholderMessage=computed(()=>mapError.value||(sdkLoading.value?'正在加载地图服务…':'正在加载底图…'))
// Saved roads remain visible even when the live basemap/SDK is unavailable.
// Only actual road polylines are drawn; POIs are never joined by straight lines.
const fallback=computed(()=>{
  const points=data.value?.points||[],lines=itineraryLines(points,data.value?.routes||[],props.stops.map(s=>s.id))
  if(!points.length)return undefined
  let west=Infinity,east=-Infinity,north=Infinity,south=-Infinity
  const include=(p:[number,number])=>{const [x,y]=project(p,10);west=Math.min(west,x);east=Math.max(east,x);north=Math.min(north,y);south=Math.max(south,y)}
  points.forEach(p=>include(p.location));lines.forEach(l=>l.path.forEach(include))
  const scale=Math.min(700/Math.max(1,east-west),390/Math.max(1,south-north))
  const xy=(p:[number,number])=>{const [x,y]=project(p,10);return [400+(x-(east+west)/2)*scale,250+(y-(north+south)/2)*scale]}
  return {paths:lines.map(l=>l.path.map((p,i)=>`${i?'L':'M'}${xy(p).join(',')}`).join(' ')),points:points.map(p=>({...p,xy:xy(p.location),order:props.stops.findIndex(s=>s.id===p.id)+1}))}
})

function renderMap(fit=false) {
  if(!pointLayer)return
  pointLayer.setData(data.value?.points||[],data.value?.routes||[],props.stops.map(s=>s.id),props.mode)
  pointLayer.setSelected(props.selected)
  if(fit)pointLayer.fit()
}
function destroyMap() {
  pointLayer?.destroy();pointLayer=undefined
  observer?.disconnect();map?.destroy();map=undefined
}
async function initialize() {
  if(disposed) return
  const current=++initVersion
  sdkLoading.value=true;mapError.value=''
  try {
    const config=await getMapConfig(props.destination)
    if(disposed||current!==initVersion)return
    rendererKey.value++
    baseMap.value=config.base_map
    if(!config.enabled&&config.static_enabled){staticEnabled.value=true;return}
    if(!config.enabled){mapError.value='地图暂时无法加载，请稍后重试';return}
    sdk=await loadAMap(config)
    await preloadMassIcons()
    await nextTick()
    if(disposed||current!==initVersion||!container.value) return
    destroyMap()
    // The published style belongs to the configured JS API application.
    map=new sdk.Map(container.value,{zoom:config.base_map.zoom,center:config.base_map.center,viewMode:'2D',resizeEnable:true,animateEnable:true,jogEnable:true,mapStyle:config.map_style||'amap://styles/normal'})
    pointLayer=new AMapPointLayer(sdk,map,container.value,id=>emit('select',id))
    mapReady.value=true
    renderMap(true)
    observer?.disconnect()
    observer=new ResizeObserver(()=>map?.resize())
    observer.observe(container.value)
  } catch(e) {if(current===initVersion)mapError.value='地图暂时无法加载，请稍后重试'}
  finally {if(current===initVersion)sdkLoading.value=false}
}
async function refresh(force=false) {
  const current=++version
  controller?.abort();controller=new AbortController()
  const key=JSON.stringify([props.destination,props.stops.map(s=>[s.id,s.name,s.address])])
  const changed=key!==contentKey;contentKey=key
  const saved=selectMapData(props.savedData,props.stops)
  if(saved&&(props.readOnly||!saved.mode||saved.mode===props.mode))data.value=saved
  else if(changed||data.value?.mode!==props.mode)data.value=restoreMapData(props.stops,props.destination)
  queryError.value='';renderMap(changed)
  if(!props.stops.length){loading.value=false;data.value=undefined;return}
  if(props.readOnly||(!force&&saved&&saved.mode===props.mode)){loading.value=false;return}
  loading.value=true
  try {
    const result=await getItineraryMap(props.destination,props.stops.map(({id,name,address,attractionId})=>({id,name,address,attraction_id:attractionId})),props.mode,controller.signal)
    if(disposed||current!==version) return
    const hadPoints=!!data.value?.points.length
    if(!result.points.length&&hadPoints&&['unavailable','partial'].includes(result.status)){
      queryError.value='地点信息更新未完成，已保留现有地点';return
    }
    data.value=result;renderMap(changed||!hadPoints);emit('updated',result)
  } catch(e:any) {
    if(disposed||current!==version) return
    queryError.value=[401,403].includes(e.response?.status)?'当前账号无行程地点查询权限，请登录普通用户账号':'地点信息更新失败，请重试'
  } finally {if(current===version)loading.value=false}
}
function focusSelected() { pointLayer?.setSelected(props.selected,true) }
function zoom(offset:number){if(staticEnabled.value)staticMap.value?.zoomBy(offset);else if(map)map.setZoom(Math.max(2,Math.min(19,map.getZoom()+offset)))}
function fitView(){
  if(staticEnabled.value)staticMap.value?.fitView()
  else if(!data.value?.points.length&&baseMap.value){map?.setZoom(baseMap.value.zoom);map?.panTo(baseMap.value.center)}
  else renderMap(true)
}
function mapLoaded(){mapReady.value=true;mapError.value=''}
onMounted(()=>{void initialize();void refresh()})
watch(()=>JSON.stringify([props.destination,props.mode,props.savedData?.snapshot_id,props.stops.map(s=>[s.id,s.name,s.address])]),()=>void refresh())
watch(()=>props.selected,focusSelected)
watch(()=>props.destination,()=>{mapReady.value=false;staticEnabled.value=false;baseMap.value=undefined;destroyMap();void initialize()})
onBeforeUnmount(()=>{disposed=true;++version;++initVersion;controller?.abort();destroyMap()})
</script>

<template>
  <section class="planner-map" aria-label="地图与每日行程路线">
    <div ref="container" class="amap-container" aria-label="交互地图"/>
    <svg v-if="readOnly&&!mapReady&&fallback" class="saved-route-fallback" viewBox="0 0 800 500" role="img" aria-label="已保存的实际路线图"><path v-for="(path,index) in fallback.paths" :key="index" :d="path" fill="none" stroke="#4388ff" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/><g v-for="p in fallback.points" :key="p.id" :transform="`translate(${p.xy.join(',')})`" @click="emit('select',p.id)"><circle r="14" fill="#4388ff" stroke="white" stroke-width="3"/><text text-anchor="middle" dy="5" fill="white" font-size="13">{{p.order}}</text><text text-anchor="middle" dy="-24" fill="#344b64" font-size="13">{{p.name}}</text></g></svg>
    <AMapStaticMap v-if="staticEnabled" :key="destination+rendererKey" ref="staticMap" :base-map="baseMap" :points="data?.points||[]" :routes="data?.routes||[]" :ids="stops.map(s=>s.id)" :selected="selected" :mode="mode" @select="emit('select',$event)" @interaction="container?.closest('.planner-map')?.classList.toggle('map-interacting',$event)" @ready="mapLoaded" @error="mapError=$event"/>
    <div class="map-topline"><span><i :class="{ready:mapReady}"/>{{destination||'中国全境'}}<template v-if="stops.length"> · {{day<0?'全程路线':'第 '+(day+1)+' 天'}}</template></span></div>
    <div v-if="!mapReady&&!(readOnly&&fallback)" class="map-placeholder"><span class="map-symbol"><AppIcon name="pin" :size="25"/></span><p>{{placeholderMessage}}</p><button type="button" v-if="mapError" @click="initialize">重新加载地图</button></div>
    <div v-if="queryError" class="map-query-error" role="alert">{{queryError}}<button type="button" :disabled="loading" @click="refresh(true)">重试</button></div>
    <div v-if="!loading&&missingRoutes&&!queryError" class="map-route-notice" role="status">{{missingRoutes}} 段尚未取得实际线路，未绘制连线<button type="button" v-if="!readOnly" @click="refresh(true)">重试线路</button></div>
    <div v-if="destination && day>=0 && !stops.length && !loading" class="map-route-notice" role="status">当日为休息与自由安排，无景点路线</div>
    <article v-if="point&&(!readOnly||selected)" class="map-place"><div class="map-place-top"><span>{{stops.findIndex(s=>s.id===point?.id)+1}}</span><div><strong>{{point.name}}</strong><small>{{point.address||point.city}}</small></div></div><p v-if="route"><b>{{route.mode}}</b><span v-if="route.minutes!==null">约 {{route.minutes}} 分钟</span><span v-if="route.distance_m!==null">{{(route.distance_m/1000).toFixed(1)}} 公里</span></p><small v-if="route?.summary" class="route-summary">{{route.summary}}</small><div class="map-legend"><i/>实际交通线路<span v-if="loading"> · 线路查询中…</span><span v-else-if="missingRoutes"> · {{missingRoutes}} 段暂未取得线路</span></div></article>
    <div class="map-footer"><div v-if="stops.length" class="map-day"><button type="button" aria-label="地图上一天" @click="emit('previous')"><AppIcon name="left" :size="13"/></button><span>{{day<0?'全程路线':'第 '+(day+1)+' 天'}} <i>· {{stops.length}} 个停靠点</i></span><button type="button" aria-label="地图下一天" @click="emit('next')"><AppIcon name="chevron" :size="13"/></button></div><div class="map-zoom"><button type="button" aria-label="缩小地图" :disabled="!mapReady" @click="zoom(-1)"><AppIcon name="minus" :size="14"/></button><button type="button" aria-label="查看全部行程地点" :disabled="!mapReady" @click="fitView"><AppIcon name="pin" :size="14"/></button><button type="button" aria-label="放大地图" :disabled="!mapReady" @click="zoom(1)"><AppIcon name="plus" :size="14"/></button></div></div>
  </section>
</template>

<style scoped>
.saved-route-fallback{position:absolute;inset:0;width:100%;height:100%;background:#eef4ef;z-index:2}
.map-route-notice { position: absolute; left: 18px; top: 62px; z-index: 4; max-width: calc(100% - 36px); display: flex; align-items: center; gap: 12px; padding: 9px 12px; border: 1px solid #e5e9df; border-radius: 8px; color: #849177; background: #fffffff2; font-size: 11px; }
.map-route-notice button { padding: 0; border: 0; background: none; color: #427763; font: inherit; white-space: nowrap; }
:deep(.amap-logo),:deep(.amap-copyright){display:none!important}
.map-zoom{margin-left:auto}.map-query-error{position:absolute;top:64px;left:17px;right:17px;z-index:3;display:flex;gap:12px;align-items:center;padding:10px 12px;background:#fff5f2;color:#a36a58;border-radius:8px;font-size:12px}.map-query-error button{margin-left:auto;background:none;color:inherit;white-space:nowrap}
.planner-map{position:relative;min-width:0;height:100%;overflow:hidden;background:#eaf3f5}.amap-container{will-change:transform;transform:translateZ(0);position:absolute;inset:0;width:100%;height:100%}.map-topline{position:absolute;top:17px;left:17px;right:17px;display:flex;justify-content:space-between;gap:8px;pointer-events:none;z-index:3}.map-topline>span{background:#fffffff2;padding:8px 11px;border-radius:8px;box-shadow:0 2px 8px #384b5820;font-size:13px;display:flex;gap:7px;align-items:center}.map-topline i{width:7px;height:7px;border-radius:50%;background:#b5c0c8}.map-topline i.ready{background:#40b887}.map-placeholder{position:absolute;top:39%;left:50%;transform:translate(-50%,-50%);width:min(340px,85%);padding:27px;text-align:center;background:#ffffffec;backdrop-filter:blur(8px);border:1px solid #fff;border-radius:18px;box-shadow:0 14px 50px #344a6412;color:#344b64;z-index:2}.map-symbol{display:grid;place-items:center;width:52px;height:52px;margin:auto;border-radius:16px;background:#edf4ff;color:#4388ff}.map-placeholder h3{font-size:21px;margin:14px 0 10px}.map-placeholder p{font-size:14px;line-height:1.8;color:#70859a}.map-placeholder button{padding:9px 15px;background:#4388ff;color:white;border-radius:8px;margin:10px}.map-placeholder small{display:block;font-size:12px;line-height:1.6;color:#91a0ad}.map-place{position:absolute;bottom:81px;left:17px;right:17px;background:#fffffff5;border:1px solid #e7edf2;box-shadow:0 6px 26px #34506a14;padding:15px;border-radius:12px;z-index:3}.map-place-top{display:flex;gap:10px;align-items:center}.map-place-top>span{display:grid;place-items:center;border-radius:9px;flex-shrink:0;width:32px;height:32px;background:#ecf3ff;color:#4388ff;font-weight:700}.map-place-top>div{min-width:0;flex:1}.map-place strong{display:block;font-size:16px;color:#344b64}.map-place small{display:block;color:#8394a6;font-size:12px;line-height:1.6;margin-top:4px}.map-place-top a{display:grid;place-items:center;color:#4388ff;width:32px;height:32px;border-radius:8px;background:#f0f6ff}.map-place p{display:flex;gap:12px;align-items:center;color:#698099;font-size:13px;padding-top:12px}.map-place b{font-weight:500;color:#4388ff}.map-legend{display:flex;align-items:center;gap:5px;margin-top:12px;padding-top:10px;border-top:1px solid #eef1f4;color:#98a6b4;font-size:11px}.map-legend i{width:17px;border-top:2px solid #4388ff}.map-legend .dashed{border-top-style:dashed;margin-left:6px}.map-footer{position:absolute;bottom:33px;left:17px;right:17px;display:flex;justify-content:space-between;gap:8px;pointer-events:none;z-index:3}.map-day,.map-zoom{display:flex;align-items:center;background:#fff;border:1px solid #e3e9ed;box-shadow:0 3px 10px #30465614;border-radius:8px;pointer-events:auto;height:35px}.map-footer button{display:grid;place-items:center;background:none;color:#4c637c;width:31px;height:31px}.map-footer button:disabled{opacity:.3}.map-day span{font-size:13px;white-space:nowrap}.map-day i{font-style:normal;color:#8a9bad;font-size:12px}
:deep(.amap-stop-marker){display:grid;place-items:center;width:34px;height:34px;border-radius:50%;border:3px solid white;background:#4388ff;color:#fff;font-size:14px;font-weight:700;box-shadow:0 3px 12px #235ab955;cursor:pointer}:deep(.amap-stop-marker.selected){background:#205ccd;box-shadow:0 0 0 6px #4388ff30,0 3px 12px #235ab955}
.map-interacting :deep(*){transition:none!important;box-shadow:none!important;backdrop-filter:none!important}.map-interacting .map-place{pointer-events:none}
@keyframes pulse{50%{opacity:.3}}@media(max-width:1200px){.map-day i{display:none}.map-legend{font-size:10px}.map-topline,.map-place{left:12px;right:12px}}@media(max-width:700px){.planner-map{min-height:520px;border-radius:12px}.map-day i{display:inline}}
</style>
