import type { AMapSDK, AMapPoint, AMapRoute, MapInstance, MarkerInstance, MassInstance, LabelsInstance, LabelInstance } from '@/api/amap'
import { PointIndex, pointDiff, visiblePoints, itineraryLines, type VisiblePoint, type ViewBounds } from './mapViewport'

const iconURLs=['#4388ff','#35a47c','#205ccd'].map(color=>'data:image/svg+xml;charset=UTF-8,'+encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28"><circle cx="14" cy="14" r="11" fill="${color}" stroke="white" stroke-width="3"/></svg>`))
let iconsReady:Promise<void>|undefined
export function preloadMassIcons() {
  // Decode icons once before attaching MassMarks, preventing first-frame flicker.
  return iconsReady??=(Promise.all(iconURLs.map(async url=>{const img=new Image();img.src=url;await img.decode()})).then(()=>{}).catch(e=>{iconsReady=undefined;throw e}))
}

/** All SDK instances stay in this ordinary class, outside Vue reactivity. */
export class AMapPointLayer {
  private mass:MassInstance
  private labels:LabelsInstance|undefined
  private labelRows=new Map<string,LabelInstance>()
  private current=new Map<string,VisiblePoint>()
  private points:AMapPoint[]=[]
  private index=new PointIndex([])
  private ids:string[]=[]
  private selected=''
  private highlighted:MarkerInstance|undefined
  private lines=new Map<string,{signature:string;overlay:unknown}>()
  private timer:ReturnType<typeof setTimeout>|undefined
  private frame=0
  private interacting=false
  private disposed=false
  private revision=0
  private pending:AbortController|undefined
  // Optional remote viewport query. Local itinerary data requires no pan requests.
  constructor(private sdk:AMapSDK,private map:MapInstance,private container:HTMLElement,private select:(id:string)=>void,
    private query?:(bounds:ViewBounds,signal:AbortSignal)=>Promise<AMapPoint[]>) {
    this.mass=new sdk.MassMarks([],{zIndex:110,cursor:'pointer',opacity:1,zooms:[2,20],
      style:iconURLs.map((url,i)=>({url,size:new sdk.Size(28,28),anchor:new sdk.Pixel(14,14),zIndex:110+i}))})
    this.mass.on('click',this.click);this.mass.setMap(map)
    if(sdk.LabelsLayer&&sdk.LabelMarker){this.labels=new sdk.LabelsLayer({zIndex:115,collision:true,allowCollision:false});this.labels.setMap(map)}
    for(const event of ['movestart','zoomstart'])map.on(event,this.start)
    for(const event of ['mapmove','zoomchange'])map.on(event,this.move)
    for(const event of ['moveend','zoomend'])map.on(event,this.end)
  }
  private click=(event:{data?:{id?:string}})=>{if(event.data?.id)this.select(event.data.id)}
  private start=()=>{
    if(this.disposed)return
    this.interacting=true;this.revision++;this.pending?.abort();clearTimeout(this.timer)
    this.container.closest('.planner-map')?.classList.add('map-interacting')
  }
  private move=()=>{
    // Camera events only coalesce a tiny UI update; no data or overlay work here.
    if(!this.frame)this.frame=requestAnimationFrame(()=>{this.frame=0;this.container.dataset.zoom=this.map.getZoom().toFixed(1)})
  }
  private end=()=>{
    clearTimeout(this.timer)
    this.timer=setTimeout(()=>{this.interacting=false;void this.settle()},200)
  }
  private bounds():ViewBounds {
    const bounds=this.map.getBounds(),sw=bounds.getSouthWest(),ne=bounds.getNorthEast()
    return {west:sw.getLng(),south:sw.getLat(),east:ne.getLng(),north:ne.getLat()}
  }
  private async settle() {
    const revision=++this.revision
    const controller=new AbortController();this.pending?.abort();this.pending=controller
    try{
      if(this.query){
        const points=await this.query(this.bounds(),controller.signal)
        if(this.disposed||revision!==this.revision||controller.signal.aborted)return
        this.points=points;this.index=new PointIndex(points)
      }
      if(!this.disposed)this.render()
    }catch(e){if(!controller.signal.aborted)console.warn('地图视口数据暂时不可用')}
    finally{if(revision===this.revision)this.container.closest('.planner-map')?.classList.remove('map-interacting')}
  }
  setData(points:AMapPoint[],routes:AMapRoute[],ids:string[],mode:string) {
    this.points=points;this.index=new PointIndex(points);this.ids=ids
    const desired=new Set<string>(),added:unknown[]=[],removed:unknown[]=[]
    // Reuse unchanged polylines; selection and camera changes never rebuild routes.
    for(const line of itineraryLines(points,routes,ids)) {
      desired.add(line.key)
      const signature=JSON.stringify([line.path,line.dashed,mode]),old=this.lines.get(line.key)
      if(old?.signature===signature)continue
      if(old)removed.push(old.overlay)
      const overlay=new this.sdk.Polyline({path:line.path,strokeColor:mode==='步行'?'#35a47c':'#4388ff',strokeWeight:5,strokeOpacity:.85,strokeStyle:line.dashed?'dashed':'solid',lineJoin:'round',showDir:!line.dashed})
      this.lines.set(line.key,{signature,overlay});added.push(overlay)
    }
    for(const [key,row] of this.lines)if(!desired.has(key)){removed.push(row.overlay);this.lines.delete(key)}
    if(removed.length)this.map.remove(removed)
    if(added.length)this.map.add(added)
    if(!this.interacting)this.render()
  }
  setSelected(id:string,pan=false) {
    this.selected=id
    if(!this.interacting)this.render()
    const p=this.points.find(p=>p.id===id)
    if(pan&&p&&!visiblePoints(this.index,this.bounds(),this.map.getZoom(),this.ids,id).some(row=>row.id===id))this.map.panTo(p.location)
  }
  render() {
    const zoom=this.map.getZoom(),next=visiblePoints(this.index,this.bounds(),zoom,this.ids,this.selected)
    const diff=pointDiff(this.current,next);this.current=diff.next
    const changedIds=new Set(diff.updated.map(p=>p.id))
    // MassMarks has no public per-point add/remove. Diff first; submit only a
    // changed viewport to the SAME instance with setData(), never clear().
    if(diff.changed)this.mass.setData([...this.current.values()].map(p=>({...p,lnglat:p.location})))
    const labels=zoom>=14?next.filter(p=>p.order):[]
    const wanted=new Set(labels.map(p=>p.id)),remove:LabelInstance[]=[],add:LabelInstance[]=[]
    for(const [id,row] of this.labelRows)if(!wanted.has(id)){remove.push(row);this.labelRows.delete(id)}
    if(this.labels&&this.sdk.LabelMarker)for(const p of labels){
      let row=this.labelRows.get(p.id)
      const text={content:`${p.order} ${p.name}`,direction:'right',offset:[14,0],style:{fontSize:12,fillColor:'#344b64',strokeColor:'#fff',strokeWidth:3}}
      if(!row){row=new this.sdk.LabelMarker({position:p.location,rank:p.id===this.selected?100:1,text});this.labelRows.set(p.id,row);add.push(row)}
      else if(changedIds.has(p.id)){row.setPosition(p.location);row.setText(text)}
    }
    if(remove.length)this.labels?.remove(remove)
    if(add.length)this.labels?.add(add)
    const selected=this.current.get(this.selected)
    if(selected){
      if(!this.highlighted){
        const button=document.createElement('button');button.className='amap-stop-marker selected';button.addEventListener('click',this.highlightClick)
        this.highlightButton=button
        this.highlighted=new this.sdk.Marker({position:selected.location,content:button,offset:new this.sdk.Pixel(-17,-17),zIndex:130})
      }
      this.highlightButton!.textContent=String(selected.order||'●');this.highlightButton!.setAttribute('aria-label',`定位 ${selected.name}`)
      this.highlighted.setPosition(selected.location);this.highlighted.setMap(this.map)
    }else this.highlighted?.setMap(null)
  }
  private highlightButton:HTMLButtonElement|undefined
  private highlightClick=()=>this.select(this.selected)
  fit() {
    if(!this.points.length)return
    const lng=this.points.map(p=>p.location[0]),lat=this.points.map(p=>p.location[1])
    this.map.setBounds(new this.sdk.Bounds([Math.min(...lng)-.002,Math.min(...lat)-.002],[Math.max(...lng)+.002,Math.max(...lat)+.002]),false,[110,70,225,70])
    if(this.map.getZoom()>15)this.map.setZoom(15)
    this.end()
  }
  destroy() {
    this.disposed=true;this.revision++;this.pending?.abort();clearTimeout(this.timer);if(this.frame)cancelAnimationFrame(this.frame)
    for(const event of ['movestart','zoomstart'])this.map.off(event,this.start)
    for(const event of ['mapmove','zoomchange'])this.map.off(event,this.move)
    for(const event of ['moveend','zoomend'])this.map.off(event,this.end)
    this.mass.off('click',this.click);this.mass.setMap(null);this.labels?.setMap(null)
    this.highlightButton?.removeEventListener('click',this.highlightClick);this.highlighted?.setMap(null)
    this.map.remove([...this.lines.values()].map(row=>row.overlay));this.lines.clear();this.labelRows.clear();this.current.clear()
    this.container.closest('.planner-map')?.classList.remove('map-interacting')
  }
}
