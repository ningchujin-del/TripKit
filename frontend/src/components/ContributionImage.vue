<script setup lang="ts">
import {ref,watch,onBeforeUnmount} from 'vue'
import http from '@/api/http'
const props=defineProps<{id:number;alt:string}>(),src=ref(''),failed=ref(false)
let controller:AbortController|undefined,version=0
function cleanup(){controller?.abort();if(src.value)URL.revokeObjectURL(src.value);src.value=''}
watch(()=>props.id,async id=>{
 cleanup();failed.value=false;const current=++version,request=new AbortController();controller=request
 try{const {data}=await http.get<Blob>(`/api/community/contributions/${id}/image`,{responseType:'blob',signal:request.signal});if(current===version&&!request.signal.aborted)src.value=URL.createObjectURL(data)}catch{if(!request.signal.aborted)failed.value=true}
},{immediate:true})
onBeforeUnmount(()=>{++version;cleanup()})
</script>
<template><img v-if="src" :src="src" :alt="alt" class="contribution-image"/><span v-else class="contribution-image-placeholder">{{failed?'照片不可用':'加载中…'}}</span></template>
<style scoped>.contribution-image{display:block;width:100%;height:150px;object-fit:cover;border-radius:7px}.contribution-image-placeholder{display:grid;place-items:center;min-height:100px;font-size:12px;color:#9ba491;background:#f3f6ef;border-radius:7px}</style>
