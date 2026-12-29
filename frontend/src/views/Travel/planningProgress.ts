// User-facing milestones group internal graph nodes; detailed events stay intact.
export interface ExecutionEntry {id:string;text:string;status:string;time:string;node?:string}
const stages=[
  // Planner also runs after Critic feedback; it cannot represent intake status.
  {id:'prepare',name:'理解旅行需求',nodes:['travel_master','requirement','prepare','clarification']},
  {id:'research',name:'查找景点与出行资料',nodes:['knowledge','destination','weather','weather_refresh','transport','accommodation','food','event_monitor']},
  {id:'itinerary',name:'安排行程与路线',nodes:['itinerary','route_transport_initial','route_optimizer','route_transport']},
  {id:'budget',name:'核算费用',nodes:['budget']},
  {id:'guide',name:'检查并整理攻略',nodes:['reviewer','approval','writer']},
]
export function planningMilestones(entries:ExecutionEntry[]){
  const states=new Map<string,string>()
  for(const entry of entries)if(entry.node)states.set(entry.node,entry.status)
  return stages.map(stage=>{
    const values=stage.nodes.map(node=>states.get(node)).filter(Boolean)
    let status=values.includes('failed')?'failed':values.includes('running')?'running':values.length?'succeeded':'pending'
    // A completed reviewer node may report that changes are still required.
    // Only the durable result event confirms generation AND persistence.
    if(stage.id==='guide'&&status==='succeeded'&&states.get('result')!=='succeeded')status='running'
    return {id:stage.id,name:stage.name,status}
  })
}
