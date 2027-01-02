import http from './http'

export interface SandboxItem {
  id: string
  sandbox_id: string | null
  owner_id: string
  owner_name: string
  kind: string
  name: string
  status: string
  image: string | null
  cpu: string | null
  memory: string | null
  ttl_seconds: number | null
  source_ref: string | null
  live_state: string | null
  orphan: boolean
  note: string | null
  expires_at: string | null
  created_at: string | null
  grants?: Array<{ user_id: string; action: string; granted_by: string }>
  secrets?: Array<{ id: string; name: string; fingerprint: string; status: string; expires_at: string | null }>
}

export interface SandboxList {
  items: SandboxItem[]
  summary: Record<string, number>
  opensandbox: { reachable: boolean; live_count: number; error: string | null }
  isolation?: { scope: string; summary: string }
}

export async function listSandboxes() {
  return (await http.get<SandboxList>('/sandboxes')).data
}
export async function getSandbox(id: string) {
  return (await http.get<SandboxItem>('/sandboxes/' + id)).data
}
export async function inspectSandbox(id: string, path = '/workspace') {
  return (await http.get('/sandboxes/' + id + '/inspect', { params: { path } })).data
}
export async function readSandboxFile(id: string, path: string) {
  return (await http.get('/sandboxes/' + id + '/files', { params: { path } })).data
}
export async function writeSandboxFile(id: string, path: string, content: string) {
  return (await http.put('/sandboxes/' + id + '/files', { path, content })).data
}
export async function deleteSandboxFile(id: string, path: string) {
  return (await http.delete('/sandboxes/' + id + '/files', { params: { path } })).data
}
export async function createSandbox(body: Record<string, unknown>) {
  return (await http.post<SandboxItem>('/sandboxes', body)).data
}
export async function operateSandbox(id: string, action: 'pause' | 'resume' | 'destroy') {
  return (await http.post<SandboxItem>('/sandboxes/' + id + '/' + action)).data
}
export async function renewSandbox(id: string, ttl_seconds?: number) {
  return (await http.post<SandboxItem>('/sandboxes/' + id + '/renew', { ttl_seconds })).data
}
export async function grantSandbox(id: string, user_id: string, action: string) {
  return (await http.post('/sandboxes/' + id + '/grants', { user_id, action })).data
}
export async function revokeSandbox(id: string, user_id: string, action: string) {
  return (await http.delete('/sandboxes/' + id + '/grants', { params: { user_id, action } })).data
}
export async function putSandboxSecret(id: string, name: string, value: string) {
  return (await http.post('/sandboxes/' + id + '/secrets', { name, value })).data
}
export async function revokeSandboxSecret(id: string, name: string) {
  return (await http.delete('/sandboxes/' + id + '/secrets/' + encodeURIComponent(name))).data
}
export async function snapshotSandbox(id: string, name?: string) {
  return (await http.post('/sandboxes/' + id + '/snapshots', { name })).data
}
export async function getSandboxPolicy() {
  return (await http.get('/sandboxes/policy')).data
}
export async function saveSandboxPolicy(body: Record<string, unknown>) {
  return (await http.put('/sandboxes/policy', body)).data
}
export async function listSandboxTemplates() {
  return (await http.get<{ items: any[] }>('/sandboxes/templates')).data.items
}
export async function saveSandboxTemplate(body: Record<string, unknown>, id?: string) {
  return id
    ? (await http.put('/sandboxes/templates/' + id, body)).data
    : (await http.post('/sandboxes/templates', body)).data
}
export async function deleteSandboxTemplate(id: string) {
  return (await http.delete('/sandboxes/templates/' + id)).data
}
export async function listSandboxUsers() {
  return (await http.get<{ items: Array<{ user_id: string; username: string; display_name: string }> }>('/sandboxes/users')).data.items
}
export async function listSandboxEvents() {
  return (await http.get<{ items: any[] }>('/sandboxes/events')).data.items
}
export async function reclaimSandboxes() {
  return (await http.post<{ destroyed: number }>('/sandboxes/reclaim')).data
}
export async function listSandboxSnapshots() {
  return (await http.get<{ items: any[] }>('/sandboxes/snapshots')).data.items
}
