<script setup lang="ts">
import {nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import AnnouncementInbox from './AnnouncementInbox.vue'
import { auth, hasAdmin, adminHome, logout } from '@/stores/access'

// One navigation definition and one style contract for every public page.
const items = [
  { to: '/', label: '首页', routes: ['Home'] },
  { to: '/destinations', label: '全部城市', routes: ['Destinations'] },
  { to: '/guides/hot', label: '热门攻略', routes: ['HotGuides'] },
  { to: '/guides', label: '攻略广场', routes: ['Guides', 'PublicGuide'] },
  { to: '/travel/create', label: 'AI 规划', routes: ['CreateTrip'] },
  { to: '/favorites', label: '我的收藏', routes: ['Favorites'] },
  { to: '/my-guides', label: '我的攻略', routes: ['MyGuides', 'UploadGuide', 'PlanDetail'] },
]
const route = useRoute()
const router = useRouter()
const mobileMenuOpen=ref(false),navigation=ref<HTMLElement>()
const selected = (item: typeof items[number]) => item.to === '/' ? route.path === '/' : item.routes.includes(String(route.name))
async function followMobileRoute(){
  mobileMenuOpen.value=false
  await nextTick()
  if(window.matchMedia('(max-width: 700px), (max-width: 1000px) and (hover: none) and (pointer: coarse)').matches){
    const current=navigation.value?.querySelector<HTMLElement>('.is-current')
    const links=current?.parentElement
    // Scroll only the horizontal strip, without moving the page or desktop nav.
    if(current&&links)links.scrollLeft=Math.max(0,current.offsetLeft-links.offsetLeft-(links.clientWidth-current.clientWidth)/2)
  }
}
function closeOutside(event:PointerEvent){if(!navigation.value?.contains(event.target as Node))mobileMenuOpen.value=false}
watch(()=>route.fullPath,followMobileRoute)
onMounted(()=>{void followMobileRoute();document.addEventListener('pointerdown',closeOutside)})
onBeforeUnmount(()=>document.removeEventListener('pointerdown',closeOutside))
async function signOut() {
  try { await logout(); await router.push('/') }
  catch { alert('退出失败，请检查后端连接后重试') }
}
</script>

<template>
  <header ref="navigation" class="site-navigation" @keydown.esc="mobileMenuOpen=false">
    <router-link to="/" class="site-navigation__brand" aria-label="TripKit 首页">
      <span class="site-navigation__mark" aria-hidden="true"><AppIcon name="spark" :size="24"/></span>TripKit
    </router-link>
    <nav class="site-navigation__links" aria-label="主导航">
      <router-link v-for="item in items" :key="item.to" :to="item.to"
        class="site-navigation__link" :class="{'is-current':selected(item)}"
        :aria-current="selected(item)?'page':undefined">{{item.label}}</router-link>
    </nav>
    <div class="site-navigation__account">
      <router-link v-if="hasAdmin()" :to="adminHome()" class="site-navigation__action">管理后台</router-link>
      <button v-if="auth.user" class="site-navigation__action" :title="auth.user.username+' · 退出'" @click="signOut">{{auth.user.username}} · 退出</button>
      <template v-else><router-link to="/login" class="site-navigation__action">登录</router-link><router-link to="/register" class="site-navigation__action">注册</router-link></template>
      <AnnouncementInbox/>
      <router-link v-if="auth.user" to="/profile" aria-label="个人资料与旅行偏好"><UserAvatar class="site-navigation__avatar" :user="auth.user" alt="我的头像"/></router-link>
      <UserAvatar v-else class="site-navigation__avatar" alt="旅行者头像"/>
      <button type="button" class="site-navigation__mobile-toggle" :aria-label="mobileMenuOpen?'关闭导航菜单':'打开导航菜单'" :aria-expanded="mobileMenuOpen" aria-controls="mobile-site-menu" @click="mobileMenuOpen=!mobileMenuOpen"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path :d="mobileMenuOpen?'m6 6 12 12M6 18 18 6':'M4 6h16M4 12h16M4 18h16'"/></svg></button>
    </div>
    <nav v-if="mobileMenuOpen" id="mobile-site-menu" class="site-navigation__mobile-menu" aria-label="全部页面"><router-link v-for="item in items" :key="item.to" :to="item.to" :class="{'is-current':selected(item)}" :aria-current="selected(item)?'page':undefined" @click="mobileMenuOpen=false">{{item.label}}</router-link></nav>
  </header>
</template>

<style scoped>
.site-navigation__mobile-toggle,.site-navigation__mobile-menu{display:none}
/* Unique, scoped selectors prevent planner and page styles changing the header. */
.site-navigation { height: var(--app-header-height); box-sizing: border-box; display: grid; grid-template-columns: auto minmax(0,1fr) auto; align-items: center; gap: 18px; padding: 0 20px; background: #fff; border-bottom: 1px solid #edf0f3; border-radius: 17px 17px 0 0; position: relative; z-index: 20; font-family: Arial,'Microsoft YaHei','PingFang SC',sans-serif; }
.site-navigation__brand { display: inline-flex; align-items: center; gap: 9px; color: #30445c; font-size: 24px; line-height: 32px; font-weight: 800; letter-spacing: -.6px; white-space: nowrap; }
.site-navigation__mark { display: grid; place-items: center; width: 32px; height: 32px; flex-shrink: 0; border-radius: 8px; background: #61c76d; color: #fff; }
.site-navigation__links { display: flex; align-items: center; justify-content: safe center; gap: 4px; height: 100%; min-width: 0; overflow-x: auto; overflow-y: hidden; scrollbar-width: none; }
.site-navigation__links::-webkit-scrollbar { display: none; }
.site-navigation__link { --item-width: clamp(96px,7.2vw,112px); display: flex; align-items: center; justify-content: center; box-sizing: border-box; flex: 0 0 var(--item-width); width: var(--item-width); height: 44px; padding: 0 8px; margin: 0; border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: #393939; font-family: inherit; font-size: 16px; font-weight: 400; line-height: 24px; letter-spacing: 0; white-space: nowrap; }
.site-navigation__link.is-current { color: var(--navigation-accent); border-bottom-color: var(--navigation-accent); }
.site-navigation__link:hover { color: var(--navigation-accent); }
.site-navigation__account { display: flex; align-items: center; gap: 12px; min-width: 0; }
.site-navigation__action { display: inline-flex; align-items: center; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 0; border: 0; background: none; color: #9498f9; font: 400 12px/20px Arial,'Microsoft YaHei','PingFang SC',sans-serif; }
.site-navigation__action:hover { color: var(--navigation-accent); }
.site-navigation__avatar { width: 36px; height: 36px; border-radius: 50%; object-fit: cover; }
@media (max-width: 1100px) {
  .site-navigation { grid-template-columns: auto minmax(0,1fr); grid-template-rows: 54px 44px; gap: 0 12px; padding: 0 14px 12px; }
  .site-navigation__account { grid-column: 2; grid-row: 1; justify-self: end; }
  .site-navigation__links { grid-column: 1 / -1; grid-row: 2; justify-content: flex-start; }
}
@media (max-width: 600px) {
  .site-navigation { padding-inline: 12px; }
  .site-navigation__brand { font-size: 20px; gap: 7px; }
  .site-navigation__mark { width: 28px; height: 28px; }
  .site-navigation__account { gap: 8px; }
  .site-navigation__action { max-width: 80px; }
  .site-navigation__avatar { width: 30px; height: 30px; }
}
</style>
