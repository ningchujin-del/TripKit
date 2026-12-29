<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import http from '@/api/http'
import { auth, can, apiError } from '@/stores/access'
import { validationFieldErrors, type FieldErrors } from '@/utils/formValidation'
import AppIcon from '@/components/AppIcon.vue'
import DeleteAction from '@/components/DeleteAction.vue'
import ScenicCollectionPanel from './ScenicCollectionPanel.vue'
import {mediaSourceURL} from '@/utils/media'

interface Attraction {
  id:number; name:string; city:string; province:string; destination_name:string; destination_id:number
  address:string; ticket_price:number; ticket_price_known?:boolean; latitude:number|null; longitude:number|null
  description:string; opening_hours:string; contact_phone:string; cover_image:string
  category?:string;level?:string;poi_id?:string|null
  knowledge_source_id?:number|null;index_status?:string;index_error?:string
  managed_by_id:number|null; managed_by_name:string
  data_sources?:{provider:string;url:string;fetched_at:string;fields:string[]}[];image_source?:string;image_kind?:string;collected_at?:string
}
interface Place {poi_id:string|null; name:string; address:string; district:string; city:string; longitude:number; latitude:number}
const props = defineProps<{rows:Attraction[]; loading:boolean; query:string}>()
const emit = defineEmits<{refresh:[]; 'update:query':[value:string]}>()
const indexLabel=(status?:string)=>({ready:'已入库',pending:'等待入库',processing:'入库中',failed:'入库失败',disabled:'已停用',empty:'资料为空',unindexed:'尚未入库'}[status||'unindexed']||'等待入库')
const indexRetrying=ref<number|null>(null)
async function retryIndex(row:Attraction){
  if(!row.knowledge_source_id||indexRetrying.value!==null)return
  indexRetrying.value=row.id
  try{await http.post(`/api/admin/knowledge/${row.knowledge_source_id}/reindex`);emit('refresh')}
  catch(e){notice.value=apiError(e)}finally{indexRetrying.value=null}
}
let indexTimer:ReturnType<typeof setTimeout>|undefined
watch(()=>[props.rows,props.loading] as const,()=>{
  clearTimeout(indexTimer)
  if(!props.loading&&props.rows.some(a=>['pending','processing'].includes(a.index_status||'')))indexTimer=setTimeout(()=>emit('refresh'),3000)
},{immediate:true})
onBeforeUnmount(()=>clearTimeout(indexTimer))

