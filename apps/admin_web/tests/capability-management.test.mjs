import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { before, test } from 'node:test'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'
import { JSDOM, VirtualConsole } from 'jsdom'

// Mount the actual compiled application. The API is isolated to this test server.
let bundle
const menuDefaults = [
  ['studio', null, '工作台', '/studio'], ['reviews', null, '审批中心', '/reviews'],
  ['files', null, '文件与附件', '/files'], ['knowledge', null, '数据与知识库', '/knowledge'],
  ['catalog', null, '能力目录', null], ['agents', 'catalog', 'Agent 中心', '/catalog/agents'],
  ['mcp', 'catalog', 'MCP 目录', '/catalog/mcp'], ['skills', 'catalog', 'Skill 目录', '/catalog/skills'],
  ['users', null, '用户管理', '/catalog/users'], ['roles', null, '角色管理', '/catalog/roles'],
  ['permissions', null, '权限管理', '/catalog/permissions'], ['menus', null, '菜单管理', '/catalog/menus'],
  ['audits', null, '审计管理', '/catalog/audits'],
]
const menuRoutes = menuDefaults.filter(n => n[3]).map(n => ({ label: n[2], path: n[3] }))
const user = {
  user_id: 'u1', username: '目录管理员', tenant_id: 'tenant-test',
  roles: ['iam_admin'], permissions: ['iam:manage', 'agent:invoke', 'review:read', 'review:approve'],
}
const agent = {
  id: 'secure-review', name: '审批助手', description: '审批流程说明',
  capability: 'review', protocol: 'langgraph', version: '1.0', enabled: true, managed: false,
}
const role = { code: 'iam_admin', name: '租户管理员', permissions: ['iam:manage'] }
const permission = { code: 'iam:manage', name: '权限管理' }

before(async () => {
  const result = await build({
    configFile: false, plugins: [vue()], logLevel: 'error',
    build: {
      write: false, cssCodeSplit: false,
      lib: { entry: resolve('src/main.ts'), name: 'AdminApp', formats: ['iife'] },
    },
  })
  bundle = (Array.isArray(result) ? result[0] : result).output.find(item => item.type === 'chunk').code
})

async function waitFor(check, message, timeout = 5000) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    if (await check()) return
    await delay(25)
  }
  throw new Error(message)
}

