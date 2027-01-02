<script setup lang="ts">
import TablePage from '../TablePage.vue'
import type { Version } from '../../api/knowledgeBases'
import { dateTime, strategyNames } from './format'
defineProps<{ version: Version }>()
const state = { running: '进行中', done: '完成', failed: '失败' }
</script>

<template>
  <div class="build">
    <p>v{{ version.version }} · {{ version.filename }} · {{ version.author }} · {{ dateTime(version.created_at) }}</p>
    <p>{{ strategyNames[version.strategy] }} · 上限 {{ version.size }} {{ version.strategy === 'fixed_token' ? 'Token' : '字' }} · 重叠上限 {{ version.overlap }}</p>
    <p v-if="version.reason">修订原因 · {{ version.reason }}</p>
    <p v-if="version.error" class="failed">{{ version.error }}</p>
    <TablePage v-slot="{ rows: pageRows }" :data="version.steps" v-if="version.steps.length">
      <table>
        <thead><tr><th>处理阶段</th><th>状态</th><th>耗时</th><th>处理结果</th></tr></thead>
        <tbody>
          <tr v-for="(step, i) in pageRows" :key="i">
            <td>{{ i + 1 }}. {{ step.name }}</td>
            <td :class="step.status">{{ state[step.status] }}</td>
            <td>{{ step.ms }} ms</td>
            <td>{{ step.detail || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </TablePage>
    <p v-else>暂无阶段记录</p>
  </div>
</template>

<style scoped>
.build { color: var(--kyen-muted); font-size: 13px; line-height: 1.7; overflow: auto; overflow-wrap: anywhere; }
table { width: 100%; margin-top: 12px; border-collapse: collapse; background: white; }
th, td { padding: 7px 12px; border-bottom: 1px solid var(--border); text-align: left; }
th, td:not(:last-child) { white-space: nowrap; }
.done { color: #128472; }
.running { color: #2456cd; }
.failed { color: #c83939; }
</style>
