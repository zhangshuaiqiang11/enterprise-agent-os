import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { createServer } from 'vite'

// Live mode receives a short-lived token and a pre-bound *test* Run from the
// isolated harness. Do not fall back to mocks when its config is incomplete.
const { DAY06_LIVE_API: api, DAY06_LIVE_RUN_ID: runId, DAY06_LIVE_TOKEN: token } = process.env
delete process.env.DAY06_LIVE_TOKEN
const live = Boolean(api || runId || token)
if (live) {
  assert.ok(api && runId && token, 'Live test needs API, run ID and token')
  assert.match(api, /^http:\/\/127\.0\.0\.1:\d+$/)
}

async function waitFor(fn, message, timeout = 15000) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    if (await fn()) return
    await delay(100)
  }
  throw new Error(message)
}

const report = {
  file_count: 1, total_bytes: 20, total_shots: 2, all_verified: true,
  items: [{ file_id: 'f1', version: 1, filename: '测试文件.txt', media_kind: 'text',
    size_bytes: 20, sha256_verified: true, shot_count: 2, metadata: {} }], errors: [],
}

function mockApi(calls) {
  let state = 'queued'
  const submitted = new Set()
  return async (req, res, next) => {
    if (!req.url.startsWith('/api/')) return next()
    const respond = (body, status = 200) => {
      res.writeHead(status, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(body))
    }
    if (req.url.endsWith('/auth/me')) return respond({
      user: { user_id: 'u1', username: 'tester', tenant_id: 'tenant1', roles: [],
        permissions: ['agent:invoke', 'file:read', 'file:write', 'file:bind', 'file:sandbox'] },
    })
    if (req.url.endsWith('/files')) return respond({ total: 0, items: [] })
    if (req.url.startsWith('/api/v1/files/binding-targets')) {
      return respond({ has_more: false, items: ['legacy', 'lost', 'stale', 'exhausted'].map(id => ({
        id, name: '任务 ' + id, status: 'completed', updated: '2027-01-01T00:00:00Z',
      })) })
    }
    if (/\/files\/bindings\/\w+$/.test(req.url)) {
      return respond({ total: 1, items: [{ filename: '测试文件.txt', pinned_version: 1 }] })
    }
    const match = req.url.match(/\/bindings\/(\w+)\/sandbox-audit(?:\/(retry|cancel))?$/)
    if (!match) return respond({}, 404)
    const [, run, action = req.method === 'GET' ? 'query' : 'submit'] = match
    let data = ''
    for await (const chunk of req) data += chunk
    calls.push({ run, action, body: data && JSON.parse(data), key: req.headers['idempotency-key'] })
    const first = calls.filter(c => c.run === run && c.action === action).length === 1
    if (action === 'query' && !submitted.has(run) && run !== 'exhausted') return respond({}, 404)
    if (action === 'submit') {
      if (run === 'lost' && first) return respond({}, 504)
      submitted.add(run)
      state = run === 'lost' ? 'running' : 'queued'
      return respond({ run_id: run, task_id: 't1', status: 'queued' }, 202)
    }
    if (action === 'cancel') {
      if (run === 'stale') {
        state = 'completed'
        return respond({ detail: '任务已完成' }, 409)
      }
      state = 'cancelling'
      return respond({}, 202)
    }
    if (action === 'retry') {
      if (first) return respond({}, 504)
      state = 'recovering'
      return respond({}, 202)
    }
    const status = run === 'exhausted' ? 'failed' : state
    const second = run === 'lost' && ['recovering', 'queued', 'completed'].includes(state)
    if (state === 'queued') state = 'completed'
    else if (state === 'cancelling') state = 'cancelled'
    else if (state === 'recovering') state = 'queued'
    return respond({
      run_id: run, task_id: second ? 't2' : 't1', status,
      ...(run !== 'legacy' && {
        attempt: run === 'exhausted' ? 3 : second ? 2 : 1, max_attempts: 3, can_retry: status === 'cancelled',
        cleanup_pending: status === 'recovering' || status === 'cancelling',
        next_retry_at: second && status === 'queued' ? new Date(Date.now() + 2000).toISOString() : null,
      }),
      report: status === 'completed' ? report : null, error_code: null,
    })
  }
}

