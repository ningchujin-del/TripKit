<script setup lang="ts">
import {toRef} from 'vue'
import RegionHeatMap from '@/components/RegionHeatMap.vue'
import {usePublicHeatmap} from './usePublicHeatmap'
const props=defineProps<{days:number}>()
const {data,loading,error,refresh}=usePublicHeatmap(toRef(props,'days'))
defineExpose({refresh})
</script>
<template><section class="public-region-map" aria-label="公开旅游热度地图">
  <div class="public-region-toolbar"><span>全国市域概览 <i>·</i> {{data?.cities.length||0}} 座城市有景点资料</span><span>展开省份，对比各市热度</span></div>
  <p v-if="error" class="public-region-error" role="alert">{{error}} <button @click="refresh">重试</button></p>
  <div class="public-region-frame"><RegionHeatMap :data="data" compact/><span v-if="loading" class="public-region-loading" role="status">正在更新…</span></div>
</section></template>
<style scoped>
.public-region-map{min-width:0}.public-region-toolbar{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:12px 0;color:#94a389;font-size:11px}.public-region-toolbar i{font-style:normal;margin:0 5px;color:#bdc8b9}.public-region-toolbar nav{display:flex;gap:3px;border:1px solid #e3eadc;border-radius:5px;padding:3px;background:#fff}.public-region-toolbar button{padding:5px 10px;border-radius:3px;background:transparent;color:#95a38c;font-size:11px}.public-region-toolbar button.active{background:#edf3e6;color:#75905f}.public-region-frame{position:relative;background:#fcfdfb;border-radius:7px;border:1px solid #edf1e6;padding:6px}.public-region-loading{position:absolute;top:10px;left:12px;color:#a2ae96;font-size:10px;background:#fffffff0;padding:6px 9px;border-radius:4px;pointer-events:none}.public-region-error{font-size:12px;color:#a47c57;padding:9px 12px;background:#fff7ed;border-radius:6px}.public-region-error button{background:none;text-decoration:underline;color:inherit;margin-left:8px}@media(max-width:650px){.public-region-toolbar{font-size:10px;align-items:flex-start}.public-region-toolbar>span{line-height:1.8}.public-region-toolbar nav{flex-shrink:0}.public-region-toolbar button{padding:5px 6px;font-size:10px}.public-region-frame{padding:2px}}
</style>
