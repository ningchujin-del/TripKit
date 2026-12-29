<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {publicTravelText} from '@/utils/travelPresentation'
import {mediaSourceURL} from '@/utils/media'
import AppIcon from '@/components/AppIcon.vue'
const props=defineProps<{category:'scenic'|'hotel'|'food';photo?:{url:string;name:string;source_url?:string;reference?:boolean}}>()
const failed=ref(false)
const labels={scenic:'景点',hotel:'酒店',food:'美食'}
const references={scenic:'景点印象',hotel:'住宿参考',food:'风味印象'}
const source=computed(()=>mediaSourceURL(props.photo?.source_url))
const photoURL=computed(()=>{
  const value=props.photo?.url||''
  if(/^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+$/.test(value))return value
  if(/^\/(?:images|api\/knowledge\/images)\//.test(value)&&!value.includes('\\'))return value
  if(/^\/api\/community\/contributions\/[1-9]\d*\/image$/.test(value))return value
  return mediaSourceURL(value)
})
watch(photoURL,()=>{failed.value=false})
const real=computed(()=>!!photoURL.value&&!failed.value)
const caption=computed(()=>real.value?(props.photo?.reference?'参考 · ':'')+publicTravelText(props.photo?.name,labels[props.category]):references[props.category])
</script>
<template><figure class="trip-photo"><div><img :src="real?photoURL:`/images/planner/${category}-reference.svg`" :alt="real?publicTravelText(photo?.name,labels[category]):references[category]" loading="lazy" referrerpolicy="no-referrer" @error="failed=true"/><span>{{labels[category]}}</span></div><figcaption><span>{{caption}}</span><a v-if="real&&source" :href="source" target="_blank" rel="noopener noreferrer" :aria-label="labels[category]+'图片出处'"><AppIcon name="link" :size="11"/></a></figcaption></figure></template>
<style scoped>.trip-photo{margin:0;min-width:0}.trip-photo>div{position:relative;overflow:hidden;border-radius:9px;background:#eef2e9;aspect-ratio:1.25}.trip-photo img{display:block;width:100%;height:100%;object-fit:cover}.trip-photo>div>span{position:absolute;top:6px;left:6px;background:#ffffffed;color:#54744e;font-size:11px;padding:2px 6px;border-radius:4px}.trip-photo figcaption{display:flex;align-items:center;justify-content:space-between;gap:5px;margin-top:6px;font-size:12px;color:#819079;line-height:1.6}.trip-photo figcaption>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.trip-photo a{flex-shrink:0;color:#93a18a;display:flex}</style>
