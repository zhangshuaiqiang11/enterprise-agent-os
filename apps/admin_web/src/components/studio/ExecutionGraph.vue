<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import type { ChatStep } from '../../types/studio'
const props = defineProps<{ steps: ChatStep[] }>()
const groups = computed(() => {
  const grouped = new Map<string, ChatStep[]>()
  for (const s of props.steps) {
    if (!s.nodeId) continue
    const key = s.parentId || 'root'
    grouped.set(key, [...(grouped.get(key) || []), s])
  }
  return [...grouped.entries()].map(([key, nodes]) => {
    const remaining = [...nodes]
    const done = new Set<string>()
    const layers: ChatStep[][] = []
    // Only show dependencies supplied by the scheduler. Unknown dependencies stay visible.
    while (remaining.length) {
      const ready = remaining.filter(n => (n.dependencies || []).every(d => done.has(d)))
      if (!ready.length) { layers.push(remaining.splice(0)); break }
      layers.push(ready)
      for (const n of ready) {
        done.add(n.nodeId!)
        remaining.splice(remaining.indexOf(n), 1)
      }
    }
    return { key, layers, title: props.steps.find(s => s.id === key)?.label || '任务编排' }
  })
})
const canvas = ref<HTMLElement>()
const edges = ref<string[]>([])
let observer: ResizeObserver | undefined
function measure() {
  const root = canvas.value
  if (!root) return
  const origin = root.getBoundingClientRect()
  const cards = [...root.querySelectorAll<HTMLElement>('[data-node]')]
  const paths: string[] = []
  for (const target of cards) {
    const group = target.dataset.group
    const node = props.steps.find(s => s.id === target.dataset.step)
    for (const dependency of node?.dependencies || []) {
      const source = cards.find(c => c.dataset.group === group && c.dataset.node === dependency)
      if (!source) continue
      const a = source.getBoundingClientRect(), b = target.getBoundingClientRect()
      const x1 = a.left + a.width / 2 - origin.left, y1 = a.bottom - origin.top
      const x2 = b.left + b.width / 2 - origin.left, y2 = b.top - origin.top
      const mid = (y1 + y2) / 2
      paths.push(`M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2}`)
    }
  }
  edges.value = paths
}
watch(() => props.steps, async () => { await nextTick(); measure() }, { deep: true })
onMounted(() => {
  if (typeof ResizeObserver !== 'undefined' && canvas.value) {
    observer = new ResizeObserver(measure)
    observer.observe(canvas.value)
  }
  void nextTick(measure)
})
onUnmounted(() => observer?.disconnect())
const status: Record<ChatStep['state'], string> = {
  done:'完成', active:'运行中', failed:'失败', skipped:'跳过', waiting:'等待',
  partial:'部分完成', denied:'已拒绝', cancelled:'已取消', unknown:'未知'
}
</script>
<template>
  <div ref="canvas" class="graphs">
    <svg class="edges" aria-hidden="true"><path v-for="(edge, i) in edges" :key="i" :d="edge" /></svg>
    <p class="hint">展示调度器上报的任务和依赖。每张节点卡标明其直接前置任务。</p>
    <section v-for="group in groups" :key="group.key" class="graph-group">
      <h3>{{ group.title }}</h3>
      <div class="layers">
        <div v-for="(layer, index) in group.layers" :key="index" class="layer">
          <span class="layer-label">{{ index === 0 ? '起始层' : '依赖层 ' + index }}</span>
          <div v-for="node in layer" :key="node.id" class="node" :data-state="node.state" :data-group="group.key" :data-node="node.nodeId" :data-step="node.id">
            <div class="node-head"><b>{{ node.nodeId?.toUpperCase() }}</b><span>{{ status[node.state] }}</span></div>
            <strong>{{ node.label }}</strong>
            <small>{{ node.dependencies?.length ? '前置 ' + node.dependencies.map(d => d.toUpperCase()).join('、') : '无前置任务' }}</small>
          </div>
        </div>
      </div>
    </section>
    <p v-if="!groups.length" class="hint">本轮暂无带依赖信息的任务节点。可查看时间线中的实际执行步骤。</p>
  </div>
</template>
<style scoped>
.graphs{position:relative;isolation:isolate}.edges{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:1;overflow:visible}
.edges path{stroke:#7296ed;stroke-width:1.5;fill:none}
.hint{font-size:13px;color:var(--kyen-muted);line-height:1.6}.graph-group{margin:18px 0;border:1px solid #dce5f2;border-radius:12px;padding:14px;background:#f7f9fd}
h3{font-size:15px;color:#203653;margin-bottom:14px}.layers{display:grid;gap:14px}.layer{display:grid;gap:8px;border-left:2px solid #c9d8f4;padding-left:12px}
.layer-label,.node small{font-size:12px;color:var(--kyen-muted)}.node{position:relative;z-index:2;display:grid;gap:6px;border:1px solid #dce5f2;background:white;border-radius:9px;padding:12px}
.node-head{display:flex;justify-content:space-between;align-items:center;color:var(--kyen-brand);font-size:12px}.node-head span{background:#edf3ff;padding:3px 7px;border-radius:5px}
.node[data-state=done]{border-left:3px solid #15967b}.node[data-state=active]{border-left:3px solid var(--kyen-brand)}.node[data-state=failed],.node[data-state=denied]{border-left:3px solid #c84350}
.node strong{font-size:14px;color:#253650;overflow-wrap:anywhere}
.layer{grid-template-columns:repeat(auto-fit,minmax(min(180px,100%),1fr))}
.layer-label{grid-column:1 / -1}
</style>
