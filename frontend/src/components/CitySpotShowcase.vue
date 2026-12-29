<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import CitySpotCard from '@/components/CitySpotCard.vue'
import http from '@/api/http'
import { apiError, auth, can } from '@/stores/access'
import type { HotCity } from '@/api/showcase'

type Attraction={id:number;name:string;city:string;cover_image?:string;category?:string;level?:string}
const props=defineProps<{items:HotCity[];loading:boolean;error?:boolean}>()
const router=useRouter(),spotsByCity=ref<Record<string,Attraction[]>>({})
const favorites=ref<string[]>([]),favoriteBusy=ref(false),favoriteError=ref('')
const visibleCities=computed(()=>props.items.slice(0,3))
let requestVersion=0,controller:AbortController|undefined
const cache=new Map<string,Attraction[]>()
watch(()=>props.items,async items=>{
 const cities=items.slice(0,3),version=++requestVersion
 controller?.abort();favoriteError.value=''
 if(!cities.length){spotsByCity.value={};return}
 spotsByCity.value=Object.fromEntries(cities.map(city=>[city.city,cache.get(city.city)||[]]))
 const missing=cities.filter(city=>!cache.has(city.city))
 if(!missing.length)return
 const currentController=new AbortController();controller=currentController
 await Promise.allSettled(missing.map(async city=>{
   const {data}=await http.get<Attraction[]>('/api/public/attraction-cards',{params:{city:city.city,limit:3},signal:currentController.signal})
   if(version!==requestVersion)return
   const rows=(Array.isArray(data)?data:[]).filter(row=>row.city===city.city)
   rows.sort((a,b)=>Number(!!b.cover_image)-Number(!!a.cover_image))
   cache.set(city.city,rows.slice(0,3))
   spotsByCity.value={...spotsByCity.value,[city.city]:cache.get(city.city)||[]}
 }))
},{immediate:true})
async function loadFavorites(){if(!auth.user||!can('personal.manage'))return;try{favorites.value=(await http.get('/api/personal')).data.favorites||[]}catch{}}
async function toggleFavorite(city:HotCity){if(!auth.user){void router.push('/login?redirect=/');return}if(!can('personal.manage')||favoriteBusy.value)return;favoriteBusy.value=true;favoriteError.value='';try{const key='destination:'+city.id;const {data}=await http.post('/api/personal/actions',{key,action:favorites.value.includes(key)?'unfavorite':'favorite'});favorites.value=data.favorites}catch(error){favoriteError.value=apiError(error)}finally{favoriteBusy.value=false}}
onMounted(()=>void loadFavorites())
onBeforeUnmount(()=>{requestVersion++;controller?.abort()})
</script>

<template>
 <section v-if="props.loading&&!visibleCities.length" class="city-spot-skeleton" aria-busy="true" aria-label="正在加载目的地"><i v-for="n in 3" :key="n"/></section>
 <section v-else-if="visibleCities.length" class="city-spot-showcase" aria-label="热门城市景点">
  <CitySpotCard v-for="city in visibleCities" :key="city.id" :city="city" :attractions="spotsByCity[city.city]||[]" :saved="favorites.includes('destination:'+city.id)" :disabled="favoriteBusy||!!auth.user&&!can('personal.manage')" @favorite="toggleFavorite(city)"/>
  <p v-if="favoriteError" class="favorite-error" role="alert">{{favoriteError}}</p>
 </section>
</template>

<style scoped>
.city-spot-skeleton{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:17px}.city-spot-skeleton i{display:block;aspect-ratio:16/9;border-radius:13px;background:linear-gradient(100deg,#e9efe6 20%,#f6f8f3 45%,#e9efe6 70%);background-size:250% 100%;animation:city-shimmer 1.7s linear infinite}.city-spot-showcase{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:17px}.favorite-error{grid-column:1/-1;margin:0;color:#a66f58;font-size:11px}@keyframes city-shimmer{to{background-position:-150% 0}}@media(max-width:950px){.city-spot-skeleton,.city-spot-showcase{grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}}@media(max-width:600px){.city-spot-skeleton,.city-spot-showcase{grid-auto-flow:column;grid-auto-columns:82%;grid-template-columns:none;overflow-x:auto;overscroll-behavior-x:contain;scroll-snap-type:x mandatory;padding:1px 1px 8px}.city-spot-skeleton i,.city-spot-showcase>*{scroll-snap-align:start}}@media(prefers-reduced-motion:reduce){.city-spot-skeleton i{animation:none}}
</style>
