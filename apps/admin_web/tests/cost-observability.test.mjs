import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import { test } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { JSDOM } from 'jsdom'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'

test('clicking a conversation fetches its cost records and clearing restores the tenant view', async t => {
  const entry = resolve('src/cost-observability-test.ts')
  const built = await build({
    configFile: false, logLevel: 'error',
    plugins: [vue(), {
      name: 'cost-observability-test-entry',
      resolveId: id => id === entry ? entry : null,
      load: id => id === entry ? `
        import { createApp } from 'vue'
        import ElementPlus from 'element-plus'
        import CostObservability from './views/CostObservability.vue'
        import http from './api/http'
        http.defaults.adapter = async config => ({
          data: window.reply(config.params), status: 200, headers: {}, config
        })
        const app = createApp(CostObservability)
        app.use(ElementPlus).mount('#app')
        window.unmount = () => app.unmount()
      ` : null,
    }],
    build: { write: false, lib: { entry, name: 'CostView', formats: ['iife'] } },
  })
  const bundle = (Array.isArray(built) ? built[0] : built).output.find(item => item.type === 'chunk').code
  const { window } = new JSDOM('<div id="app"></div>', {
    url: 'http://localhost/', runScripts: 'outside-only', pretendToBeVisual: true,
  })
  window.process = { env: { NODE_ENV: 'production' } }
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
  const calls = []
  const id = 'a'.repeat(32)
  window.reply = params => {
    calls.push({ ...params })
    return {
      summary: { conversations: 1 }, daily: [], stages: [], records: [],
      conversations: [{ id, title: '评测对话' }],
    }
  }
  window.eval(bundle)
  t.after(() => { window.unmount(); window.close() })
  await delay(50)

  const row = [...window.document.querySelectorAll('tbody tr')].find(el => el.textContent.includes('评测对话'))
  assert.ok(row)
  row.click()
  await delay(50)
  const clear = [...window.document.querySelectorAll('button')].find(el => el.textContent.includes('清除筛选'))
  assert.ok(clear)
  clear.click()
  await delay(50)
  assert.deepEqual(calls, [{ days: 7 }, { days: 7, conversation_id: id }, { days: 7 }])

  window.reply = () => ({
    summary: {}, daily: [], stages: [], records: [],
    conversations: Array.from({ length: 12 }, (_, i) => ({
      id: String(i), title: '对话 ' + (i + 1), last_activity: '2027-01-' + String(i + 1).padStart(2, '0') + 'T00:00:00Z',
    })),
  })
  const refresh = [...window.document.querySelectorAll('button')].find(el => el.textContent.trim() === '刷新')
  assert.ok(refresh)
  refresh.click()
  await delay(100)
  const card = [...window.document.querySelectorAll('.el-card')].find(el => el.querySelector('h2')?.textContent === '对话明细')
  assert.ok(card)
  const titles = () => [...card.querySelectorAll('tbody tr')].map(row => row.querySelector('td')?.textContent.trim())
  assert.equal(titles().length, 10)
  assert.equal(titles()[0], '对话 12')
  const next = card.querySelector('.btn-next')
  assert.ok(next)
  next.click()
  await delay(50)
  assert.deepEqual(titles(), ['对话 2', '对话 1'])
})