async function mount(path = '/studio', isAdmin = true) {
  const calls = []
  const errors = []
  const agents = [{ ...agent }]
  let composed
  let navigation = menuDefaults.map(([id, parent_id, label, path]) => ({ id, parent_id, label, path, enabled: true }))
  const server = createServer(async (req, res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    const url = new URL(req.url, 'http://localhost').pathname
    calls.push({ method: req.method, path: url, body: body ? JSON.parse(body) : null })
    const reply = (value, status = 200) => {
      res.writeHead(status, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(value))
    }
    if (url === '/api/v1/platform/providers') return reply({ items: [{id:'builtin', kind:'mcp', allowed:['lookup']}] })
    if (url === '/api/v1/platform/registrations') return reply({ items: [{id:'a'.repeat(32), provider:'builtin',
      name:'lookup', kind:'mcp', enabled:true, description:'查询', schema:{type:'object'}}] })
    if (url === '/api/v1/platform/skills') return reply({items:[]})
    if (url === '/api/v1/platform/plan/discover') return reply({tasks:[{
      id:'n1', capability_id:'a'.repeat(32), arguments:{}, dependencies:[], bindings:{}
    }]})
    if (url === '/api/v1/platform/templates') return reply(req.method === 'POST'
      ? {id:'template-1', name:'测试模板'} : {items:[]})
    if (url === '/api/v1/platform/models' || url === '/api/v1/platform/runs' || url === '/api/v1/platform/evidence') return reply({items:[]})
    if (url === '/api/v1/auth/me') return reply({ user: isAdmin ? user : { ...user, roles: [], permissions: [] } })
    if (url === '/api/v1/management/compositions/options') return reply({
      tools: [{ id: 'get_case_review', name: '审批单查询' }], skills: [], libraries: [], users: [], roles: [], models: [] })
    if (url === '/api/v1/management/compositions' && req.method === 'POST') {
      const { definition } = JSON.parse(body)
      const id = 'asset-' + 'a'.repeat(32)
      composed = { id, owner_id: 'u1', revision: 1, latest: 1, active: null, enabled: false, candidate: null,
        canary_percent: 0, versions: [{ version: 1, definition, tested: false, published: false }], receipts: [] }
      agents.push({ ...agent, id, name: definition.name, kind: 'composition', managed: false, enabled: false, version: '0' })
      return reply(composed, 201)
    }
    if (composed && url === '/api/v1/management/compositions/' + composed.id) return reply(composed)
    if (composed && url === '/api/v1/management/compositions/' + composed.id + '/test') {
      composed.revision++; composed.versions[0].tested = true
      return reply({ detail: composed, answer: 'review-001 已查到', passed: true })
    }
    if (composed && url === '/api/v1/management/compositions/' + composed.id + '/release') {
      composed.revision++; composed.active = 1; composed.enabled = true; composed.versions[0].published = true
      Object.assign(agents.find(a => a.id === composed.id), { enabled: true, version: '1' })
      return reply(composed)
    }
    if (url === '/api/v1/management/agents' && req.method === 'POST') {
      const fields = JSON.parse(body)
      const created = { ...agent, ...fields, id: 'managed-test', managed: true }
      agents.push(created)
      return reply(created, 201)
    }
    if (url === '/api/v1/management/agents') return reply({ total: agents.length, items: agents })
    if (url === '/api/v1/management/agents/templates') return reply({ items: [agent] })
    if (url === '/api/v1/management/agents/managed-test' && ['PATCH', 'DELETE'].includes(req.method)) {
      Object.assign(agents[1], req.method === 'DELETE' ? { enabled: false } : JSON.parse(body))
      return reply(agents[1])
    }
    if (url === '/api/v1/lab/mcp/tools') return reply({
      total: 1, items: [{ agent_id: 'secure-review', status: 'available', tools: [
        { name: 'review_lookup', description: '查询审批详情', input_schema: { type: 'object', properties: { review_id: { type: 'string' } } } },
      ] }],
    })
    if (url === '/api/v1/management/skills') return reply({ total: 1, items: [
      { name: 'review-skill', description: '审批技能说明', agents: ['secure-review'], source: 'skills/review-skill/SKILL.md', available: true, trusted_sha256: 'abc123' },
    ] })
    if (url === '/api/v1/iam/users') return reply({ total: 1, items: [
      { user_id: 'u1', username: '目录管理员', tenant_id: 'tenant-test', is_active: true, roles: ['iam_admin'], permissions: ['iam:manage'] },
    ] })
    if (url === '/api/v1/iam/roles') return reply({ roles: [role], permissions: [permission] })
    if (url === '/api/v1/iam/audits') return reply({ total: 0, items: [] })
    if (url === '/api/v1/management/navigation') {
      if (req.method === 'PUT') navigation = JSON.parse(body).items
      return reply({ items: navigation, routes: menuRoutes })
    }
    if (url === '/api/v1/agents') return reply({ total: agents.length, items: agents.filter(a => a.enabled) })
    return reply({ detail: 'Unexpected test request' }, 404)
  })
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve) })
  const origin = 'http://127.0.0.1:' + server.address().port
  const virtualConsole = new VirtualConsole()
  virtualConsole.on('jsdomError', error => errors.push(error.message))
  const dom = new JSDOM('<div id="app"></div>', {
    url: origin + path, runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole,
  })
  const window = dom.window
  window.process = { env: { NODE_ENV: 'production' } }
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  window.localStorage.setItem('admin_access_token', 'test-only')
  window.eval(bundle)
  await waitFor(() => window.document.querySelector('.el-menu'), 'authenticated layout did not render')
  return {
    window, document: window.document, calls, errors,
    async close() {
      window.document.querySelector('#app')?.__vue_app__?.unmount()
      await delay(350)
      window.close()
      server.closeAllConnections()
      await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
    },
  }
}

function menuItem(document, label) {
  return [...document.querySelectorAll('.el-menu-item')].find(item => item.textContent.trim() === label)
}

