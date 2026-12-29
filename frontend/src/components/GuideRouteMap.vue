<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import PlannerMap from './PlannerMap.vue'
import {selectMapData} from '@/data/amapData'
import type {Plan} from '@/data/planner'
import type {AMapData} from '@/api/amap'
const props=defineProps<{plan:Plan}>()
const active=ref(-1),selected=ref('')
const days=computed(()=>props.plan.days||[])
const stops=computed(()=>active.value<0?days.value.flatMap(d=>d.stops||[]):days.value[active.value]?.stops||[])
const data=computed<AMapData|undefined>(()=>{
 if(active.value>=0)return days.value[active.value]?.mapData||selectMapData(props.plan.mapData,stops.value)
 if(props.plan.mapData)return props.plan.mapData
 const maps=days.value.flatMap(d=>d.mapData?[d.mapData]:[])
 if(!maps.length)return undefined
 return {...maps[0],points:maps.flatMap(m=>m.points),routes:maps.flatMap(m=>m.routes),unresolved:maps.flatMap(m=>m.unresolved)}
})
watch(()=>props.plan.id,()=>{active.value=-1;selected.value=''})
function choose(index:number){active.value=index;selected.value=''}
</script>
<template><section v-if="stops.length&&(data||stops.some(s=>s.location))" class="guide-route-map" aria-label="攻略路线地图"><header><h2>路线地图</h2><nav aria-label="选择行程路线"><button type="button" :class="{active:active<0}" @click="choose(-1)">全程</button><button type="button" v-for="(day,index) in days" :key="day.id||index" :class="{active:active===index}" @click="choose(index)">第 {{index+1}} 天</button></nav></header><div class="guide-route-canvas"><PlannerMap read-only :saved-data="data" :stops="stops" :selected="selected" :day="active" :destination="plan.requirements?.destination||''" :mode="data?.mode||'公共交通'" @select="selected=$event" @previous="choose(Math.max(0,active-1))" @next="choose(Math.min(days.length-1,active+1))"/></div><small v-if="data?.fetched_at">线路查询时间：{{new Date(data.fetched_at).toLocaleString('zh-CN')}}</small></section></template>
<style scoped>.guide-route-map{margin:20px 0 25px;border:1px solid #e3e9da;border-radius:12px;background:#fff;overflow:hidden}.guide-route-map header{padding:17px 20px;display:flex;gap:15px;align-items:center;flex-wrap:wrap}.guide-route-map h2{font-size:20px;font-weight:500;color:#66825e}.guide-route-map nav{display:flex;flex-wrap:wrap;gap:6px;margin-left:auto}.guide-route-map nav button{font-size:14px;border:1px solid #e3e9da;border-radius:6px;padding:6px 10px;background:#fff;color:#8e9f85}.guide-route-map nav button.active{background:#edf4e6;color:#6e8d5d}.guide-route-canvas{height:430px}.guide-route-map>small{display:block;padding:10px 18px;color:#95a38d;font-size:13px}.guide-route-canvas :deep(.planner-map){min-height:0;border-radius:0}@media(max-width:600px){.guide-route-canvas{height:390px}}
</style>
