<script setup lang="ts">
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {auth} from '@/stores/access'
import {usePublicContents,type PublicContent} from '@/stores/publicContents'
import AppIcon from './AppIcon.vue'
const {contents,loaded}=usePublicContents()
const root=ref<HTMLElement>(),open=ref(false),expanded=ref<number|null>(null),seen=ref<Record<string,string>>({})
const key=computed(()=>`tripkit.announcements.read:${auth.user?.id||'guest'}`)
const announcements=computed(()=>contents.value.filter(row=>row.kind==='announcement'))
const unread=computed(()=>announcements.value.filter(row=>seen.value[row.id]!==row.updated_at).length)
function restore(){try{const data=JSON.parse(localStorage.getItem(key.value)||'{}');seen.value=data&&typeof data==='object'&&!Array.isArray(data)?data:{}}catch{seen.value={}}}
function remember(rows:readonly PublicContent[]){
 const next={...seen.value};for(const row of rows)next[row.id]=row.updated_at
 seen.value=Object.fromEntries(Object.entries(next).slice(-500))
 try{localStorage.setItem(key.value,JSON.stringify(seen.value))}catch{/* Read state remains usable in memory. */}
}
function read(row:PublicContent){expanded.value=expanded.value===row.id?null:row.id;remember([row])}
function outside(event:PointerEvent){if(!root.value?.contains(event.target as Node))open.value=false}
function sync(event:StorageEvent){if(event.key===key.value)restore()}
const date=(value:string)=>new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
watch(key,()=>{restore();expanded.value=null;open.value=false},{immediate:true})
watch(announcements,rows=>{if(expanded.value&&!rows.some(r=>r.id===expanded.value))expanded.value=null})
onMounted(()=>{document.addEventListener('pointerdown',outside);window.addEventListener('storage',sync)})
onBeforeUnmount(()=>{document.removeEventListener('pointerdown',outside);window.removeEventListener('storage',sync)})
</script>
<template><div ref="root" class="announcement-inbox" @keydown.esc="open=false"><button type="button" class="announcement-trigger" :aria-label="`公告${unread?'，'+unread+'条未读':''}`" :aria-expanded="open" aria-controls="travel-announcements" @click="open=!open"><AppIcon name="message" :size="19"/><i v-if="unread" aria-hidden="true">{{unread>99?'99+':unread}}</i></button><section v-if="open" id="travel-announcements" class="announcement-panel" aria-label="旅游公告"><header><h2>旅游公告<span v-if="unread" aria-live="polite">{{unread}} 条未读</span></h2><button v-if="unread" type="button" @click="remember(announcements)">全部已读</button></header><div class="announcement-list"><p v-if="!loaded" class="announcement-empty">加载中…</p><p v-else-if="!announcements.length" class="announcement-empty">暂无公告</p><article v-for="row in announcements" :key="row.id" :class="{unread:seen[row.id]!==row.updated_at}"><button type="button" :aria-expanded="expanded===row.id" @click="read(row)"><span>{{row.region}}<time>{{date(row.updated_at)}}</time></span><strong>{{row.title}}</strong><p v-if="expanded!==row.id">{{row.body}}</p></button><p v-if="expanded===row.id" class="announcement-body">{{row.body}}</p></article></div></section></div></template>
<style scoped>
.announcement-inbox{position:relative;flex-shrink:0}.announcement-trigger{position:relative;display:grid;place-items:center;width:30px;height:34px;padding:0;background:none;color:#566355}.announcement-trigger i{position:absolute;right:-5px;top:-2px;min-width:14px;height:16px;box-sizing:content-box;padding:0 3px;border:2px solid #fff;border-radius:12px;background:#8a9e74;color:#fff;font:normal 10px/16px Arial;text-align:center}.announcement-panel{position:absolute;right:0;top:45px;width:360px;max-width:calc(100vw - 30px);border:1px solid #e4e9df;border-radius:12px;background:#fff;box-shadow:0 12px 40px #20301b20;overflow:hidden;color:#64745b}.announcement-panel>header{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:16px 18px;border-bottom:1px solid #edf0e8}.announcement-panel h2{display:flex;align-items:center;gap:10px;font-size:15px;font-weight:500;margin:0}.announcement-panel h2 span{font-size:11px;font-weight:400;color:#9ba98f}.announcement-panel>header button{background:none;color:#8a9e74;font-size:12px;padding:0}.announcement-list{max-height:min(480px,65dvh);overflow:auto;overscroll-behavior:contain}.announcement-list article+article{border-top:1px solid #edf0e8}.announcement-list article>button{display:block;width:100%;text-align:left;padding:15px 18px;background:#fff;color:inherit}.announcement-list article.unread>button{background:#f8faf5}.announcement-list article>button>span{display:flex;justify-content:space-between;gap:10px;font-size:11px;color:#98a58d}.announcement-list time{font-size:11px}.announcement-list strong{display:block;font-size:14px;line-height:1.7;font-weight:500;margin:6px 0;overflow-wrap:anywhere}.announcement-list .unread strong:before{content:'';display:inline-block;width:5px;height:5px;border-radius:50%;background:#8da776;margin-right:7px;vertical-align:middle}.announcement-list article>button>p{font-size:12px;line-height:1.8;color:#95a18b;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}.announcement-body{font-size:13px;line-height:1.9;white-space:pre-wrap;overflow-wrap:anywhere;padding:0 18px 18px}.announcement-empty{padding:30px 18px;text-align:center;font-size:13px;color:#9aa78f}@media(max-width:600px){.announcement-panel{position:fixed;top:75px;right:15px;width:360px}}
</style>