async function navigate(app, label) {
  const item = menuItem(app.document, label)
  assert.ok(item, 'Missing menu item ' + label)
  item.click()
  await delay(100)
}

function button(document, label, scope = document) {
  return [...scope.querySelectorAll('button')].find(item => item.textContent.trim() === label)
}

function setValue(window, input, value) {
  assert.ok(input, 'Input not found')
  input.value = value
  input.dispatchEvent(new window.Event('input', { bubbles: true }))
}

test('catalog navigation, tables, and tenant agent actions', { timeout: 45000 }, async () => {
  const app = await mount()
  try {
    const catalog = [...app.document.querySelectorAll('.el-sub-menu')].find(el => el.querySelector('.el-sub-menu__title')?.textContent.trim() === '能力目录')
    assert.ok(catalog, 'Capability submenu missing')
    assert.deepEqual([...catalog.querySelectorAll('.el-menu-item')].map(el => el.textContent.trim()), ['Agent 中心', 'MCP 目录', 'Skill 目录'])
    for (const label of ['用户管理', '角色管理', '权限管理', '菜单管理', '审计管理']) {
      assert.ok(menuItem(app.document, label), 'Missing top-level ' + label)
      assert.ok(!catalog.contains(menuItem(app.document, label)), 'Unexpected nested ' + label)
    }
    const pages = [
      ['Agent 中心', 'agents', '审批助手'],
      ['MCP 目录', 'mcp', 'review_lookup'],
      ['Skill 目录', 'skills', 'review-skill'],
      ['用户管理', 'users', '目录管理员'],
      ['角色管理', 'roles', '租户管理员'],
      ['权限管理', 'permissions', 'iam:manage'],
      ['菜单管理', 'menus', 'Agent 中心'],
      ['审计管理', 'audits', null],
    ]
    for (const [label, key, sample] of pages) {
      await navigate(app, label)
      await waitFor(() => app.window.location.pathname === '/catalog/' + key, 'Wrong route for ' + label)
      if (sample) await waitFor(() => app.document.body.textContent.includes(sample), 'Missing data on ' + label)
      if (key === 'mcp') {
        const row = [...app.document.querySelectorAll('tr.el-table__row')].find(el => el.textContent.includes('review_lookup'))
        assert.ok(row, 'MCP tool row missing')
        row.querySelector('td:not(:first-child)').click()
        await waitFor(() => app.document.querySelector('.expanded pre')?.textContent.includes('review_id'), 'MCP schema did not expand')
        assert.ok(app.document.querySelector('.expanded')?.textContent.includes('查询审批详情'))
        row.querySelector('td:not(:first-child)').click()
        await waitFor(() => !app.document.querySelector('.expanded'), 'MCP row did not collapse')
      }
      if (key === 'menus') {
        const down = button(app.document, '下移')
        assert.ok(down, 'Menu ordering controls missing')
        down.click()
        await waitFor(() => !button(app.document, '保存设置')?.disabled, 'Menu changes not marked dirty')
        button(app.document, '保存设置').click()
        await waitFor(() => app.calls.some(c => c.method === 'PUT' && c.path === '/api/v1/management/navigation'), 'Menu order was not saved')
        const saved = app.calls.find(c => c.method === 'PUT' && c.path === '/api/v1/management/navigation').body.items
        assert.deepEqual(saved.slice(0, 2).map(item => item.id), ['reviews', 'studio'])
        const addNode = async (scope, name) => {
          button(app.document, scope ? '添加子菜单' : '添加一级菜单', scope || app.document).click()
          await waitFor(() => app.document.querySelector('.el-dialog input'), 'Menu editor missing')
          const dialog = app.document.querySelector('.el-dialog')
          setValue(app.window, dialog.querySelector('input'), name)
          button(app.document, '确定', dialog).click()
          await waitFor(() => !app.document.querySelector('.el-dialog input')?.offsetParent ||
            !app.document.querySelector('.el-overlay-dialog'), 'Menu editor did not close')
          const next = app.document.querySelector('.el-pagination .btn-next')
          if (next && !next.disabled) next.click()
          await waitFor(() => [...app.document.querySelectorAll('tr.el-table__row')].some(r => r.textContent.includes(name)), 'Menu node missing')
        }
        await addNode(null, '业务目录')
        const findRow = name => [...app.document.querySelectorAll('tr.el-table__row')].find(r => r.textContent.includes(name))
        await addNode(findRow('业务目录'), '二级目录')
        await addNode(findRow('二级目录'), '三级页面')
        assert.equal(button(app.document, '添加子菜单', findRow('三级页面')), undefined)
        button(app.document, '保存设置').click()
        await waitFor(() => app.calls.filter(c => c.method === 'PUT' && c.path === '/api/v1/management/navigation').length >= 2, 'Nested menu was not saved')
        const latest = app.calls.filter(c => c.method === 'PUT' && c.path === '/api/v1/management/navigation').at(-1).body.items
        const parent = latest.find(n => n.label === '业务目录')
        const child = latest.find(n => n.label === '二级目录')
        assert.equal(child.parent_id, parent.id)
        assert.equal(latest.find(n => n.label === '三级页面').parent_id, child.id)
      }
    }
    await navigate(app, 'Agent 中心')
    await waitFor(() => button(app.document, '添加 Agent'), 'Add action missing')
    button(app.document, '添加 Agent').click()
    await waitFor(() => app.document.querySelector('.el-dialog input'), 'Agent editor did not open')
    const dialog = app.document.querySelector('.el-dialog')
    setValue(app.window, dialog.querySelector('input'), '自建测试助手')
    setValue(app.window, dialog.querySelector('textarea'), '自建说明')
    dialog.querySelector('.el-select').click()
    await waitFor(() => [...app.document.querySelectorAll('.el-select-dropdown__item')].find(el => el.textContent.trim() === '审批助手'), 'Template option missing')
    ;[...app.document.querySelectorAll('.el-select-dropdown__item')].find(el => el.textContent.trim() === '审批助手').click()
    button(app.document, '保存', dialog).click()
    await waitFor(() => app.calls.some(c => c.method === 'POST' && c.path === '/api/v1/management/agents'), 'Create was not sent')
    assert.deepEqual(app.calls.find(c => c.method === 'POST' && c.path === '/api/v1/management/agents').body,
      { name: '自建测试助手', description: '自建说明', template_id: 'secure-review' })
    await waitFor(() => app.document.body.textContent.includes('自建测试助手'), 'Created agent missing from table')
    const row = [...app.document.querySelectorAll('tr')].find(el => el.textContent.includes('自建测试助手'))
    assert.ok(row)
    button(app.document, '删除', row).click()
    await waitFor(() => button(app.document, '确定'), 'Confirmation missing')
    button(app.document, '确定').click()
    await waitFor(() => app.calls.some(c => c.method === 'DELETE' && c.path === '/api/v1/management/agents/managed-test'), 'Delete was not sent')
    await waitFor(() => [...app.document.querySelectorAll('tr')].some(el => el.textContent.includes('自建测试助手') && button(app.document, '恢复', el)), 'Restore action missing')
    assert.deepEqual(app.errors, [])
  } finally { await app.close() }
})

