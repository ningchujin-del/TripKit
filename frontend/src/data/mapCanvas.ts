import type { VisiblePoint } from './mapViewport'

/** Shared Canvas batch painter: one backing surface, no per-point DOM nodes. */
export function drawMapPoints(ctx:CanvasRenderingContext2D,points:VisiblePoint[],xy:(p:VisiblePoint)=>[number,number],labels:boolean) {
  for(const style of [0,1,2]) {
    ctx.beginPath()
    for(const p of points)if(p.style===style){const [x,y]=xy(p);ctx.moveTo(x+10,y);ctx.arc(x,y,10,0,Math.PI*2)}
    ctx.fillStyle=['#4388ff','#35a47c','#205ccd'][style];ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke()
  }
  ctx.font='600 12px Arial';ctx.textAlign='center';ctx.textBaseline='middle'
  for(const p of points)if(p.order&&(labels||p.style===2)) {
    const [x,y]=xy(p);ctx.fillStyle='#fff';ctx.fillText(String(p.order),x,y)
  }
}
