import http from './http'
export interface Contribution {
 id:number;kind:'food'|'photo';user_id:number;author:string;guide_id?:number;attraction_id?:number;attraction_name:string;city:string;title:string
 content:FoodInput&{caption?:string};taken_on?:string;status:string;review_note:string;created_at:string;updated_at:string
 image_url:string;source_url:string;index_status:string;can_edit:boolean;can_review:boolean
}
export interface FoodInput {day:number|null;meal_type:string;restaurant_name:string;dishes:string[];average_cost:number|null;address:string;notes:string;visited_on:string|null}
export const listFood=async(id:number,signal?:AbortSignal)=>(await http.get<Contribution[]>(`/api/community/guides/${id}/food`,{signal})).data
export const saveFood=async(id:number,data:FoodInput,contribution?:number)=>(await (contribution?http.put(`/api/community/contributions/${contribution}/food`,data):http.post(`/api/community/guides/${id}/food`,data))).data
export const listPhotos=async(id:number)=>(await http.get<Contribution[]>(`/api/community/attractions/${id}/photos`)).data
export const uploadPhoto=async(id:number,data:FormData)=>(await http.post<Contribution>(`/api/community/attractions/${id}/photos`,data,{timeout:30000})).data
export const removeContribution=async(id:number)=>http.delete(`/api/community/contributions/${id}`)
export const contributionStatus=(status:string)=>({pending:'待审核',approved:'已公开',rejected:'未通过',replaced:'已更新',deleted:'已删除'}[status]||status)
