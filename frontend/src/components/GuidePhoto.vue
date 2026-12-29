<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import type {Stop} from '@/data/planner'
import {mediaURL} from '@/utils/media'
const props=defineProps<{stop:Stop}>(),failed=ref(false)
const url=computed(()=>{
 const value=props.stop.image||''
 if(props.stop.imageKind==='illustration'||value.includes('place-illustration.svg'))return ''
 if(/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value))return value
 if(/^\/(?:images|api\/knowledge\/images)\//.test(value)&&!value.includes('\\'))return value
 if(/^\/api\/community\/contributions\/[1-9]\d*\/image$/.test(value))return mediaURL(value)
 try{const parsed=new URL(value);return parsed.protocol==='https:'&&!parsed.username&&!parsed.password?parsed.href:''}catch{return ''}
})
watch(url,()=>{failed.value=false})
</script>
<template><figure v-if="url&&!failed" class="guide-photo"><img :src="url" :alt="stop.name" loading="lazy" referrerpolicy="no-referrer" @error="failed=true"/></figure></template>
<style scoped>.guide-photo{margin:0;flex-shrink:0;width:clamp(120px,19vw,180px)}.guide-photo img{display:block;width:100%;height:125px;object-fit:cover;border-radius:9px}.guide-photo figcaption{display:flex;flex-wrap:wrap;gap:6px;font-size:13px;line-height:1.7;padding-top:6px;color:#8e9f85}.guide-photo a{color:inherit;text-decoration:underline}@media(max-width:600px){.guide-photo{width:100%;max-width:100%}.guide-photo img{height:190px}}</style>
