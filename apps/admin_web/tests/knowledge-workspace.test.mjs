import assert from 'node:assert/strict'
import { test } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { resolve } from 'node:path'
import { JSDOM } from 'jsdom'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'

test('knowledge center opens independently, polls uploads, requires edit reasons and protects draft actions', async t => {
  const entry = resolve('src/workspace-test.ts')
  const result = await build({
    configFile: false, logLevel: 'error',
    plugins: [vue(), {
      name: 'workspace-test-entry',
      resolveId: id => id === entry ? entry : null,
      load: id => id === entry ? `
        import { createApp } from 'vue'
        import { createPinia } from 'pinia'
        import { createMemoryHistory, createRouter } from 'vue-router'
        import ElementPlus from 'element-plus'
        import KnowledgeCenter from './views/KnowledgeCenter.vue'
        import http from './api/http'
        http.defaults.adapter = async config => ({
          data: await window.reply(config), status: 200, headers: {}, config
        })
        const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: KnowledgeCenter }] })
        const app = createApp(KnowledgeCenter)
        app.use(createPinia()).use(router).use(ElementPlus).mount('#app')
        window.unmount = () => app.unmount()
      ` : null,
    }],
    build: { write: false, lib: { entry, name: 'Workspace', formats: ['iife'] } },
  })
  const bundle = (Array.isArray(result) ? result[0] : result).output.find(item => item.type === 'chunk').code
  const { window } = new JSDOM('<div id="app"></div>', {
    url: 'http://localhost/', runScripts: 'outside-only', pretendToBeVisual: true,
  })
  window.process = { env: { NODE_ENV: 'production' } }
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
  const base = { id: 'b', name: '摄影报价', manage: true, model: 'local-ngram-512-v1', visibility: '私有' }
  const v1 = { version: 1, filename: '价格.md', author: '经理', status: 'draft', count: 1,
    steps: [{ name: '切分文本', status: 'done', ms: 12, detail: '1 段' }],
    size: 500, overlap: 50, strategy: 'parent_child', edits: {} }
  const doc = { id: 'd', name: v1.filename, latest: 1, active: null, versions: [v1], status: 'draft' }
  const calls = []
  let polls = 0, upload, rebuilt
  window.reply = ({ method, url, data }) => {
    calls.push([method, url])
    if (url.startsWith('/data-sources')) return { items: [], can_manage: false }
    if (url.startsWith('/knowledge/evaluation/') || url === '/knowledge/traces') return { items: [] }
    if (url === '/knowledge/bases') return { items: [base], can_create: true }
    if (url.endsWith('/documents')) { upload = data; return {} }
    if (url.endsWith('/chunks')) return { items: [{ index: 0, page: 1, original: '半天 800 元', text: '半天 800 元' }] }
    if (url.endsWith('/rebuild')) { rebuilt = JSON.parse(data); return {} }
    if (url.endsWith('/b')) {
      if (!upload) return { ...base, documents: [] }
      const running = polls++ === 0
      return { ...base, documents: [running ? { ...doc, status: 'running' } : doc] }
    }
    throw new Error('Unexpected URL ' + url)
  }
  window.eval(bundle)
  t.after(() => { window.unmount(); window.close() })
  const document = window.document
  const button = text => [...document.querySelectorAll('button')].find(b => b.textContent.trim() === text)
  async function waitFor(check, label) {
    for (let i = 0; i < 120; i++) {
      if (check()) return
      await delay(25)
    }
    assert.fail('Missing ' + label + ' in ' + document.body.textContent.slice(-500))
  }
  function set(input, text) {
    input.value = text
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
  }
  await waitFor(() => button('进入'), 'knowledge list')
  assert.deepEqual(calls, [['get', '/knowledge/bases']])
  button('进入').click()
  await waitFor(() => document.querySelector('input[type=file]'), 'upload control')
  const input = document.querySelector('input[type=file]')
  Object.defineProperty(input, 'files', { value: [new window.File(['半天 800 元'], v1.filename)] })
  input.dispatchEvent(new window.Event('change'))
  await waitFor(() => document.body.textContent.includes('自动刷新'), 'running stage')
  assert.equal(upload.get('file').name, v1.filename)
  assert.equal(upload.get('size'), '500')
  assert.equal(upload.get('strategy'), 'parent_child')
  assert.equal(upload.has('document_id'), false)
  await waitFor(() => button('预览发布'), 'draft after polling')
  assert.equal(polls, 2)
  button('预览发布').click()
  await waitFor(() => button('修订切片'), 'draft chunks')
  assert.equal(button('发布 v1').disabled, false)
  button('修订切片').click()
  await waitFor(() => document.querySelector('.review textarea'), 'chunk editor')
  set(document.querySelector('.review textarea'), '半天 880 元')
  await delay(20)
  assert.equal(button('发布 v1').disabled, true)
  assert.equal(button('重建新版本').disabled, true)
  set(document.querySelector('input[placeholder^=修订原因]'), '更正报价')
  await delay(20)
  button('重建新版本').click()
  await waitFor(() => rebuilt, 'rebuild request')
  assert.deepEqual(rebuilt, { expected: 1, version: 1, size: 500, overlap: 50, strategy: 'parent_child',
    edits: { 0: '半天 880 元' }, reason: '更正报价' })
  base.manage = false
  button('刷新').click()
  await waitFor(() => !button('上传文档'), 'permission refresh')
  assert.equal(button('预览发布'), undefined)
  assert.equal(document.querySelector('.review'), null)
  const tabs = [...document.querySelectorAll('[role=tab]')]
  assert.deepEqual(tabs.map(tab => tab.textContent.trim()), ['知识库', '数据问答', '数据源目录'])
  tabs[2].click()
  await waitFor(() => calls.some(([, url]) => url === '/data-sources/catalog'), 'source data')
  assert.ok(!calls.some(([, url]) => url.includes('/evaluation/')))
  document.querySelector('.source-switch input[value=search]').click()
  await waitFor(() => button('查看连接与授权'), 'file retrieval')
  await delay(25)
  document.querySelector('.source-switch input[value=evaluation]').click()
  await waitFor(() => calls.some(([, url]) => url === '/knowledge/traces'), 'file evaluation')
})
