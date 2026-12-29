<script setup lang="ts">
import { onMounted, onBeforeUnmount, nextTick, watch, ref ,computed} from 'vue'
import http from '@/api/http'
import AppIcon from '@/components/AppIcon.vue'
import ProvinceCitySelect from '@/components/ProvinceCitySelect.vue'
import { cityProvince } from '@/stores/regions'
import DeleteAction from '@/components/DeleteAction.vue'
import { auth,can,apiError } from '@/stores/access'
const props=defineProps<{section:string;rows:any[];loading:boolean;liveState?:string;updatedAt?:string}>(),emit=defineEmits<{refresh:[]}>()
const options=ref<any[]>([]),editing=ref(false),selected=ref<number|null>(null),form=ref<any>({}),busy=ref(false),error=ref('')
let priorFocus:HTMLElement|null=null
watch(editing,async value=>{if(value){priorFocus=document.activeElement as HTMLElement;await nextTick();document.querySelector<HTMLElement>('.regional-editor')?.focus();document.body.style.overflow='hidden'}else{document.body.style.overflow='';priorFocus?.focus()}})
onBeforeUnmount(()=>{document.body.style.overflow=''})
function trap(event:KeyboardEvent){const targets=Array.from(document.querySelectorAll<HTMLElement>('.regional-editor button:not(:disabled),.regional-editor input:not(:disabled),.regional-editor select:not(:disabled),.regional-editor textarea:not(:disabled)')).filter(e=>e.offsetParent!==null);const first=targets[0],last=targets[targets.length-1];if(event.shiftKey&&(document.activeElement===first||document.activeElement?.classList.contains('regional-editor'))){event.preventDefault();last?.focus()}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus()}}
const kindName=(key:string)=>({recommendation:'热门推荐',announcement:'地方公告',route:'特色路线'} as Record<string,string>)[key]||key
const editProvince=ref(''),editCity=ref('')
const destinationChoices=computed(()=>options.value.filter(d=>(!editProvince.value||cityProvince(d.city)===editProvince.value)&&(!editCity.value||d.city===editCity.value)))
watch([editProvince,editCity],()=>{if(editing.value&&props.section==='attractions'&&!destinationChoices.value.some(d=>d.id===form.value.destination_id))form.value.destination_id=destinationChoices.value[0]?.id||0})
function open(row?:any){selected.value=row?.id||null;error.value='';form.value=props.section==='attractions'?{destination_id:row?.destination_id||options.value[0]?.id||0,name:row?.name||'',address:row?.address||'',ticket_price:row?.ticket_price||0,latitude:row?.latitude??null,longitude:row?.longitude??null}:{region:row?.region||auth.user?.region||'',kind:row?.kind||'announcement',title:row?.title||'',body:row?.body||'',published:row?.published??true};editCity.value=props.section==='attractions'?(row?.city||options.value.find(d=>d.id===form.value.destination_id)?.city||auth.user?.region||''):form.value.region;editProvince.value=cityProvince(editCity.value);editing.value=true}
function body(){if(props.section==='attractions'&&!destinationChoices.value.some(d=>d.id===form.value.destination_id)){throw new Error('请选择所属地区的目的地')}return props.section==='attractions'?{...form.value,latitude:form.value.latitude===''?null:form.value.latitude,longitude:form.value.longitude===''?null:form.value.longitude}:form.value}
async function save(){if(busy.value)return;busy.value=true;error.value='';try{const url='/api/admin/'+props.section;if(selected.value)await http.put(url+'/'+selected.value,body());else await http.post(url,body());editing.value=false;emit('refresh')}catch(e){error.value=apiError(e)}finally{busy.value=false}}
onMounted(async()=>{if(props.section==='attractions'&&!can('scope.all'))try{options.value=(await http.get('/api/admin/destination-options')).data}catch(e){error.value=apiError(e)}})
</script>
<template><section class="admin-panel regional-resources"><div class="activity-toolbar"><h2>{{section==='attractions'?(can('scope.all')?'景点概览':'辖区景点'):section==='attraction-stats'?'景点热度':'本地旅游内容'}}<span>{{rows.length}} RECORDS</span></h2><button v-if="section!=='attraction-stats'&&!(section==='attractions'&&can('scope.all'))" class="admin-primary" :disabled="loading" @click="open()">＋ {{section==='attractions'?'新增景点':'新增公告'}}</button></div><p v-if="section==='attraction-stats'" class="stats-live" role="status"><i :class="liveState"/>{{liveState==='live'?'实时同步中':liveState==='retrying'?'连接恢复中，自动补查':liveState==='paused'?'已暂停，返回页面后继续同步':liveState==='revoked'?'登录或权限已变更':'正在建立实时连接…'}}<span v-if="updatedAt">最近更新 {{new Date(updatedAt).toLocaleTimeString('zh-CN',{hour12:false})}}</span></p><p v-if="error&&!editing" role="alert" class="access-error">{{error}}</p><p v-if="loading" class="admin-empty">正在加载授权地区资源…</p><p v-else-if="!rows.length" class="admin-empty">暂无记录。</p><div v-else class="admin-table-scroll"><table class="admin-table"><thead><tr v-if="section==='attractions'"><th>景点</th><th>所属目的地</th><th>城市 / 地区</th><th>地址</th><th>参考门票</th><th>维护管理员</th><th>维护状态</th><th>操作</th></tr><tr v-else-if="section==='attraction-stats'"><th>景点</th><th>所属地区</th><th>收藏账号数</th><th>近30天浏览账号数</th></tr><tr v-else><th>标题</th><th>地区</th><th>类型</th><th>状态</th><th>操作</th></tr></thead><tbody><tr v-for="row in rows" :key="row.id"><template v-if="section==='attractions'"><td><b>{{row.name}}</b></td><td>{{row.destination_name}}</td><td>{{row.city}}</td><td>{{row.address||'—'}}</td><td>¥{{row.ticket_price}}</td><td>{{row.managed_by_name||'—'}}</td><td><span class="badge" :class="row.managed_by_id?'active':'pending'">{{row.managed_by_id?'地区管理员已维护':'历史记录 · 待维护'}}</span></td><td><button v-if="!can('scope.all')" class="table-action" @click="open(row)">编辑景点</button><DeleteAction kind="attractions" :id="row.id" :title="row.name" @completed="emit('refresh')"/></td></template><template v-else-if="section==='attraction-stats'"><td>{{row.name}}</td><td>{{row.city}}</td><td>{{row.favorites}}</td><td>{{row.recent_visitors}}</td></template><template v-else><td><b>{{row.title}}</b></td><td>{{row.region}}</td><td>{{kindName(row.kind)}}</td><td><span class="badge" :class="row.published?'active':'pending'">{{row.published?'已公开':'草稿'}}</span></td><td><button class="table-action" @click="open(row)">编辑 / 上下线</button><DeleteAction kind="local-contents" :id="row.id" :title="row.title" @completed="emit('refresh')"/></td></template></tr></tbody></table></div><p v-if="section==='attraction-stats'" class="modal-hint regional-note">收藏按当前收藏状态统计；浏览按近 30 天登录账号去重，同一账号多次浏览只计一次。数据变更后自动推送；连接中断时每 5 秒补查。</p></section>
<Teleport to="body"><div v-if="editing" class="admin-modal-backdrop" @click.self="!busy&&(editing=false)" @keydown.esc="!busy&&(editing=false)" @keydown.tab="trap">
<section class="admin-modal regional-editor" tabindex="-1" role="dialog" aria-modal="true" aria-label="地区资源编辑">
  <header class="resource-heading">
    <div class="resource-heading-title"><span class="resource-symbol"><AppIcon name="message" :size="20"/></span><h2>{{section==='attractions'?'维护景点信息':(selected?'编辑':'新增')+(form.kind==='announcement'?'公告':kindName(form.kind))}}</h2></div>
    <div class="resource-heading-actions"><button type="button" aria-label="关闭资源编辑" class="resource-close" :disabled="busy" @click="editing=false">×</button></div>
  </header>
  <form class="resource-form" @submit.prevent="save">
    <p v-if="error" class="access-error" role="alert">{{error}}</p>
    <template v-if="section==='attractions'">
      <ProvinceCitySelect v-model:province="editProvince" v-model:city="editCity" required :disabled="busy" :only-city="can('scope.all')?undefined:auth.user?.region||'__none__'" label="景点地区"/>
      <label>所属目的地<select v-model.number="form.destination_id" required :disabled="busy"><option :value="0" disabled>选择所属目的地</option><option v-for="d in destinationChoices" :key="d.id" :value="d.id">{{d.city}} · {{d.name}}</option></select></label>
      <label>景点名称<input v-model="form.name" maxlength="100" required :disabled="busy"/></label>
      <label>地址<input v-model="form.address" maxlength="255" :disabled="busy"/></label>
      <div class="resource-form-grid"><label>纬度<input v-model.number="form.latitude" type="number" min="-90" max="90" step="any" :disabled="busy"/></label><label>经度<input v-model.number="form.longitude" type="number" min="-180" max="180" step="any" :disabled="busy"/></label></div>
      <label>参考门票（元）<input v-model.number="form.ticket_price" type="number" min="0" max="1000000" step="0.01" required :disabled="busy"/></label>
    </template>
    <template v-else>
      <ProvinceCitySelect v-model:province="editProvince" v-model:city="form.region" required :disabled="busy" :only-city="can('scope.all')?undefined:auth.user?.region||'__none__'" label="发布地区"/>
      <div class="resource-form-grid">
        <label>内容类型<select v-model="form.kind" :disabled="busy"><option value="announcement">地方公告</option><option value="recommendation">热门推荐</option><option value="route">特色路线</option></select></label>
        <fieldset class="resource-visibility"><legend>发布状态</legend><div><label><input v-model="form.published" type="radio" :value="true" :disabled="busy"/>立即发布</label><label><input v-model="form.published" type="radio" :value="false" :disabled="busy"/>存为草稿</label></div></fieldset>
      </div>
      <label>标题<input v-model="form.title" maxlength="150" placeholder="输入公告标题" required :disabled="busy"/></label>
      <label>正文<textarea v-model="form.body" rows="7" maxlength="10000" placeholder="填写公告内容" required :disabled="busy"/></label>
    </template>
    <footer class="resource-footer"><button class="admin-secondary" type="button" :disabled="busy" @click="editing=false">取消</button><button class="admin-primary" :disabled="busy||section==='attractions'&&!form.destination_id">{{busy?'保存中…':section==='attractions'?'保存景点':form.published?(selected?'保存并发布':'发布'+(form.kind==='announcement'?'公告':'内容')):'保存草稿'}}</button></footer>
  </form>
