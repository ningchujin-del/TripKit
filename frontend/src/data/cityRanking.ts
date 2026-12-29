export function cityRanking<T extends {city:string;name?:string}>(rows:T[]):T[] {
  const unique=new Map<string,T>()
  for(const row of rows){
    const existing=unique.get(row.city)
    if(!existing||row.name===row.city&&existing.name!==existing.city)unique.set(row.city,row)
  }
  const cities=[...unique.values()]
  return cities.sort((a,b)=>a.city.localeCompare(b.city,'zh-CN'))
}
