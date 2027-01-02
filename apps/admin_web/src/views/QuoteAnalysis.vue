<script setup lang="ts">
import TablePage from '../components/TablePage.vue'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import http from '../api/http'
import { listFilesApi, type AssetFileItem } from '../api/files'
import { catalog, type Source } from '../api/knowledge'

interface Report {
  row_count: number
  total_cents: number
  review_quote_ids: string[]
  rows: { id: string; price_cents: number }[]
  project_id: string
  period: string
  collected_at?: string
  sql_trace: string
  policy: { id: string; threshold_cents: number; excerpt: string; version: number; page: number; rag_trace: string }
}
interface Grade {
  version: string
  verdict: 'pass' | 'fail'
  checks: Record<string, boolean>
}
interface Stage {
  outcome: 'ok' | 'failed'
  duration_ms: number | null
  error_code: string | null
  trace_id: string | null
}
interface Attempt {
  attempt: number
  state: string
  error_code: string | null
  queue_ms: number | null
  attempt_ms: number | null
  cleanup_ms: number | null
  evaluation: Grade | null
  stages: Record<string, Stage>
}
interface Distribution {
  samples: number
  p50_ms: number | null
  p95_ms: number | null
}
interface Metrics {
  hours: number
  limit: number
  truncated: boolean
  runs: number
  attempts: number
  retried_runs: number
  decisions: Record<string, number>
  attempt_errors: Record<string, number>
  evaluation: { pass: number; fail: number; unscored: number }
  timings: Record<string, Distribution>
  stages: Record<string, Distribution & { ok: number; failed: number }>
}
interface Run {
  status: string
  job_status: string
  error_code?: string
  attempt: number
  can_review: boolean
  can_control: boolean
  report?: Report
  digest?: string
  observability?: {
    attempts: Attempt[]
    submit_to_draft_ms: number | null
    draft_to_decision_ms: number | null
  }
  events: { seq: number; at: string; kind: string; status: string }[]
}
const route = useRoute()
const base = '/studio/quote-analysis/runs'
const runId = ref(typeof route.query.run === 'string' ? route.query.run : '')
const run = ref<Run>()
const metrics = ref<Metrics>()
const metricRows = computed(() => {
  if (!metrics.value) return []
  return [
    ...Object.entries(metrics.value.timings).map(([key, value]) => ({ ...value, key: 'timing-' + key, name: key, failed: null })),
    ...Object.entries(metrics.value.stages).map(([key, value]) => ({ ...value, key: 'stage-' + key, name: key })),
  ]
})
const stageNames: Record<string, string> = {
  rag: '制度检索', sql: '报价 SQL', sandbox: '沙箱执行', evaluation: '自动评测',
  queue: '排队', attempt: '整次尝试', cleanup: '回收确认',
  submit_to_draft: '提交到待审', draft_to_decision: '待审到决定',
}
const checkNames: Record<string, string> = {
  attachment_integrity: '附件完整性', manifest_coverage: '清单覆盖', policy_reference: '制度引用',
  report_schema: '报告结构', row_count: '报价条数', total_cents: '合计金额', review_quote_ids: '复核名单',
}
function ms(value: number | null) { return value == null ? '—' : `${value} ms` }
async function loadMetrics() {
  metrics.value = undefined
  metrics.value = (await http.get<Metrics>(base + '/metrics')).data
}
const files = ref<AssetFileItem[]>([])
const sources = ref<Source[]>([])
const project = ref('')
const period = ref('')
const manifest = ref('')
const policy = ref('')
const reviewer = ref('')
const sql = computed(() => sources.value.find(s => s.kind === 'postgresql' && s.connection_ref === 'platform'))
const knowledge = ref('')
const byProject = computed(() => files.value.filter(f => f.project_id === project.value))
const ready = computed(() => project.value && period.value && manifest.value && policy.value
  && manifest.value !== policy.value && reviewer.value.trim() && sql.value && knowledge.value)
