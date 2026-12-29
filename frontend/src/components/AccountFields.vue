<script setup lang="ts">
import { ref, nextTick, getCurrentInstance, watch } from 'vue'
import ProvinceCitySelect from './ProvinceCitySelect.vue'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import { validateAccount, type FieldErrors } from '@/utils/formValidation'
const props=defineProps<{form:any;publicId?:string|null;disabled?:boolean;appearance?:'settings'}>()
const root=ref<HTMLElement|null>(null),fields=ref<FieldErrors>({})
const fieldId=`account-${getCurrentInstance()?.uid}`
async function focusError(){await nextTick();const input=root.value?.querySelector<HTMLElement>('[aria-invalid="true"]:not(:disabled)');input?.scrollIntoView({block:'center',behavior:'smooth'});input?.focus({preventScroll:true})}
function validate(){fields.value={...validateAccount(props.form),...(error.value?{avatar:error.value}:{})};if(Object.keys(fields.value).length){void focusError();return false}return true}
function setErrors(errors:FieldErrors){fields.value=errors;if(Object.keys(errors).length)void focusError()}
function clearErrors(){fields.value={};error.value=''}
function clearField(field:string){delete fields.value[field]}
watch(()=>[props.form.username,props.form.email,props.form.province,props.form.city,props.form.signature],(values,previous)=>{['username','email','province','city','signature'].forEach((field,i)=>{if(values[i]!==previous[i])clearField(field)})})
defineExpose({validate,setErrors,clearErrors})
const error=ref('')
async function upload(e:Event){
  const file=(e.target as HTMLInputElement).files?.[0];if(!file)return
  if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>5*1024*1024){error.value='请选择 5MB 以内的 PNG、JPEG 或 WebP 图片';return}
  error.value='';clearField('avatar')
  const reader=new FileReader();reader.onload=()=>emit('avatar',String(reader.result));reader.onerror=()=>{error.value='头像读取失败，请重新选择图片'};reader.readAsDataURL(file)
}
const emit=defineEmits<{avatar:[string]}>()
</script>

<template>
  <div ref="root" class="account-fields" :class="{'settings-fields':appearance==='settings'}">
    
    <div class="account-avatar"><UserAvatar :user="form" alt="账号头像"/><div><label class="avatar-upload"><span><AppIcon v-if="appearance==='settings'" name="edit" :size="14"/> 更换头像</span><input aria-label="上传头像" type="file" accept="image/png,image/jpeg,image/webp" :disabled="disabled" :aria-invalid="!!(error||fields.avatar)" :aria-describedby="error||fields.avatar?`${fieldId}-avatar-error`:undefined" @change="upload"/></label><small>PNG / JPEG / WebP · ≤5MB</small><button v-if="form.avatar" type="button" :disabled="disabled" @click="emit('avatar','');clearField('avatar');error=''">恢复默认头像</button></div></div>
    <p v-if="error||fields.avatar" :id="`${fieldId}-avatar-error`" role="alert" class="field-error">{{error||fields.avatar}}</p>
    <label class="account-id">账号 ID<input :value="publicId||'选择所在城市并保存后自动生成'" readonly/></label>
    <div class="account-grid">
      <label><span><span class="required-mark" aria-hidden="true">*</span> 用户名</span><input v-model="form.username" aria-label="用户名" name="username" minlength="2" maxlength="50" required :disabled="disabled" autocomplete="username" :aria-invalid="!!fields.username" :aria-describedby="fields.username?`${fieldId}-username-error`:undefined"/><small v-if="fields.username" :id="`${fieldId}-username-error`" class="field-error">{{fields.username}}</small></label>
      <label><span><span class="required-mark" aria-hidden="true">*</span> 邮箱</span><input v-model="form.email" aria-label="邮箱" name="email" type="email" maxlength="120" required :disabled="disabled" :aria-invalid="!!fields.email" :aria-describedby="fields.email?`${fieldId}-email-error`:undefined"/><small v-if="fields.email" :id="`${fieldId}-email-error`" class="field-error">{{fields.email}}</small></label>
    </div>
    <ProvinceCitySelect v-model:province="form.province" v-model:city="form.city" required identity-only :disabled="disabled" :errors="fields" label="所在地区"/>
    <label class="signature-field">个性签名<textarea v-model="form.signature" rows="2" maxlength="200" placeholder="个性签名（选填）" :disabled="disabled" :aria-invalid="!!fields.signature" :aria-describedby="fields.signature?`${fieldId}-signature-error`:undefined"/><small v-if="fields.signature" :id="`${fieldId}-signature-error`" class="field-error">{{fields.signature}}</small><small v-if="appearance==='settings'" class="signature-count">{{form.signature?.length||0}} / 200</small></label>
  </div>
</template>
<style scoped>.account-fields{display:grid;gap:19px}.account-fields label{display:flex;flex-direction:column;gap:9px;font-size:14px}.account-fields input:not([type=file]),.account-fields textarea{padding:12px;border:1px solid #e5e3ee;border-radius:8px;color:#625970;background:#fcfbfe;min-width:0;font:inherit}.account-fields input[readonly]{background:#f2f0f8;color:#8b819c}.account-fields small{font-size:12px;color:#9b93a8;line-height:1.7}.account-grid{display:grid;grid-template-columns:1fr 1fr;gap:15px}.account-avatar{display:flex;align-items:center;gap:20px}.account-avatar>img,.account-avatar>span{width:75px;height:75px;border-radius:50%;object-fit:cover;background:#eeebfa;display:grid;place-items:center;font-size:26px;color:#9c8cc3}.account-avatar>div{display:grid;gap:7px}.account-avatar input{font-size:12px;max-width:240px}.account-avatar button{background:none;color:#a06e88;text-align:left;width:max-content}.account-fields p{color:#b15f74}@media(max-width:550px){.account-grid{grid-template-columns:1fr}}</style>
<style scoped src="@/components/account-settings.css"></style>
