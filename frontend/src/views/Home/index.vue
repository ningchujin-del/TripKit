<script setup lang="ts">
import AppIcon from '@/components/AppIcon.vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { getHotDestinations, type HotCity } from '@/api/showcase'
import CitySpotShowcase from '@/components/CitySpotShowcase.vue'
import PublicHeatMap from './PublicHeatMap.vue'
import TrendChart from '@/views/Dashboard/TrendChart.vue'
import { useDashboard } from '@/views/Dashboard/useDashboard'
const {data,days,loading,error,load,number,rate,duration,colors,donut}=useDashboard('public')
const publicMap=ref<InstanceType<typeof PublicHeatMap>>()
const hotCities=ref<HotCity[]>([])
const showcaseLoading=ref(true)
const hotError=ref(false)
const trendMode=ref<'generation'|'activity'>('generation')
const controller=new AbortController()
let showcaseTimer:ReturnType<typeof setInterval>|undefined
async function loadHotCities(){
  try {
    const result=await getHotDestinations(controller.signal)
    hotCities.value=result.items||[]
    hotError.value=false
  } catch {hotError.value=true} finally {showcaseLoading.value=false}
}
onMounted(()=>{void loadHotCities();showcaseTimer=setInterval(()=>{void loadHotCities()},300000)})
onBeforeUnmount(()=>{controller.abort();clearInterval(showcaseTimer)})
function changeTrend(event:KeyboardEvent){
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return
  event.preventDefault()
  trendMode.value=event.key==='Home'?'generation':event.key==='End'?'activity':trendMode.value==='generation'?'activity':'generation'
  document.getElementById(trendMode.value+'-tab')?.focus()
}
function refresh(){void load();publicMap.value?.refresh()}
</script>
<template>
  <div class="home-insights">
    <div class="welcome-row"><div><span class="overline">EXPLORE MORE. TRAVEL BETTER.</span><h1>每一段好旅程，从这里开始<span>✧</span></h1></div><router-link to="/destinations" class="home-outline">探索目的地 <AppIcon name="chevron" :size="16"/></router-link></div>
    <section class="journey-banner"><div><span class="banner-label"><AppIcon name="spark" :size="15"/> YOUR NEXT ADVENTURE</span><h2>心之所向，即刻启程。</h2><p>告诉 AI 你的目的地，<br/>把每一个旅行想法，变成触手可及的行程。</p><router-link to="/travel/create" class="home-cta"><AppIcon name="spark" :size="17"/>开始规划我的旅程 <span>↗</span></router-link></div><div class="banner-note"><span>TRIPKIT JOURNAL</span><strong>去看山河，<br/>也遇见自己。</strong><small>Plan less. Experience more.</small></div></section>
    <section v-if="showcaseLoading||hotCities.length||hotError" class="home-inspiration" aria-labelledby="inspiration-title">
      <header class="inspiration-heading"><h2 id="inspiration-title">目的地灵感<span>下一站，去哪里</span></h2><router-link to="/destinations">全部城市<AppIcon name="chevron" :size="15"/></router-link></header>
      <CitySpotShowcase :items="hotCities" :loading="showcaseLoading" :error="hotError"/>
    </section>
    <div class="insight-toolbar"><div><span class="live-dot"/><h2>旅行数据一览</h2><span class="public-tag">全平台 · 实时统计</span></div><div><select v-model.number="days" aria-label="首页趋势统计周期" :disabled="loading"><option v-for="d in [7,14,30]" :key="d" :value="d">近 {{d}} 天</option></select><button :disabled="loading" class="home-refresh" @click="refresh"><AppIcon name="route" :size="15"/>{{loading?'更新中':'刷新'}}</button></div></div>
    <p v-if="error" class="home-error" role="alert">{{error}}<button @click="refresh">重新加载</button></p>
    <div v-if="!data" class="home-loading">{{loading?'正在汇总旅行数据…':'统计数据暂时不可用'}}</div>
    <template v-else>
      <section class="home-metrics" aria-label="首页核心指标">
        <article><span class="metric-icon lavender"><AppIcon name="users" :size="21"/></span><div><span>旅行伙伴</span><strong>{{number(data.core.users_total)}}<small>位</small></strong><p>平台注册账号</p></div></article>
        <article><span class="metric-icon mint"><AppIcon name="folder" :size="21"/></span><div><span>旅行攻略</span><strong>{{number(data.core.guides_total)}}<small>篇</small></strong><p>已公开 {{number(data.core.published_guides)}} 篇</p></div></article>
        <article><span class="metric-icon peach"><AppIcon name="trend" :size="21"/></span><div><span>今日新攻略</span><strong>{{number(data.core.today_new_guides)}}<small>篇</small></strong><p>北京时间 · 今日新增</p></div></article>
        <article><span class="metric-icon lemon"><AppIcon name="check" :size="21"/></span><div><span>规划成功率</span><strong>{{rate(data.core.success_rate_pct)}}</strong><p>近 {{data.meta.days}} 天真实任务</p></div></article>
      </section>
      <div class="home-analytics-grid">
        <section class="insight-card public-map"><header><div><span class="overline">DISCOVER CHINA</span><h2>各地旅游热度</h2></div><span class="subtle-tag">公开景点 · 真实热度</span></header><PublicHeatMap ref="publicMap" :days="days"/></section>
        <section class="insight-card light-chart home-trends"><header><div><span class="overline">TRAVEL IN MOTION</span><h2>旅行趋势</h2></div><AppIcon name="trend" :size="20"/></header><div class="trend-tabs" role="tablist" aria-label="旅行趋势" @keydown="changeTrend"><button id="generation-tab" type="button" role="tab" :aria-selected="trendMode==='generation'" aria-controls="home-trend-panel" :tabindex="trendMode==='generation'?0:-1" @click="trendMode='generation'">攻略生成</button><button id="activity-tab" type="button" role="tab" :aria-selected="trendMode==='activity'" aria-controls="home-trend-panel" :tabindex="trendMode==='activity'?0:-1" @click="trendMode='activity'">社区活跃</button></div><div id="home-trend-panel" role="tabpanel" :aria-labelledby="trendMode+'-tab'"><TrendChart :key="trendMode" :data="data.trends" :mode="trendMode" theme="light"/></div><div class="trend-summary"><span>{{trendMode==='generation'?'今日新攻略':'周期活跃用户'}}</span><strong>{{number(trendMode==='generation'?data.core.today_new_guides:data.users.active_in_period)}}<small>{{trendMode==='generation'?'篇':'位'}}</small></strong></div></section>
        <section class="insight-card home-budget"><header><div><span class="overline">MAKE EVERY MOMENT COUNT</span><h2>旅行预算洞察</h2></div><AppIcon name="wallet" :size="21"/></header><div class="budget-highlight"><span>平均人均预算</span><strong>{{data.budget.average_per_person===null?'—':'¥'+number(data.budget.average_per_person)}}<small>CNY</small></strong></div><div class="public-bars"><div v-for="item in data.budget.distribution" :key="item.key"><span>{{item.label}}</span><div><i :style="{width:(item.share_pct||0)+'%'}"/></div><strong>{{item.count}}<small>篇</small></strong></div></div><p class="card-caption">{{data.budget.valid_samples}} 篇有效预算样本 · {{data.budget.missing_budget}} 篇资料不完整</p></section>
        <section class="insight-card home-expenses"><header><div><span class="overline">YOUR TRAVEL, IN BALANCE</span><h2>费用构成</h2></div><span class="subtle-tag">累计预估</span></header><div class="public-expenses"><div class="public-ring" :style="{background:data.budget.cost_samples?donut:'#edf2ef'}"><div><small>预估费用合计</small><strong>{{data.budget.cost_samples?'¥'+number(data.budget.total_estimated_cost):'—'}}</strong></div></div><div class="public-expense-legend"><div v-for="(item,i) in data.budget.cost_breakdown" :key="item.key"><i :style="{background:colors[i]}"/><span>{{item.label}}</span><strong>{{rate(item.share_pct)}}</strong></div></div></div><p class="card-caption">{{data.budget.cost_samples}} 篇有效行程 · 不含往返大交通</p></section>
        <section class="insight-card home-agents"><header><div><span class="overline">POWERED BY INTELLIGENCE</span><h2>AI 规划服务</h2></div><span class="service-pill"><i/>{{data.agents.running?'正在规划':'服务概览'}}</span></header><div class="public-agent-stats"><div><strong>{{number(data.agents.total)}}</strong><span>真实任务</span></div><div><strong>{{duration(data.agents.average_duration_ms)}}</strong><span>平均耗时</span></div><div><strong>{{rate(data.agents.failure_rate_pct)}}</strong><span>失败率</span></div></div><div class="public-task-status"><span>运行中 <b>{{data.agents.running}}</b></span><span>待执行 <b>{{data.agents.pending}}</b></span><span>成功 <b>{{data.agents.succeeded}}</b></span><span>失败 <b>{{data.agents.failed}}</b></span></div><p class="card-caption">近 {{data.meta.days}} 天</p></section>
      </div>
      <footer class="home-data-footer"><span><i class="live-dot"/>旅行统计每 30 秒更新 · 热度每 5 分钟更新</span><span>数据快照 {{new Date(data.meta.generated_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})}} · 北京时间</span></footer>
    </template>
  </div>
</template>
<style scoped src="./home.css"></style>
