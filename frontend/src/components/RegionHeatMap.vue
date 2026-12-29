<script setup lang="ts">
import {computed,onMounted,onBeforeUnmount,ref,shallowRef,watch} from 'vue'
import {canonicalProvince,heatColor,HEAT_COLOR_STOPS,HEAT_LEGEND_GRADIENT,HEAT_SCALE_DESCRIPTION,projection,regionPath,regionLabels,type RegionFeature,type RegionHeatData,type RegionSelection} from '@/data/regionHeatmap'
import {attachCityHeat,cityLabel,mapPosition,zoomCamera,fitCamera,projectedBounds,INITIAL_CAMERA,type CityFeature,type MapCamera} from '@/data/cityHeatmap'
const props=withDefaults(defineProps<{data?:RegionHeatData;compact?:boolean;focusRegion?:string}>(),{focusRegion:''})
const emit=defineEmits<{select:[region:RegionSelection]}>()
const root=ref<HTMLElement>(),svg=ref<SVGSVGElement>()
const provinceFeatures=shallowRef<RegionFeature[]>([]),cityFeatures=shallowRef<CityFeature[]>([])
const error=ref(''),loading=ref(true),selected=ref<RegionSelection>(),province=ref('')
const camera=shallowRef<MapCamera>({...INITIAL_CAMERA}),dragging=ref(false),nativeFull=ref(false),expanded=ref(false)
const isExpanded=computed(()=>nativeFull.value||expanded.value)
const project=projection(),insetProject=projection([105,125,3,24],76,94,4)
const clipId='city-inset-'+Math.random().toString(36).slice(2)
let controller:AbortController|undefined,version=0,frame=0,queued:MapCamera|undefined,ignoreClickUntil=0
let visibilityObserver:IntersectionObserver|undefined
let pointer:{id:number;clientX:number;clientY:number;point:[number,number];camera:MapCamera;moved:boolean}|undefined
const cachedGeometry=new Map<CityFeature,{path:string;position:number[]}>()
async function load(){
  const current=++version;controller?.abort();const request=new AbortController();controller=request;loading.value=true;error.value=''
  try{
    const responses=await Promise.all([fetch('/geo/china.json',{signal:request.signal}),fetch('/geo/cities.json',{signal:request.signal})])
    if(responses.some(r=>!r.ok))throw new Error()
    const [provinces,cities]=await Promise.all(responses.map(r=>r.json()))
    if(current!==version)return
    provinceFeatures.value=provinces.features;cityFeatures.value=cities.features
    cachedGeometry.clear()
    for(const feature of cityFeatures.value){const center=feature.properties.center;const bounds=!center?projectedBounds([feature]):undefined;cachedGeometry.set(feature,{path:regionPath(feature,project),position:center?project(...center):[(bounds![0]+bounds![2])/2,(bounds![1]+bounds![3])/2]})}
    focusRegion(props.focusRegion)
  }catch{if(current===version&&!request.signal.aborted)error.value='城市区域地图加载失败，请重试'}finally{if(current===version)loading.value=false}
}
const heat=computed(()=>attachCityHeat(cityFeatures.value,props.data?.cities||[]))
const allCities=computed(()=>heat.value.rows.map(row=>({...row,...cachedGeometry.get(row.feature)!})))
const cities=computed(()=>province.value?allCities.value.filter(c=>c.province===province.value):allCities.value)
const provincePaths=computed(()=>provinceFeatures.value.filter(f=>f.properties.name).map(f=>({name:f.properties.name,path:regionPath(f,project),feature:f,position:regionLabels[f.properties.name]&&project(...regionLabels[f.properties.name])})))
const borders=computed(()=>province.value?provincePaths.value.filter(r=>r.name===province.value):provincePaths.value)
const insets=computed(()=>provinceFeatures.value.map(f=>regionPath(f,insetProject)))
const labels=computed(()=>cities.value.filter(c=>{const x=c.position[0]*camera.value.zoom+camera.value.x,y=c.position[1]*camera.value.zoom+camera.value.y;return x>-25&&x<785&&y>-25&&y<485}))
const transform=computed(()=>`translate(${camera.value.x},${camera.value.y}) scale(${camera.value.zoom})`)
// The actual maximum is a statistic only. The fixed color scale never changes
// when drilling down, filtering, or switching between public and admin views.
const maximum=computed(()=>heat.value.max)
const missing=computed(()=>heat.value.unmatched.filter(c=>c.spotCount>0).length)
function queue(value:MapCamera){queued=value;if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(queued)camera.value=queued;queued=undefined})}
function setCamera(value:MapCamera){cancelAnimationFrame(frame);frame=0;queued=undefined;camera.value=value}
function zoomBy(factor:number){queue(zoomCamera(queued||camera.value,(queued||camera.value).zoom*factor))}
function reset(){province.value='';selected.value=undefined;setCamera({...INITIAL_CAMERA})}
function drill(name:string){
  province.value=name;selected.value=undefined
  const shapes=provinceFeatures.value.filter(f=>f.properties.name===name)
  setCamera(shapes.length?fitCamera(projectedBounds(shapes)):{...INITIAL_CAMERA})
}
function focusRegion(name:string){
  if(!name){reset();return}
  const p=canonicalProvince(name)
  if(provinceFeatures.value.some(f=>f.properties.name===p)){drill(p);return}
  const c=allCities.value.find(c=>c.requestName===name||c.name===name||cityLabel(c.name)===cityLabel(name))
  if(c)drill(c.province)
}
function selectCity(c:typeof allCities.value[number],activate=false){
  if(activate&&Date.now()<ignoreClickUntil)return
  selected.value={kind:'city',name:c.requestName,province:c.province,count:c.count,spotCount:c.spotCount,cityCount:1}
  if(!activate)return
  if(!province.value){const choice=selected.value;drill(c.province);selected.value=choice;return}
  if(c.spotCount)emit('select',selected.value)
}
function locate(point:{city?:string;name?:string}){
  const name=point.city||point.name||'',c=allCities.value.find(c=>c.requestName===name||c.name===name||cityLabel(c.name)===cityLabel(name))
  if(c){drill(c.province);selectCity(c,true)}
}
function wheel(event:WheelEvent){if(pointer)return;const rect=svg.value!.getBoundingClientRect();const view=queued||camera.value;queue(zoomCamera(view,view.zoom*Math.exp(-Math.max(-120,Math.min(120,event.deltaY))*.003),mapPosition(event.clientX,event.clientY,rect)))}
function down(event:PointerEvent){
  if(event.button!==0)return
  const rect=svg.value!.getBoundingClientRect();pointer={id:event.pointerId,clientX:event.clientX,clientY:event.clientY,point:mapPosition(event.clientX,event.clientY,rect),camera:{...(queued||camera.value)},moved:false}
  // Capture the actual path target so a non-drag click still selects that city.
  ;(event.target as Element).setPointerCapture?.(event.pointerId)
}
function move(event:PointerEvent){
  if(!pointer||pointer.id!==event.pointerId)return
  if(!pointer.moved&&Math.hypot(event.clientX-pointer.clientX,event.clientY-pointer.clientY)<4)return
  pointer.moved=true;dragging.value=true
  const p=mapPosition(event.clientX,event.clientY,svg.value!.getBoundingClientRect())
  queue({...pointer.camera,x:pointer.camera.x+p[0]-pointer.point[0],y:pointer.camera.y+p[1]-pointer.point[1]})
}
function up(event:PointerEvent){if(pointer?.id!==event.pointerId)return;if(pointer.moved)ignoreClickUntil=Date.now()+250;pointer=undefined;dragging.value=false}
async function toggleExpanded(){
  if(expanded.value){expanded.value=false;return}
  if(document.fullscreenElement===root.value){await document.exitFullscreen();return}
  try{if(!root.value?.requestFullscreen)throw new Error();await root.value.requestFullscreen()}catch{expanded.value=true}
}
function fullChange(){nativeFull.value=document.fullscreenElement===root.value}
function key(event:KeyboardEvent){if(event.key==='Escape'&&expanded.value)expanded.value=false}
function keyMap(event:KeyboardEvent){if(event.target!==svg.value)return;if(event.key==='+'||event.key==='='){event.preventDefault();zoomBy(1.3)}else if(event.key==='-'){event.preventDefault();zoomBy(1/1.3)}else if(event.key==='0'){event.preventDefault();reset()}}
defineExpose({locate,toggleExpanded,reset})
watch(()=>props.focusRegion,focusRegion)
watch(()=>props.data,()=>{selected.value=undefined})
onMounted(()=>{
  if(props.compact&&typeof IntersectionObserver!=='undefined'&&root.value){
    visibilityObserver=new IntersectionObserver(entries=>{
      if(entries.some(entry=>entry.isIntersecting)){visibilityObserver?.disconnect();visibilityObserver=undefined;void load()}
    },{rootMargin:'180px'})
    visibilityObserver.observe(root.value)
  }else void load()
  document.addEventListener('fullscreenchange',fullChange);document.addEventListener('keydown',key)
})
onBeforeUnmount(()=>{visibilityObserver?.disconnect();++version;controller?.abort();cancelAnimationFrame(frame);document.removeEventListener('fullscreenchange',fullChange);document.removeEventListener('keydown',key);if(document.fullscreenElement===root.value)void document.exitFullscreen().catch(()=>{})})
</script>
<template><section ref="root" class="city-map-root" :class="{compact,'is-expanded':expanded,'is-fullscreen':nativeFull}">
  <div class="city-map-tools"><div class="city-map-breadcrumb"><button :class="{active:!province}" @click="reset">全国城市热度</button><span v-if="province">/ {{province}}</span></div><div class="city-map-actions"><label><span class="city-select-label">展开省份</span><select :value="province" aria-label="展开省份城市地图" @change="(e)=>{const value=(e.target as HTMLSelectElement).value;value?drill(value):reset()}"><option value="">全国</option><option v-for="r in provincePaths" :key="r.name" :value="r.name">{{r.name}}</option></select></label><button aria-label="缩小地图" :disabled="camera.zoom<=1" @click="zoomBy(1/1.35)">−</button><span class="city-zoom" aria-live="polite">{{Math.round(camera.zoom*100)}}%</span><button aria-label="放大地图比例" :disabled="camera.zoom>=32" @click="zoomBy(1.35)">＋</button><button class="map-expand" :aria-label="isExpanded?'退出地图全屏':'地图全屏查看'" @click="toggleExpanded">{{isExpanded?'退出全屏':'放大查看'}} ⛶</button></div></div>
  <div v-if="error||loading" class="city-map-message" :role="error?'alert':'status'">{{error||'正在加载城市区域…'}}<button v-if="error" @click="load">重试</button></div>
  <div v-else class="city-map-stage" :class="{dragging}" aria-label="可缩放城市热度地图">
    <svg ref="svg" class="city-map-svg" viewBox="0 0 760 460" tabindex="0" role="group" :aria-label="(province||'全国')+'城市渐变热度图，支持滚轮缩放和拖拽'" @wheel.prevent="wheel" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @keydown="keyMap">
      <defs><clipPath :id="clipId"><rect width="76" height="94"/></clipPath></defs>
      <g :transform="transform" class="city-camera">
        <g v-memo="[borders]" class="city-base"><path v-for="r in borders" :key="r.name" :d="r.path"/></g>
        <!-- Only municipal scores color municipal polygons. Camera updates reuse
             cached paths instead of recalculating/recreating hundreds of shapes. -->
        <g v-memo="[cities,selected?.name]" class="city-areas"><path v-for="c in cities" :key="c.feature.properties.adcode" :d="c.path" :fill="heatColor(c.count)" :class="{selected:selected?.name===c.requestName&&selected?.province===c.province}" fill-rule="evenodd" vector-effect="non-scaling-stroke" :tabindex="c.spotCount||province?0:-1" role="button" :aria-label="c.name+'，热度 '+c.count+'，'+c.spotCount+'个景点'" @mouseenter="selectCity(c)" @focus="selectCity(c)" @click.stop="selectCity(c,true)" @keydown.enter.prevent="selectCity(c,true)" @keydown.space.prevent="selectCity(c,true)"><title>{{c.name}} · 热度 {{c.count}} · {{c.spotCount}} 个景点</title></path></g>
        <g v-memo="[borders]" class="city-province-borders" pointer-events="none"><path v-for="r in borders" :key="r.name" :d="r.path" fill="none" vector-effect="non-scaling-stroke"/></g>
        <g v-if="province||camera.zoom>=2.8" class="city-labels" :style="{fontSize:(11/camera.zoom)+'px',strokeWidth:(2.5/camera.zoom)+'px'}" aria-hidden="true"><text v-for="c in labels" :key="c.feature.properties.adcode" :x="c.position[0]" :y="c.position[1]">{{cityLabel(c.name)}}</text></g>
        <g v-else class="city-province-labels" :style="{fontSize:(10/camera.zoom)+'px',strokeWidth:(2.5/camera.zoom)+'px'}" aria-hidden="true"><template v-for="r in borders" :key="r.name"><text v-if="r.position" :x="r.position[0]" :y="r.position[1]">{{r.name.replace(/(?:壮族自治区|回族自治区|维吾尔自治区|特别行政区|自治区|省|市)$/,'')}}</text></template></g>
      </g>
      <g v-if="!province&&camera.zoom<1.8" transform="translate(660,340)" class="city-map-inset" aria-label="南海诸岛"><rect width="80" height="113" rx="4"/><g :clip-path="'url(#'+clipId+')'"><path v-for="(path,i) in insets" :key="i" :d="path"/></g><text x="40" y="105">南海诸岛</text></g>
    </svg>
    <p v-if="province&&!cities.length" class="city-boundary-empty">该地区暂无市级边界资料</p>
    <div class="city-map-hint">{{province?'点击城市查看热度':'点击城市区域展开所在省份'}} · 滚轮缩放 / 拖拽平移</div>
  </div>
  <div v-if="!error&&!loading" class="city-map-bottom"><div class="city-map-legend" :title="HEAT_SCALE_DESCRIPTION"><span><i class="no-heat"/>暂无热度</span><div class="city-scale"><i class="city-color-scale" :style="{background:HEAT_LEGEND_GRADIENT}"/><div class="city-scale-ticks"><span v-for="stop in HEAT_COLOR_STOPS" :key="stop.value">{{stop.value===0?'低':stop.value>=1000?(stop.value/1000)+'千'+(stop.value===10000?'+':''):stop.value}}</span></div></div></div><span class="city-map-note">{{maximum?'当前最高 '+maximum.toLocaleString('zh-CN')+' · 固定热度刻度':'当前周期尚无热度记录'}}<template v-if="missing"> · {{missing}} 座城市地区资料待完善</template></span></div>
  <footer class="city-map-selection" aria-live="polite"><div><strong>{{selected?.name||province||'全国城市热度分布'}}</strong><small>{{selected?(selected.spotCount?'热度 '+selected.count.toLocaleString('zh-CN')+' · '+selected.spotCount+' 个景点':'暂无热度记录'):'悬停查看城市热度，点击省内城市查看详情'}}</small></div><span>{{province?cities.length+' 个市级地区':'全国市域概览'}}</span></footer>
  <!-- Keep details inside the fullscreen subtree. -->
  <slot name="overlay"/>
