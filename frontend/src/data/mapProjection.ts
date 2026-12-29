// The v3/staticmap scale=1 raster uses 512 * 2^zoom pixels per world.
// This differs from the JS/tile zoom convention. Calibrated against two live
// provider images: +0.087890625 degrees at zoom 10 moves the raster 128px.
const WORLD_PIXELS=512
export function project(location:[number,number],zoom:number):[number,number] {
  const size=WORLD_PIXELS*2**zoom
  const latitude=Math.max(-85,Math.min(85,location[1]))*Math.PI/180
  return [(location[0]+180)/360*size,(1-Math.log(Math.tan(latitude)+1/Math.cos(latitude))/Math.PI)/2*size]
}
export function unproject(point:[number,number],zoom:number):[number,number] {
  const size=WORLD_PIXELS*2**zoom
  return [((point[0]/size*360)%360+360)%360-180,Math.atan(Math.sinh(Math.PI*(1-2*point[1]/size)))*180/Math.PI]
}
export function fitLocations(locations:[number,number][],width:number,height:number):{center:[number,number];zoom:number} {
  if(!locations.length)return {center:[104,35],zoom:4}
  const points=locations.map(p=>project(p,0))
  const minX=Math.min(...points.map(p=>p[0])),maxX=Math.max(...points.map(p=>p[0]))
  const minY=Math.min(...points.map(p=>p[1])),maxY=Math.max(...points.map(p=>p[1]))
  const top=110,bottom=225
  const zoom=Math.max(3,Math.min(15,Math.floor(Math.log2(Math.min(Math.max(width-140,80)/Math.max(maxX-minX,.001),Math.max(height-top-bottom,80)/Math.max(maxY-minY,.001))))))
  // Reserve the bottom place card as well as the top query status panel.
  return {center:unproject([(minX+maxX)/2,(minY+maxY)/2+(bottom-top)/2/2**zoom],0),zoom}
}

export interface MapView { center:[number,number]; zoom:number }
export interface MapSize { width:number; height:number }
export type MapImageView = MapView & MapSize

// The image, SVG routes and POIs share this single transform. Pointer frames
// only move their composited layer; geographic projection runs on camera changes.
export function mapImageTransform(image:MapImageView,view:MapView,size:MapSize) {
  const origin=project(image.center,view.zoom),target=project(view.center,view.zoom)
  const world=WORLD_PIXELS*2**view.zoom
  const dx=((origin[0]-target[0]+world/2)%world+world)%world-world/2
  const scale=2**(view.zoom-image.zoom)
  return {x:size.width/2-image.width*scale/2+dx,y:size.height/2-image.height*scale/2+origin[1]-target[1],scale}
}
export function mapImageCovers(image:MapImageView,view:MapView,size:MapSize,padding=24) {
  if(image.zoom!==view.zoom)return false
  const {x,y,scale}=mapImageTransform(image,view,size)
  return x<=-padding&&y<=-padding&&x+image.width*scale>=size.width+padding&&y+image.height*scale>=size.height+padding
}
export function panMapCenter(center:[number,number],zoom:number,dx:number,dy:number):[number,number] {
  const point=project(center,zoom)
  const next=unproject([point[0]-dx,point[1]-dy],zoom)
  return [next[0],Math.max(-85,Math.min(85,next[1]))]
}
export function mapImageSize(size:MapSize):MapSize {
  return {width:Math.min(1024,Math.ceil((size.width+320)/64)*64),height:Math.min(1024,Math.ceil((size.height+320)/64)*64)}
}

// Keep the geographic point under the anchor at exactly the same screen pixel.
// Toolbar zoom uses the viewport center; wheel zoom uses the pointer position.
export function zoomMapAt(view:MapView,nextZoom:number,size:MapSize,anchor:[number,number]):MapView {
  const origin=project(view.center,view.zoom),scale=2**(nextZoom-view.zoom)
  const dx=anchor[0]-size.width/2,dy=anchor[1]-size.height/2
  return {center:unproject([(origin[0]+dx)*scale-dx,(origin[1]+dy)*scale-dy],nextZoom),zoom:nextZoom}
}

// Request stable nearby centers rather than a different URL for every pixel pan.
// Overscan absorbs the <=32px snap, without changing the user's camera.
export function mapRequestView(view:MapView,size:MapSize):MapImageView {
  const p=project(view.center,view.zoom)
  return {center:unproject([Math.round(p[0]/64)*64,Math.round(p[1]/64)*64],view.zoom),zoom:view.zoom,...mapImageSize(size)}
}

export function mapPointerDelta(dx:number,dy:number,rect:MapSize,size:MapSize):[number,number] {
  return [dx*size.width/rect.width,dy*size.height/rect.height]
}