const city = computed(() => auth.user?.region || '未分配城市')
const globalAdmin = computed(() => can('scope.all'))
const entryMode=ref<'manual'|'agent'>('manual')
const search = computed({get:()=>props.query,set:value=>emit('update:query',value)})
const quality = ref('all'), price = ref('all'), page = ref(1), pageSize = 10
const missing = (a:Partial<Attraction>) => [
  !a.address?.trim() && '地址', !a.description?.trim() && '简介', !a.opening_hours?.trim() && '开放时间',
  a.ticket_price_known===false && '门票', !a.contact_phone?.trim() && '电话', !a.cover_image && '封面',
  (a.latitude == null || a.longitude == null) && '地图坐标',
].filter(Boolean) as string[]
const complete = computed(() => props.rows.filter(a => !missing(a).length).length)
const visible = computed(() => props.rows.filter(a => {
  const q = search.value.trim().toLocaleLowerCase()
  return (!q || [a.name,a.address,a.description,a.city,a.destination_name,a.contact_phone].some(v=>String(v||'').toLocaleLowerCase().includes(q))) &&
    (quality.value==='all' || (quality.value==='complete' ? !missing(a).length : quality.value==='legacy' ? !a.managed_by_id : !!missing(a).length)) &&
    (price.value==='all' || (price.value==='unknown'?a.ticket_price_known===false:price.value==='free' ? a.ticket_price_known!==false&&a.ticket_price===0 : a.ticket_price>0))
}).sort((a,b)=>b.id-a.id))
const pages = computed(()=>Math.max(1,Math.ceil(visible.value.length/pageSize)))
const paged = computed(()=>visible.value.slice((page.value-1)*pageSize,page.value*pageSize))
watch([search,quality,price],()=>{page.value=1})
watch(pages,value=>{page.value=Math.min(page.value,value)})
const editor = ref<HTMLDialogElement>(), detailDialog = ref<HTMLDialogElement>()
const selected = ref<Attraction|null>(null), detail = ref<Attraction|null>(null)
const form = ref({name:'',poi_id:null as string|null,address:'',category:'其他',level:'',ticket_price:0 as number|string,latitude:'' as number|string,longitude:'' as number|string,description:'',opening_hours:'',contact_phone:'',cover_image:''})
const busy=ref(false), reading=ref(false), error=ref(''), notice=ref(''), fieldErrors=ref<FieldErrors>({}), imageFailed=ref(false)
const coverLink=ref('')
const coverValue=computed(()=>coverLink.value.trim()||form.value.cover_image)
const coverPreview=computed(()=>coverLink.value.trim()?mediaSourceURL(coverLink.value.trim()):form.value.cover_image)
const locating=ref(false), places=ref<Place[]>([]), chosenPlace=ref<Place|null>(null), locationNotice=ref('')
let locationVersion=0, pendingVersion=0, lastLocatedKey='', pendingKey='', pendingLocation:Promise<void>|null=null
const locationKey=()=>JSON.stringify([city.value,form.value.name.trim(),form.value.address.trim()])
watch(()=>[form.value.name,form.value.address],()=>{
  if(!editor.value?.open)return
  locationVersion++;lastLocatedKey='';places.value=[];chosenPlace.value=null;locationNotice.value=''
  form.value.latitude='';form.value.longitude='';form.value.poi_id=null;locating.value=false
})
function choosePlace(place:Place){chosenPlace.value=place;form.value.poi_id=place.poi_id;form.value.longitude=place.longitude;form.value.latitude=place.latitude;locationNotice.value='已从高德地图获取位置（GCJ-02）'}
async function locate(force=false):Promise<void>{
  if(!form.value.name.trim()&&!form.value.address.trim())return
  const key=locationKey()
  if(!force&&lastLocatedKey===key)return
  if(pendingLocation&&pendingKey===key&&pendingVersion===locationVersion)return pendingLocation
  const version=++locationVersion;pendingVersion=version;pendingKey=key;locating.value=true;locationNotice.value='正在通过高德地图查找本市景点…'
  const request=(async()=>{
    try{
      const {data}=await http.post('/api/admin/attraction-location',{name:form.value.name.trim(),address:form.value.address.trim()},{timeout:45000})
      if(version!==locationVersion||key!==locationKey()||!editor.value?.open)return
      places.value=data.candidates||[];lastLocatedKey=key;locationNotice.value=data.notice||'暂未找到匹配景点'
      const exact=places.value.filter(p=>p.poi_id&&p.name===form.value.name.trim())
      if(places.value.length===1)choosePlace(places.value[0]!)
      else if(!form.value.address.trim()&&exact.length===1)choosePlace(exact[0]!)
      else if(places.value.length>1)locationNotice.value='找到多个本市地点，请确认与景点相符的地址'
    }catch(e){if(version===locationVersion){locationNotice.value='暂时无法获取高德位置，可稍后重新定位；其他景点资料可先保存。'}}
    finally{if(version===locationVersion)locating.value=false}
  })()
  pendingLocation=request
  try{await request}finally{if(pendingLocation===request){pendingLocation=null;pendingKey=''}}
}
watch(coverPreview,()=>{imageFailed.value=false})
function clearCover(){coverLink.value='';form.value.cover_image='';delete fieldErrors.value.cover_image}
function changeCoverLink(event:Event){
  coverLink.value=(event.target as HTMLInputElement).value
  form.value.cover_image=''
  delete fieldErrors.value.cover_image
}
async function open(row?:Attraction) {
  entryMode.value='manual'
  locationVersion++;locating.value=false;places.value=[];chosenPlace.value=null;locationNotice.value=''
  selected.value=row||null; error.value=''; fieldErrors.value={}; imageFailed.value=false
  form.value={name:row?.name||'',poi_id:row?.poi_id||null,address:row?.address||'',category:row?.category||'其他',level:row?.level||'',ticket_price:row?.ticket_price_known===false?'':row?.ticket_price??0,
    latitude:row?.latitude??'',longitude:row?.longitude??'',description:row?.description||'',
    opening_hours:row?.opening_hours||'',contact_phone:row?.contact_phone||'',cover_image:''}
  const savedCover=row?.cover_image||''
  coverLink.value=savedCover.startsWith('data:')?'':savedCover
  if(!coverLink.value)form.value.cover_image=savedCover
  lastLocatedKey=row?.latitude!=null&&row?.longitude!=null?locationKey():''
  if(lastLocatedKey)locationNotice.value='已保存的景点位置，可通过高德地图重新获取'
  await nextTick(); editor.value?.showModal()
}
function view(row:Attraction){detail.value=row;detailDialog.value?.showModal()}
function editDetail(){const row=detail.value;detailDialog.value?.close();if(row)void open(row)}
async function upload(event:Event) {
  const input=event.target as HTMLInputElement, file=input.files?.[0]; input.value=''
  if(!file)return
  delete fieldErrors.value.cover_image
  if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>5*1024*1024){fieldErrors.value.cover_image='请选择 5MB 以内的 PNG、JPEG 或 WebP 图片';return}
  reading.value=true
  try{
    form.value.cover_image=await new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(new Error('图片读取失败，请重新选择'));reader.readAsDataURL(file)})
    coverLink.value=''
  }
  catch(e){fieldErrors.value.cover_image=(e as Error).message}finally{reading.value=false}
}
async function save(){
  if(busy.value||reading.value)return
  fieldErrors.value={};error.value=''
  if(!form.value.name.trim())fieldErrors.value.name='请填写景点名称'
  if(coverLink.value.trim()&&!coverPreview.value)fieldErrors.value.cover_image='请输入有效的 HTTPS 图片地址'
  else if(imageFailed.value&&coverValue.value!==selected.value?.cover_image)fieldErrors.value.cover_image='封面无法加载，请使用可直接打开的图片地址或上传图片'
  const {ticket_price}=form.value
  if(ticket_price!==''&&(!Number.isFinite(Number(ticket_price))||Number(ticket_price)<0))fieldErrors.value.ticket_price='请填写有效的参考门票，免费景点填写 0'
  if(Object.keys(fieldErrors.value).length){await nextTick();editor.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();return}
  busy.value=true
  try{
    if(form.value.latitude===''||form.value.longitude==='')await locate()
    if(places.value.length>1&&!chosenPlace.value&&form.value.latitude===''){error.value='请在高德匹配结果中确认景点地址后保存';return}
    const {latitude,longitude}=form.value
    const data={...form.value,cover_image:coverValue.value,name:form.value.name.trim(),ticket_price:ticket_price===''?null:Number(ticket_price),latitude:latitude===''?null:Number(latitude),longitude:longitude===''?null:Number(longitude)}
    if(!data.address&&chosenPlace.value)data.address=chosenPlace.value.address
    if(selected.value)await http.put('/api/admin/attractions/'+selected.value.id,data)
    else await http.post('/api/admin/attractions',data)
    notice.value=selected.value?'景点资料已更新，游客端同步生效':'景点已添加至本市资源库，游客端同步生效'
    if(latitude===''||longitude==='')notice.value+='；暂未获取高德位置，可稍后补充定位'
    editor.value?.close();emit('refresh')
  }catch(e){const values={cover_image:coverValue.value};error.value=apiError(e,values);fieldErrors.value=validationFieldErrors(e,values)}finally{busy.value=false}
}
function deleted(result:{message:string}){notice.value=result.message||'景点已删除';emit('refresh')}
function reset(){search.value='';quality.value='all';price.value='all'}
</script>

