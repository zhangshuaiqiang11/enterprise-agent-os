import type { AxiosAdapter, InternalAxiosRequestConfig } from 'axios'
import { defaultNavigation } from './utils/navigationTree'

const now = () => new Date().toISOString()
const user = {
  user_id: 'demo-admin', username: 'demo-admin', display_name: '演示管理员',
  tenant_id: 'demo', tenant_name: '演示工作区', roles: ['iam_admin'],
  permissions: ['iam:manage', 'agent:invoke', 'review:read', 'review:approve', 'file:read', 'file:manage', 'file:write', 'file:bind', 'knowledge:manage'],
  is_active: true, knowledge_clearance: 3,
}
const agents = [
  { id: 'demo-review', name: '审批助手', description: '查询审批单并协助处理审批事项', capability: 'review', protocol: 'langgraph', version: '1.0', enabled: true, managed: false },
  { id: 'demo-research', name: '知识检索助手', description: '检索授权知识库并整理引用', capability: 'knowledge', protocol: 'langgraph', version: '1.0', enabled: true, managed: false },
  { id: 'demo-planner', name: '任务规划助手', description: '拆解任务并协调执行', capability: 'planning', protocol: 'http', version: '1.0', enabled: true, managed: false },
]
let navigation = defaultNavigation()
const roles = [{ code: 'iam_admin', name: '目录管理员', permissions: ['iam:manage'] }]
const permissions = [{ code: 'iam:manage', name: '权限管理' }, { code: 'agent:invoke', name: '调用 Agent' }]
const skills = [{ name: 'review-summary', description: '整理审批记录', agents: ['demo-review'], source: 'skills/review-summary/SKILL.md', available: true, trusted_sha256: 'demo' }]
const tools = [{ agent_id: 'demo-review', status: 'available', tools: [{ name: 'review_lookup', description: '查询审批单详情', input_schema: { type: 'object', properties: { review_id: { type: 'string' } } } }] }]
const files = [{ id: 'demo-file', tenant_id: 'demo', project_id: 'demo', owner_id: user.user_id, filename: '平台使用指南.md', media_kind: 'text', mime_type: 'text/markdown', status: 'published', current_version: 1, created_at: now(), updated_at: now() }]
const bases: Array<Record<string, unknown>> = [{
  id: 'demo-base', name: '平台使用知识库', owner: user.user_id, model: 'BAAI/bge-small-zh-v1.5',
  vector_store: 'postgres', vector_config: { database: 'default', index_type: 'HNSW', m: 16, ef_construction: 200, ef: 64 },
  milvus_configured: false, revision: 1, manage: true, visibility: 'private', count: 0, failed: 0,
  generation_available: false, vision_enabled: false, updated_at: now(), documents: [],
}]
type DemoRun = { id: string; name: string; status: string; mode: string; updated: string; request: string; rev: number; events: unknown[]; state: { pos: number }; conversation: { id: string; turns: Array<{id:string; question:string; answer:string; at:string; start:number; end:number}> } }
const runs = new Map<string, DemoRun>()
const id = () => 'demo-' + crypto.randomUUID()
const reply = (config: InternalAxiosRequestConfig, data: unknown) => Promise.resolve({
  data, status: 200, statusText: 'OK', headers: {}, config,
})
export const demoAdapter: AxiosAdapter = async config => {
  const path = new URL(config.url || '/', 'https://demo.invalid').pathname
  const method = (config.method || 'get').toLowerCase()
  const body = typeof config.data === 'string' ? JSON.parse(config.data || '{}') : config.data || {}
  const send = (data: unknown) => reply(config, data)
  if (path === '/auth/me') return send({ user })
  if (path === '/auth/login') return send({ access_token: 'demo-session', token_type: 'bearer' })
  if (path === '/management/navigation') {
    if (method === 'put' && Array.isArray(body.items)) navigation = body.items
    return send({ items: navigation, routes: defaultNavigation().filter(n => n.path).map(n => ({ label: n.label, path: n.path })) })
  }
  if (path === '/management/agents/templates') return send({ items: agents.filter(a => !a.managed) })
  if (path === '/management/agents' && method === 'post') {
    const item = { ...agents[0]!, ...body, id: id(), managed: true, enabled: true }
    agents.push(item); return send(item)
  }
  if (path === '/management/agents' || path === '/agents') return send({ items: agents, total: agents.length })
  const agentMatch = path.match(/^\/management\/agents\/([^/]+)$/)
  if (agentMatch) {
    const item = agents.find(a => a.id === agentMatch[1])
    if (item) { Object.assign(item, method === 'delete' ? { enabled: false } : body); return send(item) }
  }
  if (path === '/lab/mcp/tools') return send({ items: tools, total: tools.length })
  if (path === '/management/skills') return send({ items: skills, total: skills.length })
  if (path === '/management/compositions/options') return send({ tools: [{ id: 'review_lookup', name: '审批查询' }], skills, libraries: bases, users: [user], roles, models: [] })
  if (path === '/iam/users') return send({ items: [user], total: 1 })
  if (path === '/iam/roles') return send({ roles, permissions })
  if (path === '/iam/audits') return send({ items: [], total: 0 })
  if (path === '/files' && method === 'get') return send({ items: files, total: files.length })
  if (path === '/files' && method === 'post' && body instanceof FormData) {
    const f = body.get('file')
    if (f instanceof File) {
      const item = { ...files[0]!, id: id(), filename: f.name, status: 'draft', updated_at: now() }
      files.push(item); return send(item)
    }
  }
  const fileMatch = path.match(/^\/files\/([^/]+)$/)
  if (fileMatch) {
    const file = files.find(f => f.id === fileMatch[1])
    if (file) { if (method === 'patch') Object.assign(file, body); return send({ file, versions: [], grants: [] }) }
  }
  if (path === '/knowledge/bases' && method === 'get') return send({ items: bases, can_create: true, can_enable_external: false, milvus_configured: false })
  if (path === '/knowledge/bases' && method === 'post') {
    const item = { ...bases[0], ...body, id: id(), revision: 1, documents: [], updated_at: now() }
    bases.push(item); return send(item)
  }
  const baseMatch = path.match(/^\/knowledge\/bases\/([^/]+)$/)
  if (baseMatch) {
    const item = bases.find(b => b.id === baseMatch[1])
    if (item) {
      if (method === 'patch') Object.assign(item, body)
      if (method === 'delete') bases.splice(bases.indexOf(item), 1)
      return send(item)
    }
  }
  if (path === '/studio' && method === 'get') return send([...runs.values()].map(({id,name,status,mode,updated}) => ({id,name,status,mode,updated})))
  const runMatch = path.match(/^\/studio\/([^/]+)$/)
  if (runMatch && runs.has(runMatch[1]!)) return send(runs.get(runMatch[1]!))
  if (path === '/studio/delete') {
    if (body.clear_all) runs.clear()
    else if (Array.isArray(body.ids)) body.ids.forEach((key: string) => runs.delete(key))
    return send({})
  }
  if (method === 'get') {
    if (path === '/data-sources') return send({ items: [], can_manage: true })
    if (path === '/data-sources/metrics') return send({ actions: {} })
    if (path === '/knowledge/traces' || path.includes('/evaluation/')) return send({ items: [] })
    if (path === '/data-sources/connectors') return send({ items: [] })
    if (path.startsWith('/platform/')) return send({ items: [] })
    if (path.includes('review')) return send({ items: [], total: 0 })
  }
  throw new Error('此操作需要连接真实后台，演示环境暂不支持。')
}

