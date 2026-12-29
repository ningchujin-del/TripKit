<script setup lang="ts">
import { computed,ref,onMounted } from 'vue'
import http from '@/api/http'
import { apiError } from '@/stores/access'
import { regionTree,loadRegions } from '@/stores/regions'
const props=defineProps<{rows:any[];loading:boolean}>(),emit=defineEmits<{refresh:[];destinations:[city:string]}>()
const groups=computed(()=>[...new Set(props.rows.map(r=>r.province))].map(province=>({province,cities:props.rows.filter(r=>r.province===province)})))
const dialog=ref<HTMLDialogElement|null>(null),editing=ref<any>(null),form=ref({province:'',city:'',plate_prefix:''}),busy=ref(false),error=ref('')
function open(row?:any){editing.value=row||null;form.value=row?{province:row.province,city:row.city,plate_prefix:row.plate_prefix}:{province:'',city:'',plate_prefix:''};error.value='';dialog.value?.showModal()}
async function save(){busy.value=true;error.value='';try{if(editing.value)await http.put('/api/admin/cities/'+editing.value.id,form.value);else await http.post('/api/admin/cities',form.value);await loadRegions(true);dialog.value?.close();emit('refresh')}catch(e){error.value=apiError(e)}finally{busy.value=false}}
onMounted(()=>loadRegions().catch(()=>{}))
</script>
<template><section class="admin-panel city-management"><div class="activity-toolbar"><h2>城市目录 <span>{{rows.length}} 个城市</span></h2><button class="admin-primary" @click="open()">＋ 新增城市</button></div><p v-if="loading" class="admin-empty">正在读取城市目录…</p><p v-else-if="!rows.length" class="admin-empty">没有匹配的城市。</p><div v-if="!loading&&groups.length" class="city-groups"><details v-for="group in groups" :key="group.province"><summary>{{group.province}} <span>{{group.cities.length}} 个城市</span></summary><div class="city-cards"><article v-for="city in group.cities" :key="city.id"><div><strong>{{city.city}}</strong><small>城市编号 · {{city.plate_prefix||'尚未设置'}}</small><small>地区管理员 · {{city.regional_admins?.map((a:any)=>a.username).join('、')||'未分配'}}</small><small>目的地 {{city.destination_count??0}} 个 · 已开放 {{city.open_destinations??0}} 个</small></div><div class="city-actions"><button class="table-action" @click="emit('destinations',city.city)">查看景点</button><button class="table-action" @click="open(city)">编辑城市编号</button></div></article></div></details></div></section><dialog ref="dialog" class="city-dialog" aria-label="城市资料" @cancel="e=>{if(busy)e.preventDefault()}"><form @submit.prevent="save"><header><h2>{{editing?'编辑城市编号':'按省份新增城市'}}</h2><button type="button" aria-label="关闭城市编辑" :disabled="busy" @click="dialog?.close()">×</button></header><label>省级行政区<select v-model="form.province" required :disabled="!!editing||busy"><option value="" disabled>请选择省级行政区</option><option v-for="p in regionTree" :key="p.province" :value="p.province">{{p.province}}</option></select></label><label>城市名称<input v-model="form.city" maxlength="50" required :disabled="!!editing||busy" placeholder="例如：广州（与平台城市名称保持一致）"/></label><label>城市编号<input v-model="form.plate_prefix" maxlength="10" required :disabled="busy" placeholder="例如：粤A"/></label><p>新账号 ID：{{form.city||'城市'}}-{{form.plate_prefix||'城市编号'}}12345678</p><small>大陆城市编号格式如广州“粤A”、深圳“粤B”；港澳台采用城市名称。既有账号 ID 保持不变。</small><p v-if="error" class="access-error" role="alert">{{error}}</p><footer><button type="button" class="admin-secondary" :disabled="busy" @click="dialog?.close()">取消</button><button class="admin-primary" :disabled="busy">{{busy?'保存中…':'保存城市'}}</button></footer></form></dialog></template>
<style scoped>
.city-management>.activity-toolbar{padding:0 16px;height:52px}
.city-management>.modal-hint{padding:9px 16px;margin:0;border-radius:0;border-block:1px solid #eeeaf5;font-size:12px}
.city-management>.admin-empty{padding:28px 16px}
.city-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));align-items:start;gap:8px;padding:12px}
.city-groups details{border:1px solid #eeeaf5;border-radius:8px;overflow:hidden;min-width:0}
.city-groups details[open]{grid-column:1/-1}
.city-management summary{cursor:pointer;background:#f7f5fb;padding:10px 12px;color:#8f7fa8;font-size:14px;line-height:1.5}
.city-management summary span{float:right;font-size:12px;color:#a898b8;margin-left:8px}
.city-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:1px;background:#eeebf5}
.city-cards article{display:flex;align-items:flex-start;justify-content:space-between;background:white;padding:12px;gap:10px}
.city-cards article>div:first-child{display:grid;gap:5px;min-width:0}
.city-cards strong{font-weight:500;color:#847393;font-size:15px}
.city-cards small{font-size:12px;color:#aca0bb;overflow-wrap:anywhere}
.city-actions{display:flex;flex-direction:column;gap:4px;flex-shrink:0}
.city-dialog{margin:auto;width:470px;max-width:calc(100% - 25px);max-height:90vh;overflow:auto;padding:20px;border:1px solid #e7dfef;border-radius:12px;color:#8d7c9e}
.city-dialog::backdrop{background:#23133066}
.city-dialog header{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}
.city-dialog h2{font-size:21px;font-weight:500}
.city-dialog header button{background:none;font-size:25px;color:inherit}
.city-dialog label{display:grid;gap:6px;margin:12px 0;font-size:14px}
.city-dialog input,.city-dialog select{padding:9px 10px;border:1px solid #e5dfec;border-radius:7px;font:inherit;color:inherit;width:100%}
.city-dialog p,.city-dialog small{font-size:12px;line-height:1.7}
.city-dialog footer{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}
@media(max-width:1100px){.city-groups{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:550px){.city-groups{grid-template-columns:1fr;padding:10px}.city-cards{grid-template-columns:1fr}}
</style>
