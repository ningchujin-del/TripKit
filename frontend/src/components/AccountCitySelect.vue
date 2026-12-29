<script setup lang="ts">
import { computed,onMounted,ref } from 'vue'
import { regionTree,loadRegions } from '@/stores/regions'
const props=withDefaults(defineProps<{city:string;required?:boolean;disabled?:boolean;identityOnly?:boolean;label?:string}>(),{label:'所在城市'})
const emit=defineEmits<{'update:city':[string];'update:province':[string]}>()
const error=ref('')
const selected=computed(()=>regionTree.value.flatMap(p=>p.cities).find(c=>c.city===props.city))
function selectCity(event:Event){
  const city=(event.target as HTMLSelectElement).value
  emit('update:city',city)
  emit('update:province',regionTree.value.find(p=>p.cities.some(c=>c.city===city))?.province||'')
}
async function load(){try{await loadRegions();error.value=''}catch{error.value='城市目录加载失败，请重试'}}
onMounted(load)
</script>
<template>
  <div class="account-city-select">
    <label><span><span v-if="required" class="required-mark" aria-hidden="true">*</span> {{label}}</span>
      <select :aria-label="label" :value="city" :required="required" :disabled="disabled" @change="selectCity">
        <option value="" disabled>请选择城市</option>
        <optgroup v-for="p in regionTree.filter(p=>p.cities.length)" :key="p.province" :label="p.province">
          <option v-for="c in p.cities" :key="c.id" :value="c.city" :disabled="identityOnly&&!c.identity_ready">{{c.city}}</option>
        </optgroup>
      </select>
    </label>
    <div class="city-metadata" aria-live="polite"><div><span>所属省份</span><strong>{{selected?.province||'选择城市后自动匹配'}}</strong></div><div><span>城市编号</span><strong>{{selected?.plate_prefix||'选择城市后自动匹配'}}</strong></div></div>
    <p v-if="error" role="alert">{{error}} <button type="button" @click="load">重试</button></p>
  </div>
</template>
<style scoped>
.account-city-select{margin:20px 0}.account-city-select label{display:flex;flex-direction:column;gap:10px}.account-city-select select{width:100%;padding:12px;border:1px solid #e5e3ef;border-radius:8px;background:#fff;color:#72688a;font:inherit}.city-metadata{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px;padding:15px;border-radius:8px;background:#f8f6fc}.city-metadata span{display:block;font-size:12px;color:#a091ae}.city-metadata strong{display:block;margin-top:7px;font-size:14px;font-weight:500;color:#726483}.account-city-select p{color:#b15f74;font-size:13px}
</style>
