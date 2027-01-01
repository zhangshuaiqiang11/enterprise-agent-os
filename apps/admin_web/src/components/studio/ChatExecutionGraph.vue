<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import type { ChatStep } from '../../types/studio'
import { stepDuration } from '../../utils/chatProgress'
import { chatFlowGraph, type FlowEdge } from '../../utils/chatFlowGraph'
const props = withDefaults(defineProps<{ steps: ChatStep[]; complete?: boolean }>(), {complete:true})
const flowSteps = computed<ChatStep[]>(() => {
  const steps=props.steps
  if (!steps.some(s=>s.stage==='intent') || steps.some(s=>s.id==='ui-received')) return steps
  const result=steps.find(s=>s.stage==='result' && s.state==='done')
  return [
    {id:'ui-received',label:'接收提问',state:'done',offsetMs:0,elapsedMs:0},
    ...steps,
    ...(props.complete && result ? [{id:'ui-reply',label:'助手回复',state:'done' as const,
      offsetMs:(result.offsetMs || 0)+(result.elapsedMs || 0),elapsedMs:0}] : []),
  ]
})
const graph = computed(() => chatFlowGraph(flowSteps.value))
const selected = ref<string>()
const current = computed(() => flowSteps.value.find(s => s.id === selected.value) ||
  [...flowSteps.value].reverse().find(s => s.state === 'active') || flowSteps.value[0])
const labels: Record<ChatStep['state'], string> = {
  done:'完成', active:'运行中', failed:'失败', skipped:'跳过', waiting:'等待',
  partial:'部分完成', denied:'已拒绝', cancelled:'已取消', unknown:'未知'
}
const canvas = ref<HTMLElement>()
const lines = ref<{d:string; kind:FlowEdge['kind']}[]>([])
const now = ref(Date.now())
const drawingWidth = ref(0)
let clock: ReturnType<typeof setInterval> | undefined
let observer: ResizeObserver | undefined
function measure() {
  if (!canvas.value) return
  const origin=canvas.value.getBoundingClientRect()
  const nodes=[...canvas.value.querySelectorAll<HTMLElement>('[data-flow-id]')]
  const paths: typeof lines.value = []
  for (const edge of graph.value.edges) {
    const a=nodes.find(n=>n.dataset.flowId===edge.from)?.getBoundingClientRect()
    const b=nodes.find(n=>n.dataset.flowId===edge.to)?.getBoundingClientRect()
    if (!a || !b) continue
    const x1=a.left+a.width/2-origin.left+canvas.value.scrollLeft, y1=a.bottom-origin.top+canvas.value.scrollTop
    const x2=b.left+b.width/2-origin.left+canvas.value.scrollLeft, y2=b.top-origin.top+canvas.value.scrollTop
    const mid=(y1+y2)/2
    paths.push({d:'M '+x1+' '+y1+' C '+x1+' '+mid+', '+x2+' '+mid+', '+x2+' '+y2, kind:edge.kind})
  }
  lines.value=paths
  drawingWidth.value=Math.max(canvas.value.clientWidth, ...nodes.map(n =>
    n.getBoundingClientRect().right-origin.left+canvas.value!.scrollLeft+8))
}
watch(graph, async () => { await nextTick(); measure() }, {deep:true})
onMounted(() => {
  clock=setInterval(()=>{ now.value=Date.now() }, 250)
  if (typeof ResizeObserver !== 'undefined' && canvas.value) {
    observer=new ResizeObserver(measure); observer.observe(canvas.value)
  }
  void nextTick(measure)
})
onUnmounted(() => { observer?.disconnect(); if (clock) clearInterval(clock) })
const incoming = computed(() => graph.value.edges.filter(e=>e.to===current.value?.id))
const outgoing = computed(() => graph.value.edges.filter(e=>e.from===current.value?.id))
const label = (id:string) => flowSteps.value.find(s=>s.id===id)?.label || id
const edgeLabel = {call:'调用', sequence:'执行先后', dependency:'任务依赖'}
</script>

