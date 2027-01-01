import assert from 'node:assert/strict'
import { before, test } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { resolve } from 'node:path'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'
import { JSDOM } from 'jsdom'

// Exercise the actual Vue controls. Intercept only transport, without opening a port.
let bundle
before(async () => {
  const entry = resolve('src/knowledge-panels-test.ts')
  const result = await build({
    configFile: false, logLevel: 'error',
    plugins: [vue(), {
      name: 'panel-test-entry',
      resolveId: id => id === entry ? entry : null,
      load: id => id === entry ? `
        import { createApp, h, reactive } from 'vue'
        import ElementPlus from 'element-plus'
        import Search from './views/KnowledgeSearch.vue'
        import Access from './views/KnowledgeAccess.vue'
        import http from './api/http'
        http.defaults.adapter = async config => ({
          data: await window.reply(config.url, config.data && JSON.parse(config.data)),
          status: 200, headers: {}, config
        })
        const base = window.base = reactive(window.fixture)
        const app = createApp(() => h(window.access ? Access : Search, { base }))
        app.use(ElementPlus).mount('#app')
        window.unmount = () => app.unmount()
      ` : null,
    }],
    build: { write: false, lib: { entry, name: 'Panels', formats: ['iife'] } },
  })
  bundle = (Array.isArray(result) ? result[0] : result).output.find(item => item.type === 'chunk').code
})

async function mount(t, access, reply) {
  const { window } = new JSDOM('<div id="app"></div>', {
    url: 'http://localhost/', runScripts: 'outside-only', pretendToBeVisual: true,
  })
  window.process = { env: { NODE_ENV: 'production' } }
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
  window.fixture = { id: 'a', manage: true, documents: [
    { id: 'd1', name: '报价表新草稿', active: 1, versions: [{ version: 1, filename: '报价表' }] },
    { id: 'd2', name: '合约', active: 2, versions: [] },
    { id: 'd3', name: '未发布', active: null, versions: [] },
  ] }
  window.access = access
  window.reply = reply
  window.eval(bundle)
  t.after(() => { window.unmount(); window.close() })
  await delay(20)
  const doc = window.document
  async function choose(label, option) {
    const input = doc.querySelector('[aria-label="' + label + '"]')
    input.closest('.el-select__wrapper').click()
    await delay(30)
    const options = doc.getElementById(input.getAttribute('aria-controls'))
    const item = [...options.querySelectorAll('li')].find(li => li.textContent.trim() === option)
    assert.ok(item, 'Missing ' + option)
    item.click()
    await delay(20)
  }
  async function submit() {
    doc.querySelector('form').dispatchEvent(new window.Event('submit', { cancelable: true }))
    await delay(20)
  }
  return { doc, window, choose, submit, text: () => doc.getElementById('app').textContent }
}

test('search exposes measured stages, clears stale evidence and scores only labelled questions', async t => {
  const calls = []
  const hit = {
    filename: '报价表', document_id: 'd1', version: 1, index: 0, page: 2, text: '实际费用',
    lexical_rank: 2, vector_rank: null, rank_before: 2, rank_after: 1,
    lexical_score: 0.9, fusion_score: 0.3, score: 0.5,
  }
  const { doc, window, choose, submit, text } = await mount(t, false, (url, body) => {
    if (url.endsWith('/evaluations')) return { items: [] }
    calls.push({ url, body })
    return {
      hits: [hit], candidates: [hit], steps: [{ name: '融合', ms: 1.23, detail: '去重' }],
      answer: '费用', trace_id: 'test', total_ms: 9, metrics: body.expected_ids ? { precision: 1, recall: 0.5, mrr: 1 } : null,
    }
  })
  const query = doc.querySelector('[aria-label="检索问题"]')
  query.value = '费用'
  query.dispatchEvent(new window.Event('input', { bubbles: true }))
  await delay(10)
  await submit()
  assert.equal(calls[0].url, '/knowledge/bases/a/search')
  assert.equal(calls[0].body.expected_ids, undefined)
  assert.equal(doc.querySelector('form + section .answer').textContent, '费用')
  assert.equal(doc.querySelectorAll('details.diagnostics').length, 2)
  for (const panel of doc.querySelectorAll('details.tuning, details.diagnostics, details.labels')) {
    assert.equal(panel.open, false)
    panel.querySelector('summary').click()
    assert.equal(panel.open, true)
  }
  assert.match(text(), /1.23 ms/)
  assert.match(text(), /实际费用/)
  assert.doesNotMatch(text(), /Recall@/)
  await choose('本题应命中的文档', '报价表 · v1')
  await choose('本题应命中的文档', '合约 · v2')
  await submit()
  assert.deepEqual([...calls[1].body.expected_ids], ['d1', 'd2'])
  assert.match(text(), /Recall@5 50.0%/)
  assert.match(text(), /Precision@5 100.0%/)
  window.base.id = 'b'
  window.base.manage = false
  await delay(20)
  assert.doesNotMatch(text(), /实际费用|相关性标注|Recall@/)
  assert.equal(query.value, '')
})

