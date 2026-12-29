<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { AMapPoint, AMapRoute, BaseMap } from '@/api/amap'
import { getMapTile } from '@/api/amap'
import { fitLocations, project, unproject, mapImageTransform, mapPointerDelta, panMapCenter, zoomMapAt, type MapImageView, type MapView } from '@/data/mapProjection'
import { PointIndex, visiblePoints, itineraryLines, type VisiblePoint } from '@/data/mapViewport'
import { RasterTileCache, rasterTiles, tileBatch, TILE_SIZE, type RasterTile } from '@/data/mapTiles'
import { drawMapPoints } from '@/data/mapCanvas'

const props=defineProps<{points:AMapPoint[];routes:AMapRoute[];selected:string;ids:string[];mode:string;baseMap?:BaseMap}>()
const emit=defineEmits<{select:[id:string];ready:[];error:[message:string];interaction:[active:boolean]}>()
const root=ref<HTMLElement>(),layer=ref<HTMLElement>(),bitmapLayer=ref<HTMLElement>(),canvas=ref<HTMLCanvasElement>()
const loading=ref(false),error=ref(''),interacting=ref(false)
// Keep all cameras, cache, image and map objects outside deep Vue proxies.
let size={width:640,height:640},camera:MapView={center:props.baseMap?.center||[104,35],zoom:props.baseMap?.zoom||4}
let snapshot:MapImageView={...camera,width:896,height:896},sceneReady=false,measured=false,disposed=false,lastFitIds=''
let index=new PointIndex(props.points),rendered:VisiblePoint[]=[]
const cache=new RasterTileCache((tile,signal)=>getMapTile(tile,signal))
let tiles=new Map<string,HTMLImageElement>(),observer:ResizeObserver|undefined,controller:AbortController|undefined
let timer:ReturnType<typeof setTimeout>|undefined,frame=0,animation=0,version=0,wheelDelta=0,wheelAnchor:[number,number]=[0,0],targetZoom:number|undefined
let drag:{pointer:number;x:number;y:number;dx:number;dy:number;rect:{width:number;height:number};camera:MapView}|undefined
let suppressClick=false