test('non-admin cannot open catalog routes or see its menu', { timeout: 15000 }, async () => {
  const app = await mount('/catalog/agents', false)
  try {
    await waitFor(() => app.window.location.pathname === '/studio', 'Catalog route guard did not redirect')
    assert.equal(menuItem(app.document, 'Agent 中心'), undefined)
    assert.ok(!app.calls.some(call => call.path.startsWith('/api/v1/management/') && call.path !== '/api/v1/management/navigation'))
    assert.deepEqual(app.errors, [])
  } finally { await app.close() }
})

test('composition editor creates, tests and publishes a real-version contract', { timeout: 45000 }, async () => {
  const app = await mount('/catalog/agents')
  try {
    await waitFor(() => button(app.document, '创建编排 Agent'), 'Composition entry absent')
    button(app.document, '创建编排 Agent').click()
    await waitFor(() => app.document.querySelector('.composition .el-form input'), 'Editor did not load')
    const drawer = app.document.querySelector('.composition')
    setValue(app.window, drawer.querySelector('.el-form input'), '审批组合测试')
    const item = [...drawer.querySelectorAll('.el-form-item')].find(el => el.textContent.includes('MCP 工具'))
    item.querySelector('.el-select').click()
    await waitFor(() => [...app.document.querySelectorAll('.el-select-dropdown__item')].find(el => el.textContent.includes('get_case_review')), 'Tool missing')
    ;[...app.document.querySelectorAll('.el-select-dropdown__item')].find(el => el.textContent.includes('get_case_review')).click()
    await waitFor(() => !button(app.document,'保存新版本',drawer)?.disabled, 'Save disabled')
    button(app.document,'保存新版本',drawer).click()
    await waitFor(() => drawer.textContent.includes('待测试'), 'Draft not shown')
    const request = app.calls.find(c=>c.method==='POST' && c.path==='/api/v1/management/compositions')
    assert.equal(request.body.definition.name,'审批组合测试')
    assert.deepEqual(request.body.definition.tools,['get_case_review'])
    assert.equal(button(app.document,'发布',drawer).disabled,true)
    setValue(app.window,drawer.querySelector('textarea[placeholder^="例如："]'),'查询 review-001')
    setValue(app.window,drawer.querySelector('textarea[placeholder^="可选断言"]'),'review-001')
    await waitFor(()=>!button(app.document,'真实测试 v1',drawer)?.disabled,'Test button stayed disabled')
    button(app.document,'真实测试 v1',drawer).click()
    await waitFor(()=>drawer.textContent.includes('review-001 已查到'),'Test output missing')
    const tested = app.calls.find(c=>c.path.endsWith('/test'))
    assert.deepEqual(tested.body,{expected:1,version:1,text:'查询 review-001',expected_text:['review-001']})
    await waitFor(()=>!button(app.document,'发布',drawer)?.disabled,'Publish button stayed disabled')
    button(app.document,'发布',drawer).click()
    await waitFor(()=>button(app.document,'确定'),'Publish confirmation missing')
    button(app.document,'确定').click()
    await waitFor(()=>drawer.textContent.includes('正式 v1'),'Published version missing')
    assert.equal(app.calls.find(c=>c.path.endsWith('/release')).body.expected,2)
  } finally { await app.close() }
})

