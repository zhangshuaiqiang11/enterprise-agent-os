import http from './http'

export interface IamUserItem {
  user_id: string
  username: string
  tenant_id: string
  is_active: boolean
  created_at: string | null
  roles: string[]
  permissions: string[]
  knowledge_clearance: number
}

export async function setKnowledgeClearanceApi(userId: string, clearance: number) {
  await http.put(`/iam/users/${encodeURIComponent(userId)}/knowledge-clearance`, { clearance })
}

export interface IamRoleItem {
  code: string
  name: string
  permissions: string[]
}

export interface IamPermissionItem {
  code: string
  name: string
}

export interface IamAuditItem {
  id: string
  tenant_id: string
  actor_user_id: string
  action: string
  target_type: string
  target_id: string
  detail: Record<string, unknown>
  request_id: string
  created_at: string | null
}

export async function listIamUsersApi() {
  const { data } = await http.get<{ total: number; items: IamUserItem[] }>('/iam/users')
  return data
}

export async function assignUserRoleApi(userId: string, roleCode: string) {
  const { data } = await http.post(`/iam/users/${encodeURIComponent(userId)}/roles`, {
    role_code: roleCode,
  })
  return data
}

export async function revokeUserRoleApi(userId: string, roleCode: string) {
  const { data } = await http.delete(
    `/iam/users/${encodeURIComponent(userId)}/roles/${encodeURIComponent(roleCode)}`,
  )
  return data
}

export async function listIamRolesApi() {
  const { data } = await http.get<{
    roles: IamRoleItem[]
    permissions: IamPermissionItem[]
  }>('/iam/roles')
  return data
}

export async function grantRolePermissionApi(roleCode: string, permissionCode: string) {
  const { data } = await http.post(
    `/iam/roles/${encodeURIComponent(roleCode)}/permissions`,
    { permission_code: permissionCode },
  )
  return data
}

export async function revokeRolePermissionApi(roleCode: string, permissionCode: string) {
  const { data } = await http.delete(
    `/iam/roles/${encodeURIComponent(roleCode)}/permissions/${encodeURIComponent(permissionCode)}`,
  )
  return data
}

export async function listIamAuditsApi(limit = 50) {
  const { data } = await http.get<{ total: number; items: IamAuditItem[] }>('/iam/audits', {
    params: { limit },
  })
  return data
}