<template>
  <section class="flow-view">
    <header><div><h3>本轮执行流程</h3><p>实线表示调用或执行先后，蓝色虚线表示 DAG 依赖。</p></div>
      <span>{{ flowSteps.length }} 个节点</span></header>
    <div class="flow-layout">
      <div ref="canvas" class="flow-canvas">
        <svg class="flow-lines" :style="{width: drawingWidth ? drawingWidth + 'px' : '100%'}" aria-hidden="true">
          <defs>
            <marker id="flow-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0 0 L8 4 L0 8 Z" fill="#8295b1" />
            </marker>
            <marker id="flow-dep-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
              <path d="M0 0 L8 4 L0 8 Z" fill="#356be5" />
            </marker>
          </defs>
          <path v-for="(line,i) in lines" :key="i" :d="line.d" :class="{dependency:line.kind==='dependency'}"
            :marker-end="line.kind==='dependency' ? 'url(#flow-dep-arrow)' : 'url(#flow-arrow)'" />
        </svg>
        <div v-for="(row,i) in graph.rows" :key="i" class="flow-row">
          <button v-for="step in row" :key="step.id" class="graph-node" :data-flow-id="step.id"
            :data-state="step.state" :class="{selected:current===step}" @click="selected=step.id">
            <strong>{{ step.label }}</strong>
            <small>{{ labels[step.state] }} · {{ stepDuration(step, now) || '—' }}</small>
          </button>
        </div>
      </div>
      <aside v-if="current" class="node-detail">
        <h4>{{ current.label }}</h4>
        <p>状态 · {{ labels[current.state] }}</p>
        <p>耗时 · {{ stepDuration(current, now) || '—' }}</p>
        <p v-if="current.stage">阶段 · {{ current.stage }}</p>
        <template v-if="incoming.length">
          <p>来源</p><button v-for="e in incoming" :key="e.from" class="jump" @click="selected=e.from">
            {{ label(e.from) }} · {{ edgeLabel[e.kind] }}</button>
        </template>
        <template v-if="outgoing.length">
          <p>去向</p><button v-for="e in outgoing" :key="e.to" class="jump" @click="selected=e.to">
            {{ label(e.to) }} · {{ edgeLabel[e.kind] }}</button>
        </template>
      </aside>
    </div>
  </section>
</template>
<style scoped>
.flow-view{padding:18px;color:#263954}header{display:flex;align-items:center;justify-content:space-between;gap:10px}
h3,h4{margin:0;color:#263954}header p,.node-detail p{font-size:13px;color:#63748d;line-height:1.5}
header span{font-size:12px;color:#63748d;white-space:nowrap}
.flow-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(145px,210px);gap:14px;align-items:start}
.flow-canvas{position:relative;min-width:0;overflow:auto;padding:22px 8px;background-color:#eef2f8;
  background-image:radial-gradient(#c6d1e1 1px,transparent 1px);background-size:22px 22px;border-radius:12px}
.flow-lines{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible}
.flow-lines>path{fill:none;stroke:#8295b1;stroke-width:1.6}.flow-lines>path.dependency{stroke:#356be5;stroke-dasharray:5 4}
.flow-row{position:relative;display:flex;justify-content:center;gap:14px;min-width:max-content;margin:0 auto 34px}
.flow-row:last-child{margin-bottom:0}.graph-node{position:relative;z-index:1;display:grid;gap:3px;place-items:center;
  width:clamp(115px,13vw,220px);min-height:52px;padding:8px 12px;border:2px solid transparent;
  border-radius:24px;background:#e2e8f0;color:#263954;cursor:pointer}
.graph-node strong{font-size:14px;line-height:1.35}.graph-node small{font-size:11px;color:#53647d}
.graph-node[data-state=active]{background:#dce9ff;border-color:#3772eb}
.graph-node[data-state=failed],.graph-node[data-state=denied]{background:#fce0e4}
.graph-node.selected{border-color:#356be5;box-shadow:0 0 0 2px #c8d9ff}
.node-detail{background:#f7f9fd;border:1px solid #dce5f2;border-radius:12px;padding:14px;overflow-wrap:anywhere}
.jump{display:block;border:0;background:#e5edfc;color:#315da9;border-radius:8px;padding:5px 8px;margin:4px 0;cursor:pointer;text-align:left}
@media(max-width:760px){.flow-layout{grid-template-columns:1fr}.flow-row{gap:8px}.graph-node{width:115px}}
</style>