<template>
  <div class="attraction-management">
    <section v-if="!globalAdmin" class="tourism-scope">
      <span class="scope-icon"><AppIcon name="pin" :size="26"/></span>
      <div><small>LOCAL TOURISM / 地方文旅工作台</small><h2>{{city}}景点资源库</h2></div>
      <span class="scope-chip"><AppIcon name="shield" :size="14"/>管辖城市 · {{city}}</span>
    </section>
    <div class="attraction-metrics">
      <article><span>景点总数</span><strong>{{loading?'—':rows.length}}</strong><small>{{globalAdmin?'当前地区筛选范围':'本市景点资源'}}</small></article>
      <article><span>资料完整</span><strong>{{loading?'—':complete}}</strong><small>地址、简介、开放时间、电话、封面与坐标齐全</small></article>
      <article><span>待完善资料</span><strong>{{loading?'—':rows.length-complete}}</strong><small>补充出行信息，方便游客了解景点</small></article>
    </div>
    <p v-if="notice" class="admin-notice" role="status">{{notice}}<button aria-label="关闭景点操作提示" @click="notice=''">×</button></p>
    <section class="admin-panel attraction-panel" :aria-busy="loading">
      <div class="attraction-toolbar"><div><h2>{{globalAdmin?'景点概览':'景点管理'}} <span>{{visible.length}} 个景点</span></h2><p>{{globalAdmin?'查看各城市文旅管理员维护的景点资料。':'景点自动归属本市，保存后自动入库，完成索引后供攻略检索。'}}</p></div><button v-if="!globalAdmin" class="admin-primary" :disabled="loading||!auth.user?.region" @click="open()"><AppIcon name="plus" :size="16"/>新增景点</button></div>
      <div class="attraction-filters">
        <label class="attraction-search"><AppIcon name="search" :size="17"/><input v-model="search" placeholder="搜索景点名称、地址或简介" aria-label="搜索景点" maxlength="100"/><button v-if="search" aria-label="清空景点搜索" @click="search=''">×</button></label>
        <label>资料状态<select v-model="quality"><option value="all">全部状态</option><option value="complete">资料完整</option><option value="incomplete">待完善资料</option><option value="legacy">历史记录待维护</option></select></label>
        <label>门票类型<select v-model="price"><option value="all">全部门票</option><option value="unknown">门票待核实</option><option value="free">免费景点</option><option value="paid">收费景点</option></select></label>
        <button class="table-action" @click="reset">重置</button>
      </div>
      <p v-if="loading" class="admin-empty" role="status">正在读取景点资源…</p>
      <div v-else-if="!visible.length" class="attraction-empty"><AppIcon name="pin" :size="35"/><h3>{{rows.length?'未找到符合条件的景点':'本市暂无景点记录'}}</h3><p>{{rows.length?'试试其他关键词，或重置筛选条件。':globalAdmin?'该地区尚未录入景点。':'从新增第一个景点开始，完善本市旅游资源。'}}</p><button v-if="rows.length" class="admin-secondary" @click="reset">重置筛选</button><button v-else-if="!globalAdmin" class="admin-primary" :disabled="!auth.user?.region" @click="open()">新增第一个景点</button></div>
      <div v-else class="admin-table-scroll"><table class="admin-table attraction-table"><thead><tr><th>景点资料</th><th>{{globalAdmin?'所属城市 / 地址':'景点地址'}}</th><th>开放时间 / 门票</th><th>资料状态</th><th>操作</th></tr></thead><tbody><tr v-for="row in paged" :key="row.id">
        <td><div class="attraction-cell"><img v-if="row.cover_image" :src="row.cover_image" alt="" loading="lazy" referrerpolicy="no-referrer"/><span v-else class="cover-placeholder"><AppIcon name="pin" :size="22"/></span><div><button class="attraction-name" @click="view(row)">{{row.name}}</button><small :title="row.description||'暂无景点简介'">{{row.description||'暂无景点简介'}}</small></div></div></td>
        <td class="address-cell"><b v-if="globalAdmin">{{row.city}}</b><span :title="row.address||'地址待补充'">{{row.address||'地址待补充'}}</span><small>{{row.contact_phone||'联系电话待补充'}}</small></td>
        <td class="hours-cell"><span :title="row.opening_hours||'开放时间待补充'">{{row.opening_hours||'开放时间待补充'}}</span><small class="ticket">{{row.ticket_price_known===false?'门票待核实':row.ticket_price===0?'免费开放':'¥ '+Number(row.ticket_price).toFixed(2)}}</small></td>
        <td><span class="badge" :class="!row.managed_by_id||missing(row).length?'pending':'active'">{{!row.managed_by_id?'历史记录 · 待维护':missing(row).length?'待完善资料':'资料完整'}}</span><small class="quality-note">{{missing(row).length?'待补：'+missing(row).slice(0,2).join('、')+(missing(row).length>2?'等':''):'出行资料已齐全'}}</small><small class="quality-note" :title="row.index_error||''">知识索引 · {{indexLabel(row.index_status)}}</small><button v-if="!globalAdmin&&row.index_status==='failed'&&row.knowledge_source_id" class="table-action" :disabled="indexRetrying!==null" @click="retryIndex(row)">{{indexRetrying===row.id?'重试中…':'重试入库'}}</button></td>
        <td><div class="attraction-actions"><button class="table-action" @click="view(row)">详情</button><button v-if="!globalAdmin" class="table-action" @click="open(row)">编辑</button><DeleteAction kind="attractions" :id="row.id" :title="row.name" @completed="deleted"/></div></td>
      </tr></tbody></table></div>
      <footer v-if="!loading&&visible.length" class="attraction-pagination"><span>共 {{visible.length}} 个景点 · 每页 {{pageSize}} 条</span><div><button class="admin-secondary" :disabled="page<=1" aria-label="上一页景点" @click="page--">上一页</button><span>{{page}} / {{pages}}</span><button class="admin-secondary" :disabled="page>=pages" aria-label="下一页景点" @click="page++">下一页</button></div></footer>
    </section>
  </div>
  <Teleport to="body">
    <dialog ref="editor" class="attraction-dialog" aria-labelledby="attraction-editor-title" @cancel="(busy||reading)&&$event.preventDefault()">
      <header><div><small>{{city}} · 文旅景点资料</small><h2 id="attraction-editor-title">{{selected?'编辑景点':'新增景点'}}</h2></div><button type="button" aria-label="关闭景点编辑" :disabled="busy||reading" @click="editor?.close()">×</button></header>
      <p class="editor-scope"><AppIcon name="shield" :size="15"/>所属城市：{{city}}<span>根据账号授权自动归属</span></p>
      <div v-if="!selected" class="entry-modes" role="group" aria-label="新增景点方式"><button type="button" :class="{selected:entryMode==='manual'}" :aria-pressed="entryMode==='manual'" :disabled="busy" @click="entryMode='manual';error=''">手动填写</button><button type="button" :class="{selected:entryMode==='agent'}" :aria-pressed="entryMode==='agent'" :disabled="busy" @click="entryMode='agent';error=''">Agent 自动采集</button></div>
      
      <p v-if="error" class="access-error" role="alert">{{error}}</p>
      <ScenicCollectionPanel v-if="entryMode==='agent'" :city="city" @refresh="emit('refresh')"/>
      <form v-else @submit.prevent="save"><fieldset :disabled="busy||reading">
        <h3>基本资料</h3>
        <div class="attraction-form-grid"><label>景点类型<select v-model="form.category"><option v-for="c in ['自然风光','历史人文','主题乐园','城市地标','休闲度假','其他']" :key="c">{{c}}</option></select></label><label>景区等级<select v-model="form.level"><option value="">未评级 / 未提供</option><option v-for="level in ['1A','2A','3A','4A','5A']" :key="level">{{level}}</option></select></label></div>
        <label>景点名称 <span class="required-mark">*</span><input v-model="form.name" maxlength="100" required placeholder="例如：莲花山公园" :aria-invalid="!!fieldErrors.name" @blur="locate()"/><small v-if="fieldErrors.name" class="field-error">{{fieldErrors.name}}</small></label>
        <label>详细地址<input v-model="form.address" maxlength="255" placeholder="填写区、街道及门牌号，方便游客查找" @blur="locate()"/></label>
        <label>景点简介<textarea v-model="form.description" rows="4" maxlength="5000" placeholder="介绍景点特色、游览亮点和出行提示"/><small class="input-hint">{{form.description.length}} / 5000</small></label>
        <h3>游览信息</h3>
        <div class="attraction-form-grid"><label>开放时间<input v-model="form.opening_hours" maxlength="300" placeholder="例如：每日 06:00–22:00"/></label><label>联系电话<input v-model="form.contact_phone" type="tel" maxlength="50" placeholder="例如：0755-12345678"/></label></div>
        <label>参考门票（元）<input v-model="form.ticket_price" type="number" min="0" max="1000000" step="0.01" placeholder="未知可留空" :aria-invalid="!!fieldErrors.ticket_price"/><small class="input-hint">未知留空，免费填 0。</small><small v-if="fieldErrors.ticket_price" class="field-error">{{fieldErrors.ticket_price}}</small></label>
        <h3>地图位置 <small>高德地图自动获取</small></h3>
        <div class="amap-location-box">
          <div class="location-heading"><span><AppIcon name="pin" :size="16"/>{{city}} · 高德地图</span><button type="button" class="table-action" :disabled="locating||(!form.name.trim()&&!form.address.trim())" @click="locate(true)">{{locating?'正在定位…':form.latitude!==''?'重新定位':'获取位置'}}</button></div>
          <p role="status">{{locationNotice||'填写景点名称和地址后自动定位，无需输入经纬度。'}}</p>
          <div v-if="places.length>1" class="location-candidates" role="group" aria-label="高德匹配景点"><button v-for="place in places" :key="place.poi_id??place.longitude+','+place.latitude" type="button" :class="{selected:chosenPlace===place}" :aria-pressed="chosenPlace===place" @click="choosePlace(place)"><b>{{place.name}}</b><span>{{place.city}} · {{place.district}} {{place.address}}</span></button></div>
          <div v-if="form.longitude!==''&&form.latitude!==''" class="location-coordinates"><span>经度 <b>{{form.longitude}}</b></span><span>纬度 <b>{{form.latitude}}</b></span><small>高德坐标系 GCJ-02</small></div>
          <small v-if="chosenPlace" class="matched-address">已匹配：{{chosenPlace.name}} · {{chosenPlace.address}}</small>
        </div>
        <h3>景点封面</h3>
        <div class="cover-editor"><img v-if="coverPreview&&!imageFailed" :key="coverPreview" :src="coverPreview" alt="景点封面预览" referrerpolicy="no-referrer" @error="imageFailed=true"/><div v-else class="cover-empty"><AppIcon name="pin" :size="28"/><span>{{imageFailed?'封面加载失败，请更换图片':'添加景点实景封面'}}</span></div><div><label class="upload-button">{{reading?'读取中…':'上传封面'}}<input type="file" accept="image/png,image/jpeg,image/webp" aria-label="上传景点封面" @change="upload"/></label><button v-if="coverValue" type="button" class="table-action" @click="clearCover">移除封面</button><small>PNG、JPEG 或 WebP，最大 5MB。</small></div></div>
        <label>或使用 HTTPS 图片地址<input :value="coverLink" type="text" inputmode="url" maxlength="2048" placeholder="https://…" :aria-invalid="!!fieldErrors.cover_image" @input="changeCoverLink"/><small v-if="fieldErrors.cover_image" class="field-error">{{fieldErrors.cover_image}}</small></label>
      </fieldset><footer><span>保存后同步至游客端</span><button class="admin-secondary" type="button" :disabled="busy||reading" @click="editor?.close()">取消</button><button class="admin-primary" :disabled="busy||reading">{{busy?'保存中…':reading?'读取图片中…':selected?'保存修改':'添加景点'}}</button></footer></form>
    </dialog>
    <dialog ref="detailDialog" class="attraction-dialog attraction-detail" aria-label="景点资料详情"><template v-if="detail"><header><div><small>{{detail.city}} · 景点资料</small><h2>{{detail.name}}</h2></div><button type="button" aria-label="关闭景点详情" @click="detailDialog?.close()">×</button></header><img v-if="detail.cover_image" class="detail-cover" :src="detail.cover_image" :alt="detail.name" referrerpolicy="no-referrer"/><p class="detail-description">{{detail.description||'暂无简介。'}}</p><dl><dt>景点地址</dt><dd>{{detail.address||'待补充'}}</dd><dt>开放时间</dt><dd>{{detail.opening_hours||'待补充'}}</dd><dt>参考门票</dt><dd>{{detail.ticket_price_known===false?'待核实':detail.ticket_price===0?'免费开放':'¥ '+Number(detail.ticket_price).toFixed(2)}}</dd><dt>联系电话</dt><dd>{{detail.contact_phone||'待补充'}}</dd><dt>地图坐标</dt><dd>{{detail.longitude!=null&&detail.latitude!=null?detail.longitude+'，'+detail.latitude:'待补充'}}</dd><dt>维护人员</dt><dd>{{detail.managed_by_name||'历史记录待维护'}}</dd><template v-if="detail.data_sources?.length"><dt>采集时间</dt><dd>{{detail.collected_at?new Date(detail.collected_at).toLocaleString('zh-CN'):'见来源记录'}}</dd><dt>数据来源</dt><dd><p v-for="(source,index) in detail.data_sources" :key="index"><a :href="mediaSourceURL(source.url)" target="_blank" rel="noopener noreferrer">{{source.provider}} · 查看原始资料 ↗</a></p></dd></template><template v-if="detail.image_source"><dt>图片来源</dt><dd><a :href="mediaSourceURL(detail.image_source)" target="_blank" rel="noopener noreferrer">{{detail.image_kind==='video_cover'?'视频封面出处 ↗':'查看原始图片出处 ↗'}}</a><small v-if="detail.image_kind==='video_cover'"> · 视频封面</small></dd></template></dl><footer><button class="admin-secondary" @click="detailDialog?.close()">关闭</button><button v-if="!globalAdmin" class="admin-primary" @click="editDetail">编辑景点</button></footer></template></dialog>
  </Teleport>
