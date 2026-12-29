<script setup lang="ts">
import type {HeatFilters} from '@/api/heatmap'
defineProps<{modelValue:HeatFilters;regions:{city:string;province:string}[];scope?:string|null}>()
const emit=defineEmits<{ 'update:modelValue':[value:HeatFilters] }>()
function update(value:HeatFilters,key:string,event:Event){const raw=(event.target as HTMLInputElement).value;emit('update:modelValue',{...value,[key]:['minHeat','maxHeat'].includes(key)?Number(raw):raw})}
</script>
<template><form class="heat-filters" @submit.prevent>
  <label>时间范围<select :value="modelValue.timeRange" @change="update(modelValue,'timeRange',$event)"><option value="7d">近 7 天</option><option value="14d">近 14 天</option><option value="30d">近 30 天</option><option value="90d">近 90 天</option><option value="custom">自定义</option></select></label>
  <template v-if="modelValue.timeRange==='custom'"><label>开始日期<input type="date" :value="modelValue.startDate" @change="update(modelValue,'startDate',$event)"/></label><label>结束日期<input type="date" :value="modelValue.endDate" @change="update(modelValue,'endDate',$event)"/></label></template>
  <label>景点类型<select :value="modelValue.category" @change="update(modelValue,'category',$event)"><option value="">全部类型</option><option v-for="c in ['自然风光','历史人文','主题乐园','城市地标','休闲度假','其他']" :key="c">{{c}}</option></select></label>
  <label>行政区划<select :value="modelValue.region" @change="update(modelValue,'region',$event)"><option value="">{{scope||'全部地区'}}</option><optgroup v-for="province in [...new Set(regions.map(r=>r.province))]" :key="province" :label="province"><option v-if="!scope" :value="province">{{province}} · 全省</option><option v-for="r in regions.filter(r=>r.province===province)" :key="r.city" :value="r.city">{{r.city}}</option></optgroup></select></label>
  <label>最低热度<input type="number" min="0" max="1000000000000" :value="modelValue.minHeat" @change="update(modelValue,'minHeat',$event)"/></label>
  <label>最高热度<input type="number" min="0" max="1000000000000" :value="modelValue.maxHeat===1e12?'':modelValue.maxHeat" placeholder="不限" @change="(e)=>emit('update:modelValue',{...modelValue,maxHeat:(e.target as HTMLInputElement).value?Number((e.target as HTMLInputElement).value):1e12})"/></label>
</form></template>