test('only current corpus runs can restore questions, annotations and all ranking settings', async t => {
  const row = {
    trace_id: 'run', created_at: '2026-01-01T00:00:00Z', query: '合同金额',
    parameters: { mode: 'keyword', top_k: 3, recall_k: 8, rerank: false, expected_ids: ['d2'] },
    versions: { d1: 1, d2: 2 }, metrics: { precision: 0.25, recall: 1, mrr: 0.5 }, total_ms: 14,
  }
  let search
  let historyCalls = 0
  const { doc, text, submit } = await mount(t, false, (url, body) => {
    if (url.endsWith('/evaluations')) {
      historyCalls++
      return { items: [
        row, { ...row, query: '其他问题', trace_id: 'other' },
        { ...row, query: '旧版信息', trace_id: 'old', versions: { d1: 1, d2: 1 } },
      ] }
    }
    search = body
    return { hits: [], candidates: [], steps: [], answer: '', trace_id: 'new', total_ms: 9, metrics: row.metrics }
  })
  assert.equal(historyCalls, 0)
  doc.querySelector('.evaluations > summary').click()
  await delay(30)
  assert.equal(historyCalls, 1)
  assert.match(text(), /其他问题/)
  assert.doesNotMatch(text(), /旧版信息/)
  const restore = [...doc.querySelectorAll('button')].find(b => b.textContent.trim() === '回填')
  restore.click()
  await delay(20)
  assert.doesNotMatch(text(), /其他问题/)
  await submit()
  assert.deepEqual(JSON.parse(JSON.stringify(search)), { query: row.query, ...row.parameters })
})

test('preview applies explicit denial across personal, department and role grants and updates a rule by revision', async t => {
  const data = {
    revision: 3, can_organize: false,
    users: [{ id: 'u', name: '张三', roles: ['reader'], can_search: true }],
    departments: [{ id: 'dept', name: '设计部', members: ['u'] }],
    roles: [{ id: 'reader', name: '读者' }],
    rules: [
      { document_id: null, kind: 'role', subject: 'reader', effect: 'allow' },
      { document_id: 'd1', kind: 'department', subject: 'dept', effect: 'deny' },
      { document_id: 'd1', kind: 'user', subject: 'u', effect: 'allow' },
    ],
  }
  let saved
  const { choose, text, submit } = await mount(t, true, (_, body) => {
    if (body) saved = body
    return data
  })
  await choose('预览用户', '张三')
  assert.match(text(), /可检索 1 \/ 2 份/)
  assert.match(text(), /报价表 · v1拒绝文档 · 部门 · 设计部/)
  assert.match(text(), /合约 · v2允许整库 · 角色 · 读者/)
  assert.doesNotMatch(text(), /更新部门|新建部门/)
  await choose('授权范围', '报价表')
  await choose('对象类型', '部门')
  await choose('授权对象', '设计部')
  await submit()
  assert.equal(saved.revision, 3)
  assert.equal(saved.rules.length, 3)
  assert.equal(saved.rules.find(item => item.kind === 'department').effect, 'allow')
})

test('department management submits the complete membership only after confirmation', async t => {
  const data = {
    revision: 3, can_organize: true,
    users: [{ id: 'u', name: '张三' }, { id: 'v', name: '李四' }],
    departments: [{ id: 'dept', name: '设计部', members: ['u'] }],
    roles: [], rules: [],
  }
  let saved
  const { choose, doc } = await mount(t, true, (url, body) => {
    if (body) saved = { url, body }
    return data
  })
  await choose('选择部门', '设计部 · 1 人')
  await choose('部门成员', '李四')
  const button = label => [...doc.querySelectorAll('button')].find(b => b.textContent.trim() === label)
  button('更新部门').click()
  await delay(100)
  assert.equal(saved, undefined)
  button('保存').click()
  await delay(30)
  assert.equal(saved.url, '/knowledge/bases/a/departments')
  assert.equal(saved.body.id, 'dept')
  assert.equal(saved.body.name, '设计部')
  assert.deepEqual([...saved.body.members], ['u', 'v'])
})
