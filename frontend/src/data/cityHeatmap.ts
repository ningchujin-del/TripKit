import {canonicalProvince,projection,type HeatCity,type RegionFeature} from './regionHeatmap'
export interface CityFeature extends RegionFeature {properties:{name:string;province:string;adcode:number;provinceCode:number;center?:[number,number]}}
export interface MapCamera {zoom:number;x:number;y:number}
export interface MapRect {left:number;top:number;width:number;height:number}
export const MAP_WIDTH=760,MAP_HEIGHT=460
export const INITIAL_CAMERA:MapCamera={zoom:1,x:0,y:0}

export function cityName(name:string){return name.trim().replace(/(?:市|地区|自治州|盟)$/,'')}
export function cityLabel(name:string){
  return name.replace(/(?:土家族|苗族|羌族|藏族|彝族|哈尼族|布依族|侗族|白族|傣族|景颇族|傈僳族|朝鲜族|回族|蒙古族|哈萨克|蒙古|柯尔克孜|壮族|黎族)+自治州$/,'').replace(/(?:市|地区|盟)$/,'')
}

/** Match official names and prefecture aliases inside their province.
 * Never put one city's score on every polygon in the same province. */
export function attachCityHeat(features:CityFeature[],cities:HeatCity[]){
  const values=new Map<CityFeature,HeatCity[]>()
  const unmatched:HeatCity[]=[]
  for(const city of cities){
    const province=canonicalProvince(city.province),name=cityName(city.name)
    const available=features.filter(f=>canonicalProvince(f.properties.province)===province)
    const match=available.find(f=>cityName(f.properties.name)===name||cityLabel(f.properties.name)===name||
      f.properties.name.endsWith('自治州')&&cityLabel(f.properties.name)===name.replace(/州$/,''))
    if(!match){unmatched.push(city);continue}
    const group=values.get(match)||[];group.push(city);values.set(match,group)
  }
  const rows=features.map(feature=>{const matches=values.get(feature)||[];return {
    feature,name:feature.properties.name,province:feature.properties.province,
    requestName:matches[0]?.name||cityLabel(feature.properties.name),
    count:Number(matches.reduce((sum,c)=>sum+c.count,0).toFixed(3)),
    spotCount:matches.reduce((sum,c)=>sum+c.spotCount,0),
  }})
  return {rows,unmatched,max:Math.max(0,...rows.map(r=>r.count))}
}

/** Convert pointer coordinates through SVG's xMidYMid/meet letterboxing. */
export function mapPosition(clientX:number,clientY:number,rect:MapRect):[number,number]{
  const scale=Math.max(.0001,Math.min(rect.width/MAP_WIDTH,rect.height/MAP_HEIGHT))
  return [(clientX-rect.left-(rect.width-MAP_WIDTH*scale)/2)/scale,
    (clientY-rect.top-(rect.height-MAP_HEIGHT*scale)/2)/scale]
}
export function zoomCamera(camera:MapCamera,zoom:number,anchor:[number,number]=[MAP_WIDTH/2,MAP_HEIGHT/2]):MapCamera{
  const next=Math.max(1,Math.min(32,zoom)),ratio=next/camera.zoom
  return {zoom:next,x:anchor[0]-(anchor[0]-camera.x)*ratio,y:anchor[1]-(anchor[1]-camera.y)*ratio}
}
export function fitCamera(bounds:[number,number,number,number],padding=35):MapCamera{
  const [west,south,east,north]=bounds
  const zoom=Math.max(1,Math.min(24,(MAP_WIDTH-padding*2)/Math.max(east-west,.1),(MAP_HEIGHT-padding*2)/Math.max(north-south,.1)))
  return {zoom,x:MAP_WIDTH/2-(west+east)/2*zoom,y:MAP_HEIGHT/2-(south+north)/2*zoom}
}
export function projectedBounds(features:RegionFeature[]):[number,number,number,number]{
  const project=projection(),xs:number[]=[],ys:number[]=[]
  function walk(value:any){if(typeof value?.[0]==='number'){const [x,y]=project(value[0],value[1]);xs.push(x);ys.push(y)}else if(Array.isArray(value))value.forEach(walk)}
  features.forEach(f=>walk(f.geometry.coordinates))
  if(!xs.length)return [0,0,MAP_WIDTH,MAP_HEIGHT]
  return [Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)]
}
