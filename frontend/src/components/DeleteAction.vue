<script setup lang="ts">
import { computed,nextTick,ref } from 'vue'
import http from '@/api/http'
import { apiError,auth,can } from '@/stores/access'
const props=defineProps<{kind:string;id:number;title:string;personal?:boolean;disabled?:boolean}>()
const emit=defineEmits<{completed:[result:{deleted:boolean;status:string;message:string;request_id?:number}]}>()
const dialog=ref<HTMLDialogElement>(),reason=ref(''),busy=ref(false),error=ref(''),notice=ref('')
const direct=computed(()=>props.personal||props.kind==='attractions'&&can('attraction.manage')||can('deletion.approve')&&auth.user?.roles.some(r=>r.code==='super_admin'))
async function open(){reason.value='';error.value='';await nextTick();dialog.value?.showModal()}
async function remove(){
  if(busy.value)return
  busy.value=true;error.value=''
  try{
    const path=props.personal?(props.kind==='comments'?'/api/community/comments/':'/api/plans/')+props.id:'/api/deletions/'+props.kind+'/'+props.id
    const {data}=await http.delete(path,{data:{reason:reason.value}})
    notice.value=data.message||(data.deleted?'已删除':'等待系统管理员审批')
    dialog.value?.close();emit('completed',data)
  }catch(e){error.value=apiError(e)}finally{busy.value=false}
}
</script>
<template>
  <span class="delete-action-wrap"><button type="button" class="delete-action" :disabled="disabled||busy" @click="open">{{direct?'删除':'申请删除'}}</button><small v-if="notice" role="status">{{notice}}</small></span>
  <Teleport to="body"><dialog ref="dialog" class="deletion-dialog" :aria-label="direct?'确认删除':'提交删除申请'" @cancel="busy&&$event.preventDefault()"><form @submit.prevent="remove"><header><div><small>RESOURCE MANAGEMENT</small><h2>{{direct?'确认删除':'提交删除申请'}}</h2></div><button type="button" aria-label="关闭删除确认" :disabled="busy" @click="dialog?.close()">×</button></header><p class="delete-target">{{title}}</p><p>{{personal?(kind==='comments'?'这是你自己的评论，确认后立即删除，无需审核。':'这是你自己的攻略，确认后立即删除，无需审核。删除后无法恢复，互动数据（点赞、评论、浏览、收藏）一并清除，公开展示同步移除。'):direct?(kind==='users'?'账号删除后无法登录，历史署名和审计记录保留。':'确认后删除此记录，相关引用会由后端检查和处理。'):'此操作仅提交申请，原数据继续保留。系统管理员审批通过后才会执行删除。'}}</p><label>{{direct?'删除原因（选填）':'删除原因'}}<textarea v-model="reason" rows="3" maxlength="1000" :minlength="direct?0:2" :required="!direct" placeholder="说明需要删除的原因"/></label><p v-if="error" role="alert" class="deletion-error">{{error}}</p><footer><button type="button" :disabled="busy" @click="dialog?.close()">取消</button><button class="confirm-delete" :disabled="busy||!direct&&reason.trim().length<2">{{busy?'处理中…':direct?'确认删除':'提交系统管理员审批'}}</button></footer></form></dialog></Teleport>
</template>
<style scoped>
.delete-action-wrap{display:inline-flex;flex-direction:column;align-items:flex-start;gap:5px}.delete-action{font:inherit;font-size:13px;color:#b46c6c!important;background:transparent!important;border:0!important;padding:7px 8px!important;border-radius:5px;cursor:pointer}.delete-action:hover{background:#fff1ed!important}.delete-action-wrap>small{font-size:12px;line-height:1.6;color:#8b754e;max-width:220px}.deletion-dialog{border:1px solid #e3e8ed;border-radius:16px;padding:26px;width:min(530px,calc(100vw - 32px));margin:auto;color:#445b6d;box-shadow:0 24px 80px #20384a35;max-height:90vh;overflow:auto}.deletion-dialog::backdrop{background:#243a4c75;backdrop-filter:blur(3px)}header{display:flex;align-items:center;justify-content:space-between;margin-bottom:22px}header small{font-size:10px;letter-spacing:1.7px;color:#97a6b2}h2{font-size:22px;font-weight:500;margin-top:8px}header button{background:none;border:0;color:#8396a6;font-size:25px;cursor:pointer}.deletion-dialog p{font-size:14px;line-height:1.9;margin:14px 0;color:#7f909d;white-space:pre-wrap;overflow-wrap:anywhere}.deletion-dialog .delete-target{font-size:17px;color:#435d70;background:#f4f7f9;padding:14px;border-radius:9px}.deletion-dialog label{font-size:14px;color:#687e8e;display:block;margin:20px 0}.deletion-dialog textarea{display:block;width:100%;box-sizing:border-box;border:1px solid #dce4ea;border-radius:8px;padding:12px;font:inherit;line-height:1.8;margin-top:9px;resize:vertical;color:#496174}.deletion-dialog footer{display:flex;justify-content:flex-end;gap:10px;margin-top:24px}.deletion-dialog footer button{font:inherit;font-size:14px;border:1px solid #dee5eb;border-radius:7px;padding:10px 16px;background:#fff;color:#748795;cursor:pointer}.deletion-dialog footer .confirm-delete{background:#b97165;border-color:#b97165;color:#fff}.deletion-dialog button:disabled{opacity:.5;cursor:not-allowed}.deletion-dialog .deletion-error{color:#bb655e;background:#fff2ee;padding:10px;border-radius:7px}
</style>