</section></div></Teleport></template>
<style scoped>
.stats-live{display:flex;align-items:center;gap:8px;padding:0 22px 12px;color:#8a8493;font-size:12px}.stats-live i{width:7px;height:7px;border-radius:50%;background:#d5b76b}.stats-live i.live{background:#62a881}.stats-live span{margin-left:auto;font-size:11px}.regional-note{padding:15px 22px}.regional-resources{margin-top:22px}
.regional-editor{width:680px;box-sizing:border-box;padding:0;background:#fff;color:#5e556b;max-height:92dvh;overflow:auto}
.resource-heading{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:20px 24px;border-bottom:1px solid #eeeaf4}
.resource-heading-title{display:flex;align-items:center;gap:11px}.resource-heading h2{font-size:20px;font-weight:500;color:#554966;margin:0;white-space:nowrap}
.resource-symbol{display:grid;place-items:center;width:38px;height:38px;background:#f3effc;border-radius:10px;color:#9b85bd;flex-shrink:0}
.resource-heading-actions{display:flex;align-items:center;gap:12px}
.resource-close{width:30px;height:30px;border-radius:8px;background:#f7f5fa;font-size:25px;color:#a89ab8;line-height:1}
.resource-form{display:flex;flex-direction:column;gap:18px;padding:22px 24px}
.resource-form>label,.resource-form-grid>label{display:flex;flex-direction:column;gap:8px;margin:0;font-size:13px;color:#776987;line-height:1.6;min-width:0}
.resource-form input:not([type=radio]),.resource-form textarea,.resource-form select{box-sizing:border-box;display:block;width:100%;min-width:0;border:1px solid #e5e0ed;background:#fff;border-radius:8px;padding:10px 12px;color:#665a77;font:inherit;font-size:14px;line-height:1.6;outline:none}
.resource-form textarea{min-height:160px;resize:vertical}.resource-form input:focus,.resource-form textarea:focus,.resource-form select:focus{border-color:#ad9acb;box-shadow:0 0 0 3px #af9acf18}
.resource-form :deep(.province-city-select){gap:16px}.resource-form :deep(.province-city-select label){font-size:13px;color:#776987}.resource-form :deep(.province-city-select select){padding:10px 12px;font-size:14px;line-height:1.6;border-color:#e5e0ed}
.resource-form-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;align-items:start}
.resource-visibility{border:0;padding:0;margin:0;min-width:0}.resource-visibility legend{font-size:13px;color:#776987;line-height:1.6;margin-bottom:8px;padding:0}.resource-visibility>div{display:flex;gap:17px;align-items:center;min-height:44px}.resource-visibility label{display:inline-flex;align-items:center;gap:7px;font-size:13px;cursor:pointer;white-space:nowrap;color:#776987}.resource-visibility input{accent-color:#8c77b7;width:15px;height:15px;margin:0}
.resource-footer{display:flex;justify-content:flex-end;gap:10px;margin-top:2px;padding-top:18px;border-top:1px solid #eeeaf4}.resource-footer button{min-width:88px;justify-content:center}
.resource-form button:disabled,.resource-heading button:disabled{opacity:.5;cursor:not-allowed}
@media(max-width:550px){.regional-editor{width:100%;max-height:94dvh}.resource-heading{padding:16px;gap:8px}.resource-heading h2{font-size:18px}.resource-symbol{display:none}.resource-heading-actions{gap:8px}.resource-form{padding:18px 16px;gap:16px}.resource-form-grid{grid-template-columns:1fr}.resource-visibility>div{min-height:32px}}
</style>