const working = ref(false)
const error = ref('')
let lastRequest = { body: '', key: '' }

async function action(fn: () => Promise<void>) {
  working.value = true
  error.value = ''
  try { await fn() } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '请求失败'
  } finally { working.value = false }
}
async function load() {
  run.value = undefined
  run.value = (await http.get<Run>(base + '/' + encodeURIComponent(runId.value.trim()))).data
}
async function submit() {
  if (!ready.value) return
  const body = { project_id: project.value, period: period.value, manifest_file_id: manifest.value,
    policy_file_id: policy.value, knowledge_source_id: knowledge.value, sql_source_id: sql.value?.id,
    reviewer: reviewer.value.trim() }
  const serialized = JSON.stringify(body)
  if (lastRequest.body !== serialized) lastRequest = { body: serialized, key: crypto.randomUUID() }
  const response = await http.post(base, body, { headers: { 'Idempotency-Key': lastRequest.key } })
  runId.value = response.data.run_id
  await load()
}
async function decide(decision: 'approve' | 'reject') {
  await http.post(base + '/' + encodeURIComponent(runId.value) + '/decision', { decision, digest: run.value?.digest })
  await load()
}
async function control(value: 'cancel' | 'retry') {
  await http.post(base + '/' + encodeURIComponent(runId.value) + '/control', null, {
    params: { action: value, attempt: run.value?.attempt },
  })
  await load()
}
async function download() {
  const { data } = await http.get(base + '/' + encodeURIComponent(runId.value) + '/artifact', { responseType: 'blob' })
  const url = URL.createObjectURL(data)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'quote-analysis.json'
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 500)
}
function changeProject() { manifest.value = ''; policy.value = '' }
const statuses: Record<string, string> = {
  queued: '排队中', running: '执行中', recovering: '正在回收沙箱', cancelling: '正在取消',
  waiting_approval: '待独立审批', completed: '已归档', failed: '失败', denied: '无权执行',
  cancelled: '已取消', rejected: '已驳回',
}
onMounted(() => action(async () => {
  if (runId.value) await load()
  const [assets, directory] = await Promise.all([listFilesApi({ status: 'published' }), catalog.list(true)])
  files.value = assets.items
  sources.value = directory.items
  knowledge.value = directory.items.find(s => s.kind === 'minio')?.id ?? ''
}))
</script>

