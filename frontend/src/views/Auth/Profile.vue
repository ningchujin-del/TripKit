<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import http from '@/api/http'
import { auth, apiError, refreshAuth, can, adminHome, hasAdmin } from '@/stores/access'
import AccountFields from '@/components/AccountFields.vue'
import AppIcon from '@/components/AppIcon.vue'
import UserAvatar from '@/components/UserAvatar.vue'
import { validationFieldErrors } from '@/utils/formValidation'

type Section = 'account' | 'security' | 'preferences'
const router = useRouter()
const section = ref<Section>('account')
const accountFields=ref<InstanceType<typeof AccountFields>|null>(null)
const form = ref({email:'', display_name:'', interests:[] as string[], pace:'balanced', budget:5000})
const account = ref({username:'', email:'', province:'', city:'', avatar:'', signature:''})
const passwords = ref({current_password:'', password:'', confirm:''})
const loading = ref(true), busy = ref(false), error = ref(''), notice = ref(''), loadFailed = ref(false)
const titles = {account:'基本资料', security:'账号安全', preferences:'旅行偏好'}
const interests = [{name:'历史文化',icon:'home'}, {name:'城市漫步',icon:'pin'}, {name:'自然风光',icon:'sun'}, {name:'当地美食',icon:'heart'}, {name:'亲子旅行',icon:'users'}, {name:'艺术展览',icon:'spark'}]
const paces = [{value:'relaxed',label:'悠闲慢游',detail:'留一点时间，感受当地生活',icon:'sun'}, {value:'balanced',label:'舒适适中',detail:'风景与休息，刚刚好的安排',icon:'route'}, {value:'packed',label:'充实探索',detail:'多走一些，发现更多精彩',icon:'plane'}]
const roleName = computed(() => auth.user?.roles.map(r=>r.name).join(' / ') || '旅行者')
const location = computed(() => [auth.user?.home_province, auth.user?.home_city].filter(Boolean).join(' · ') || '还未设置所在地区')

function resetAccount() {
  const u = auth.user
  if (u) account.value = {username:u.username,email:u.email,province:u.home_province||'',city:u.home_city||'',avatar:u.avatar||'',signature:u.signature||''}
  accountFields.value?.clearErrors(); error.value=''; notice.value=''
}
function switchSection(value: Section) { section.value=value; error.value=''; notice.value='' }
async function load() {
  loading.value=true; error.value=''; loadFailed.value=false
  try {
    const [profile,current] = await Promise.all([http.get('/api/auth/profile'),http.get('/api/auth/account')])
    form.value=profile.data
    const u=current.data
    account.value={username:u.username,email:u.email,province:u.home_province||'',city:u.home_city||'',avatar:u.avatar||'',signature:u.signature||''}
  } catch(e) { error.value=apiError(e); loadFailed.value=true } finally { loading.value=false }
}
async function saveAccount() {
  if(!accountFields.value?.validate()){error.value='请完善下方标红的必填项，或按提示修改资料。';notice.value='';return}
  busy.value=true; error.value=''; notice.value=''
  try { await http.put('/api/auth/account',account.value); form.value.email=account.value.email; await refreshAuth(); notice.value='个人资料已保存' }
  catch(e) { error.value=apiError(e);accountFields.value?.setErrors(validationFieldErrors(e)) } finally { busy.value=false }
}
async function savePreferences() {
  busy.value=true; error.value=''; notice.value=''
  try { await http.put('/api/auth/profile',{...form.value,email:auth.user?.email||form.value.email}); await refreshAuth(); notice.value='旅行偏好已保存' }
  catch(e) { error.value=apiError(e) } finally { busy.value=false }
}
async function changePassword() {
  error.value=''; notice.value=''
  if(passwords.value.password!==passwords.value.confirm) { error.value='两次新密码不一致'; return }
  busy.value=true
  try { await http.put('/api/auth/password',{current_password:passwords.value.current_password,password:passwords.value.password}); sessionStorage.removeItem('tripkit.token'); auth.user=null; await router.push('/login?passwordChanged=1') }
  catch(e) { error.value=apiError(e) } finally { busy.value=false }
}
onMounted(load)
</script>

