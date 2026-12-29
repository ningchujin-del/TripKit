import http from './http'

export interface AMapPoint { id:string; name:string; requested_name:string; address:string; poi_id:string; city:string; location:[number,number]; source:'amap_mcp'|'database' }
export interface AMapRoute { from:string; to:string; paths:[number,number][][]; minutes:number|null; distance_m:number|null; summary:string; mode:string; source:'amap_mcp' }
export interface AMapData { snapshot_id?:string;mode?:string;destination?:string;status:string; notice:string; points:AMapPoint[]; routes:AMapRoute[]; unresolved:string[]; fetched_at:string }
export interface BaseMap { provider:'amap'|'osm'; center:[number,number]; zoom:number }
export interface MapConfig { enabled:boolean; static_enabled:boolean; js_key:string; service_host:string; map_style:string; mcp_status:string; mcp_notice:string; notice:string; base_map:BaseMap }

export interface MapInstance {
  add(overlays:unknown[]):void
  remove(overlays:unknown[]):void
  destroy():void
  setFitView(overlays?:unknown[], immediately?:boolean, padding?:number[], maxZoom?:number):void
  setZoom(zoom:number):void
  getZoom():number
  panTo(position:number[]):void
  resize():void
  getBounds():{getSouthWest():{getLng():number;getLat():number};getNorthEast():{getLng():number;getLat():number}}
  setBounds(bounds:unknown,immediately?:boolean,padding?:number[]):void
  on(event:string,handler:(event?:any)=>void):void
  off(event:string,handler:(event?:any)=>void):void
}
export interface MarkerInstance { on(event:string,handler:()=>void):void;off(event:string,handler:()=>void):void;setMap(map:MapInstance|null):void;setPosition(position:number[]):void; setContent(content:HTMLElement):void; setzIndex(index:number):void }
export interface MassInstance {setMap(map:MapInstance|null):void;setData(data:unknown[]):void;on(event:string,handler:(event:any)=>void):void;off(event:string,handler:(event:any)=>void):void}
export interface LabelInstance {setText(options:Record<string,unknown>):void;setPosition(position:number[]):void}
export interface LabelsInstance {add(labels:LabelInstance[]):void;remove(labels:LabelInstance[]):void;setMap(map:MapInstance|null):void}
export interface AMapSDK {
  Map:new(container:HTMLElement,options:Record<string,unknown>)=>MapInstance
  Marker:new(options:Record<string,unknown>)=>MarkerInstance
  Polyline:new(options:Record<string,unknown>)=>unknown
  Pixel:new(x:number,y:number)=>unknown
  Size:new(width:number,height:number)=>unknown
  Bounds:new(southWest:number[],northEast:number[])=>unknown
  MassMarks:new(data:unknown[],options:Record<string,unknown>)=>MassInstance
  LabelsLayer?:new(options:Record<string,unknown>)=>LabelsInstance
  LabelMarker?:new(options:Record<string,unknown>)=>LabelInstance
}
type AMapWindow = Window & { AMap?:AMapSDK; _AMapSecurityConfig?:{serviceHost:string}; __tripkitAMapReady?:()=>void }
let loading:Promise<AMapSDK>|undefined

export function loadAMap(config:MapConfig):Promise<AMapSDK> {
  const w=window as AMapWindow
  if(w.AMap) return Promise.resolve(w.AMap)
  if(loading) return loading
  loading=new Promise((resolve,reject)=>{
    // The browser gets the JS Key only. Security signing stays in the backend proxy.
    w._AMapSecurityConfig={serviceHost:location.origin+config.service_host}
    const script=document.createElement('script')
    const timer=setTimeout(()=>fail(),20000)
    const cleanup=()=>{clearTimeout(timer);delete w.__tripkitAMapReady}
    const fail=()=>{cleanup();script.remove();loading=undefined;reject(new Error('高德地图加载失败，请检查 Web端 Key、域名白名单和网络'))}
    w.__tripkitAMapReady=()=>{if(w.AMap){cleanup();resolve(w.AMap)}else fail()}
    script.onerror=fail
    script.src='https://webapi.amap.com/maps?'+new URLSearchParams({v:'2.0',key:config.js_key,callback:'__tripkitAMapReady'})
    document.head.appendChild(script)
  })
  return loading
}

export async function getMapConfig(destination='') { return (await http.get<MapConfig>('/api/maps/amap/config',{params:{destination}})).data }
export async function getStaticMap(params:{lng:number;lat:number;zoom:number;width:number;height:number},signal:AbortSignal) {
  return (await http.get<Blob>('/api/maps/amap/static',{params,signal,responseType:'blob',timeout:20000})).data
}
export async function getMapTile(tile:{z:number;x:number;y:number},signal:AbortSignal) {
  // Version the bitmap format so older 30-day cached images are not reused.
  return (await http.get<Blob>(`/api/maps/amap/tiles/${tile.z}/${tile.x}/${tile.y}?v=2`,{signal,responseType:'blob',timeout:20000})).data
}
export async function getItineraryMap(destination:string,stops:{id:string;name:string;address:string;attraction_id?:number|string}[],mode:string,signal:AbortSignal) {
  return (await http.post<AMapData>('/api/maps/amap/itinerary',{destination,stops,mode},{signal,timeout:65000})).data
}
