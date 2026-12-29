<script setup lang="ts">
import { onMounted,ref } from 'vue'
import { useRoute } from 'vue-router'
import http from '@/api/http'
import { apiError,can } from '@/stores/access'
import AppIcon from '@/components/AppIcon.vue'
import GuideCard from './GuideCard.vue'
const hot=useRoute().name==='HotGuides',rows=ref<any[]>([]),total=ref(0),query=ref(''),source=ref('all'),loading=ref(false),error=ref(''),page=ref(0)
let version=0
async function load(reset=true){if(reset)page.value=0;const current=++version;loading.value=true;error.value='';try{const {data}=await http.get('/api/community/guides',{params:{q:query.value,source:source.value,sort:hot?'hot':'latest',offset:page.value*12,limit:12}});if(current!==version)return;rows.value=data.items;total.value=data.total}catch(e){if(current===version)error.value=apiError(e)}finally{if(current===version)loading.value=false}}
async function changePage(delta:number){page.value+=delta;await load(false)}
onMounted(()=>load())
</script>
<template><div class="community-page"><header class="community-page-heading"><div><h1>{{hot?'热门旅行攻略':'旅行攻略广场'}}</h1></div><router-link to="/travel/create" class="community-secondary">AI 生成攻略</router-link><router-link to="/guides/upload" class="community-primary"><AppIcon name="plus" :size="17"/>分享我的攻略</router-link></header><form class="guide-filterbar" @submit.prevent="load()"><label><AppIcon name="search" :size="18"/><input v-model="query" placeholder="搜索城市、攻略标题或作者" aria-label="搜索公开攻略" maxlength="100"/></label><select v-model="source" aria-label="筛选攻略来源" @change="load()"><option value="all">全部来源</option><option value="agent">智能体生成</option><option value="upload">用户上传</option><option value="manual">旅行者分享</option></select><button class="community-secondary" :disabled="loading">搜索攻略</button><router-link :to="hot?'/guides':'/guides/hot'">{{hot?'查看最新攻略':'查看热门攻略'}} ↗</router-link></form><div class="guide-result-heading"><span>{{hot?'热度榜单':'最新发布'}} <small>{{total}} 篇公开攻略</small></span><router-link v-if="can('plan.own')" to="/my-guides">管理我的攻略 →</router-link></div><p v-if="error" class="community-error" role="alert">{{error}} <button @click="load(false)">重试</button></p><div v-if="loading" class="community-empty">正在收集旅行灵感…</div><div v-else-if="rows.length" class="guide-grid"><GuideCard v-for="(guide,i) in rows" :key="guide.id" :guide="guide" :rank="hot?page*12+i+1:undefined"/></div><div v-else class="community-empty"><AppIcon name="route" :size="38"/><h2>下一段好故事，等你分享</h2><p>{{query||source!=='all'?'换个关键词或来源试试。':'暂无已审核的公开攻略，可以生成或上传一份，提交审核后分享给大家。'}}</p><router-link to="/guides/upload" class="community-secondary">上传旅行攻略</router-link></div><div v-if="total>12" class="community-pagination"><button :disabled="loading||page===0" @click="changePage(-1)">上一页</button><span>{{page+1}} / {{Math.ceil(total/12)}}</span><button :disabled="loading||(page+1)*12>=total" @click="changePage(1)">下一页</button></div></div></template>
<style src="./guides.css"></style>
