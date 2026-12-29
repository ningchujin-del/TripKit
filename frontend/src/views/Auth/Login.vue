<script setup lang="ts">
import { ref } from 'vue'
import { useRoute,useRouter } from 'vue-router'
import { login,hasAdmin,adminHome,apiError } from '@/stores/access'
const route=useRoute(),router=useRouter()
const quickAccounts=import.meta.env.DEV?[
  {name:'系统管理员',username:'admin',password:'admin'},
  {name:'地区管理员',username:'local',password:'admin'},
  {name:'普通用户',username:'柠郝',password:'TripKit@2026'},
]:[]
const notice=ref('')
const username=ref(''),password=ref(''),busy=ref(false),error=ref(route.query.offline?'后端暂时不可用，请启动服务后重试':'')
async function submit(){busy.value=true;error.value='';notice.value='';try{await login(username.value,password.value);const next=String(route.query.redirect||'');await router.push(next.startsWith('/')&&!next.startsWith('//')?next:hasAdmin()?adminHome():'/')}catch(e){error.value=apiError(e)}finally{busy.value=false}}
function fillAccount(account:typeof quickAccounts[number]){username.value=account.username;password.value=account.password;error.value='';notice.value=`已填入${account.name}账号，点击「登录并继续」即可。`}
</script>
<template><div class="access-login"><aside><router-link to="/" class="login-brand">◈ TripKit <span>ADMINOS</span></router-link><div><span class="login-eyebrow">ONE PLATFORM. EVERY JOURNEY.</span><h1>每一个角色，<br/>都有恰当的权限。</h1><p>让旅行规划与内容运营井然有序。<br/>统一登录，进入属于你的工作空间。</p><div class="login-tiles"><i>✧</i><i>⌘</i><i>◈</i></div></div><small>TripKit · 智能旅行规划平台</small></aside><main><router-link to="/" class="login-back">← 以游客身份浏览</router-link><form @submit.prevent="submit"><p v-if="route.query.passwordChanged" role="status">密码已修改，请使用新密码重新登录。</p><p v-if="route.query.registered" role="status">注册成功，请使用新账号登录。</p><span class="login-eyebrow">WELCOME BACK</span><h2>登录你的工作空间</h2><label>用户名<input v-model="username" autocomplete="username" placeholder="输入用户名" maxlength="50" required/></label><label>密码<input v-model="password" type="password" autocomplete="current-password" placeholder="输入密码" maxlength="128" required/></label><div v-if="error" class="access-error" role="alert">{{error}}</div><button class="admin-primary" :disabled="busy">{{busy?'正在验证…':'登录并继续 →'}}</button><p><router-link to="/register">还没有账号？注册普通用户 →</router-link></p><div v-if="quickAccounts.length" class="demo-access"><b>测试账号快捷填入</b><div><button v-for="account in quickAccounts" :key="account.username" type="button" :disabled="busy" @click="fillAccount(account)">{{account.name}}</button></div><p v-if="notice" role="status">{{notice}}</p><small>管理员测试密码：admin；普通用户测试密码：TripKit@2026。</small></div><div v-else class="demo-access"><b>账号登录说明</b><small>普通用户可自行注册；地区管理员由系统管理员创建并分配管辖城市。忘记用户名或密码请联系系统管理员。</small></div></form><small>安全访问 · 资源归属校验 · 操作全程留痕</small></main></div></template>
<style src="../Admin/admin.css"></style>