<template>
  <div class="personal-center">
    <div class="profile-breadcrumb"><router-link to="/">首页</router-link><AppIcon name="chevron" :size="13"/><span>个人中心</span></div>
    <header class="profile-heading"><h1>我的个人中心<span>把日常留给生活，把远方留给自己。</span></h1><router-link :to="hasAdmin()?adminHome():'/'" class="back-link"><AppIcon name="left" :size="16"/>{{hasAdmin()?'返回管理后台':'返回旅行首页'}}</router-link></header>
    <section class="profile-welcome" aria-label="个人中心欢迎信息">
      <div class="welcome-copy"><h2>下一站，遇见更好的风景。</h2></div>
      <svg class="welcome-art" viewBox="0 0 390 180" fill="none" aria-hidden="true">
        <circle cx="285" cy="90" r="72" fill="#E6E0F5"/><circle cx="285" cy="90" r="52" stroke="#F7F4FC"/><path d="M37 126C75 145 99 104 131 115S168 81 204 89S249 40 295 53" stroke="#B7A6D9" stroke-width="2" stroke-dasharray="5 7"/>
        <g transform="rotate(-9 190 90)"><rect x="95" y="31" width="206" height="120" rx="12" fill="#FFF" stroke="#DCD4EE"/><path d="M247 34V149" stroke="#DED7ED" stroke-dasharray="4 5"/><rect x="111" y="47" width="71" height="15" rx="7" fill="#F0EBF8"/><text x="120" y="58" fill="#8974AD" font-size="9">旅行通行证</text><path d="m208 57 20-9-8 21-4-9-8-3Z" fill="#8E75BE"/><text x="112" y="92" fill="#514268" font-size="20" font-weight="600">此刻</text><path d="M162 85h35m-5-5 5 5-5 5" stroke="#C5B7DC" stroke-width="1.5"/><text x="205" y="92" fill="#514268" font-size="20" font-weight="600">远方</text><text x="112" y="126" fill="#ADA2BE" font-size="10">出发时间</text><text x="185" y="126" fill="#8974AD" font-size="11">随时，随心</text><path d="M266 53v73m5-73v73m7-73v73m4-73v73" stroke="#C0B2D7" stroke-width="2"/></g>
        <circle cx="58" cy="64" r="5" fill="#D0C1E7"/><path d="m332 134 4-9 4 9 9 4-9 4-4 9-4-9-9-4 9-4Z" fill="#BAA7D8"/>
      </svg>
    </section>
    <div class="profile-layout">
      <aside class="profile-sidebar">
        <section class="identity-card"><div class="identity-cover"></div><div class="identity-avatar"><UserAvatar :user="auth.user" alt="个人中心头像"/><i><AppIcon name="check" :size="13"/></i></div><h2>{{auth.user?.username||'旅行者'}}</h2><span class="identity-role">{{roleName}}</span><p class="identity-signature">{{auth.user?.signature||'心有所向，行有所往。'}}</p><div class="identity-location"><AppIcon name="pin" :size="15"/>{{location}}</div><div class="identity-id"><span>专属账号 ID</span><strong>{{auth.user?.public_id||'完善地区后自动生成'}}</strong></div></section>
        <nav class="profile-menu" aria-label="个人设置"><span class="menu-caption">账号设置</span><button type="button" :aria-pressed="section==='account'" :class="{selected:section==='account'}" :disabled="busy" @click="switchSection('account')"><AppIcon name="users" :size="18"/>基本资料<AppIcon class="menu-arrow" name="chevron" :size="14"/></button><button type="button" :aria-pressed="section==='security'" :class="{selected:section==='security'}" :disabled="busy" @click="switchSection('security')"><AppIcon name="shield" :size="18"/>账号安全<AppIcon class="menu-arrow" name="chevron" :size="14"/></button><button v-if="can('profile.manage')" type="button" :aria-pressed="section==='preferences'" :class="{selected:section==='preferences'}" :disabled="busy" @click="switchSection('preferences')"><AppIcon name="route" :size="18"/>旅行偏好<AppIcon class="menu-arrow" name="chevron" :size="14"/></button></nav>
        
      </aside>
      <section class="settings-panel" :aria-busy="loading||busy" aria-labelledby="settings-title">
        <header class="settings-heading"><div><h2 id="settings-title">{{titles[section]}}</h2></div><span class="section-number">{{section==='account'?'01':section==='security'?'02':'03'}}</span></header>
        <div v-if="error" role="alert" class="profile-alert error"><AppIcon name="message" :size="18"/><span>{{error}}</span><button v-if="loadFailed" type="button" @click="load">重新加载</button></div>
        <div v-if="notice" role="status" class="profile-alert success"><AppIcon name="check" :size="18"/>{{notice}}</div>
        <form v-if="section==='account'" class="settings-form" novalidate @submit.prevent="saveAccount"><fieldset :disabled="loading||busy||loadFailed"><AccountFields ref="accountFields" :form="account" :public-id="auth.user?.public_id" appearance="settings" :disabled="loading||busy||loadFailed" @avatar="account.avatar=$event"/><footer class="settings-footer"><div><button type="button" class="secondary-action" :disabled="loading||busy||loadFailed" @click="resetAccount">撤销修改</button><button class="save-action" :disabled="loading||busy||loadFailed"><AppIcon name="check" :size="16"/>{{loading?'正在加载…':busy?'保存中…':'保存修改'}}</button></div></footer></fieldset></form>
        <form v-else-if="section==='security'" class="settings-form security-form" @submit.prevent="changePassword"><fieldset :disabled="loading||busy||loadFailed"><label><span><span class="required-mark" aria-hidden="true">*</span> 当前密码</span><input v-model="passwords.current_password" type="password" autocomplete="current-password" required placeholder="请输入当前使用的密码"/></label><div class="form-grid"><label><span><span class="required-mark" aria-hidden="true">*</span> 新密码</span><input v-model="passwords.password" type="password" autocomplete="new-password" minlength="6" maxlength="128" required placeholder="请输入至少 6 位新密码"/></label><label><span><span class="required-mark" aria-hidden="true">*</span> 确认新密码</span><input v-model="passwords.confirm" type="password" autocomplete="new-password" minlength="6" maxlength="128" required placeholder="请再次输入新密码"/></label></div><footer class="settings-footer"><span><AppIcon name="shield" :size="14"/>修改后需在所有设备重新登录</span><button class="save-action" :disabled="loading||busy||loadFailed">{{busy?'更新中…':'更新密码'}}</button></footer></fieldset></form>
        <form v-else-if="can('profile.manage')" class="settings-form preferences-form" @submit.prevent="savePreferences"><fieldset :disabled="loading||busy||loadFailed"><div class="form-grid"><label>旅行昵称<input v-model="form.display_name" maxlength="50" placeholder="旅途中，想被如何称呼？"/></label><label><span><span class="required-mark" aria-hidden="true">*</span> 默认人均预算</span><span class="budget-input"><span>¥</span><input v-model.number="form.budget" type="number" min="100" max="1000000" required/><span>元 / 人</span></span></label></div><div class="preference-title"><h3>你偏爱的旅行节奏</h3><span>找到适合自己的步调</span></div><div class="pace-options"><label v-for="pace in paces" :key="pace.value" :class="{chosen:form.pace===pace.value}"><input v-model="form.pace" type="radio" name="旅行节奏" :value="pace.value"/><AppIcon :name="pace.icon" :size="24"/><strong>{{pace.label}}</strong><small>{{pace.detail}}</small></label></div><div class="preference-title"><h3>旅途中，什么让你心动？</h3><span>可多选</span></div><div class="interest-options"><label v-for="interest in interests" :key="interest.name" :class="{chosen:form.interests.includes(interest.name)}"><input v-model="form.interests" type="checkbox" :value="interest.name"/><AppIcon :name="interest.icon" :size="18"/>{{interest.name}}<AppIcon v-if="form.interests.includes(interest.name)" name="check" :size="14"/></label></div><footer class="settings-footer"><button class="save-action" :disabled="loading||busy||loadFailed">{{busy?'保存中…':'保存旅行偏好'}}</button></footer></fieldset></form>
      </section>
    </div>
  </div>
</template>
<style scoped src="@/views/Auth/profile.css"></style>
