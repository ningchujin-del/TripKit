import http from './http'

export interface AdminAction {name:string;label:string;description:string;writes:boolean}
export interface AdminStep {
  id:number;name:string;label:string;status:string;summary:string;items?:Record<string,unknown>[]
  collection_id?:number;changed?:string;collection?:CollectionStatus
}
export interface AdminAgentRun {
  id:string;conversation_id:string;instruction:string;status:string;phase:string;steps:AdminStep[]
  response:{reply?:string;results?:AdminStep[];changed?:string[];needs_clarification?:boolean};error:string
}
export interface AdminConversation {id:string;title:string;updated_at:string}
export interface CollectionStatus {
  id:number;status:string;import_status:string;error:string;working:boolean
  report:{message?:string;created?:{id:number;name:string;source_urls?:string[]}[];skipped_existing?:{id:number;name:string}[]}
  text_ready:number;text_total:number;image_ready:number;image_total:number
}
export async function adminCapabilities(signal?:AbortSignal){return (await http.get<{actions:AdminAction[]}>('/api/admin/assistant/capabilities',{signal})).data}
export async function adminConversations(signal?:AbortSignal){return (await http.get<AdminConversation[]>('/api/admin/assistant/conversations',{signal})).data}
export async function adminConversation(id:string,signal?:AbortSignal){return (await http.get<{id:string;runs:AdminAgentRun[]}>(`/api/admin/assistant/conversations/${id}`,{signal})).data}
export async function sendAdminCommand(data:{request_id:string;conversation_id?:string;instruction:string;context:Record<string,string>}){return (await http.post<AdminAgentRun>('/api/admin/assistant/commands',data,{timeout:15000})).data}
export async function adminCommandStatus(id:string,signal?:AbortSignal){return (await http.get<AdminAgentRun>(`/api/admin/assistant/commands/${id}`,{signal})).data}
export async function adminCollectionStatus(id:number,signal?:AbortSignal){return (await http.get<CollectionStatus>(`/api/admin/attractions/collection/${id}`,{signal})).data}
