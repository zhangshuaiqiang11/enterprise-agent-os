import assert from 'node:assert/strict'
import { test } from 'node:test'
import { chatFlowGraph } from '../src/utils/chatFlowGraph.ts'

test('parallel tasks branch and join using declared dependencies', () => {
  const s=(id,parentId,offsetMs,elapsedMs,extra={})=>({id,label:id,state:'done',parentId,offsetMs,elapsedMs,...extra})
  const graph=chatFlowGraph([
    s('business',null,0,100), s('plan','business',0,5),
    s('a','business',5,30,{nodeId:'n1',dependencies:[]}),
    s('tool','a',6,20),
    s('b','business',6,30,{nodeId:'n2',dependencies:[]}),
    s('c','business',36,10,{nodeId:'n3',dependencies:['n1','n2']}),
    s('summary','business',50,2),
  ])
  const has=(a,b,kind)=>graph.edges.some(e=>e.from===a && e.to===b && e.kind===kind)
  assert.ok(has('plan','a','sequence') && has('plan','b','sequence'))
  assert.ok(has('tool','c','dependency') && has('b','c','dependency'))
  assert.ok(has('c','summary','sequence'))
  assert.ok(!graph.edges.some(e=>(e.from==='a' && e.to==='b') || (e.from==='b' && e.to==='a')))
  assert.ok(graph.rows.some(row=>row.some(s=>s.id==='a') && row.some(s=>s.id==='b')))
})
