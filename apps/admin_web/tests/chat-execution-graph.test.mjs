import assert from 'node:assert/strict'
import { test } from 'node:test'
import { resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'
import { JSDOM } from 'jsdom'

test('chat graph renders recorded MCP steps and follows explicit dependencies', async t => {
  const entry=resolve('src/graph-test.ts')
  const result=await build({configFile:false, logLevel:'error', plugins:[vue(), {
    name:'entry', resolveId:id=>id===entry?entry:null,
    load:id=>id===entry ? `
      import {createApp,h} from 'vue'
      import Graph from './components/studio/ChatExecutionGraph.vue'
      import {savedChatProgress} from './utils/chatProgress'
      const labels=['识别意图','处理业务请求','生成 DAG','搜索子代理','连接 MCP',
        '发现 MCP 工具','调用 MCP 工具','复核权限','汇总子代理','汇总结果']
      const steps=savedChatProgress(labels.map((label,i)=>({
        id:'step-'+i, label, status:'completed', elapsed_ms:10,
        ...(i===3?{node_id:'n1'}:i===7?{node_id:'n2',dependencies:['n1']}:{}),
        depth:i>=4 && i<=6?3:0
      })))
      createApp(()=>h(Graph,{steps})).mount('#app')
    ` : null
  }],build:{write:false,lib:{entry,name:'GraphTest',formats:['iife']}}})
  const {window}=new JSDOM('<div id="app"></div>',{runScripts:'outside-only'})
  t.after(()=>window.close())
  window.process={env:{NODE_ENV:'production'}}
  window.eval((Array.isArray(result)?result[0]:result).output.find(x=>x.type==='chunk').code)
  const doc=window.document
  assert.equal(doc.querySelectorAll('.graph-node').length,10)
  assert.match(doc.body.textContent,/调用 MCP 工具/)
  ;[...doc.querySelectorAll('.graph-node')].find(n=>n.textContent.includes('复核权限')).click()
  await delay(0)
  assert.match(doc.querySelector('.node-detail').textContent,/任务依赖/)
  ;[...doc.querySelectorAll('.jump')].find(n=>n.textContent.includes('搜索子代理')).click()
  await delay(0)
  assert.match(doc.querySelector('.node-detail').textContent,/搜索子代理/)
})
