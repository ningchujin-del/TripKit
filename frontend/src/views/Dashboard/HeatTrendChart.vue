<script setup lang="ts">
import {computed,ref} from 'vue'
import HeatChart from './HeatChart.vue'
import type {Overview} from '@/api/heatmap'
const props=defineProps<{rows:Overview['trends']}>(),period=ref('day')
const data=computed(()=>{const grouped=new Map<string,number>();for(const row of props.rows){const d=new Date(row.date+'T00:00:00Z');if(period.value==='week')d.setUTCDate(d.getUTCDate()-(d.getUTCDay()+6)%7);const key=period.value==='month'?row.date.slice(0,7):d.toISOString().slice(0,10);grouped.set(key,(grouped.get(key)||0)+row.score)}return [...grouped]})
const option=computed(()=>({animationDuration:350,tooltip:{trigger:'axis',renderMode:'richText'},grid:{left:8,right:14,top:16,bottom:8,containLabel:true},xAxis:{type:'category',boundaryGap:false,data:data.value.map(r=>r[0].slice(5)||r[0]),axisLine:{lineStyle:{color:'#e9e1f1'}},axisLabel:{color:'#a18ead',hideOverlap:true},axisTick:{show:false}},yAxis:{type:'value',minInterval:1,axisLabel:{color:'#a18ead'},splitLine:{lineStyle:{color:'#f0eaf5'}}},series:[{name:'行为加权分',type:'line',smooth:.2,showSymbol:false,data:data.value.map(r=>r[1]),lineStyle:{color:'#9a7bc5',width:2},itemStyle:{color:'#9a7bc5'},areaStyle:{color:'#f3edf9'}}]}))
</script>
<template><div class="trend-content"><div class="heat-segment"><button v-for="(name,key) in {day:'日',week:'周',month:'月'}" :key="key" :class="{active:period===key}" @click="period=key">{{name}}</button></div><HeatChart :option="option" label="按行为发生时间统计的加权趋势"/></div></template>
