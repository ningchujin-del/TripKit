<script setup lang="ts">
import {computed} from 'vue'
import HeatChart from './HeatChart.vue'
import type {Overview} from '@/api/heatmap'
const props=defineProps<{rows:Overview['ranks']}>(),emit=defineEmits<{select:[point:Overview['ranks'][number]]}>()
const option=computed(()=>({animationDuration:350,grid:{left:8,right:32,top:8,bottom:10,containLabel:true},tooltip:{trigger:'axis',renderMode:'richText',axisPointer:{type:'shadow'}},xAxis:{type:'value',splitLine:{lineStyle:{color:'#f0eaf5'}},axisLabel:{color:'#a18ead'}},yAxis:{type:'category',inverse:true,data:props.rows.map(r=>r.name),axisLine:{show:false},axisTick:{show:false},axisLabel:{color:'#88749b',width:110,overflow:'truncate'}},series:[{type:'bar',data:props.rows.map(r=>r.score),barMaxWidth:13,itemStyle:{color:'#9a7bc5',borderRadius:[0,4,4,0]},label:{show:true,position:'right',color:'#88749b'}}]}))
</script>
<template><div class="rank-content"><HeatChart v-if="rows.length" :option="option" label="景点热度前十，点击定位地图" @select="emit('select',rows[$event])"/><p v-else class="heat-empty">本周期暂无景点热度记录</p></div></template>