</section></template>
<style scoped>
.city-map-root{display:flex;flex-direction:column;width:100%;height:100%;min-height:0;position:relative;background:#fcfdfb;color:#73866b;border-radius:8px}.city-map-tools{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;border-bottom:1px solid #edf1e8;flex-wrap:wrap}.city-map-breadcrumb{display:flex;align-items:center;gap:7px;font-size:12px;color:#8d9e80}.city-map-breadcrumb button{background:#edf3e6;color:#76905e;border-radius:5px;padding:7px 10px;font-size:12px}.city-map-actions{display:flex;align-items:center;gap:5px}.city-map-actions label{display:flex;gap:6px;align-items:center;font-size:10px;color:#a2ad98}.city-map-actions select{font:inherit;font-size:11px;border:1px solid #dfe7d7;border-radius:5px;padding:6px;max-width:150px;background:white;color:#7c906d}.city-map-actions button{background:#fff;border:1px solid #e0e7d8;border-radius:5px;min-width:29px;padding:6px;font-size:12px;color:#7b906a}.city-map-actions button:disabled{opacity:.35;cursor:default}.city-map-actions .map-expand{margin-left:3px;padding-inline:9px;background:#f1f6eb}.city-zoom{min-width:38px;text-align:center;font-size:10px;color:#9da990;font-variant-numeric:tabular-nums}.city-map-stage{flex:1;min-height:0;position:relative;overflow:hidden;cursor:grab}.city-map-stage.dragging{cursor:grabbing}.city-map-svg{position:absolute;inset:0;width:100%;height:100%;display:block;overflow:hidden;touch-action:none;user-select:none}.city-areas path{stroke:#c1cdb8;stroke-width:.55;outline:none;cursor:inherit}.city-areas path:hover,.city-areas path:focus,.city-areas path.selected{stroke:#5d7c45;stroke-width:1.7}.dragging .city-areas path{pointer-events:none}.city-base path{fill:#eff3ed;stroke:none}.city-province-borders path{stroke:#9dad91;stroke-width:.9;opacity:.65}.city-labels,.city-province-labels{pointer-events:none;fill:#758969;text-anchor:middle;dominant-baseline:middle;paint-order:stroke;stroke:#fffffff0;stroke-linejoin:round;font-family:'Microsoft YaHei',sans-serif}.city-map-inset{pointer-events:none}.city-map-inset rect{fill:#f8faf5;stroke:#cbd7c2;stroke-width:.8}.city-map-inset path{fill:#eff3ed;stroke:#b7c9ad;stroke-width:.5}.city-map-inset text{fill:#92a386;font-size:9px;text-anchor:middle}.city-map-bottom{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 15px;flex-wrap:wrap}.city-map-legend{display:flex;align-items:center;gap:7px;font-size:10px;color:#95a38a}.city-map-legend>span:first-child{display:flex;align-items:center;gap:5px;margin-right:6px}.no-heat{display:inline-block;width:10px;height:7px;background:#eff3ed;border:1px solid #c4d2bb;border-radius:2px}.city-scale{width:200px}.city-color-scale{display:block;width:100%;height:7px;border-radius:4px}.city-scale-ticks{display:flex;justify-content:space-between;gap:4px;margin-top:5px;font-size:9px;font-variant-numeric:tabular-nums}.city-map-legend b{font-weight:400}.city-map-note{font-size:10px;color:#a2ad97}.city-map-selection{display:flex;justify-content:space-between;gap:12px;align-items:center;margin:0 12px 10px;border:1px solid #e4ebdc;border-radius:6px;padding:11px 14px;background:#f7faf2}.city-map-selection strong{display:block;font-size:13px;font-weight:500;color:#789264}.city-map-selection small{display:block;margin-top:5px;font-size:11px;color:#9cac8d}.city-map-selection>span{font-size:10px;color:#a0ac93}.city-map-hint{position:absolute;bottom:7px;left:12px;font-size:10px;color:#a4af9b;background:#fcfdfbdc;padding:4px 7px;border-radius:4px;pointer-events:none}.city-map-message{flex:1;min-height:300px;display:flex;align-items:center;justify-content:center;gap:12px;font-size:13px;color:#99aa8d}.city-map-message button{padding:7px 10px;background:#eaf1e2;border-radius:5px;color:#7d955f}.city-boundary-empty{position:absolute;left:50%;top:45%;transform:translate(-50%,-50%);font-size:12px;color:#9cab90;background:#fff;padding:12px 16px;border-radius:5px}.compact{height:auto}.compact .city-map-stage{flex:none;aspect-ratio:760/480;min-height:300px}.city-map-root:fullscreen,.city-map-root.is-expanded{border:1px solid #dce5d3;border-radius:10px;padding:10px;height:100vh!important;min-height:0!important;box-sizing:border-box;background:#fcfdfb}.city-map-root.is-expanded{position:fixed;inset:0;z-index:1000}.city-map-root:fullscreen .city-map-stage,.city-map-root.is-expanded .city-map-stage{flex:1;aspect-ratio:auto;min-height:0}.city-map-root:fullscreen .city-map-tools,.city-map-root.is-expanded .city-map-tools{padding:12px 18px}.city-map-root:fullscreen .city-map-actions button,.city-map-root.is-expanded .city-map-actions button{font-size:14px;padding:8px 12px}.city-map-root:fullscreen .city-map-selection,.city-map-root.is-expanded .city-map-selection{margin-inline:18px}:global(body:has(.city-map-root.is-expanded)){overflow:hidden}@media(max-width:650px){.city-map-tools{padding:7px;gap:7px}.city-map-actions{gap:3px;flex-wrap:wrap}.city-select-label{display:none}.city-map-actions select{max-width:120px;font-size:10px}.city-map-actions .map-expand{padding-inline:6px}.city-map-bottom{padding:6px 8px}.city-scale{width:170px}.city-map-selection{margin-inline:5px;padding:9px}.city-map-selection>span{display:none}.city-map-selection small{font-size:10px}.compact .city-map-stage{min-height:290px}.city-map-hint{font-size:9px;left:5px}.city-map-note{font-size:9px}}
@media(prefers-reduced-motion:no-preference){.city-areas path{transition:fill .6s ease}.dragging .city-areas path{transition:none}}
</style>
