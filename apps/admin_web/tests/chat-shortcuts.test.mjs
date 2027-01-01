import assert from 'node:assert/strict'
import { test } from 'node:test'
import { resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'
import { JSDOM } from 'jsdom'

test('composer shortcuts respect current access, IME, selection and submission boundaries', async t => {
  const entry = resolve('src/shortcuts-test.ts')
  const result = await build({
    configFile: false, logLevel: 'error',
    plugins: [vue(), {
      name: 'shortcuts-entry',
      resolveId: id => id === entry ? entry : null,
      load: id => id === entry ? `
        import { createApp, h, reactive } from 'vue'
        import ChatComposer from './components/studio/ChatComposer.vue'
        const state = window.state = reactive({
          modelValue: '', choices: [], busy: false, active: 'current',
          permissions: ['agent:invoke', 'review:read', 'quote:read'],
          threads: [
            { id: 'current', name: '当前会话' },
            { id: 'old', name: '工作台', summary: '深圳客户咨询' },
          ],
        })
        const app = createApp(() => h(ChatComposer, {
          ...state,
          'onUpdate:modelValue': text => state.modelValue = text,
          onHistory: id => window.log('history', id),
          onCatalog: path => window.log('catalog', path),
          onSubmit: () => window.log('submit', state.modelValue),
        }))
        app.mount('#app')
        window.unmount = () => app.unmount()
      ` : null,
    }],
    build: { write: false, lib: { entry, name: 'Shortcuts', formats: ['iife'] } },
  })
  const { window } = new JSDOM('<div id="app"></div>', { runScripts: 'outside-only' })
  t.after(() => { window.unmount(); window.close() })
  const events = []
  window.log = (...args) => events.push(args)
  window.process = { env: { NODE_ENV: 'production' } }
  window.eval((Array.isArray(result) ? result[0] : result).output.find(item => item.type === 'chunk').code)
  const doc = window.document
  const input = doc.querySelector('textarea')
  const options = () => [...doc.querySelectorAll('[role=option]')]
  async function enter(text) {
    input.focus()
    input.value = text
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
    await delay(0)
  }
  async function key(key, extra = {}) {
    input.dispatchEvent(new window.KeyboardEvent('keydown', { key, ...extra, cancelable: true }))
    await delay(0)
  }
  await enter('test@example.com')
  assert.equal(options().length, 0)
  await enter('@')
  assert.equal(options().length, 3)
  assert.doesNotMatch(doc.body.textContent, /当前会话|Skill 目录/)
  await key('Enter', { isComposing: true })
  await key('ArrowDown')
  await key('Enter')
  assert.equal(input.value, '查询报价 quote-')
  await key('Enter')
  assert.equal(doc.querySelector('.send').disabled, true)
  assert.deepEqual(events, [])
  await enter('@review-001')
  await key('Enter')
  assert.equal(input.value, '查询审批单 review-001')
  assert.deepEqual(events, [])
  await key('Enter')
  assert.deepEqual(events.pop(), ['submit', '查询审批单 review-001'])
  await enter('@深圳')
  options()[0].click()
  await delay(0)
  assert.deepEqual(events.pop(), ['history', 'old'])
  assert.equal(input.value, '')
  await enter('@审批')
  window.state.permissions = ['iam:manage']
  await delay(0)
  assert.equal(options().length, 0)
  await key('Enter')
  assert.deepEqual(events, [])
  await key('Escape')
  assert.equal(doc.querySelector('[role=listbox]'), null)
  await enter('@skill')
  await key('Enter')
  assert.match(doc.querySelector('.inline-catalog').textContent, /Skill 目录/)
  assert.deepEqual(events, [])
  window.state.permissions = ['agent:invoke', 'quote:read', 'web:search']
  const kbId = 'a'.repeat(32)
  const agentId = 'asset-' + 'b'.repeat(32)
  const chatId = 'c'.repeat(32)
  window.state.resources = [{ id: kbId, name: '部门资料', kind: 'kb' }, { id: agentId, name: '核对助手', kind: 'agent' }]
  window.state.threads.push({ id: chatId, name: '报价核对', mode: 'chat' })
  await enter('@知识库')
  await key('Enter')
  assert.equal(input.value, '@kb:' + kbId + ' ')
  assert.equal(doc.querySelector('.send').disabled, true)
  await enter('@kb:' + kbId + ' 查询合同')
  await key('Enter')
  assert.deepEqual(events.pop(), ['submit', '@kb:' + kbId + ' 查询合同'])
  await enter('@核对助手')
  await key('Enter')
  assert.equal(input.value, '@agent:' + agentId + ' ')
  const connectorId = 'd'.repeat(32)
  const skillId = 'e'.repeat(32)
  window.state.resources.push({id:connectorId, name:'审批工具', kind:'connector'},
    {id:skillId, name:'简历梳理', kind:'skill'})
  await enter('@审批工具')
  await key('Enter')
  assert.equal(input.value, '@connector:' + connectorId + ' {}')
  assert.deepEqual(events, [])
  await enter('@简历梳理')
  await key('Enter')
  assert.equal(input.value, '@skill:' + skillId + ' ')
  assert.deepEqual(events, [])
  await enter('@引用')
  await key('Enter')
  assert.equal(input.value, '@history:' + chatId)
  await key('Enter')
  assert.deepEqual(events.pop(), ['submit', '@history:' + chatId])
  window.state.resources.push({id:'quote-brief', name:'报价答复', kind:'skill'})
  await enter('@skill')
  await key('Enter')
  ;[...doc.querySelectorAll('.inline-row')].find(row => row.textContent.includes('报价答复')).click()
  await delay(0)
  assert.equal(input.value, '@skill:quote-brief quote-')
  window.state.choices = [{ value: 'a', label: '同意' }]
  await enter('@')
  assert.equal(options().length, 0)
})
