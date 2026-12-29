import { project, unproject, type MapView, type MapSize } from './mapProjection'
export const TILE_SIZE=512
export interface RasterTile { key:string; z:number; x:number; y:number; worldX:number; center:[number,number] }
export function rasterTiles(view:MapView,size:MapSize,ring=0):RasterTile[] {
  const z=Math.max(3,Math.min(17,Math.round(view.zoom))),scale=2**(view.zoom-z),center=project(view.center,z),n=2**z
  const minX=Math.floor((center[0]-size.width/2/scale)/TILE_SIZE)-ring
  const maxX=Math.floor((center[0]+size.width/2/scale-0.001)/TILE_SIZE)+ring
  const minY=Math.max(0,Math.floor((center[1]-size.height/2/scale)/TILE_SIZE)-ring)
  const maxY=Math.min(n-1,Math.floor((center[1]+size.height/2/scale-0.001)/TILE_SIZE)+ring)
  const result:RasterTile[]=[]
  for(let worldX=minX;worldX<=maxX;worldX++)for(let y=minY;y<=maxY;y++) {
    const x=((worldX%n)+n)%n
    result.push({key:`${z}/${x}/${y}`,z,x,y,worldX,center:unproject([(x+.5)*TILE_SIZE,(y+.5)*TILE_SIZE],z)})
  }
  return result
}

export interface DecodedTile { bitmap:HTMLImageElement;url:string;tile:RasterTile }
export class RasterTileCache {
  private cache=new Map<string,DecodedTile>()
  constructor(private fetchTile:(tile:RasterTile,signal:AbortSignal)=>Promise<Blob>,private limit=32){}
  peek(tile:RasterTile){const row=this.cache.get(tile.key);if(row){this.cache.delete(tile.key);this.cache.set(tile.key,row)}return row}
  async get(tile:RasterTile,signal:AbortSignal):Promise<DecodedTile> {
    const existing=this.peek(tile);if(existing)return existing
    const blob=await this.fetchTile(tile,signal)
    const url=URL.createObjectURL(blob)
    try{
      const bitmap=new Image();bitmap.alt='地图底图';bitmap.draggable=false;bitmap.src=url;await bitmap.decode()
      if(signal.aborted)throw new DOMException('Aborted','AbortError')
      if(bitmap.naturalWidth!==TILE_SIZE||bitmap.naturalHeight!==TILE_SIZE)throw new Error('地图瓦片尺寸无效')
      const entry={bitmap,url,tile};this.cache.set(tile.key,entry);return entry
    }catch(e){URL.revokeObjectURL(url);throw e}
  }
  prune(keep:Set<string>) {
    for(const [key,row] of this.cache){
      if(this.cache.size<=this.limit)break
      if(keep.has(key))continue
      URL.revokeObjectURL(row.url);this.cache.delete(key)
    }
  }
  dispose(){for(const row of this.cache.values())URL.revokeObjectURL(row.url);this.cache.clear()}
}

/** Bounded prefetching never competes with an unbounded per-tile Promise.all. */
export async function tileBatch(tiles:RasterTile[],cache:RasterTileCache,signal:AbortSignal,concurrency=3) {
  let cursor=0
  const result=new Map<string,DecodedTile>()
  await Promise.all(Array.from({length:Math.min(concurrency,tiles.length)},async()=>{
    while(cursor<tiles.length&&!signal.aborted){const tile=tiles[cursor++];result.set(tile.key,await cache.get(tile,signal))}
  }))
  return result
}
