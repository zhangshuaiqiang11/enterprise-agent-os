import http from './http'
import type { AgentInfo } from '../types'

export interface ManagedAgentInfo extends AgentInfo {
  protocol: string
  enabled: boolean
  managed: boolean
  template_id: string | null
}
export interface AgentTemplate { id: string; name: string; description: string }
export interface SkillItem {
  name: string
  description: string
  agents: string[]
  source: string
  trusted_sha256: string | null
  available: boolean
}
export interface MenuNode {
  id: string
  parent_id: string | null
  label: string
  path: string | null
  enabled: boolean
}
export interface MenuRoute { path: string; label: string }
export interface NavigationData { items: MenuNode[]; routes: MenuRoute[] }

export async function listManagedAgents() {
  return (await http.get<{ items: ManagedAgentInfo[] }>('/management/agents')).data.items
}
export async function listAgentTemplates() {
  return (await http.get<{ items: AgentTemplate[] }>('/management/agents/templates')).data.items
}
export async function createManagedAgent(body: { name: string; description: string; template_id: string }) {
  return (await http.post<ManagedAgentInfo>('/management/agents', body)).data
}
export async function updateManagedAgent(id: string, body: { name?: string; description?: string; enabled?: boolean }) {
  return (await http.patch<ManagedAgentInfo>('/management/agents/' + encodeURIComponent(id), body)).data
}
export async function disableManagedAgent(id: string) {
  return (await http.delete<ManagedAgentInfo>('/management/agents/' + encodeURIComponent(id))).data
}
export async function listSkills() {
  return (await http.get<{ items: SkillItem[] }>('/management/skills')).data.items
}
export async function getNavigation() {
  return (await http.get<NavigationData>('/management/navigation')).data
}
export async function saveNavigation(items: MenuNode[]) {
  return (await http.put<NavigationData>('/management/navigation', { items })).data
}
