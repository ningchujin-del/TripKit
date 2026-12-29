<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import CityArtwork from '@/components/CityArtwork.vue'
import AppIcon from '@/components/AppIcon.vue'
import type { HotCity } from '@/api/showcase'

type Attraction={id:number;name:string;city:string;cover_image?:string;category?:string;level?:string}
const props=defineProps<{city:HotCity;attractions:Attraction[];saved:boolean;disabled:boolean}>()
const emit=defineEmits<{favorite:[]}>()
const router=useRouter(),activeIndex=ref(0),hovered=ref(false),focused=ref(false),paused=computed(()=>hovered.value||focused.value),reduceMotion=ref(false),failedImages=ref(new Set<number>())
const activeAttraction=computed(()=>props.attractions[activeIndex.value])
let timer:ReturnType<typeof setInterval>|undefined,media:MediaQueryList|undefined
function select(index:number,event?:Event){event?.preventDefault();event?.stopPropagation();if(!props.attractions.length)return;activeIndex.value=(index+props.attractions.length)%props.attractions.length}
function rotate(){clearInterval(timer);if(!paused.value&&!reduceMotion.value&&props.attractions.length>1)timer=setInterval(()=>select(activeIndex.value+1),4500)}
function keydown(event:KeyboardEvent){if(event.key==='ArrowLeft'){event.preventDefault();select(activeIndex.value-1)}if(event.key==='ArrowRight'){event.preventDefault();select(activeIndex.value+1)}}
function focusOut(event:FocusEvent){if(!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node|null))focused.value=false}
function openCity(){void router.push(`/destinations/${encodeURIComponent(props.city.city)}`)}
function preloadNext(){const next=props.attractions[(activeIndex.value+1)%props.attractions.length];if(next?.cover_image&&typeof Image!=='undefined'){const image=new Image();image.src=next.cover_image}}
function onMotionChange(event:MediaQueryListEvent){reduceMotion.value=event.matches}
watch(()=>props.city.city,()=>{activeIndex.value=0;failedImages.value=new Set()})
watch(()=>props.attractions.map(spot=>spot.id).join('|'),()=>{activeIndex.value=0;failedImages.value=new Set();rotate();preloadNext()})
watch([activeIndex,paused,reduceMotion],()=>{rotate();preloadNext()})
onMounted(()=>{media=window.matchMedia('(prefers-reduced-motion: reduce)');reduceMotion.value=media.matches;media.addEventListener?.('change',onMotionChange);rotate();preloadNext()})
onBeforeUnmount(()=>{clearInterval(timer);media?.removeEventListener?.('change',onMotionChange)})
</script>

<template>
 <article class="city-spot-card" @mouseenter="hovered=true" @mouseleave="hovered=false" @focusin="focused=true" @focusout="focusOut" @keydown="keydown">
  <a class="city-card-link" :href="`/destinations/${encodeURIComponent(city.city)}`" :aria-label="city.city+'城市详情'" @click.prevent="openCity">
   <Transition name="spot-fade">
    <div v-if="activeAttraction?.cover_image&&!failedImages.has(activeAttraction.id)" :key="'photo-'+activeAttraction.id" class="city-card-image"><img :src="activeAttraction.cover_image" :alt="city.city+' '+activeAttraction.name+'景点照片'" decoding="async" @error="failedImages.add(activeAttraction.id)"/></div>
    <div v-else :key="'art-'+(activeAttraction?.id??city.id)" class="city-card-image"><CityArtwork :city="city.city" :area="city.area"/></div>
   </Transition>
   <span class="city-card-shade"/><span class="city-card-title"><small>热门城市 {{city.rank}}</small><strong>{{city.city}}</strong><span v-if="activeAttraction">{{activeAttraction.name}}</span></span>
  </a>
  <button type="button" class="city-card-favorite" :class="{saved}" :aria-label="(saved?'取消收藏':'收藏')+city.city" :aria-pressed="saved" :disabled="disabled" @click.stop.prevent="emit('favorite')"><AppIcon name="heart" :size="19"/></button>
  <div v-if="attractions.length" class="city-spot-dots" :aria-label="city.city+'景点选择'"><button v-for="(spot,index) in attractions" :key="spot.id" type="button" :aria-label="city.city+'：查看第 '+(index+1)+' 个景点 '+spot.name" :aria-pressed="activeIndex===index" :class="{active:activeIndex===index}" @click="select(index,$event)"/></div>
 </article>
</template>

<style scoped>
.city-spot-card{position:relative;aspect-ratio:16/9;min-width:0;overflow:hidden;border:1px solid #e5eae3;border-radius:13px;background:#e9efe6;box-shadow:0 4px 15px #2745340b}.city-card-link{position:absolute;inset:0;display:block;overflow:hidden;color:#fff;text-decoration:none}.city-card-image,.city-card-image>img{position:absolute;inset:0;width:100%;height:100%}.city-card-image>img{object-fit:cover}.city-card-image :deep(.city-artwork){height:100%}.city-card-image :deep(.art-city){display:none}.spot-fade-enter-active,.spot-fade-leave-active{transition:opacity .28s ease,transform .28s ease}.spot-fade-enter-from{opacity:0;transform:translateX(5px)}.spot-fade-leave-to{opacity:0;transform:translateX(-5px)}.city-card-shade{position:absolute;inset:0;background:linear-gradient(180deg,#173c3525 0%,transparent 35%,#153b35bc 100%);pointer-events:none}.city-card-title{position:absolute;left:16px;right:56px;top:14px;display:flex;flex-direction:column;gap:3px;text-shadow:0 1px 8px #12352c80}.city-card-title small{font-size:11px;color:#ffffffe8}.city-card-title strong{font-size:23px;line-height:1.2;letter-spacing:1px}.city-card-title>span{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px;color:#ffffffe8}.city-card-favorite{position:absolute;right:13px;top:12px;z-index:2;display:grid;place-items:center;width:37px;height:37px;border:1px solid #ffffffa8;border-radius:50%;background:#ffffffe6;color:#70886f;cursor:pointer}.city-card-favorite.saved{background:#fff0f2;color:#b97282}.city-card-favorite.saved :deep(svg){fill:#efc6ce}.city-card-favorite:disabled{opacity:.55;cursor:default}.city-spot-dots{position:absolute;left:50%;bottom:7px;z-index:3;display:flex;align-items:center;justify-content:center;gap:5px;transform:translateX(-50%)}.city-spot-dots button{display:grid;place-items:center;width:26px;height:26px;padding:0;border:0;background:transparent;cursor:pointer}.city-spot-dots button:before{content:'';width:8px;height:8px;border:1px solid #fff;border-radius:50%;background:#ffffff78;box-shadow:0 1px 5px #102c2766;transition:transform .18s,background .18s,box-shadow .18s}.city-spot-dots button.active:before{background:#fff;transform:scale(1.15);box-shadow:0 0 0 3px #ffffff56,0 1px 5px #102c2766}.city-spot-dots button:focus-visible{outline:2px solid white;outline-offset:-2px;border-radius:50%}.city-card-link:focus-visible,.city-card-favorite:focus-visible{outline:2px solid #fff;outline-offset:-4px}@media(prefers-reduced-motion:reduce){.spot-fade-enter-active,.spot-fade-leave-active,.city-spot-dots button:before{transition:none}}
</style>
