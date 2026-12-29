<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import {useRouter} from 'vue-router'
import AdminWorkspace from '@/components/AdminWorkspace.vue'
import AppIcon from '@/components/AppIcon.vue'
import HeatFilterBar from './HeatFilterBar.vue'
import HeatStatCard from './HeatStatCard.vue'
import HeatTopRankList from './HeatTopRankList.vue'
import HeatTrendChart from './HeatTrendChart.vue'
import HeatChart from './HeatChart.vue'
import RegionHeatMap from '@/components/RegionHeatMap.vue'
import {useHeatScreen} from './useHeatScreen'
import {getRegionDetails} from '@/api/heatmap'
import type {RegionSelection} from '@/data/regionHeatmap'
import {cityName} from '@/data/cityHeatmap'
import {auth,apiError,logout} from '@/stores/access'
const {filters,data,overview,activity,live,loading,error,refresh}=useHeatScreen()
const root=ref<HTMLElement>(),map=ref<InstanceType<typeof RegionHeatMap>>()
const router=useRouter(),query=ref(''),signingOut=ref(false),helpDialog=ref<HTMLDialogElement>()
const keyword=computed(()=>query.value.trim().toLocaleLowerCase())
const ranks=computed(()=>(overview.value?.ranks||[]).filter(row=>row.name.toLocaleLowerCase().includes(keyword.value)))
const visibleActivity=computed(()=>activity.value.filter(row=>row.name.toLocaleLowerCase().includes(keyword.value)))
async function signOut(){signingOut.value=true;try{await logout();await router.push('/login')}catch(e){error.value=apiError(e)}finally{signingOut.value=false}}
const selected=ref<RegionSelection>(),details=ref<any[]>([]),detailsTotal=ref(0),detailError=ref(''),detailNotice=ref(''),detailsLoading=ref(false)
let detailRequest:AbortController|undefined,detailVersion=0
async function select(point:RegionSelection){
  selected.value=point;details.value=[];detailsTotal.value=point.spotCount;detailError.value='';detailNotice.value='';detailRequest?.abort();const version=++detailVersion;detailsLoading.value=false
  if(data.value?.detailScope&&cityName(point.name)!==cityName(data.value.detailScope)){
    detailNotice.value='该城市热度与省内其他管理员共享；景点明细仅可查看本人授权城市。'
    return
  }
  const request=new AbortController();detailRequest=request;detailsLoading.value=true
  try{const result=await getRegionDetails({...filters.value,region:point.name},request.signal);if(version===detailVersion){details.value=result.items;detailsTotal.value=result.total}}
  catch(e){if(version===detailVersion&&!request.signal.aborted)detailError.value=apiError(e)}finally{if(version===detailVersion)detailsLoading.value=false}
}
async function fullscreen(){try{if(document.fullscreenElement)await document.exitFullscreen();else await root.value?.requestFullscreen()}catch{error.value='浏览器暂不支持全屏，可使用 F11'}}
const pie=(rows:{name:string;value:number}[],rose=false)=>({color:['#7869e6','#a18bdb','#aab6df','#82b9b0','#d9b887','#d5caed'],tooltip:{trigger:'item',renderMode:'richText'},legend:{bottom:0,type:'scroll',textStyle:{color:'#8a8499',fontSize:11},icon:'circle',itemWidth:7,itemHeight:7},series:[{type:'pie',radius:rose?['18%','63%']:['44%','65%'],roseType:rose?'area':undefined,center:['50%','42%'],data:rows,label:{show:false},itemStyle:{borderColor:'#fff',borderWidth:3},emphasis:{label:{show:true,color:'#635779'}}}]})
const origins=computed(()=>pie(overview.value?.origins||[])),categories=computed(()=>pie(overview.value?.categories||[],true))
const actionNames:Record<string,string>={view:'浏览了',favorite:'收藏了',generate:'生成攻略包含',navigate:'发起前往'}
watch(filters,()=>{selected.value=undefined;detailRequest?.abort();++detailVersion})
function localTime(value:string){return new Date(value).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}
onBeforeUnmount(()=>{detailRequest?.abort();++detailVersion})
</script>
<template><div ref="root" class="dashboard-page"><AdminWorkspace v-model:query="query" :busy="signingOut" search-placeholder="搜索景点排名与旅游动态…" content-class="admin-dashboard-content" @help="helpDialog?.showModal()" @sign-out="signOut"><section class="heat-screen">
  <div class="admin-breadcrumb">工作空间 <span>/</span> 可视化大屏 <span class="breadcrumb-right">TRIPKIT MANAGEMENT PLATFORM</span></div>
  <header class="admin-title-row"><div><h1>可视化大屏<span>Analytics</span></h1><p>查看旅游热度分布、景点表现与游客动态。</p></div><div class="title-actions"><button class="admin-secondary" :disabled="loading" @click="refresh"><AppIcon name="route" :size="15"/>{{loading?'刷新中…':'刷新数据'}}</button><button class="admin-secondary" aria-label="切换大屏全屏" @click="fullscreen">全屏 ⛶</button></div></header>
  <div class="heat-status"><span class="heat-scope">{{overview?.scope||auth.user?.region||'全域数据'}}</span><span>{{data?'更新于 '+localTime(data.updateTime):'等待更新'}}</span><span class="heat-live"><i :class="{connected:live}"/>{{live?'实时数据已连接':'数据定时更新'}}</span></div>
  <p v-if="error" class="heat-error" role="alert">{{error}} <button @click="refresh">重试</button></p>
  <section class="heat-stats"><HeatStatCard v-for="s in overview?.stats||[{key:'views',label:'今日浏览',value:0,change:null},{key:'generations',label:'今日生成攻略',value:0,change:null},{key:'active',label:'今日活跃用户',value:0,change:null},{key:'spots',label:'覆盖景点',value:0,change:null}]" :key="s.key" :stat="s"/></section>
  <div class="heat-layout"><aside class="heat-left"><section class="heat-panel heat-ranking"><header><h2>景点热度 TOP 10</h2><span>点击定位 ↗</span></header><HeatTopRankList :rows="ranks" @select="map?.locate($event)"/></section><section class="heat-panel heat-origins"><header><h2>游客来源</h2><span>按账号资料 · 去重访客</span></header><HeatChart v-if="overview?.origins.length" :option="origins" label="游客来源省份分布"/><p v-else class="heat-empty">暂无来源记录</p></section></aside>
  <section class="heat-center heat-panel"><header><div><h2>各地旅游热度</h2><p>{{data?.scope?data.scope+' · 全省市域热度':'按市分别着色'}} · {{data?.cities.filter(c=>c.count>0).length||0}} 座城市有热度 · {{data?.totalSpots||0}} 个景点</p></div><button class="heat-map-expand-button" @click="map?.toggleExpanded()">放大地图 ⛶</button></header>
    <HeatFilterBar v-model="filters" :regions="overview?.regions||[]" :scope="overview?.scope"/>
    <div class="heat-map-area heat-region-area"><RegionHeatMap ref="map" :data="data" :focus-region="data?.scope||filters.region||overview?.scope||''" @select="select"><template #overlay>
      <aside v-if="selected" class="heat-detail" aria-label="区域景点明细"><header><div><h3>{{selected.name}}</h3><small>区域内 {{detailsTotal}} 个景点{{detailNotice?' · 仅展示热度汇总':' · 最多显示100条'}}</small></div><button aria-label="关闭景点明细" @click="selected=undefined;detailRequest?.abort();detailVersion++">×</button></header><p v-if="detailsLoading">正在加载景点…</p><p v-if="detailError" role="alert">{{detailError}}</p><p v-if="detailNotice">热度 {{selected.count.toLocaleString('zh-CN')}} · {{detailNotice}}</p><ul><li v-for="row in details" :key="row.id"><div><strong>{{row.name}}</strong><small>{{row.city}} · {{row.category}} {{row.level}}</small></div><b>{{Number(row.score).toFixed(1)}}</b></li></ul></aside>
      </template></RegionHeatMap>
      <span v-if="loading" class="heat-region-loading">正在更新…</span>
    </div><footer class="heat-map-footer"><span>浏览 1 · 收藏 3 · 生成攻略 5 · 导航 8</span><span>近7天 ×1 · 近30天 ×0.5 · 更早 ×0.2</span></footer>
  </section>
  <aside class="heat-right"><section class="heat-panel heat-feed"><header><h2>实时旅游动态</h2><span :class="{connected:live}"><i/>{{live?'实时连接':'定时更新'}}</span></header><ol v-if="visibleActivity.length" class="heat-activity"><li v-for="row in visibleActivity" :key="row.id"><i/><div><p>游客{{actionNames[row.action]||'访问了'}}<strong>{{row.name}}</strong></p><time>{{localTime(row.time)}}</time></div></li></ol><p v-else class="heat-empty">{{keyword?'没有匹配的旅游动态':'等待新的旅行足迹'}}</p></section><section class="heat-panel heat-types"><header><h2>景点类型占比</h2><span>当前景点目录</span></header><HeatChart v-if="overview?.categories.length" :option="categories" label="景点目录类型占比玫瑰图"/><p v-else class="heat-empty">暂无景点</p></section><section class="heat-panel heat-trends"><header><h2>热度趋势</h2><span>行为加权分 · 不含衰减</span></header><HeatTrendChart :rows="overview?.trends||[]"/></section></aside></div>
  <footer class="heat-screen-footer"><span>旅游热度运营中心</span><span>北京时间 · 指标每30秒更新 · 热度每5分钟更新</span></footer>
</section><template #overlays><dialog ref="helpDialog" class="dashboard-help" aria-label="可视化大屏使用说明"><header><h2>可视化大屏使用说明</h2><button aria-label="关闭帮助" @click="helpDialog?.close()">×</button></header><p>通过时间、景点类型、地区与热度范围筛选图表。地图按城市使用渐变颜色表示热度，点击城市可查看景点明细。</p><p>点击热度排名可定位地图。支持放大地图或全屏查看，左侧导航可直接切换管理模块。</p><p>顶部搜索用于筛选景点排名与旅游动态。地图热度由同省管理员共享；其他统计与景点明细仅展示本人授权城市的数据。</p><button class="admin-primary" @click="helpDialog?.close()">我知道了</button></dialog></template></AdminWorkspace></div></template>
<style src="./heat-screen.css"></style>
