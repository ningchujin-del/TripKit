<script setup lang="ts">
import {ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {auth,can,apiError} from '@/stores/access'
import {listPhotos,uploadPhoto,removeContribution,contributionStatus,type Contribution} from '@/api/contributions'
import ContributionImage from './ContributionImage.vue'
const props=defineProps<{attractionId:number;name:string;selectable?:boolean}>()
const emit=defineEmits<{select:[row:Contribution];changed:[]}>()
const route=useRoute(),router=useRouter(),open=ref(false),rows=ref<Contribution[]>([]),busy=ref(false),error=ref(''),loading=ref(false)
const dialog=ref<HTMLDialogElement>(),fileInput=ref<HTMLInputElement>(),file=ref<File>(),caption=ref(''),takenOn=ref(''),replaces=ref<number>()
let version=0
async function load(){const current=++version;loading.value=true;try{const data=await listPhotos(props.attractionId);if(current===version)rows.value=data}catch(e){if(current===version)error.value=apiError(e)}finally{if(current===version)loading.value=false}}
function toggle(){open.value=!open.value;if(open.value)void load()}
function upload(row?:Contribution){
 if(!auth.user){void router.push({path:'/login',query:{redirect:route.fullPath}});return}
 error.value='';file.value=undefined;if(fileInput.value)fileInput.value.value='';caption.value=row?.content.caption||'';takenOn.value=row?.taken_on||'';replaces.value=row?.id;dialog.value?.showModal()
}
async function save(){
 if(!file.value||busy.value)return
 if(file.value.size>5*1024*1024){error.value='照片不能超过5MB';return}
 const form=new FormData();form.append('file',file.value);form.append('caption',caption.value)
 if(takenOn.value)form.append('taken_on',takenOn.value)
 if(replaces.value)form.append('replaces_id',String(replaces.value))
 busy.value=true;error.value=''
 try{await uploadPhoto(props.attractionId,form);dialog.value?.close();open.value=true;await load();emit('changed')}catch(e){error.value=apiError(e)}finally{busy.value=false}
}
async function remove(row:Contribution){busy.value=true;error.value='';try{await removeContribution(row.id);await load();emit('changed')}catch(e){error.value=apiError(e)}finally{busy.value=false}}
watch(()=>props.attractionId,()=>{++version;open.value=false;rows.value=[];error.value='';dialog.value?.close()})
</script>
<template><section class="tourist-photos" aria-label="游客实拍照片"><div class="photo-actions"><button type="button" @click="toggle">{{open?'收起实拍':'游客实拍'}}</button><button v-if="!auth.user||can('community.interact')" type="button" @click="upload()">上传实拍</button></div><p v-if="error&&!dialog?.open" class="contribution-error" role="alert">{{error}}</p><div v-if="open" class="photo-gallery"><span v-if="loading">加载中…</span><span v-else-if="!rows.length">暂无游客实拍</span><article v-for="row in rows" :key="row.id"><ContributionImage :id="row.id" :alt="name+' · '+row.author+'实拍'"/><div><strong>{{row.author}}</strong><small v-if="row.status!=='approved'">{{contributionStatus(row.status)}}</small></div><p v-if="row.content.caption">{{row.content.caption}}</p><small v-if="row.taken_on">{{row.taken_on}} 拍摄</small><small v-if="row.review_note">{{row.review_note}}</small><footer v-if="row.can_edit||selectable"><button type="button" v-if="selectable&&(row.status==='approved'||row.status==='pending'&&row.can_edit)" :disabled="busy" @click="emit('select',row)">设为封面</button><button type="button" v-if="row.can_edit" :disabled="busy" @click="upload(row)">更新照片</button><button type="button" v-if="row.can_edit" :disabled="busy" @click="remove(row)">删除</button></footer></article></div><Teleport to="body"><dialog ref="dialog" class="contribution-dialog" aria-label="上传景点实拍" @cancel="busy&&$event.preventDefault()"><form @submit.prevent="save"><header><h2>{{replaces?'更新实拍照片':'上传实拍照片'}}</h2><button type="button" aria-label="关闭照片上传" :disabled="busy" @click="dialog?.close()">×</button></header><p>{{name}}</p><label>实拍照片<input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" required :disabled="busy" @change="file=($event.target as HTMLInputElement).files?.[0]"/></label><label>拍摄日期（选填）<input v-model="takenOn" type="date" :max="new Date().toLocaleDateString('sv-SE')" :disabled="busy"/></label><label>图片说明（选填）<textarea v-model="caption" rows="3" maxlength="1000" :disabled="busy"/></label><p v-if="error" class="contribution-error" role="alert">{{error}}</p><footer><button type="button" :disabled="busy" @click="dialog?.close()">取消</button><button :disabled="busy||!file">{{busy?'上传中…':'提交照片'}}</button></footer></form></dialog></Teleport></section></template>
<style scoped>.tourist-photos{margin:12px 0}.photo-actions{display:flex;gap:14px}.photo-actions button,.photo-gallery button{background:none;color:#82966f;font-size:12px;padding:3px 0}.photo-gallery{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:12px}.photo-gallery>span{font-size:12px;color:#9aa68f}.photo-gallery article{border:1px solid #e4eadf;border-radius:8px;padding:10px;min-width:0;background:#fff}.photo-gallery article>div{display:flex;gap:8px;align-items:center;margin-top:8px}.photo-gallery strong{font-size:12px;font-weight:500;color:#779063}.photo-gallery small{font-size:11px;color:#9cab91;display:block}.photo-gallery p{white-space:pre-wrap;font-size:12px;line-height:1.8;margin:6px 0;color:#849579}.photo-gallery footer{display:flex;gap:16px;margin-top:8px}.contribution-error{font-size:12px;line-height:1.8;color:#b46c75;white-space:pre-wrap}</style>
<style src="./contributions.css"></style>
