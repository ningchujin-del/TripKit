import { computed,ref,watch,nextTick,onBeforeUnmount,onMounted } from 'vue'
import { useRoute,useRouter } from 'vue-router'
import http from '@/api/http'
import { auth,can,adminSections,adminMenu,adminGroup,apiError,logout,refreshAuth } from '@/stores/access'
import { loadRegions,cityProvince,regionTree } from '@/stores/regions'
import {useAttractionStatsLive} from './useAttractionStatsLive'
export function useAdmin(){
  const route=useRoute(),router=useRouter()
  const section=String(route.params.section),baseInfo=adminSections.find(s=>s.id===section)!
  const info=section==='attractions'&&can('scope.all')?{...baseInfo,label:'景点概览',en:'Attraction Overview'}:baseInfo
  const rows=ref<any[]>([]),roles=ref<any[]>([]),catalog=ref<any[]>([])
  const overview=ref<any>({}),config=ref({site_name:'TripKit',generation_enabled:true,max_days:14,review_required:true,agent_model:'',agent_max_revisions:6,agent_itinerary_max_replans:5,agent_timeout_seconds:600,agent_node_timeout_seconds:90,weather_enabled:true}),integrations=ref<any>({})
  const cityOptions=ref<{city:string;province:string}[]>([])
  const query=ref(''),status=ref('all'),loading=ref(true),busy=ref(false),error=ref(''),notice=ref('')
  const filterProvince=ref(''),filterCity=ref(typeof route.query.city==='string'?route.query.city:''),filterRole=ref(''),filterPermission=ref(''),regionMode=ref('home')
  const scopeProvince=ref('')
  const modal=ref(''),selected=ref<any>(null),form=ref<any>({}),reviewNote=ref('')
  const accountRoles=computed(()=>roles.value.filter(r=>r.code!=='guest'))
  const accountRole=computed({get:()=>form.value.role_ids?.[0]||'',set:value=>{form.value.role_ids=value?[Number(value)]:[]}})
  const selectedRoles=computed(()=>accountRoles.value.filter(r=>form.value.role_ids?.includes(r.id)))
  const isRegionalAccount=computed(()=>selectedRoles.value.some(r=>r.code==='tourism_admin'))
  const needsAccountScope=computed(()=>!selectedRoles.value.some(r=>r.permissions.includes('scope.all'))&&selectedRoles.value.some(r=>r.permissions.some((p:string)=>['destination.manage','attraction.manage','review.manage','stats.read','agent.read','local_content.manage'].includes(p))))
  let previousFocus:HTMLElement|null=null
  watch(modal,async value=>{
    if(value){previousFocus=document.activeElement as HTMLElement;await nextTick();document.querySelector<HTMLElement>('.admin-modal')?.focus();document.body.style.overflow='hidden'}
    else{document.body.style.overflow='';previousFocus?.focus()}
  })
  onBeforeUnmount(()=>{document.body.style.overflow=''})
  function trapFocus(event:KeyboardEvent){
    const items=Array.from(document.querySelectorAll<HTMLElement>('.admin-modal button:not(:disabled),.admin-modal input:not(:disabled),.admin-modal textarea:not(:disabled),.admin-modal select:not(:disabled),.admin-modal a[href]')).filter(el=>el.offsetParent!==null)
    if(!items.length)return
    const first=items[0],last=items[items.length-1]
    if(event.shiftKey&&(document.activeElement===first||document.activeElement===document.querySelector('.admin-modal'))){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
  }
  const menu=computed(adminMenu)
  const navigationGroup=adminGroup(section)
  const sectionTabs=computed(()=>navigationGroup==='users'?[
    {id:'users',label:'用户账号',permission:'user.manage'},
    {id:'roles',label:'角色与权限',permission:'role.manage'},
  ].filter(tab=>can(tab.permission)):navigationGroup==='cities'?[
    {id:'cities',label:'城市目录',permission:'region.manage'},
    can('scope.all')?{id:'attractions',label:'景点概览',permission:'attraction.manage'}:{id:'destinations',label:'本市目的地',permission:'destination.manage'},
  ].filter(tab=>can(tab.permission)):[])
  function openCityDestinations(city:string){router.push({path:can('scope.all')?'/admin/attractions':'/admin/destinations',query:{city}})}
  const filtered=computed(()=>rows.value.filter(r=>{
    const city=section==='users'?(regionMode.value==='scope'?r.region:r.home_city):r.city||r.region||''
    const province=section==='users'&&regionMode.value==='home'?r.home_province:cityProvince(city)
    return (status.value==='all'||r.status===status.value)&&
      (!filterCity.value||city===filterCity.value)&&(!filterProvince.value||province===filterProvince.value)&&
      (!filterRole.value||r.roles?.some((role:any)=>role.code===filterRole.value))&&
      (!filterPermission.value||r.permissions?.includes(filterPermission.value))&&
      JSON.stringify({...r,avatar:undefined,cover_image:undefined}).toLowerCase().includes(query.value.toLowerCase())
  }).sort((a,b)=>section==='attraction-stats'
    ? (b.favorites+b.recent_visitors)-(a.favorites+a.recent_visitors)||a.id-b.id
    : String(a.province||cityProvince(a.city||a.region)).localeCompare(String(b.province||cityProvince(b.city||b.region)),'zh-CN')||String(a.city||a.region||'').localeCompare(String(b.city||b.region||''),'zh-CN')))
  const permissionOptions=computed(()=>[...new Set(roles.value.flatMap((r:any)=>r.permissions||[]))].sort())
  const groups=computed(()=>[...new Set(catalog.value.map(p=>p.resource))].map(resource=>({resource,items:catalog.value.filter(p=>p.resource===resource)})))
  let fetching=false,statsRevision=0
  const statsLive=section==='attraction-stats'?useAttractionStatsLive({
    onSnapshot:snapshot=>{statsRevision++;rows.value=snapshot.items;loading.value=false;error.value=''},
    onFallback:()=>{void loadData(true)},
    onRevoked:message=>{statsRevision++;rows.value=[];loading.value=false;error.value=message},
  }):{state:ref(''),updatedAt:ref('')}
  const statsConnection=statsLive.state,statsUpdatedAt=statsLive.updatedAt
  function fetchData(){return loadData()}
  async function loadData(background=false){
    if(section==='attraction-stats'&&fetching)return
    fetching=true
    const revision=statsRevision
    if(!background)loading.value=true
    error.value=''
    try{
      await loadRegions()
      const endpoint='/api/admin/'+section
      const {data}=await http.get(endpoint)
      if(section==='overview')overview.value=data
      else if(section==='config'){config.value=data;integrations.value=(await http.get('/api/admin/integrations')).data}
      else if(section!=='attraction-stats'||revision===statsRevision)rows.value=data
      if(section==='roles'){
        catalog.value=(await http.get('/api/admin/permissions')).data
        if(can('stats.read')) overview.value=(await http.get('/api/admin/overview')).data
      }
      if(section==='users'){
        roles.value=(await http.get('/api/admin/role-options')).data
        if(can('role.manage'))catalog.value=(await http.get('/api/admin/permissions')).data
        cityOptions.value=regionTree.value.flatMap(p=>p.cities)
      }
    }catch(e){if(section!=='attraction-stats'||revision===statsRevision)error.value=apiError(e)}finally{loading.value=false;fetching=false}
  }
  async function act(action:()=>Promise<unknown>,success:string){
    busy.value=true;error.value='';notice.value=''
    try{await action();modal.value='';notice.value=success;await refreshAuth();await fetchData()}
    catch(e){error.value=apiError(e)}finally{busy.value=false}
  }
  function open(kind:string,item?:any){
    error.value='';selected.value=item||null
    if(kind==='role')form.value=item?{name:item.name,code:item.code,description:item.description,permissions:[...item.permissions]}:{name:'',code:'',description:'',permissions:[]}
    if(kind==='user')form.value=item?{status:item.status,role_ids:item.roles.map((r:any)=>r.id),region:item.region||''}:{username:'',email:'',password:'',status:'active',role_ids:roles.value.filter(r=>r.code==='user').map(r=>r.id),region:''}
    if(kind==='user'){scopeProvince.value=cityProvince(form.value.region);if(!item){form.value.province='';form.value.city=''}}
    if(kind==='destination')form.value=item?{name:item.name,country:item.country,province:cityProvince(item.city)||item.province,city:item.city,description:item.description}:{name:'',country:'中国',province:cityProvince(auth.user?.region||''),city:auth.user?.region||'',description:''}
    reviewNote.value='';modal.value=kind
  }
  function saveRole(){act(()=>selected.value?http.put('/api/admin/roles/'+selected.value.id,form.value):http.post('/api/admin/roles',form.value),'角色权限已保存')}
  function saveUser(){const data={...form.value};if(!selected.value){delete data.status;data.province=cityProvince(data.city);if(needsAccountScope.value)data.region=data.city}if(!needsAccountScope.value)data.region='';act(()=>selected.value?http.put('/api/admin/users/'+selected.value.id,data):http.post('/api/admin/users',data),'用户已保存')}
  function saveDestination(){act(()=>selected.value?http.put('/api/admin/destinations/'+selected.value.id,form.value):http.post('/api/admin/destinations',form.value),'目的地内容已保存')}
  function review(decision:string){act(()=>http.post('/api/admin/reviews/'+selected.value.id,{decision,note:reviewNote.value.trim()}),'审核结果已保存')}
  function removeRole(){act(()=>http.delete('/api/admin/roles/'+selected.value.id),'角色已删除')}
  function saveConfig(){act(()=>http.put('/api/admin/config',config.value),'系统配置已保存')}
  function template(){open('role');form.value={name:'内容审核员',code:'content_reviewer',description:'按授权地区审核攻略，查看运营统计',permissions:['public.read','review.manage','stats.read']}}
  function exportRoles(){const data=filtered.value.map(({name,code,description,permissions})=>({name,code,description,permissions}));const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='tripkit-roles.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
  async function signOut(){busy.value=true;try{await logout();router.push('/login')}catch(e){error.value=apiError(e)}finally{busy.value=false}}
  const date=(value:string)=>value?new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'—'
  const label=(value:string)=>({active:'启用中',disabled:'已停用',draft:'草稿',pending:'待审核',published:'已发布',rejected:'已退回',succeeded:'成功',failed:'失败',running:'运行中',cancelled:'已取消'}[value]||value)
  const agentUpdated=()=>{void fetchData()}
  onMounted(()=>{
    window.addEventListener('admin-data-changed',agentUpdated)
  })
  onBeforeUnmount(()=>{
    window.removeEventListener('admin-data-changed',agentUpdated)
  })
  void fetchData()
  return {statsConnection,statsUpdatedAt,accountRoles,accountRole,isRegionalAccount,needsAccountScope,sectionTabs,navigationGroup,adminGroup,openCityDestinations,filterProvince,filterCity,filterRole,filterPermission,regionMode,scopeProvince,permissionOptions,cityOptions,auth,can,section,info,menu,rows,roles,catalog,overview,config,integrations,query,status,filtered,loading,busy,error,notice,modal,selected,form,reviewNote,groups,fetchData,open,saveRole,saveUser,saveDestination,review,removeRole,saveConfig,template,exportRoles,signOut,date,label,trapFocus}
}
