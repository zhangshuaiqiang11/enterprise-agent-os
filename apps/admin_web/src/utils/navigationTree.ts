import type { MenuNode } from '../api/catalog'

export interface NavigationBranch extends MenuNode { children: NavigationBranch[]; depth: number }

const defaults: Array<[string, string | null, string, string | null]> = [
  ['studio', null, '工作台', '/studio'],
  ['reviews', null, '审批中心', '/reviews'],
  ['files', null, '文件与附件', '/files'],
  ['knowledge', null, '数据与知识库', '/knowledge'],
  ['costs', null, '成本观测', '/costs'],
  ['quotas', null, '配额管理', '/quotas'],
  ['sandboxes', null, '沙箱管理', '/sandboxes'],
  ['catalog', null, '能力目录', null],
  ['agents', 'catalog', 'Agent 中心', '/catalog/agents'],
  ['mcp', 'catalog', 'MCP 目录', '/catalog/mcp'],
  ['skills', 'catalog', 'Skill 目录', '/catalog/skills'],
  ['users', null, '用户管理', '/catalog/users'],
  ['roles', null, '角色管理', '/catalog/roles'],
  ['permissions', null, '权限管理', '/catalog/permissions'],
  ['menus', null, '菜单管理', '/catalog/menus'],
  ['audits', null, '审计管理', '/catalog/audits'],
]
export function defaultNavigation(): MenuNode[] {
  return defaults.map(([id, parent_id, label, path]) => ({ id, parent_id, label, path, enabled: true }))
}
export function navigationTree(items: MenuNode[]): NavigationBranch[] {
  const children = (parent: string | null, depth: number): NavigationBranch[] => depth > 3 ? [] :
    items.filter(item => item.parent_id === parent).map(item => ({
      ...item, depth, children: children(item.id, depth + 1),
    }))
  return children(null, 1)
}
export function visibleNavigation(items: MenuNode[], canManage: boolean, canReview: boolean, canSandbox = false): NavigationBranch[] {
  function filter(branches: NavigationBranch[]): NavigationBranch[] {
    return branches.filter(item => item.enabled).flatMap(item => {
      const children = filter(item.children)
      const allowed = !item.path || (
        item.path.startsWith('/catalog/') || item.path === '/costs' || item.path === '/quotas' ? canManage
        : item.path === '/sandboxes' || item.path.startsWith('/sandboxes/') ? canSandbox
        : item.path !== '/reviews' || canReview
      )
      const path = allowed ? item.path : null
      if (!path && !children.length) return []
      return [{ ...item, path, children }]
    })
  }
  return filter(navigationTree(items))
}
