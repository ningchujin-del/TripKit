<script setup lang="ts">
import {onMounted,onBeforeUnmount,ref,watch} from 'vue'
import {init,use,type EChartsType} from 'echarts/core'
import {BarChart,LineChart,PieChart} from 'echarts/charts'
import {GridComponent,TooltipComponent,LegendComponent} from 'echarts/components'
import {CanvasRenderer} from 'echarts/renderers'
use([BarChart,LineChart,PieChart,GridComponent,TooltipComponent,LegendComponent,CanvasRenderer])
const props=defineProps<{option:any;label:string}>(),emit=defineEmits<{select:[index:number]}>(),el=ref<HTMLElement>()
let chart:EChartsType|undefined,observer:ResizeObserver|undefined
function click(event:any){emit('select',event.dataIndex)}
onMounted(()=>{chart=init(el.value!,undefined,{renderer:'canvas'});chart.on('click',click);chart.setOption(props.option);observer=new ResizeObserver(()=>chart?.resize());observer.observe(el.value!)})
watch(()=>props.option,value=>chart?.setOption(value,{notMerge:true,lazyUpdate:true}))
onBeforeUnmount(()=>{observer?.disconnect();chart?.off('click',click);chart?.dispose()})
</script>
<template><div ref="el" class="heat-chart" role="img" :aria-label="label"/></template>
