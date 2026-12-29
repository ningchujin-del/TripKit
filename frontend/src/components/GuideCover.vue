<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import http from '@/api/http'
export interface Cover {key:string;url:string;name:string;kind:string;attraction_id?:number|string;author?:string;taken_on?:string;pending?:boolean;source_url?:string}
const props=defineProps<{cover?:Cover|null;alt?:string}>(),src=ref(''),failed=ref(false)
let controller:AbortController|undefined,objectURL='',version=0
const candidate=computed(()=>{
 const value=props.cover?.url||''
 if(/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value))return value
 if(/^\/api\/community\/contributions\/[1-9]\d*\/image$/.test(value))return value
 try{const u=new URL(value);return u.protocol==='https:'&&!u.username&&!u.password&&!/\.(?:svg|gif)$/i.test(u.pathname)?u.href:''}catch{return ''}
})
function cleanup(){controller?.abort();if(objectURL)URL.revokeObjectURL(objectURL);objectURL=''}
watch(candidate,async value=>{
 cleanup();src.value='';failed.value=false;const current=++version
 if(!value)return
 if(value.startsWith('/api/')){
  const request=new AbortController();controller=request
  try{const {data}=await http.get<Blob>(value,{responseType:'blob',signal:request.signal});if(current===version&&!request.signal.aborted){objectURL=URL.createObjectURL(data);src.value=objectURL}}catch{if(!request.signal.aborted)failed.value=true}
 }else src.value=value
},{immediate:true})
onBeforeUnmount(()=>{++version;cleanup()})
</script>
<template><div class="guide-cover-photo"><img v-if="src&&!failed" :src="src" :alt="alt||cover?.name||'攻略实景封面'" loading="lazy" referrerpolicy="no-referrer" @error="failed=true"/><span v-else>暂无实景封面</span></div></template>
<style scoped>.guide-cover-photo{width:100%;height:100%;overflow:hidden;background:#edf2e6;display:grid;place-items:center;color:#9eae90}.guide-cover-photo img{display:block;width:100%;height:100%;object-fit:cover}.guide-cover-photo>span{font-size:12px;font-weight:400}</style>