const name = live ? 'real browser → API → Worker → sandbox → report' : 'file audit controls, replay, polling and legacy reports'
test(name, { timeout: live ? 210000 : 60000 }, async () => {
  const profile = await mkdtemp(join(tmpdir(), 'filecenter-chrome-'))
  const calls = []
  const server = await createServer({
    server: {
      host: '127.0.0.1', port: 0,
      ...(live && { proxy: { '/api': { target: api, changeOrigin: true } } }),
    },
    plugins: live ? [] : [{
      name: 'file-center-mock',
      configureServer(vite) { vite.middlewares.use(mockApi(calls)) },
    }],
    logLevel: 'error',
  })
  let socket, chrome
  try {
    await server.listen()
    const origin = 'http://127.0.0.1:' + server.httpServer.address().port
    chrome = spawn(process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', [
      '--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-gpu',
      '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank',
    ], { stdio: 'ignore' })
    let target
    await waitFor(async () => {
      try {
        const port = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]
        const tabs = await (await fetch('http://127.0.0.1:' + port + '/json')).json()
        target = tabs.find(item => item.type === 'page')
        return target
      } catch { return false }
    }, 'Chrome failed to start')
    socket = new WebSocket(target.webSocketDebuggerUrl)
    await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject })
    let nextId = 0
    const pending = new Map()
    const requestErrors = []
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++nextId
      pending.set(id, { resolve, reject })
      socket.send(JSON.stringify({ id, method, params }))
    })
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data)
      if (message.id) {
        const task = pending.get(message.id)
        pending.delete(message.id)
        if (message.error) task?.reject(new Error(message.error.message))
        else task?.resolve(message.result)
      }
      if (message.method === 'Runtime.exceptionThrown') requestErrors.push(message.params.exceptionDetails.text)
      if (message.method === 'Network.responseReceived' && live) {
        const { url, status } = message.params.response
        if (url.endsWith('/bindings/' + runId + '/sandbox-audit')) calls.push(status)
      }
    }
    await send('Page.enable')
    await send('Runtime.enable')
    await send('Network.enable')
    await send('Page.addScriptToEvaluateOnNewDocument', {
      source: `if (location.origin === ${JSON.stringify(origin)}) localStorage.setItem('admin_access_token', ${JSON.stringify(token || 'test-token')})`,
    })
    await send('Page.navigate', { url: origin + '/files' })
    const evaluate = async (expression) => {
      const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.text)
      return result.result.value
    }
    const input = 'document.querySelector("#task-select")'
    const fill = async (id) => {
      if (!await evaluate('Boolean(' + input + ')')) await click('任务附件与核对')
      if (live) {
        await waitFor(() => evaluate('Boolean(document.querySelector("#task-search"))'), 'task search missing')
        await evaluate('(() => { const input = document.querySelector("#task-search"); input.value = ' +
          JSON.stringify(id) + '; input.dispatchEvent(new Event("input", {bubbles: true})) })()')
      }
      await waitFor(() => evaluate('Boolean(' + input + ' && [...' + input +
        '.options].some(o => o.value === ' + JSON.stringify(id) + '))'), 'task option missing: ' + id)
      await evaluate('(() => { const select = ' + input + '; select.value = ' + JSON.stringify(id) +
        '; select.dispatchEvent(new Event("change", {bubbles: true})) })()')
    }
    const buttonFor = (label) => `[...document.querySelectorAll('button')].find(b => b.textContent.trim() === ${JSON.stringify(label)})`
    const click = async (label) => {
      const button = buttonFor(label)
      await waitFor(() => evaluate(`(${button})?.disabled === false`), 'button unavailable: ' + label)
      await evaluate(`(${button}).click()`)
    }
    const includes = (text) => evaluate(`document.body.innerText.includes(${JSON.stringify(text)})`)
    const visible = (text, timeout) => waitFor(() => includes(text), 'missing: ' + text, timeout)
    await fill(runId || 'legacy')
    await click('触发沙箱核对')
    if (live) {
      await waitFor(async () => {
        const failure = calls.find(status => status >= 400 && status !== 404)
        if (failure) throw new Error('Audit HTTP status ' + failure)
        if (await evaluate('/沙箱核对 · (执行失败|权限不足|已取消)/.test(document.body.innerText)')) {
          throw new Error('Audit finished without a report')
        }
        return includes('全部校验通过')
      }, 'Missing verified report', 180000)
      assert.ok(await includes('执行完成'))
      assert.equal(await evaluate('document.querySelector("#task-select").value'), runId)
      assert.ok(calls.includes(202))
      assert.ok(calls.includes(200))
    } else {
      await visible('排队中')
      await visible('测试文件.txt')
      await visible('全部校验通过')
      await fill('lost')
      assert.equal(await includes('测试文件.txt'), false)
      await click('触发沙箱核对')
      await visible('操作结果未确认')
      await send('Page.reload')
      await waitFor(() => evaluate('Boolean(' + buttonFor('任务附件与核对') + ')'), 'file center did not reload')
      await fill('lost')
      await click('触发沙箱核对')
      await visible('执行中')
      await click('取消核对')
      await visible('正在取消')
      await visible('已取消')
      await click('重试核对')
      await waitFor(() => calls.filter(c => c.run === 'lost' && c.action === 'query' && c.body === '').length >= 4, 'missing refresh after lost response')
      await click('重试核对')
      await visible('正在恢复')
      await visible('预计重试时间')
      await visible('第 2 次执行')
      await visible('全部校验通过')
      const posts = calls.filter(c => c.run === 'lost' && c.action !== 'query')
      assert.deepEqual(posts.map(c => c.action), ['submit', 'submit', 'cancel', 'retry', 'retry'])
      assert.ok(posts[0].key && posts[3].key)
      assert.equal(posts[0].key, posts[1].key)
      assert.equal(posts[3].key, posts[4].key)
      assert.notEqual(posts[0].key, posts[3].key)
      for (const call of posts.slice(2)) assert.deepEqual(call.body, { task_id: 't1' })
      await fill('stale')
      await click('触发沙箱核对')
      await visible('排队中')
      await click('取消核对')
      await visible('任务已完成')
      await visible('全部校验通过')
      await fill('exhausted')
      await click('查询核对状态')
      await visible('已达到本次运行的执行次数上限')
      assert.equal(await evaluate(`(${buttonFor('触发沙箱核对')}).disabled`), true)
      assert.equal(await evaluate(`Boolean(${buttonFor('重试核对')})`), false)
    }
    assert.deepEqual(requestErrors, [])
  } finally {
    socket?.close()
    chrome?.kill('SIGTERM')
    await server.close()
    await rm(profile, { recursive: true, force: true, maxRetries: 4 })
  }
})
