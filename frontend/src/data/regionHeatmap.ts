export interface HeatRegion {name:string;count:number;spotCount:number;cityCount:number;filteredOut?:boolean}
export interface HeatCity {name:string;province:string;count:number;spotCount:number;lng:number|null;lat:number|null}
export interface RegionHeatData {regions:HeatRegion[];cities:HeatCity[];max:number;cityMax:number;total:number;totalSpots:number;activeRegions:number;unassignedSpots:number;updateTime:string;dimension:'province'|'city';scope?:string|null;detailScope?:string|null}
export interface RegionSelection {kind:'province'|'city';name:string;province:string;count:number;spotCount:number;cityCount:number}
export interface RegionFeature {properties:{name:string};geometry:{type:string;coordinates:any[]}}

// Approximate label anchors only. Heat always comes from persisted observations.
export const regionLabels:Record<string,[number,number]>={
  '北京市':[116.4,40.8],'天津市':[119,39.2],'河北省':[115,38],'山西省':[112,37.5],
  '内蒙古自治区':[112,44.5],'辽宁省':[123,41.2],'吉林省':[126,43.5],'黑龙江省':[128,47.4],
  '上海市':[123,31.3],'江苏省':[119.1,33.2],'浙江省':[120,28.8],'安徽省':[116.9,31.8],
  '福建省':[118,26.2],'江西省':[115.5,27.8],'山东省':[118.5,36.4],'河南省':[113.6,33.8],
  '湖北省':[112.7,31.1],'湖南省':[111.7,27.5],'广东省':[113.5,23.6],'广西壮族自治区':[108.3,23.5],
  '海南省':[109.5,19.2],'重庆市':[107.5,29.8],'四川省':[103.5,30.5],'贵州省':[106.6,26.8],
  '云南省':[101.4,24.6],'西藏自治区':[88.5,31.3],'陕西省':[108.5,35.4],'甘肃省':[103.3,37.2],
  '青海省':[96,35.5],'宁夏回族自治区':[106.2,38],'新疆维吾尔自治区':[85.4,41.7],
  '台湾省':[121.1,23.7],'香港特别行政区':[115.6,21.9],'澳门特别行政区':[111.8,21.5],
}
export function canonicalProvince(value:string){
  return Object.keys(regionLabels).find(name=>name===value||name.replace(/(?:壮族自治区|回族自治区|维吾尔自治区|特别行政区|自治区|省|市)$/,'')===value)||value
}
export const DEFAULT_HEAT_DAYS=14
export const NO_HEAT_COLOR='#eff3ed'
// Absolute weighted scores, shared by both maps. Never normalize against the
// current maximum: even a single search would otherwise become the hottest red.
export const HEAT_COLOR_STOPS=[
  {value:0,color:'#edf5df'},
  {value:100,color:'#d3e7b9'},
  {value:300,color:'#aacb86'},
  {value:1000,color:'#80a85e'},
  {value:3000,color:'#d0b263'},
  {value:10000,color:'#bd5148'},
] as const
export const HEAT_SCALE_DESCRIPTION='固定加权热度刻度：0 为暂无热度；少量记录为浅绿，100 / 300 / 1,000 / 3,000 分逐渐加深，10,000 分及以上为深红。同一分值在首页、后台和各个筛选范围内颜色一致。'
// Each segment represents one labeled interval, matching heatColor's linear
// interpolation within that interval; legend colors come from the same source.
export const HEAT_LEGEND_GRADIENT=`linear-gradient(90deg,${HEAT_COLOR_STOPS.map(s=>s.color).join(',')})`
export function heatColor(value:number){
  if(!Number.isFinite(value)||value<=0)return NO_HEAT_COLOR
  const last=HEAT_COLOR_STOPS[HEAT_COLOR_STOPS.length-1]
  if(value>=last.value)return last.color
  const index=HEAT_COLOR_STOPS.findIndex((s,i)=>i>0&&value<s.value)-1
  const from=HEAT_COLOR_STOPS[index],to=HEAT_COLOR_STOPS[index+1]
  const t=(value-from.value)/(to.value-from.value)
  const rgb=(hex:string)=>[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16))
  const a=rgb(from.color),b=rgb(to.color)
  return '#'+a.map((v,i)=>Math.round(v+(b[i]-v)*t).toString(16).padStart(2,'0')).join('')
}
export function projection(bounds=[73,136,17.5,54],width=760,height=460,padding=16){
  const merc=(lat:number)=>Math.log(Math.tan(Math.PI/4+lat*Math.PI/360))
  const [west,east,south,north]=bounds,top=merc(north),bottom=merc(south)
  const scale=Math.min((width-padding*2)/((east-west)*Math.PI/180),(height-padding*2)/(top-bottom))
  const ox=(width-(east-west)*Math.PI/180*scale)/2,oy=(height-(top-bottom)*scale)/2
  return (lng:number,lat:number)=>[ox+(lng-west)*Math.PI/180*scale,oy+(top-merc(Math.max(-85,Math.min(85,lat))))*scale]
}
export function regionPath(feature:RegionFeature,project:(lng:number,lat:number)=>number[]){
  const polygons=feature.geometry.type==='Polygon'?[feature.geometry.coordinates]:feature.geometry.type==='MultiPolygon'?feature.geometry.coordinates:[]
  return polygons.map(polygon=>polygon.map((ring:number[][])=>ring.map((p,i)=>{const [x,y]=project(p[0],p[1]);return `${i?'L':'M'}${x.toFixed(2)},${y.toFixed(2)}`}).join(' ')+'Z').join(' ')).join(' ')
}
