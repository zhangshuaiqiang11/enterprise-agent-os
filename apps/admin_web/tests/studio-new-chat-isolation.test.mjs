import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

test('new studio chats do not inherit leftover approval choices', () => {
  const chat = readFileSync(new URL('../src/composables/useStudioChat.ts', import.meta.url), 'utf8')
  const studio = readFileSync(new URL('../src/views/trace-studio/useTraceStudio.ts', import.meta.url), 'utf8')

  // 空白会话不再把账号待审批单铺成选项。
  assert.equal(chat.includes('deps.reviewTasks?.value.length'), false)
  assert.match(studio, /applyGraph\("lab"\)/)
  assert.match(studio, /const graphId = ref\("lab"\)/)
  assert.match(studio, /fresh\(\)/)
})
