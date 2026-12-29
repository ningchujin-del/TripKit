<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import http from '@/api/http'
import ProvinceCitySelect from '@/components/ProvinceCitySelect.vue'
import { apiError } from '@/stores/access'
const router=useRouter(),form=ref({username:'',email:'',password:'',province:'',city:''}),confirm=ref(''),busy=ref(false),error=ref('')
async function submit(){
  error.value=''
  if(form.value.password!==confirm.value){error.value='两次密码输入不一致';return}
  busy.value=true
  try{await http.post('/api/auth/register',form.value);await router.push('/login?registered=1')}
  catch(e){error.value=apiError(e)}finally{busy.value=false}
}
</script>
<template><div class="access-login"><aside><router-link to="/" class="login-brand">◈ TripKit <span>TRAVEL</span></router-link><div><span class="login-eyebrow">YOUR NEXT JOURNEY STARTS HERE</span><h1>把旅行灵感，<br/>变成专属行程。</h1></div><small>TripKit · 智能旅行规划平台</small></aside><main><router-link to="/" class="login-back">← 返回旅游首页</router-link><form @submit.prevent="submit"><span class="login-eyebrow">CREATE YOUR ACCOUNT</span><h2>开启你的下一段旅行</h2><label><span><span class="required-mark" aria-hidden="true">*</span> 用户名</span><input v-model="form.username" autocomplete="username" minlength="2" maxlength="50" pattern="[\w.@-]+" required/></label><label><span><span class="required-mark" aria-hidden="true">*</span> 邮箱</span><input v-model="form.email" type="email" autocomplete="email" maxlength="120" required/></label><ProvinceCitySelect v-model:province="form.province" v-model:city="form.city" required identity-only label="所在地区"/><label><span><span class="required-mark" aria-hidden="true">*</span> 密码</span><input v-model="form.password" type="password" autocomplete="new-password" minlength="10" maxlength="128" placeholder="至少 10 位" required/></label><label><span><span class="required-mark" aria-hidden="true">*</span> 确认密码</span><input v-model="confirm" type="password" autocomplete="new-password" minlength="10" maxlength="128" required/></label><div v-if="error" class="access-error" role="alert">{{error}}</div><button class="admin-primary" :disabled="busy">{{busy?'正在注册…':'注册账号'}}</button><p><router-link to="/login">已有账号？前往登录 →</router-link></p></form><small>普通用户注册 · 地方管理员由系统管理员授权</small></main></div></template>
<style src="../Admin/admin.css"></style>