test('platform workbench opens and prepares a manual durable plan', {timeout: 20000}, async () => {
  const app = await mount('/catalog/agents')
  try {
    await waitFor(() => button(app.document, '平台治理工作台'), 'Platform entry missing')
    button(app.document, '平台治理工作台').click()
    await waitFor(() => app.calls.some(c => c.path === '/api/v1/platform/registrations'), 'Registrations not loaded')
    await waitFor(() => [...app.document.querySelectorAll('.el-tabs__item')].some(el => el.textContent.trim() === '动态编排'), 'Planner tab missing')
    const tab = [...app.document.querySelectorAll('.el-tabs__item')].find(el => el.textContent.trim() === '动态编排')
    tab.click()
    await waitFor(() => button(app.document, '手动创建计划'), 'Manual plan action missing')
    assert.deepEqual(app.errors, [])
  } finally { await app.close() }
})

test('automatic plan displays a dependency preview', {timeout: 20000}, async () => {
  const app = await mount('/catalog/agents')
  try {
    await waitFor(() => button(app.document, '平台治理工作台'), 'Platform entry missing')
    button(app.document, '平台治理工作台').click()
    await waitFor(() => [...app.document.querySelectorAll('.el-tabs__item')]
      .some(el => el.textContent.trim() === '动态编排'), 'Planner tab missing')
    ;[...app.document.querySelectorAll('.el-tabs__item')].find(el => el.textContent.trim() === '动态编排').click()
    await waitFor(() => button(app.document, '自动发现并规划'), 'Discovery action missing')
    const input = app.document.querySelector('#pane-planner textarea')
    setValue(app.window, input, '查询项目')
    await waitFor(() => !button(app.document, '自动发现并规划').disabled, 'Discovery action remained disabled')
    button(app.document, '自动发现并规划').click()
    await waitFor(() => app.document.querySelector('.graph-group .node'), 'Plan graph missing: ' +
      JSON.stringify(app.calls.map(c=>c.path)))
    assert.ok(app.calls.some(c => c.path === '/api/v1/platform/plan/discover'))
    assert.deepEqual(app.errors, [])
  } finally { await app.close() }
})
