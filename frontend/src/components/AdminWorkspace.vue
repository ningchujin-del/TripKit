<script setup lang="ts">
import { computed,nextTick,onMounted,watch,ref } from 'vue'
import { useRoute } from 'vue-router'
import { auth, can, adminMenu, adminGroup } from '@/stores/access'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import AdminAssistant from './AdminAssistant.vue'

withDefaults(defineProps<{query?:string;busy?:boolean;searchPlaceholder?:string;contentClass?:string}>(),{
  query:'',searchPlaceholder:'搜索当前模块内容…',contentClass:'',
})
const emit=defineEmits<{'update:query':[value:string];help:[];signOut:[]}>()
const route=useRoute()
const dashboard=computed(()=>route.name==='AdminDashboard')
const group=computed(()=>adminGroup(String(route.params.section||'')))
const menu=computed(adminMenu)
const sidebar=ref<HTMLElement>()
async function followMobileSection(){
  await nextTick()
  if(!window.matchMedia('(max-width: 700px), (max-width: 1000px) and (hover: none) and (pointer: coarse)').matches)return
  const selected=sidebar.value?.querySelector<HTMLElement>('nav a.active')
  const strip=selected?.parentElement
  if(selected&&strip)strip.scrollLeft=Math.max(0,selected.offsetLeft-strip.offsetLeft-(strip.clientWidth-selected.clientWidth)/2)
}
onMounted(followMobileSection)
watch(()=>route.fullPath,followMobileSection)
</script>

<template>
  <div class="admin-shell">
    <aside ref="sidebar" class="admin-sidebar">
      <router-link to="/admin" class="admin-brand"><span><AppIcon name="shield" :size="25"/></span>AdminOS<i>TRIPKIT</i></router-link>
      <span class="nav-caption">WORKSPACE / 工作空间</span>
      <nav aria-label="后台管理">
        <router-link v-if="can('stats.read')" to="/admin/dashboard" :class="{active:dashboard}" :aria-current="dashboard?'page':undefined"><AppIcon name="trend" :size="18"/><span>可视化大屏</span></router-link>
        <router-link v-for="item in menu.filter(s=>!['config','audit'].includes(s.id))" :key="item.id" :to="'/admin/'+item.id" :class="{active:!dashboard&&group===adminGroup(item.id)}" :aria-current="!dashboard&&group===adminGroup(item.id)?'page':undefined"><AppIcon :name="item.icon" :size="18"/><span>{{item.label}}</span><i v-if="item.id==='reviews'">•</i></router-link>
      </nav>
      <span v-if="can('audit.read')||can('config.manage')" class="nav-caption config-caption">CONFIGURATIONS / 系统</span>
      <nav aria-label="系统管理"><router-link v-for="item in menu.filter(s=>['config','audit'].includes(s.id))" :key="item.id" :to="'/admin/'+item.id" :class="{active:!dashboard&&group===adminGroup(item.id)}"><AppIcon :name="item.icon" :size="18"/>{{item.label}}</router-link></nav>
      <div class="sidebar-bottom">
        <div class="scope-label"><AppIcon name="shield" :size="15"/><span>{{can('scope.all')?'全域管理权限':(auth.user?.region||'未分配地区')+' · 地区权限'}}</span><i/></div>
        <div class="sidebar-user"><UserAvatar class="letter-avatar" :user="auth.user" alt="当前账号头像"/><div><strong>{{auth.user?.username}}</strong><small>{{auth.user?.roles.map(r=>r.name).join(' / ')}}</small></div><button aria-label="退出登录" title="退出登录" :disabled="busy" @click="emit('signOut')">↪</button></div>
      </div>
    </aside>
    <div class="admin-workspace">
      <header class="admin-topbar">
        <label class="global-search"><AppIcon name="search" :size="16"/><input :value="query" :placeholder="searchPlaceholder" aria-label="搜索当前模块" @input="emit('update:query',($event.target as HTMLInputElement).value)"/><kbd>⌘ K</kbd></label>
        <div><router-link v-if="can('stats.read')" to="/admin/dashboard">可视化大屏 ↗</router-link><router-link to="/profile">个人资料</router-link><router-link to="/">访问旅行首页 ↗</router-link><span class="topbar-divider"/><button class="admin-help" @click="emit('help')"><AppIcon name="message" :size="16"/>帮助与说明</button><router-link to="/profile" class="topbar-avatar" aria-label="编辑我的资料"><UserAvatar :user="auth.user" alt="我的头像"/></router-link></div>
      </header>
      <main class="admin-content" :class="contentClass"><slot/></main>
    </div>
    <slot name="overlays"/>
    <AdminAssistant/>
  </div>
</template>

<style src="../views/Admin/admin.css"></style>
<style src="../views/Admin/admin-forms.css"></style>
