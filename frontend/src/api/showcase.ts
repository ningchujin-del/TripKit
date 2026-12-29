import http from './http'

export interface HotCity {
  id: number
  name: string
  city: string
  province: string
  area: string
  description: string
  heat: number
  weekly_searches: number
  weekly_ai_plans: number
  rank: number
  image_url: string
  image_kind: string
  image_source: string
}

export interface HotDestinations {items:HotCity[];meta?:Record<string,unknown>}

export async function getHotDestinations(signal?:AbortSignal) {
  return (await http.get<HotDestinations>('/api/public/destinations/hot',{signal,timeout:15000})).data
}
