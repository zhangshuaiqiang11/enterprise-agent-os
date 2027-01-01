import http from './http'

import type {
  AgentInfo,
  AgentInvokeRequest,
  AgentInvokeResult,
  ListResult,
} from '../types'

export async function getAgentsApi() {
  const { data } = await http.get<
    ListResult<AgentInfo>
  >('/agents')

  return data
}

export async function invokeAgentApi(
  agentId: string,
  body: AgentInvokeRequest,
) {
  const { data } = await http.post<
    AgentInvokeResult
  >(
    `/agents/${encodeURIComponent(agentId)}/invoke`,
    body,
  )

  return data
}
export interface McpCatalogGroup {
  agent_id: string
  status: 'available' | 'unavailable'
  tools: Array<{ name: string; description: string; input_schema: Record<string, unknown> }>
}

export async function getMcpCatalogApi() {
  const { data } = await http.get<{ items: McpCatalogGroup[]; total: number }>('/lab/mcp/tools')
  return data
}