<template>
  <main class="quote-workbench">
    <header><h1>摄影摄像报价分析</h1><router-link to="/studio">返回 Studio</router-link></header>
    <section>
      <h2>发起分析</h2>
      <p>分析范围以清单为准。清单为文本，包含 project_id、period 和 quote_ids。制度需先在知识库建索引，包含明确的摄影摄像报价复核阈值。</p>
      <form @submit.prevent="action(submit)">
        <label>项目<select v-model="project" @change="changeProject">
          <option value="">请选择</option>
          <option v-for="id in [...new Set(files.map(f => f.project_id))]" :key="id">{{ id }}</option>
        </select></label>
        <label>月份<input v-model="period" type="month" /></label>
        <label>报价清单<select v-model="manifest"><option value="">请选择</option>
          <option v-for="file in byProject.filter(f => f.media_kind === 'text')" :key="file.id" :value="file.id">{{ file.filename }}</option>
        </select></label>
        <label>制度<select v-model="policy"><option value="">请选择</option>
          <option v-for="file in byProject" :key="file.id" :value="file.id">{{ file.filename }}</option>
        </select></label>
        <label>知识库来源<select v-model="knowledge"><option value="">请选择</option>
          <option v-for="source in sources.filter(s => s.kind === 'minio')" :key="source.id" :value="source.id">{{ source.name }}</option>
        </select></label>
        <label>审批人账号<input v-model="reviewer" autocomplete="off" /></label>
        <button type="submit" :disabled="working || !ready">发起分析</button>
      </form>
      <p v-if="!sql">需要就绪并已授权的 platform 数据源。<router-link to="/knowledge">查看数据源目录</router-link></p>
    </section>
    <section>
      <h2>查询或审批</h2>
      <form @submit.prevent="action(load)">
        <label>运行 ID<input v-model.trim="runId" @input="run = undefined" /></label>
        <button :disabled="working || !runId">刷新运行</button>
      </form>
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="run">
        <p role="status">{{ statuses[run.status] ?? run.status }} · 第 {{ run.attempt }} 次{{ run.error_code ? ' · ' + run.error_code : '' }}</p>
        <div v-if="run.report">
          <p>{{ run.report.project_id }} · {{ run.report.period }} · {{ run.report.row_count }} 条 · 合计 {{ (run.report.total_cents / 100).toFixed(2) }} 元</p>
          <p v-if="run.report.collected_at">
            报告快照形成于 {{ new Date(run.report.collected_at).toLocaleString('zh-CN') }}，审批和归档以此快照为准。
          </p>
          <p>超过 {{ (run.report.policy.threshold_cents / 100).toFixed(2) }} 元的报价待复核。制度 v{{ run.report.policy.version }}，第 {{ run.report.policy.page }} 页。</p>
          <blockquote>{{ run.report.policy.excerpt }}</blockquote>
          <p>引用 {{ run.report.policy.id }} · SQL 审计 {{ run.report.sql_trace }} · RAG Trace {{ run.report.policy.rag_trace }}</p>
          <TablePage v-slot="{ rows: pageRows }" :data="run.report.rows">
            <table><thead><tr><th>报价 ID</th><th>金额（元）</th><th>复核</th></tr></thead><tbody>
              <tr v-for="row in pageRows" :key="row.id">
                <td>{{ row.id }}</td><td>{{ (row.price_cents / 100).toFixed(2) }}</td>
                <td>{{ run.report.review_quote_ids.includes(row.id) ? '需复核' : '未触发' }}</td>
              </tr>
            </tbody></table>
          </TablePage>
        </div>
        <div class="actions">
          <template v-if="run.can_review && run.status === 'waiting_approval' && run.report">
            <button :disabled="working" @click="action(() => decide('approve'))">批准并归档</button>
            <button :disabled="working" @click="action(() => decide('reject'))">驳回</button>
          </template>
          <button v-if="run.status === 'completed'" :disabled="working" @click="action(download)">下载报告</button>
          <button v-if="run.can_control && ['queued','running','recovering'].includes(run.job_status)"
            :disabled="working" @click="action(() => control('cancel'))">取消</button>
          <button v-if="run.can_control && run.attempt < 3 && ['failed','denied','cancelled'].includes(run.job_status)"
            :disabled="working" @click="action(() => control('retry'))">重试</button>
        </div>
        <section v-if="run.observability" aria-label="本次运行观测">
          <h3>本次运行观测</h3>
          <p>提交到待审 {{ ms(run.observability.submit_to_draft_ms) }} · 待审到决定 {{ ms(run.observability.draft_to_decision_ms) }}</p>
          <article v-for="item in run.observability.attempts" :key="item.attempt">
            <h4>第 {{ item.attempt }} 次尝试 · {{ item.state === 'completed' ? '执行完成' : statuses[item.state] ?? item.state }}</h4>
            <p v-if="item.error_code">原因 {{ item.error_code }}</p>
            <p>排队 {{ ms(item.queue_ms) }} · 整次尝试 {{ ms(item.attempt_ms) }} · 回收确认 {{ ms(item.cleanup_ms) }}</p>
            <div v-if="Object.keys(item.stages).length" class="scroll-table">
              <TablePage v-slot="{ rows: pageRows }" :data="Object.entries(item.stages)">
                <table aria-label="阶段观测">
                  <thead><tr><th>阶段</th><th>结果</th><th>耗时</th><th>关联编号</th></tr></thead>
                  <tbody><tr v-for="([key, stage]) in pageRows" :key="key">
                    <td>{{ stageNames[key] ?? key }}</td>
                    <td>{{ stage.outcome === 'ok' ? '完成' : '失败' }} {{ stage.error_code }}</td>
                    <td>{{ ms(stage.duration_ms) }}</td><td>{{ stage.trace_id ?? '—' }}</td>
                  </tr></tbody>
                </table>
              </TablePage>
            </div>
            <details v-if="item.evaluation">
              <summary>自动评测 {{ item.evaluation.verdict === 'pass' ? '通过' : '失败' }} · {{ Object.values(item.evaluation.checks).filter(Boolean).length }}/{{ Object.keys(item.evaluation.checks).length }} · {{ item.evaluation.version }}</summary>
              <ul><li v-for="(passed, key) in item.evaluation.checks" :key="key">{{ checkNames[key] ?? key }} · {{ passed ? '通过' : '失败' }}</li></ul>
            </details>
            <p v-else>暂无评分。前置阶段中止、仍在执行或旧运行都可能没有评分。</p>
          </article>
        </section>
        <details><summary>执行事件</summary>
          <ol><li v-for="event in run.events" :key="event.seq">{{ event.at }} · {{ event.kind }} · {{ event.status }}</li></ol>
        </details>
      </template>
    </section>
    <section aria-label="报价分析指标">
      <h2>我的报价分析指标</h2>
      <button type="button" :disabled="working" @click="action(loadMetrics)">读取近 24 小时指标</button>
      <div v-if="metrics">
        <p>最近 {{ metrics.hours }} 小时有活动的本人运行，最多 {{ metrics.limit }} 条。{{ metrics.truncated ? '当前样本已截断。' : '' }}</p>
        <p>运行 {{ metrics.runs }} · 尝试 {{ metrics.attempts }} · 有重试的运行 {{ metrics.retried_runs }}</p>
        <p>最后一次尝试评测通过 {{ metrics.evaluation.pass }} · 失败 {{ metrics.evaluation.fail }} · 未评分 {{ metrics.evaluation.unscored }}</p>
        <p v-if="Object.keys(metrics.attempt_errors).length">尝试错误
          <span v-for="(count, code) in metrics.attempt_errors" :key="code"> {{ code }} × {{ count }}</span>
        </p>
        <p v-if="metrics.runs === 0">当前窗口没有运行样本。</p>
        <div v-else class="scroll-table">
          <TablePage v-slot="{ rows: pageRows }" :data="metricRows">
            <table aria-label="指标分位数">
              <thead><tr><th>阶段</th><th>样本</th><th>失败</th><th>P50</th><th>P95</th></tr></thead>
              <tbody>
                <tr v-for="stage in pageRows" :key="stage.key">
                  <td>{{ stageNames[stage.name] ?? stage.name }}</td><td>{{ stage.samples }}</td><td>{{ stage.failed ?? '—' }}</td>
                  <td>{{ ms(stage.p50_ms) }}</td><td>{{ ms(stage.p95_ms) }}</td>
                </tr>
              </tbody>
            </table>
          </TablePage>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.quote-workbench { max-width: 1050px; margin: auto; padding: 24px; color: #172435; overflow-wrap: anywhere; }
header, .actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
section { padding: 20px; margin-top: 16px; border: 1px solid #dde5ed; border-radius: 10px; background: white; }
h1, h2 { margin: 0 0 12px; }
form { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
label { display: grid; gap: 4px; }
input, select, button { padding: 7px 10px; font: inherit; border: 1px solid #b6c3d0; border-radius: 4px; }
button { background: #eaf2fa; cursor: pointer; }
button:disabled { opacity: .55; cursor: default; }
table { width: 100%; margin: 10px 0; border-collapse: collapse; }
td, th { border-bottom: 1px solid #d9e1eb; padding: 7px; text-align: left; }
.actions { justify-content: start; margin: 12px 0; }
.scroll-table { overflow-x: auto; }
article + article { border-top: 1px solid #dde5ed; margin-top: 14px; }
[role=alert] { color: #a32926; }
</style>
