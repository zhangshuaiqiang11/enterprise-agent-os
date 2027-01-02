import http from './http'

export interface QuotaLimitView {
  studio_minute?: number | null
  studio_daily?: number | null
  search_minute?: number | null
  gateway_rpm?: number | null
  gateway_daily_micro_usd?: number | null
  request_tokens?: number | null
}

export interface QuotaUserRow {
  user_id: string
  username: string
  override: QuotaLimitView
  effective: { studio_minute: number; studio_daily: number; search_minute: number }
  used: { studio_minute: number; studio_daily: number; search_minute: number }
}

export interface LiteLLMKeyView {
  key_alias?: string
  models?: string[]
  rpm_limit?: number | null
  tpm_limit?: number | null
  max_parallel_requests?: number | null
  max_budget?: number | null
  budget_duration?: string | null
  spend?: number | null
  expires?: string | null
  error?: string
}

export interface LiteLLMModelView {
  model_name: string
  rpm?: number | null
  tpm?: number | null
  max_parallel_requests?: number | null
}

export interface QuotaOverview {
  global: {
    configured: QuotaLimitView
    effective: QuotaLimitView & { request_tokens: number }
    used: { studio_minute: number; studio_daily: number; search_minute: number }
  }
  tenant: {
    tenant_id: string
    configured: QuotaLimitView
    effective: QuotaLimitView
    used: { studio_minute: number; studio_daily: number; search_minute: number }
  }
  users: QuotaUserRow[]
  litellm: {
    available: boolean
    error: string | null
    keys: LiteLLMKeyView[]
    models: LiteLLMModelView[]
    spend: { spend?: number; max_budget?: number } | null
  }
  notes: string[]
}

export async function getQuotaOverview() {
  return (await http.get<QuotaOverview>('/quotas')).data
}
export async function saveGlobalQuota(body: QuotaLimitView) {
  return (await http.put('/quotas/global', body)).data
}
export async function saveTenantQuota(body: QuotaLimitView) {
  return (await http.put('/quotas/tenant', body)).data
}
export async function saveUserQuota(userId: string, body: QuotaLimitView) {
  return (await http.put('/quotas/users/' + encodeURIComponent(userId), body)).data
}
export async function resetUserQuota(userId: string) {
  return (await http.post('/quotas/users/' + encodeURIComponent(userId) + '/reset')).data
}
export async function saveLiteLLMKey(body: Record<string, number | string | null>) {
  return (await http.put('/quotas/litellm/key', body)).data
}
export async function saveLiteLLMModel(modelName: string, body: Record<string, number | null>) {
  return (await http.put('/quotas/litellm/models/' + encodeURIComponent(modelName), body)).data
}
