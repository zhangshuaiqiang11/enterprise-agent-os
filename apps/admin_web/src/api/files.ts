import http from './http'

export type MediaKind = 'text' | 'document' | 'image' | 'audio'
export type FileStatus = 'draft' | 'published' | 'archived'
export type FileAction = 'file:read' | 'file:bind' | 'file:sandbox'

export interface AssetVersion {
  id: string
  file_id: string
  version: number
  bucket: string
  object_key: string
  etag: string | null
  size_bytes: number
  sha256: string
  mime_type: string
  metadata: Record<string, unknown>
  uploaded_by: string
  created_at: string | null
}

export interface AssetFileItem {
  id: string
  tenant_id: string
  project_id: string
  owner_id: string
  filename: string
  media_kind: MediaKind
  mime_type: string
  status: FileStatus
  current_version: number
  created_at: string | null
  updated_at: string | null
  latest_version?: AssetVersion
}

export interface AssetGrant {
  user_id: string
  action: FileAction
  granted_by: string
  created_at: string | null
}

export interface AssetDetailResult {
  file: AssetFileItem
  versions: AssetVersion[]
  grants: AssetGrant[]
}

export interface TaskBindingItem {
  run_id: string
  file_id: string
  project_id: string
  pinned_version: number
  latest_version: number | null
  version_drift: boolean
  filename: string | null
  media_kind: MediaKind | null
  status: FileStatus | null
  sha256: string | null
  size_bytes: number | null
  metadata: Record<string, unknown>
  agent_chain: string[]
  bound_at: string | null
}

export interface SandboxAuditReport {
  file_count: number
  total_bytes: number
  total_shots: number
  all_verified: boolean
  items: Array<{
    file_id: string
    version: number
    filename: string
    media_kind: MediaKind
    size_bytes: number
    sha256_verified: boolean
    shot_count: number | null
    metadata: Record<string, unknown>
  }>
  errors: Array<{ file_id: string; error: string }>
}

export type SandboxAuditStatus =
  | 'queued' | 'running' | 'cancelling' | 'recovering'
  | 'completed' | 'failed' | 'denied' | 'partial' | 'cancelled'

export interface SandboxAuditJob {
  run_id: string
  task_id: string
  status: SandboxAuditStatus
  report: SandboxAuditReport | null
  error_code: string | null
  attempt?: number
  max_attempts?: number
  can_retry?: boolean
  next_retry_at?: string | null
  cleanup_pending?: boolean
}

export interface SandboxAuditSubmission {
  run_id: string
  task_id: string
  status: SandboxAuditStatus
  status_url: string
  events_url: string
}

export async function listFilesApi(params?: {
  project_id?: string
  media_kind?: string
  status?: string
}) {
  const { data } = await http.get<{ total: number; items: AssetFileItem[] }>('/files', { params })
  return data
}

export async function uploadFileApi(payload: {
  file: File
  project_id: string
  file_id?: string
  publish?: boolean
}) {
  const form = new FormData()
  form.append('file', payload.file)
  form.append('project_id', payload.project_id)
  if (payload.file_id) form.append('file_id', payload.file_id)
  form.append('publish', String(Boolean(payload.publish)))
  const { data } = await http.post<AssetFileItem>('/files', form)
  return data
}

export async function getFileDetailApi(fileId: string) {
  const { data } = await http.get<AssetDetailResult>(`/files/${encodeURIComponent(fileId)}`)
  return data
}

export async function updateFileStatusApi(fileId: string, status: FileStatus) {
  const { data } = await http.patch<AssetFileItem>(
    `/files/${encodeURIComponent(fileId)}/status`,
    { status },
  )
  return data
}

export async function grantFileAccessApi(
  fileId: string,
  payload: { user_id: string; action: FileAction },
) {
  const { data } = await http.post<AssetGrant>(
    `/files/${encodeURIComponent(fileId)}/grants`,
    payload,
  )
  return data
}

export async function downloadFileBlobApi(fileId: string, version?: number) {
  const response = await http.get<Blob>(`/files/${encodeURIComponent(fileId)}/content`, {
    params: version ? { version } : undefined,
    responseType: 'blob',
  })
  return {
    blob: response.data,
    sha256: response.headers['x-file-sha256'] as string | undefined,
    version: response.headers['x-file-version'] as string | undefined,
  }
}

export async function previewOfficeApi(fileId: string, version?: number) {
  const { data } = await http.get<{pages: string[]; kind: 'sheet' | 'document'}>(
    `/files/${encodeURIComponent(fileId)}/preview`, { params: version ? {version} : undefined })
  return data
}

export async function previewGeneratedWebApi(fileId: string, version: number) {
  const { data } = await http.get<{ title: string; html: string }>(
    `/files/${encodeURIComponent(fileId)}/web-preview`, { params: { version } },
  )
  return data
}

export async function downloadCodingSourceApi(fileId: string, version: number) {
  const { data } = await http.get<Blob>(
    `/files/${encodeURIComponent(fileId)}/coding-source`,
    { params: { version }, responseType: 'blob' },
  )
  return data
}

export async function bindFileToTaskApi(payload: {
  run_id: string
  file_id: string
  version?: number
}) {
  const { data } = await http.post('/files/bindings', payload)
  return data
}

export async function listTaskBindingsApi(runId: string) {
  const { data } = await http.get<{ total: number; items: TaskBindingItem[] }>(
    `/files/bindings/${encodeURIComponent(runId)}`,
  )
  return data
}

function auditPath(runId: string) {
  return `/files/bindings/${encodeURIComponent(runId)}/sandbox-audit`
}

export async function runSandboxAuditApi(runId: string, idempotencyKey: string) {
  const { data } = await http.post<SandboxAuditSubmission>(
    auditPath(runId), null, { headers: { 'Idempotency-Key': idempotencyKey } },
  )
  return data
}

export async function getSandboxAuditApi(runId: string) {
  const { data, status } = await http.get<SandboxAuditJob>(auditPath(runId), {
    validateStatus: status => status === 200 || status === 404,
  })
  return status === 404 ? null : data
}

export interface AttachmentTask {
  id: string
  name: string
  summary?: string
  mode?: string
  status: string
  updated: string
}

export async function listAttachmentTasksApi(q = '', offset = 0) {
  const { data } = await http.get<{ items: AttachmentTask[]; has_more: boolean }>(
    '/files/binding-targets', { params: { q, offset } },
  )
  return data
}

export async function cancelSandboxAuditApi(runId: string, taskId: string) {
  await http.post(`${auditPath(runId)}/cancel`, { task_id: taskId })
}

export async function retrySandboxAuditApi(runId: string, taskId: string, idempotencyKey: string) {
  await http.post(`${auditPath(runId)}/retry`, { task_id: taskId }, {
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}
