<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { ChatStep } from '../../types/studio'
import { stepDuration } from '../../utils/chatProgress'
const props = defineProps<{ steps: ChatStep[] }>()
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { timer = setInterval(() => { now.value = Date.now() }, 200) })
onUnmounted(() => { if (timer) clearInterval(timer) })
const duration = (s: ChatStep) => s.state === 'active' && s.startedAt != null
  ? Math.max(0, now.value - s.startedAt) : s.elapsedMs ?? 0
const extent = computed(() => Math.max(1, ...props.steps.map(s => (s.offsetMs ?? 0) + duration(s))))
const hasOffsets = computed(() => props.steps.some(s => s.offsetMs != null))
const active = computed(() => props.steps.filter(s => s.state === 'active').length)
const labels: Record<ChatStep['state'], string> = {
  done:'完成', active:'运行中', failed:'失败', skipped:'跳过', waiting:'等待',
  partial:'部分完成', denied:'已拒绝', cancelled:'已取消', unknown:'未知'
}
function bar(s: ChatStep) {
  return { marginLeft: ((s.offsetMs ?? 0) / extent.value * 100) + '%',
    width: Math.min(100, Math.max(0.5, duration(s) / extent.value * 100)) + '%' }
}
</script>

<template>
  <section class="execution" aria-label="执行时间线">
    <div class="summary">
      <div><span>执行步骤</span><b>{{ steps.length }}</b></div>
      <div><span>运行中</span><b>{{ active }}</b></div>
      <div><span>异常或拒绝</span><b>{{ steps.filter(s => s.state === 'failed' || s.state === 'denied').length }}</b></div>
    </div>
    <p class="caption">{{ hasOffsets ? '时间轴以本轮开始为基准，横条表示实际执行区间。' : '此记录未保存时间偏移，仅展示步骤和耗时。' }}</p>
    <ol class="timeline">
      <li v-for="s in steps" :key="s.id || s.label" :data-state="s.state" :style="{ paddingLeft: (s.depth || 0) * 14 + 'px' }">
        <div class="row"><i class="dot" aria-hidden="true"></i><strong>{{ s.label }}</strong>
          <span class="status">{{ labels[s.state] }}</span></div>
        <div class="meta"><span>{{ s.stage || '执行步骤' }}<template v-if="s.parentId && steps.some(p => p.id === s.parentId)"> · 上级 {{ steps.find(p => p.id === s.parentId)?.label }}</template></span><time>{{ stepDuration(s, now) || '—' }}</time></div>
        <div v-if="s.offsetMs != null" class="track" aria-hidden="true"><i :style="bar(s)"></i></div>
      </li>
    </ol>
    <p v-if="!steps.length" class="caption">等待执行事件</p>
  </section>
</template>

<style scoped>
.execution{color:#263954;font-size:14px}.summary{display:grid;grid-template-columns:repeat(3,1fr);background:var(--kyen-tint);border:1px solid #dce6f8;border-radius:12px;padding:16px 8px}
.summary div{display:grid;gap:4px;padding:0 12px;border-right:1px solid #d6e1f2}.summary div:last-child{border:0}
.summary span,.caption,.meta{font-size:12px;color:var(--kyen-muted)}.summary b{font-size:25px;color:#17396f;font-variant-numeric:tabular-nums}
.caption{margin:16px 0;line-height:1.6}.timeline{list-style:none;padding:0;margin:0}.timeline li{padding:12px 0;border-bottom:1px solid #e5ebf4}
.row,.meta{display:flex;align-items:center;gap:8px}.row strong{flex:1;overflow-wrap:anywhere;font-weight:600}.dot{width:9px;height:9px;border-radius:50%;background:var(--kyen-subtle);flex:none}
[data-state=done] .dot,[data-state=done] .track i{background:#139779}
[data-state=active] .dot,[data-state=active] .track i{background:var(--kyen-brand)}
[data-state=failed] .dot,[data-state=denied] .dot,[data-state=failed] .track i,[data-state=denied] .track i{background:#d34a52}
.status{font-size:11px;color:#52647e;background:#edf2f8;padding:3px 7px;border-radius:5px;white-space:nowrap}
.meta{justify-content:space-between;margin:5px 0 6px;font-variant-numeric:tabular-nums}.track{height:5px;background:#e9eef5;border-radius:4px;overflow:hidden}.track i{display:block;height:100%;border-radius:4px;background:var(--kyen-subtle)}
</style>
