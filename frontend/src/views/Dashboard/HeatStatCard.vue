<script setup lang="ts">
defineProps<{stat:{key:string;label:string;value:number;change:number|null}}>()
</script>
<template><article class="heat-stat"><span>{{stat.label}}</span><strong>{{stat.value.toLocaleString('zh-CN')}}</strong><small v-if="stat.key==='spots'">当前授权范围</small><small v-else-if="stat.change===null">昨日为零 · 暂无可比值</small><small v-else :class="stat.change>=0?'up':'down'">{{stat.change>=0?'↗':'↘'}} {{Math.abs(stat.change)}}% <em>较昨日同期</em></small></article></template>
