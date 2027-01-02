import http from './http'

export interface CodingAppRun {
  run_id: string
  status: 'building' | 'starting' | 'running' | 'failed' | 'stopped' | 'expired'
  source_file_id: string
  source_version: number
  bundle_file_id: string | null
  bundle_version: number | null
  expires_at: string
  failure_code: string | null
}

interface PreviewSession {
  preview_url: string
  expires_in_seconds: number
  renew_after_seconds: number
}

export async function getCodingAppRun(runId: string) {
  const { data } = await http.get<CodingAppRun>(`/coding-apps/${runId}`)
  return data
}

export async function createCodingAppPreviewSession(runId: string) {
  const { data } = await http.post<PreviewSession>(`/coding-apps/${runId}/preview-session`)
  return data
}

export async function restartCodingApp(runId: string) {
  const { data } = await http.post<CodingAppRun>(`/coding-apps/${runId}/restart`)
  return data
}

export async function stopCodingApp(runId: string) {
  const { data } = await http.post<CodingAppRun>(`/coding-apps/${runId}/stop`)
  return data
}
