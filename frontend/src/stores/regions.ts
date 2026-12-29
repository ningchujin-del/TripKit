import { ref } from 'vue'
import http from '@/api/http'
export interface CityOption { id:number; province:string; city:string; plate_prefix:string; identity_ready:boolean }
export interface ProvinceOption { province:string; cities:CityOption[] }
export const regionTree=ref<ProvinceOption[]>([])
let pending:Promise<void>|null=null
export async function loadRegions(force=false){
  if(regionTree.value.length&&!force)return
  if(pending)return pending
  pending=(async()=>{try{regionTree.value=(await http.get('/api/public/regions')).data}finally{pending=null}})()
  return pending
}
export function cityProvince(city:string){return regionTree.value.find(p=>p.cities.some(c=>c.city===city))?.province||''}