export function installDemoChat() {
  const original = window.fetch.bind(window)
  window.fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    if (!url.includes('/api/v1/studio/chat/stream')) return original(input, init)
    const body = JSON.parse(String(init?.body || '{}')) as { text?: string; run_id?: string }
    const question = body.text || ''
    const runId = body.run_id && runs.has(body.run_id) ? body.run_id : id()
    const at = now()
    const answer = '这是演示工作区的模拟回复。你可以在左侧查看 Agent、MCP、Skill、知识库和权限管理。连接真实后端后，工作台可执行实际任务。'
    const run: DemoRun = runs.get(runId) || { id: runId, name: question.slice(0, 32), status: 'completed', mode: 'chat', updated: at, request: question, rev: 1, events: [], state: {pos: 0}, conversation: { id: runId, turns: [] } }
    const steps = ['接收提问', '识别意图', '检查权限', '汇总结果']
    const events = steps.map((label, i) => ({ id: 'step-' + i, label, status: 'completed', elapsed_ms: 0, depth: 0 }))
    run.conversation.turns.push({ id: id(), question, answer, at, start: 0, end: 0 })
    run.updated = at
    runs.set(runId, run)
    const encoder = new TextEncoder()
    const stream = new ReadableStream({
      async start(controller) {
        const emit = (value: unknown) => controller.enqueue(encoder.encode('data: ' + JSON.stringify(value) + '\n\n'))
        for (const event of events) {
          emit({ type: 'progress', event: { ...event, status: 'running' } })
          await new Promise(resolve => setTimeout(resolve, 140))
          emit({ type: 'progress', event: { ...event, elapsed_ms: 140 } })
        }
        emit({ type: 'delta', text: answer })
        emit({ type: 'done', id: runId, metrics: {} })
        controller.close()
      },
    })
    return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } })
  }
}
