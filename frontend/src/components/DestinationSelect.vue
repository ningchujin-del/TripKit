<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const props=defineProps<{modelValue:string;cities:string[];disabled?:boolean;loading?:boolean}>()
const emit=defineEmits<{'update:modelValue':[value:string];change:[]}>()
const input=ref<HTMLInputElement>()
const query=ref(props.modelValue)
const open=ref(false)
const active=ref(0)
const listId=`destination-options-${getCurrentInstance()?.uid}`
const normalize=(value:string)=>value.trim().toLocaleLowerCase().replace(/市$/,'')
const matches=computed(()=>props.cities.filter(city=>normalize(city).includes(normalize(query.value))))
const exact=()=>props.cities.find(city=>normalize(city)===normalize(query.value))

function validate(){
  input.value?.setCustomValidity(query.value.trim()&&!exact()?'请从搜索结果中选择已有景点的城市':'')
}
function select(city:string){
  if(props.disabled||!props.cities.includes(city))return
  const changed=city!==props.modelValue
  query.value=city;open.value=false
  emit('update:modelValue',city)
  if(changed)emit('change')
  validate()
}
function blur(){
  open.value=false
  const city=exact()
  if(city)select(city)
  else if(!query.value.trim()&&props.modelValue){emit('update:modelValue','');emit('change')}
  validate()
}
function keydown(event:KeyboardEvent){
  if(event.isComposing)return
  if(event.key==='Escape'){
    event.preventDefault();query.value=props.modelValue;open.value=false;validate()
  }else if(event.key==='ArrowDown'||event.key==='ArrowUp'){
    event.preventDefault()
    const wasOpen=open.value;open.value=true
    active.value=matches.value.length?(wasOpen?(active.value+(event.key==='ArrowDown'?1:-1)+matches.value.length)%matches.value.length:0):0
    void nextTick(()=>document.getElementById(`${listId}-${active.value}`)?.scrollIntoView({block:'nearest'}))
  }else if(event.key==='Enter'&&open.value){
    event.preventDefault()
    const city=matches.value[active.value]
    if(city)select(city)
    else {validate();input.value?.reportValidity()}
  }
}
watch(()=>props.modelValue,value=>{query.value=value;void nextTick(validate)})
watch(query,()=>{active.value=0;validate()})
watch(()=>props.cities,()=>{active.value=0;validate()})
</script>

<template>
  <div class="destination-combobox">
    <div class="destination-input">
      <AppIcon name="pin" :size="16"/>
      <input ref="input" v-model="query" role="combobox" aria-label="目的地" autocomplete="off"
        aria-autocomplete="list" :aria-expanded="open" :aria-controls="listId"
        :aria-activedescendant="open&&matches.length?`${listId}-${active}`:undefined"
        :placeholder="loading?'加载中…':'输入关键词搜索城市'" :disabled="disabled" maxlength="100" required
        @focus="open=true" @input="open=true" @blur="blur" @keydown="keydown"/>
      <AppIcon name="chevron" :size="14" class="destination-chevron"/>
    </div>
    <ul v-if="open&&!disabled" :id="listId" role="listbox" aria-label="可规划目的地" class="destination-options">
      <li v-for="(city,index) in matches" :id="`${listId}-${index}`" :key="city" role="option"
        :aria-selected="city===modelValue" :class="{active:index===active}" @mouseenter="active=index" @mousedown.prevent @click="select(city)">
        <span>{{city}}</span><AppIcon v-if="city===modelValue" name="check" :size="14"/>
      </li>
      <li v-if="!matches.length" class="destination-empty" role="presentation">暂无匹配的已开放城市</li>
    </ul>
  </div>
</template>

<style scoped>
.destination-combobox{position:relative;width:100%;font:inherit}
.destination-input{position:relative}
.destination-input>svg{position:absolute;left:12px;top:50%;transform:translateY(-50%);color:#8a9e90;pointer-events:none}
.destination-input>input{box-sizing:border-box;width:100%;min-width:0;height:43px;padding:10px 32px 10px 36px;border:1px solid #e1e7e2;border-radius:8px;background:#fff;color:#354d41;font:inherit;font-size:13px}
.destination-input>input:focus{outline:2px solid #9fd8b35c;border-color:#94cfa6}
.destination-input>input::placeholder{color:#a9b2ac;font-size:12px}
.destination-input>input:disabled{cursor:not-allowed;background:#f7f9f7}
.destination-input>.destination-chevron{left:auto;right:12px;transform:translateY(-50%) rotate(90deg)}
.destination-options{position:absolute;z-index:30;top:calc(100% + 6px);left:0;right:0;max-height:230px;overflow:auto;list-style:none;margin:0;padding:5px;background:#fff;border:1px solid #dce7e1;border-radius:10px;box-shadow:0 8px 24px #234c3614}
.destination-options>li{display:flex;align-items:center;justify-content:space-between;padding:10px 12px;border-radius:6px;color:#405b52;font-size:14px;cursor:pointer}
.destination-options>li.active{background:#edf6f1;color:#2c715d}
.destination-options>.destination-empty{justify-content:center;color:#8b9993;font-size:13px;cursor:default}
</style>
