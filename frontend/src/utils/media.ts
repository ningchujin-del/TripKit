import http from '@/api/http'
const contributionPath=/^\/api\/community\/contributions\/[1-9]\d*(?:\/image)?$/
const attributionPath=/^\/api\/(?:admin\/attractions|admin\/knowledge\/[1-9]\d*\/images\/[1-9]\d*)$/
export function mediaURL(value:string){
 if(contributionPath.test(value))return new URL(value,http.defaults.baseURL||window.location.origin).href
 return value
}
export function mediaSourceURL(value?:string){
 if(contributionPath.test(value||''))return mediaURL(value!)
 if(attributionPath.test(value||''))return new URL(value!,http.defaults.baseURL||window.location.origin).href
 try{const u=new URL(value||'');return u.protocol==='https:'&&!u.username&&!u.password?u.href:''}catch{return ''}
}
