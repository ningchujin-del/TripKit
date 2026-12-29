<script setup lang="ts">
import { ref,onMounted } from 'vue'
import http from '@/api/http'
import { apiError,refreshAuth } from '@/stores/access'
import AccountFields from '@/components/AccountFields.vue'
import { validationFieldErrors } from '@/utils/formValidation'
const props=defineProps<{user:any}>(),emit=defineEmits<{close:[];saved:[]}>()
const form=ref({username:props.user.username,email:props.user.email,province:props.user.home_province||'',city:props.user.home_city||'',avatar:props.user.avatar||'',signature:props.user.signature||'',password:''})
const busy=ref(false),error=ref(''),dialog=ref<HTMLDialogElement|null>(null)
const accountFields=ref<InstanceType<typeof AccountFields>|null>(null)
async function save(){if(!accountFields.value?.validate()){error.value='请完善标红的必填项，或按提示修改资料。';return}if(form.value.password&&form.value.password.length<6){error.value='重置密码至少需要 6 位';return}busy.value=true;error.value='';try{await http.put(`/api/admin/users/${props.user.id}/profile`,form.value);await refreshAuth();emit('saved');emit('close')}catch(e){error.value=apiError(e);accountFields.value?.setErrors(validationFieldErrors(e))}finally{busy.value=false}}
onMounted(()=>dialog.value?.showModal())
</script>
<template><dialog ref="dialog" class="account-dialog" aria-label="编辑账号资料" @cancel="e=>{e.preventDefault();if(!busy)emit('close')}"><form novalidate @submit.prevent="save"><header><div><span>ACCOUNT PROFILE</span><h2>编辑账号资料</h2></div><button type="button" aria-label="关闭资料编辑" :disabled="busy" @click="emit('close')">×</button></header><AccountFields ref="accountFields" :form="form" :public-id="user.public_id" :disabled="busy" @avatar="form.avatar=$event"/><label class="reset-password">重置密码<input v-model="form.password" type="password" minlength="6" maxlength="128" autocomplete="new-password" placeholder="留空保持现有密码"/><small>填写后撤销该用户旧登录会话，不更改角色与管辖权限。</small></label><p v-if="error" class="access-error" role="alert">{{error}}</p><footer><button type="button" class="admin-secondary" :disabled="busy" @click="emit('close')">取消</button><button class="admin-primary" :disabled="busy">{{busy?'保存中…':'保存个人资料'}}</button></footer></form></dialog></template>
<style scoped>.account-dialog{margin:auto;padding:28px;width:650px;max-width:calc(100% - 24px);max-height:90vh;border:1px solid #e6dfef;border-radius:18px;color:#80718f;overflow:auto}.account-dialog::backdrop{background:#24193266;backdrop-filter:blur(3px)}header{display:flex;justify-content:space-between;align-items:center;margin-bottom:25px}header span{font-size:11px;letter-spacing:2px;color:#aa9cbc}h2{font-size:23px;font-weight:500;margin-top:9px}header button{font-size:27px;background:none;color:inherit}.reset-password{display:grid;gap:9px;margin-top:22px;font-size:14px}.reset-password input{padding:12px;border:1px solid #e5dfed;border-radius:8px}.reset-password small{color:#a597b3;font-size:12px}footer{display:flex;gap:12px;justify-content:flex-end;margin-top:25px}</style>
