import { reactive } from 'vue'
import http from '@/api/http'
import { validationSummary } from '@/utils/formValidation'
export interface RoleOption { id:number; name:string; code:string; key?:string }
export interface SessionUser { id:number; public_id:string|null; home_province:string; home_city:string; avatar:string; signature:string; username:string; email:string; status:string; roles:RoleOption[]; permissions:string[]; region:string|null; created_at:string }
export const auth = reactive<{user:SessionUser|null; ready:boolean}>({user:null,ready:false})
export const can = (permission:string) => !!auth.user?.permissions.includes(permission)
export const adminSections = [
  {id:'overview',label:'运营概览',en:'Overview',icon:'trend',permission:'stats.read'},
  {id:'users',label:'用户与权限',en:'Users & Permissions',icon:'users',permission:'user.manage'},
  {id:'regional-admins',label:'地区管理员',en:'Regional Administrators',icon:'pin',permission:'region.manage'},
  {id:'cities',label:'城市管理',en:'City Management',icon:'pin',permission:'region.manage'},
  {id:'roles',label:'用户与权限',en:'Users & Permissions',icon:'shield',permission:'role.manage'},
  {id:'destinations',label:'城市管理',en:'City Management',icon:'pin',permission:'destination.manage'},
  {id:'attractions',label:'景点管理',en:'Attractions',icon:'pin',permission:'attraction.manage'},
  {id:'local-contents',label:'本地推荐与公告',en:'Local Content',icon:'message',permission:'local_content.manage'},
  {id:'attraction-stats',label:'景点热度统计',en:'Attraction Insights',icon:'trend',permission:'stats.read'},
  {id:'reviews',label:'攻略审核',en:'Content Reviews',icon:'check',permission:'review.manage'},
  {id:'deletion-requests',label:'删除审批',en:'Deletion Requests',icon:'trash',permission:'deletion.request'},
  {id:'runs',label:'智能体运行记录',en:'Agent Activity',icon:'spark',permission:'agent.read'},
  {id:'audit',label:'操作日志',en:'Audit Log',icon:'clock',permission:'audit.read'},
  {id:'config',label:'系统配置',en:'Settings',icon:'settings',permission:'config.manage'},
]
export const adminGroup = (section:string) => section==='attractions'&&can('scope.all')?'cities':({roles:'users',destinations:'cities'} as Record<string,string>)[section]||section
export const adminMenu = () => adminSections.filter(s=>can(s.permission))
  .filter(s=>s.id!=='roles'||!can('user.manage'))
  .filter(s=>s.id!=='destinations')
  .filter(s=>s.id!=='attractions'||!can('scope.all'))
export const adminHome = () => can('user.manage') ? '/admin/users' : can('role.manage')?'/admin/roles':'/admin/'+(adminMenu()[0]?.id || 'overview')
export const hasAdmin = () => adminSections.some(s=>can(s.permission))
let pending:Promise<void>|null=null
export async function refreshAuth() {
  if(!sessionStorage.getItem('tripkit.token')) {auth.user=null;auth.ready=true;return}
  if(pending) return pending
  pending=(async()=>{
    try {auth.user=(await http.get('/api/auth/me')).data;auth.ready=true}
    catch(e:any) {if(e.response?.status===401) {auth.user=null;sessionStorage.removeItem('tripkit.token');auth.ready=true} else throw e}
    finally {pending=null}
  })()
  return pending
}
export async function login(username:string,password:string) {
  const {data}=await http.post('/api/auth/login',{username,password})
  sessionStorage.setItem('tripkit.token',data.access_token)
  auth.user=data.user;auth.ready=true
}
export async function logout() {
  await http.post('/api/auth/logout')
  sessionStorage.removeItem('tripkit.token');auth.user=null;auth.ready=true
}
export function apiError(e:any, validationValues?:Record<string,unknown>):string {
  if(e.response?.status===401 && /\/api\/auth\/login(?:[?#]|$)/.test(e.config?.url||'')) return '用户名或密码错误，或账号已停用，请检查后重试'
  if(e.response?.status===401) {sessionStorage.removeItem('tripkit.token');auth.user=null;return '登录已失效，请重新登录'}
  const detail=e.response?.data?.detail
  return typeof detail==='string'?detail:Array.isArray(detail)?validationSummary(e,validationValues):'无法连接后端服务，请检查服务是否启动'
}
