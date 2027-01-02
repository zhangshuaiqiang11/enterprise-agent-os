import http from './http'
import type { AgentInfo } from '../types'

export interface ManagedAgentInfo extends AgentInfo {
  protocol: string
  enabled: boolean
  managed: boolean
  template_id: string | null
  candidate_version?: string | null
  canary_percent?: number
  kind?: "composition" | "adapter"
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

export interface CostUsageRecord {
  call_id: string
  conversation_id: string
  request_id: string
  stage: string
  model: string | null
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
  cost_micro_usd: number | null
  cost_basis: 'configured_token_price' | 'unknown' | 'not_applicable'
  elapsed_ms: number | null
  ttft_ms: number | null
  e2e_first_token_ms: number | null
  tpot_ms: number | null
  error_code: string | null
  created_at: string | null
}
export interface CostObservabilityData {
  window_days: number
  conversation_filter: string | null
  summary: {
    conversations: number; model_calls: number; input_tokens: number; output_tokens: number; total_tokens: number
    known_cost_micro_usd: number; unknown_cost_calls: number; mean_model_ttft_ms: number | null
    mean_e2e_first_token_ms: number | null; mean_response_ms: number | null
  }
  daily: Array<{ day: string; model_calls: number; input_tokens: number; output_tokens: number; known_cost_micro_usd: number; unknown_cost_calls: number; mean_e2e_first_token_ms: number | null }>
  stages: Array<{ stage: string; model: string | null; records: number; input_tokens: number; output_tokens: number; known_cost_micro_usd: number; unknown_cost_calls: number; mean_ttft_ms: number | null; mean_elapsed_ms: number | null; mean_tpot_ms: number | null; mean_e2e_first_token_ms: number | null }>
  conversations: Array<{ id: string; title: string; last_activity: string | null; model_calls: number; input_tokens: number; output_tokens: number; total_tokens: number; known_cost_micro_usd: number; unknown_cost_calls: number; e2e_first_token_ms: number | null; response_ms: number | null }>
  records: CostUsageRecord[]
}
export async function getCostObservability(days = 7, conversationId?: string) {
  return (await http.get<CostObservabilityData>('/observability/costs', {
    params: { days, ...(conversationId ? { conversation_id: conversationId } : {}) }, timeout: 30000,
  })).data
}

export interface CompositionDefinition {
  name: string; description: string; tools: string[]; skills: string[]; knowledge_ids: string[]; connector_ids?: string[]; custom_skill_ids?: string[];
  user_ids: string[]; role_codes: string[]; model: string | null; prompt: string;
  max_tokens: number; concurrency: number;
}
export type Choice = { id: string; name: string }
export interface CompositionOptions {
  tools: Choice[]; connectors: Choice[]; custom_skills?: Choice[]; skills: string[]; libraries: Choice[]; users: Choice[]; roles: Choice[]; models: string[];
}
export interface CompositionVersion {
  version: number; definition: CompositionDefinition; tested: boolean; published: boolean; created_at: string;
}
export interface CompositionReceipt {
  id: string; version: number; mode: string; status: string; created_at: string;
  metrics: { elapsed_ms: number; assertions?: number; matched?: number; nodes: Array<{ id: string; capability: string; dependencies: string[]; status: string; elapsed_ms: number | null; usage: Record<string, number>; error?: string | null }> }
}
export interface CompositionDetail {
  id: string; owner_id: string; latest: number; revision: number; active: number | null;
  enabled: boolean; candidate: string | null; canary_percent: number;
  versions: CompositionVersion[]; receipts: CompositionReceipt[];
}
export type ReleaseAction = 'publish' | 'rollback' | 'canary' | 'disable' | 'enable'
const compositionUrl = (id: string) => '/management/compositions/' + encodeURIComponent(id)
export async function compositionOptions() {
  return (await http.get<CompositionOptions>('/management/compositions/options')).data
}
export async function getComposition(id: string) {
  return (await http.get<CompositionDetail>(compositionUrl(id))).data
}
export async function saveComposition(id: string, definition: CompositionDefinition, expected?: number) {
  const body = { definition, expected }
  return id ? (await http.put<CompositionDetail>(compositionUrl(id), body)).data
    : (await http.post<CompositionDetail>('/management/compositions', body)).data
}
export async function releaseComposition(id: string, expected: number, version: number, action: ReleaseAction, percent = 0) {
  return (await http.post<CompositionDetail>(compositionUrl(id) + '/release', { expected, version, action, percent })).data
}
export async function testComposition(id: string, expected: number, version: number, text: string, expectedText: string[] = []) {
  return (await http.post<{ detail: CompositionDetail; answer: string; passed: boolean }>(
    compositionUrl(id)+'/test', { expected, version, text, expected_text: expectedText }, { timeout: 90000 })).data
}
