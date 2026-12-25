import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'

const webPort = 15373
const debugPort = 19292

async function waitFor(fn, message, timeout = 15000) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    try { const result = await fn(); if (result) return result } catch {}
    await delay(100)
  }
  throw new Error(message)
}

test('file center displays queued and completed async audit results', { timeout: 45000 }, async () => {
  const profile = await mkdtemp(join(tmpdir(), 'filecenter-chrome-'))
  const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(webPort), '--bypass-lock'], { stdio: 'ignore' })
  const chrome = spawn(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
    '--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-gpu',
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`, 'about:blank',
  ], { stdio: 'ignore' })
  let socket
  try {
    await waitFor(async () => (await fetch(`http://127.0.0.1:${webPort}/`)).ok, 'Vite failed to start')
    const targets = await waitFor(async () => (await fetch(`http://127.0.0.1:${debugPort}/json`)).json(), 'Chrome failed to start')
    const target = targets.find((item) => item.type === 'page')
    assert.ok(target)
    socket = new WebSocket(target.webSocketDebuggerUrl)
    await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject })
    let nextId = 0
    const pending = new Map()
    let gets = 0
    const requestErrors = []
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++nextId
      pending.set(id, { resolve, reject })
      socket.send(JSON.stringify({ id, method, params }))
    })
    socket.onmessage = async (event) => {
      const message = JSON.parse(event.data)
      if (message.id) {
        const task = pending.get(message.id)
        pending.delete(message.id)
        if (message.error) task?.reject(new Error(message.error.message))
        else task?.resolve(message.result)
      }
      if (message.method === 'Runtime.exceptionThrown') requestErrors.push(message.params.exceptionDetails.text)
      if (message.method !== 'Fetch.requestPaused') return
      const { requestId, request } = message.params
      const path = new URL(request.url).pathname
      const report = { file_count: 1, total_bytes: 20, total_shots: 2, all_verified: true,
        items: [{ file_id: 'f1', version: 1, filename: '测试文件.txt', media_kind: 'text', size_bytes: 20, sha256_verified: true, shot_count: 2, metadata: {} }], errors: [] }
      let body = {}
      let status = 200
      if (path.endsWith('/auth/me')) body = { user: { user_id: 'u1', username: 'tester', tenant_id: 'tenant1', roles: [], permissions: ['file:read', 'file:write', 'file:bind', 'file:sandbox'] } }
      else if (path.endsWith('/files')) body = { total: 0, items: [] }
      else if (path.endsWith('/sandbox-audit') && request.method === 'POST') {
        status = 202
        body = { run_id: 'run1', task_id: 'task1', status: 'queued', status_url: '/status', events_url: '/events' }
      } else if (path.endsWith('/sandbox-audit')) {
        gets++
        body = { run_id: 'run1', task_id: 'task1', status: gets === 1 ? 'queued' : 'completed', report: gets === 1 ? null : report, error_code: null }
      }
      await send('Fetch.fulfillRequest', { requestId, responseCode: status, responseHeaders: [{ name: 'Content-Type', value: 'application/json' }], body: Buffer.from(JSON.stringify(body)).toString('base64') })
    }
    await send('Page.enable')
    await send('Runtime.enable')
    await send('Fetch.enable', { patterns: [{ urlPattern: '*://127.0.0.1:15373/api/*' }] })
    await send('Page.addScriptToEvaluateOnNewDocument', { source: "localStorage.setItem('admin_access_token', 'test-token')" })
    await send('Page.navigate', { url: `http://127.0.0.1:${webPort}/files` })
    const evaluate = async (expression) => {
      const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.text)
      return result.result.value
    }
    await waitFor(() => evaluate(`Boolean(document.querySelector('input[placeholder="绑定目标 Studio Run ID"]'))`), 'file center did not load')
    await evaluate(`(() => {
      const input = document.querySelector('input[placeholder="绑定目标 Studio Run ID"]');
      input.value = 'run1'; input.dispatchEvent(new Event('input', {bubbles: true}));
      [...document.querySelectorAll('button')].find(b => b.textContent.includes('触发沙箱核对')).click();
    })()`)
    await waitFor(() => evaluate("document.body.innerText.includes('排队中')"), 'queued state not displayed')
    await waitFor(() => evaluate("document.body.innerText.includes('测试文件.txt') && document.body.innerText.includes('全部校验通过')"), 'audit report not displayed')
    assert.ok(gets >= 2)
    assert.deepEqual(requestErrors, [])
  } finally {
    socket?.close()
    vite.kill('SIGTERM')
    chrome.kill('SIGTERM')
    await delay(200)
    await rm(profile, { recursive: true, force: true, maxRetries: 3 })
  }
})
