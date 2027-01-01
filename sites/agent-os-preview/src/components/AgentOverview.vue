<script setup lang="ts">
import { Collection, VideoPlay, Connection, Timer } from '@element-plus/icons-vue'
const icons: Record<string, typeof Collection> = { layers: Collection, play: VideoPlay, connection: Connection, timer: Timer }
defineProps<{ metrics: { label: string; value: number; icon: string }[]; loading: boolean }>()
</script>

<template>
  <section class="agent-overview" aria-label="当前租户资产概览">
    <svg class="contours" viewBox="0 0 420 180" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <g fill="none" stroke="currentColor" stroke-width="1">
        <ellipse v-for="n in 15" :key="n" :cx="305-n*2" :cy="130+n*2" :rx="12+n*13" :ry="5+n*5" transform="rotate(-19 300 130)" />
        <path d="M0 166 Q140 120 220 57 T420 16 M20 180 Q150 139 235 66 T420 32" />
      </g>
      <g fill="#71a7ff"><circle cx="224" cy="56" r="3"/><circle cx="355" cy="81" r="3"/></g>
    </svg>
    <div class="overview-metric" v-for="metric in metrics" :key="metric.label">
      <div class="metric-label"><span class="metric-icon" aria-hidden="true"><el-icon><component :is="icons[metric.icon]" /></el-icon></span>{{ metric.label }}</div>
      <strong>{{ loading ? '—' : metric.value }}</strong>
    </div>
  </section>
</template>

<style scoped>
.agent-overview{position:relative;isolation:isolate;overflow:hidden;display:flex;align-items:center;gap:0;min-height:138px;padding:22px 26px;background:linear-gradient(112deg,#101e3b,#12294f);border:1px solid #21365b;border-radius:14px;color:#fff;box-shadow:0 5px 14px #142b4b12;margin-bottom:22px}
.contours{position:absolute;right:0;top:0;width:36%;height:100%;color:#5996ff;opacity:.53;z-index:-1;pointer-events:none}
.overview-metric{padding:0 26px;border-right:1px solid #ffffff2b;min-width:120px}
.contours + .overview-metric{padding-left:0}
.overview-metric:last-child{border:0}
.metric-label{display:flex;align-items:center;gap:8px;color:#c9d8ef;font-size:13px;font-weight:500;white-space:nowrap}
.metric-icon{display:flex;font-size:19px;line-height:1;color:#a4c5ff}
strong{display:block;font-size:36px;font-weight:650;letter-spacing:-1.5px;line-height:1.3;font-variant-numeric:tabular-nums;margin-top:7px}
@media(max-width:1100px){.overview-metric{padding:0 15px;min-width:90px}.contours{opacity:.25}}
@media(max-width:650px){.agent-overview{display:grid;grid-template-columns:1fr 1fr;gap:18px;padding:18px}.overview-metric{padding:0;border:0}.contours{width:55%}strong{font-size:28px}}
</style>