</template>

<style scoped>
.entry-modes{display:flex;gap:8px;padding:5px;background:#f5f2fa;border-radius:9px;margin-bottom:20px}.entry-modes button{flex:1;padding:12px;border-radius:6px;color:#9788a5;background:transparent;font-size:13px}.entry-modes button.selected{background:white;color:#7562bb;box-shadow:0 2px 6px #62518112}
.tourism-scope{display:flex;align-items:center;gap:18px;background:linear-gradient(110deg,#eeecfe,#f5f5ff);border:1px solid #e5e2f7;border-radius:12px;padding:23px 25px;margin-bottom:20px}.scope-icon{display:grid;place-items:center;background:white;color:#7666db;width:54px;height:54px;border-radius:14px}.tourism-scope small{font-size:10px;letter-spacing:1.4px;color:#9085bb}.tourism-scope h2{font-size:21px;font-weight:600;color:#474161;margin:7px 0}.tourism-scope p{font-size:12px;color:#8a849e;line-height:1.8}.scope-chip{display:flex;align-items:center;gap:6px;margin-left:auto;padding:9px 13px;border-radius:25px;background:#ffffffa8;color:#807299;font-size:12px;white-space:nowrap}.attraction-metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;margin-bottom:22px}.attraction-metrics article{display:flex;flex-direction:column;padding:19px 22px;border:1px solid #ececf2;border-radius:11px;background:white}.attraction-metrics span{font-size:13px;color:#8b899c}.attraction-metrics strong{font-size:29px;color:#615875;margin:9px 0;font-weight:600}.attraction-metrics small{font-size:11px;line-height:1.7;color:#a1a0b0}.attraction-toolbar{padding:22px;display:flex;align-items:center;justify-content:space-between;gap:15px}.attraction-toolbar h2{font-size:17px;font-weight:600}.attraction-toolbar h2 span{font-size:12px;font-weight:400;color:#a29cad;margin-left:12px}.attraction-toolbar p{font-size:12px;color:#9994a8;margin-top:9px}.attraction-filters{display:flex;align-items:center;gap:14px;padding:0 22px 20px;flex-wrap:wrap}.attraction-search{display:flex;align-items:center;gap:9px;flex:1;min-width:220px;background:#f8f8fc;border:1px solid #e8e7ef;border-radius:7px;padding:0 12px;color:#a39cb5}.attraction-search input{border:0;background:none;padding:11px 0;font-size:12px;width:100%;outline-offset:2px}.attraction-search button{background:none;color:#aaa}.attraction-filters>label:not(.attraction-search){display:flex;align-items:center;gap:8px;font-size:12px;color:#9a93a8}.attraction-filters select{border:1px solid #e8e7ef;background:white;border-radius:7px;font-size:12px;padding:10px;color:#82788f}.attraction-table{min-width:1120px;table-layout:fixed}.attraction-table th:nth-child(1),.attraction-table td:nth-child(1){width:30%}.attraction-table th:nth-child(2),.attraction-table td:nth-child(2){width:20%}.attraction-table th:nth-child(3),.attraction-table td:nth-child(3){width:20%}.attraction-table th:nth-child(4),.attraction-table td:nth-child(4){width:19%}.attraction-table th:nth-child(5),.attraction-table td:nth-child(5){width:11%}.attraction-table td{white-space:normal;vertical-align:middle;overflow-wrap:anywhere}.attraction-cell{display:flex;align-items:center;gap:12px;width:100%;min-width:0;max-width:none}.attraction-cell>div{flex:1;min-width:0}.attraction-cell img,.cover-placeholder{width:58px;height:48px;object-fit:cover;border-radius:7px;flex-shrink:0}.cover-placeholder{display:grid;place-items:center;background:#f0eef8;color:#b0a5cc}.attraction-name{background:none;color:#5c536f;font-size:14px;text-align:left;line-height:1.6;font-weight:600}.attraction-cell small{display:-webkit-box;width:100%;min-width:0;white-space:normal;overflow-wrap:anywhere;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:11px;color:#aaa2b3;line-height:1.7;margin-top:4px}.address-cell{max-width:none;white-space:normal;line-height:1.8;overflow-wrap:anywhere}.address-cell span,.address-cell small,.address-cell b,.hours-cell span,.hours-cell small{display:block}.address-cell small{font-size:11px;color:#aaa2b3}.hours-cell{max-width:none;white-space:normal;line-height:1.8;overflow-wrap:anywhere}.ticket{font-size:12px;color:#8c79a9;margin-top:4px}.quality-note{display:block;white-space:normal;overflow-wrap:anywhere;font-size:10px;color:#aaa2b3;margin-top:7px;line-height:1.7}.attraction-actions{display:flex;align-items:center;white-space:nowrap}.attraction-empty{text-align:center;padding:55px 20px;color:#b4a9c9}.attraction-empty>svg{margin:auto}.attraction-empty h3{font-weight:500;font-size:17px;margin:15px 0 10px}.attraction-empty p{font-size:13px;margin-bottom:22px;line-height:1.8}.attraction-pagination{display:flex;align-items:center;justify-content:space-between;padding:18px 22px;border-top:1px solid #eeeaf4;font-size:12px;color:#a29bad}.attraction-pagination>div{display:flex;align-items:center;gap:16px}.attraction-pagination button{font-size:12px;padding:7px 11px}.attraction-dialog{margin:auto;border:1px solid #e6e1ee;border-radius:15px;padding:26px;width:min(700px,calc(100vw - 28px));max-height:90vh;overflow:auto;color:#62566f;box-shadow:0 25px 90px #30204335}.attraction-dialog::backdrop{background:#201b354f;backdrop-filter:blur(3px)}.attraction-dialog header{display:flex;align-items:center;justify-content:space-between;margin-bottom:18px}.attraction-dialog header small{font-size:12px;color:#a898b5}.attraction-dialog h2{font-size:23px;font-weight:500;margin-top:8px}.attraction-dialog header button{background:none;font-size:27px;color:#a89ab7}.editor-scope{display:flex;align-items:center;gap:8px;background:#f5f2fa;padding:13px;border-radius:8px;font-size:13px;margin-bottom:18px}.editor-scope span{margin-left:auto;font-size:11px;color:#a99ab7}.attraction-dialog fieldset{border:0;min-width:0}.attraction-dialog h3{font-weight:500;font-size:14px;border-top:1px solid #efeaf4;padding-top:18px;margin:18px 0}.attraction-dialog h3 small{font-size:11px;color:#b1a6bc;font-weight:400;margin-left:8px}.attraction-dialog label{display:block;font-size:13px;margin-bottom:18px;color:#8e7e9e}.attraction-dialog input:not([type=file]),.attraction-dialog textarea{display:block;width:100%;margin-top:9px;padding:11px 12px;border:1px solid #e7dfed;border-radius:7px;font:inherit;color:#746181;background:white;line-height:1.7}.attraction-dialog textarea{resize:vertical}.attraction-form-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}.attraction-dialog .input-hint{display:block;font-size:11px;color:#b1a6bc;margin-top:6px}.attraction-dialog .field-error{display:block;font-size:12px;color:#c15f77;margin-top:7px}.attraction-dialog input[aria-invalid=true]{border-color:#d98198}.cover-editor{display:flex;align-items:center;gap:18px;margin-bottom:18px}.cover-editor>img,.cover-empty{width:160px;height:100px;object-fit:cover;border-radius:9px}.cover-empty{display:flex;align-items:center;justify-content:center;flex-direction:column;gap:9px;background:#f4f0f8;color:#b0a0bf;font-size:11px;text-align:center}.cover-editor>div>small{display:block;font-size:11px;color:#b0a0bf;margin-top:12px}.attraction-dialog .upload-button{display:inline-flex;position:relative;align-items:center;background:#eeebfc;border:1px solid #e3dcf5;color:#8974b1;border-radius:7px;padding:9px 15px;cursor:pointer;margin:0;overflow:hidden}.upload-button input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.attraction-dialog footer{display:flex;gap:10px;align-items:center;justify-content:flex-end;border-top:1px solid #efeaf4;padding-top:20px;margin-top:20px}.attraction-dialog footer>span{font-size:11px;color:#b1a6bc;margin-right:auto}.attraction-dialog .admin-primary,.attraction-dialog .admin-secondary{font-size:13px}.detail-cover{width:100%;height:250px;object-fit:cover;border-radius:9px}.detail-description{white-space:pre-wrap;overflow-wrap:anywhere;font-size:14px;line-height:2;color:#9b8ba9;margin:23px 0}.attraction-detail dl{display:grid;grid-template-columns:90px 1fr;gap:17px;font-size:13px;line-height:1.8}.attraction-detail dt{color:#b1a2be}.attraction-detail dd{overflow-wrap:anywhere}.attraction-dialog .access-error{padding:13px;border-radius:8px;background:#fff3f4;color:#b6697a;font-size:13px;line-height:1.8;margin-bottom:14px}
@media(max-width:900px){.scope-chip{display:none}.attraction-filters{gap:10px}.attraction-metrics{gap:10px}.attraction-metrics article{padding:16px}.attraction-metrics small{font-size:10px}.attraction-search{flex-basis:100%}}@media(max-width:600px){.tourism-scope{padding:17px;gap:12px}.tourism-scope h2{font-size:18px}.scope-icon{display:none}.attraction-metrics{grid-template-columns:1fr 1fr 1fr;gap:7px}.attraction-metrics article{padding:14px 10px}.attraction-metrics small{display:none}.attraction-metrics strong{font-size:25px}.attraction-toolbar{padding:17px}.attraction-toolbar p{line-height:1.7}.attraction-toolbar h2 span{display:block;margin:7px 0}.attraction-filters{padding:0 17px 17px}.attraction-form-grid{grid-template-columns:1fr;gap:0}.attraction-dialog{padding:18px}.editor-scope span{display:none}.attraction-dialog footer>span{display:none}.attraction-pagination{padding:16px 12px;gap:10px}.attraction-pagination>div{gap:8px}.attraction-pagination>span{max-width:90px;line-height:1.7}.cover-editor{gap:10px}.cover-editor>img,.cover-empty{width:120px;height:90px}}
</style>

<style scoped>
.amap-location-box{padding:16px;border:1px solid #e6e1f2;border-radius:9px;background:#faf8fe;margin-bottom:22px}.location-heading{display:flex;align-items:center;justify-content:space-between;gap:10px}.location-heading>span{display:flex;align-items:center;gap:7px;font-size:13px;color:#88749e}.amap-location-box p{font-size:12px;color:#a796b5;line-height:1.8;margin:8px 0}.location-coordinates{display:flex;align-items:center;gap:20px;flex-wrap:wrap;padding-top:12px;border-top:1px solid #eae4f2;margin-top:12px;font-size:12px;color:#a594b3}.location-coordinates b{font-weight:500;color:#877299;margin-left:6px}.location-coordinates small{font-size:10px;margin-left:auto}.matched-address{display:block;font-size:11px;color:#9d8cab;margin-top:12px;line-height:1.8}.location-candidates{display:grid;gap:7px;margin-top:12px;max-height:210px;overflow:auto}.location-candidates button{text-align:left;background:white;border:1px solid #e9e2f0;border-radius:7px;padding:10px 12px;color:#8f7da1}.location-candidates button.selected{background:#eee9fc;border-color:#a696d5}.location-candidates b{font-size:12px;font-weight:500}.location-candidates span{display:block;font-size:11px;margin-top:6px;line-height:1.8;color:#aa9bb8}
</style>