function paint() {
  if(!layer.value)return
  const t=mapImageTransform(snapshot,camera,size)
  layer.value.style.transform=`translate3d(${t.x}px,${t.y}px,0) scale(${t.scale})`
}
function beginMotion() {
  clearTimeout(timer);controller?.abort();version++
  if(!interacting.value){interacting.value=true;emit('interaction',true)}
}
function schedule(delay=200) {clearTimeout(timer);timer=setTimeout(()=>{timer=undefined;void settle()},delay)}
function cancelPendingFrame(){if(frame)cancelAnimationFrame(frame);frame=0;wheelDelta=0}
function pointXY(location:[number,number]):[number,number] {
  const a=project(location,snapshot.zoom),b=project(snapshot.center,snapshot.zoom),world=TILE_SIZE*2**snapshot.zoom
  return [((a[0]-b[0]+world/2)%world+world)%world-world/2+snapshot.width/2,a[1]-b[1]+snapshot.height/2]
}
function drawOverlays() {
  const element=canvas.value;if(!element)return
  const ratio=Math.min(window.devicePixelRatio||1,2)
  const width=Math.ceil(snapshot.width*ratio),height=Math.ceil(snapshot.height*ratio)
  if(element.width!==width)element.width=width
  if(element.height!==height)element.height=height
  element.style.width=`${snapshot.width}px`;element.style.height=`${snapshot.height}px`
  const ctx=element.getContext('2d');if(!ctx)return
  ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,snapshot.width,snapshot.height)
  // One geographic transform for routes, points and tiles keeps POIs aligned.
  for(const line of itineraryLines(props.points,props.routes,props.ids)) {
    ctx.beginPath();line.path.forEach((p,i)=>{const [x,y]=pointXY(p);if(i)ctx.lineTo(x,y);else ctx.moveTo(x,y)})
    ctx.strokeStyle=props.mode==='步行'?'#35a47c':'#4388ff';ctx.lineWidth=4;ctx.setLineDash(line.dashed?[7,7]:[]);ctx.stroke()
  }
  ctx.setLineDash([])
  const origin=project(snapshot.center,snapshot.zoom)
  const sw=unproject([origin[0]-snapshot.width/2,origin[1]+snapshot.height/2],snapshot.zoom)
  const ne=unproject([origin[0]+snapshot.width/2,origin[1]-snapshot.height/2],snapshot.zoom)
  rendered=visiblePoints(index,{west:sw[0],south:sw[1],east:ne[0],north:ne[1]},camera.zoom,props.ids,props.selected)
  drawMapPoints(ctx,rendered,p=>pointXY(p.location),camera.zoom>=14)
}
function syncTiles(wanted:RasterTile[]) {
  const desired=new Set<string>()
  for(const tile of wanted) {
    const entry=cache.peek(tile);if(!entry)continue
    desired.add(tile.key)
    const bitmap=tiles.get(tile.key)||entry.bitmap
    // Reuse image nodes by tile ID, adding/removing only the viewport diff.
    if(!tiles.has(tile.key)){tiles.set(tile.key,bitmap);bitmapLayer.value?.appendChild(bitmap)}
    const [x,y]=pointXY(tile.center)
    bitmap.style.left=`${x-TILE_SIZE/2}px`;bitmap.style.top=`${y-TILE_SIZE/2}px`
  }
  for(const [key,bitmap] of tiles)if(!desired.has(key)){bitmap.remove();tiles.delete(key)}
}
async function settle() {
  if(disposed||!measured||drag)return
  const current=++version,request=new AbortController();controller?.abort();controller=request
  const view={center:[...camera.center] as [number,number],zoom:camera.zoom},visible=rasterTiles(view,size)
  loading.value=visible.some(tile=>!cache.peek(tile));error.value=''
  try {
    await tileBatch(visible,cache,request.signal)
    if(disposed||request.signal.aborted||version!==current)return
    const scale=2**(view.zoom-Math.round(view.zoom))
    snapshot={center:view.center,zoom:Math.round(view.zoom),width:size.width/scale+256,height:size.height/scale+256}
    if(layer.value){layer.value.style.width=`${snapshot.width}px`;layer.value.style.height=`${snapshot.height}px`}
    syncTiles(rasterTiles(view,size,1));drawOverlays();paint();sceneReady=true
    loading.value=false;interacting.value=false;emit('interaction',false);emit('ready')
    // Fetch exactly one outer ring after foreground coverage, using 2 workers.
    // Optional prefetch failures never invalidate an already ready map.
    const ring=rasterTiles(view,size,1),foreground=new Set(visible.map(tile=>tile.key))
    const extra=ring.filter(tile=>!foreground.has(tile.key)&&!cache.peek(tile))
    try{await tileBatch(extra,cache,request.signal,2)}catch{}
    if(!disposed&&!request.signal.aborted&&version===current)syncTiles(ring)
    cache.prune(new Set(tiles.keys()))
  }catch(e){
    if(!disposed&&!request.signal.aborted&&version===current){
      if(import.meta.env.DEV)console.warn('Map tile rendering failed:',e instanceof Error?e.message:'render failure')
      error.value='地图暂时无法加载';emit('error',error.value)
    }
  }finally{
    if(version===current){loading.value=false;interacting.value=false;emit('interaction',false)}
    cache.prune(new Set(tiles.keys()))
  }
}
function fitView() {
  if(drag)finish()
  cancelPendingFrame()
  if(animation){cancelAnimationFrame(animation);animation=0}
  beginMotion();targetZoom=undefined
  camera=props.points.length?fitLocations(props.points.map(p=>p.location),size.width,size.height):props.baseMap||{center:[104,35],zoom:4}
  lastFitIds=props.points.map(p=>p.id).join('|');paint();schedule(sceneReady?200:0)
}
function zoomBy(delta:number,anchor?:[number,number]) {
  if(drag)finish()
  cancelPendingFrame()
  const next=Math.max(3,Math.min(17,(targetZoom??camera.zoom)+delta))
  if(next===camera.zoom)return
  beginMotion();if(animation)cancelAnimationFrame(animation)
  const start={center:[...camera.center] as [number,number],zoom:camera.zoom},started=performance.now()
  const pivot=anchor||[size.width/2,size.height/2];targetZoom=next
  // Smooth camera interpolation reuses the composited layer; no network or
  // per-POI projection runs inside animation frames.
  const animate=(now:number)=>{
    const t=Math.min(1,(now-started)/180),ease=1-(1-t)**3
    camera=zoomMapAt(start,start.zoom+(next-start.zoom)*ease,size,pivot);paint()
    if(t<1)animation=requestAnimationFrame(animate)
    else{animation=0;targetZoom=undefined;schedule()}
  }
  animation=requestAnimationFrame(animate)
}
function wheel(event:WheelEvent) {
  if((event.target as HTMLElement).closest('button,a'))return
  if(drag)finish()
  if(animation){cancelAnimationFrame(animation);animation=0;targetZoom=undefined}
  beginMotion()
  const rect=root.value!.getBoundingClientRect()
  wheelDelta+=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?rect.height:1)
  wheelAnchor=mapPointerDelta(event.clientX-rect.left,event.clientY-rect.top,rect,size)
  if(!frame)frame=requestAnimationFrame(()=>{
    frame=0;camera=zoomMapAt(camera,Math.max(3,Math.min(17,camera.zoom-wheelDelta/300)),size,wheelAnchor)
    wheelDelta=0;paint();schedule()
  })
}
function focus(location:[number,number]) {
  if(drag)finish()
  cancelPendingFrame()
  const a=project(location,camera.zoom),b=project(camera.center,camera.zoom)
  const x=a[0]-b[0]+size.width/2,y=a[1]-b[1]+size.height/2
  if(x>=45&&x<=size.width-45&&y>=100&&y<=size.height-210){if(!interacting.value)drawOverlays();return}
  beginMotion();camera={...camera,center:location};paint();schedule()
}
function start(event:PointerEvent) {
  if(drag||!event.isPrimary||event.button!==0||(event.target as HTMLElement).closest('button,a'))return
  if(animation){cancelAnimationFrame(animation);animation=0;targetZoom=undefined}
  cancelPendingFrame()
  beginMotion();suppressClick=false
  const rect=root.value!.getBoundingClientRect()
  drag={pointer:event.pointerId,x:event.clientX,y:event.clientY,dx:0,dy:0,rect:{width:rect.width,height:rect.height},camera:{center:[...camera.center],zoom:camera.zoom}}
  root.value?.setPointerCapture(event.pointerId);event.preventDefault()
}
function move(event:PointerEvent) {
  if(!drag||event.pointerId!==drag.pointer)return
  ;[drag.dx,drag.dy]=mapPointerDelta(event.clientX-drag.x,event.clientY-drag.y,drag.rect,size)
  if(Math.hypot(drag.dx,drag.dy)>4)suppressClick=true
  // Dragging ONLY changes one GPU transform at most once per frame.
  if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(drag){camera={center:panMapCenter(drag.camera.center,drag.camera.zoom,drag.dx,drag.dy),zoom:drag.camera.zoom};paint()}})
}
function finish(event?:PointerEvent) {
  if(!drag||(event&&event.pointerId!==drag.pointer))return
  if(event?.type==='pointerup')[drag.dx,drag.dy]=mapPointerDelta(event.clientX-drag.x,event.clientY-drag.y,drag.rect,size)
  const old=drag;drag=undefined
  if(frame){cancelAnimationFrame(frame);frame=0}
  camera={center:panMapCenter(old.camera.center,old.camera.zoom,old.dx,old.dy),zoom:old.camera.zoom};paint()
  if(root.value?.hasPointerCapture(old.pointer))root.value.releasePointerCapture(old.pointer)
  schedule()
}
function selectPoint(event:MouseEvent) {
  if(suppressClick){suppressClick=false;return}
  const rect=root.value!.getBoundingClientRect(),[x,y]=mapPointerDelta(event.clientX-rect.left,event.clientY-rect.top,rect,size)
  const t=mapImageTransform(snapshot,camera,size)
  const hit=rendered.slice().sort((a,b)=>b.style-a.style).find(p=>{const pos=pointXY(p.location);return Math.hypot(t.x+pos[0]*t.scale-x,t.y+pos[1]*t.scale-y)<18})
  if(hit)emit('select',hit.id)
}
function keyboard(event:KeyboardEvent) {
  if(!['ArrowLeft','ArrowRight','Enter',' '].includes(event.key)||!rendered.length)return
  event.preventDefault()
  const current=rendered.findIndex(p=>p.id===props.selected)
  const next=(Math.max(0,current)+(event.key==='ArrowLeft'?-1:event.key==='ArrowRight'?1:0)+rendered.length)%rendered.length
  emit('select',rendered[next].id)
}
onMounted(()=>{
  observer=new ResizeObserver(entries=>{
    const box=entries[0].contentRect;if(box.width<1||box.height<1)return
    if(measured&&Math.abs(box.width-size.width)<.5&&Math.abs(box.height-size.height)<.5)return
    if(drag)finish()
    const first=!measured;measured=true;size={width:box.width,height:box.height}
    if(first&&props.points.length)fitView();else{paint();schedule(first?0:200)}
  })
  if(root.value)observer.observe(root.value)
})
watch(()=>props.points,()=>{
  index=new PointIndex(props.points)
  if(measured&&props.points.length&&props.points.map(p=>p.id).join('|')!==lastFitIds)fitView()
  else if(!interacting.value)drawOverlays()
})
watch(()=>[props.routes,props.ids,props.mode],()=>{if(!interacting.value)drawOverlays()})
watch(()=>props.selected,()=>{const p=props.points.find(p=>p.id===props.selected);if(p)focus(p.location);else if(!interacting.value)drawOverlays()})
onBeforeUnmount(()=>{
  disposed=true;version++;controller?.abort();clearTimeout(timer);observer?.disconnect()
  if(frame)cancelAnimationFrame(frame);if(animation)cancelAnimationFrame(animation)
  cache.dispose();tiles.clear();emit('interaction',false)
})
defineExpose({zoomBy,fitView,focus})
</script>
<template>
  <div ref="root" class="static-map" :class="{interacting}" aria-label="地图，可拖动调整位置" @pointerdown="start" @pointermove="move" @pointerup="finish" @pointercancel="finish" @lostpointercapture="finish" @wheel.prevent="wheel">
    <div ref="layer" class="map-layer"><div ref="bitmapLayer" class="map-bitmap"/><canvas ref="canvas" tabindex="0" role="img" aria-label="行程景点与路线，点击选点，左右方向键切换景点" @click="selectPoint" @keydown="keyboard"/></div>
    <span v-if="loading" class="map-loading">底图加载中…</span><button v-if="error" class="map-retry" @click="settle">{{error}} · 重试</button>
  </div>
</template>
<style scoped>
.static-map{position:absolute;inset:0;overflow:hidden;cursor:grab;touch-action:none;background:#eaf3f5;user-select:none;contain:layout paint;will-change:transform;transform:translateZ(0)}.static-map.interacting{cursor:grabbing}.static-map.interacting *{transition:none!important;box-shadow:none!important;backdrop-filter:none!important}.map-layer{position:absolute;left:0;top:0;transform-origin:0 0;will-change:transform;backface-visibility:hidden}.map-bitmap{position:absolute;inset:0;pointer-events:none}.map-bitmap :deep(img){position:absolute;width:512px;height:512px;max-width:none;user-select:none}.map-layer>canvas{position:absolute;left:0;top:0;outline-offset:-3px}.map-loading{position:absolute;bottom:10px;right:12px;font-size:12px;color:#71859a;pointer-events:none}.map-retry{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);background:white;padding:14px 20px;border-radius:12px;color:#58708a}
</style>
