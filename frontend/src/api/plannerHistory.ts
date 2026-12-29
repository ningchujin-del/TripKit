import http from './http'

export interface HistoryDeletion {
  deleted: boolean
  thread_id: string | null
  run_ids: number[]
  document_ids?: number[]
  message: string
}

export async function deletePlanningHistory(runId: number): Promise<HistoryDeletion> {
  const {data} = await http.delete<HistoryDeletion>(`/api/agent-runs/${runId}/history`, {timeout: 30000})
  return data
}
