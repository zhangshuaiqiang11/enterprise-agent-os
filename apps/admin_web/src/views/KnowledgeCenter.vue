<script setup lang="ts">
import TablePage from '../components/TablePage.vue'
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Search, Refresh } from '@element-plus/icons-vue'
import KnowledgeWorkspace from '../components/knowledge/KnowledgeWorkspace.vue'
import SqlQuestion from '../components/SqlQuestion.vue'
import { useAuthStore } from '../stores/auth'
import { listFilesApi, type AssetFileItem } from '../api/files'
import {
  ask, catalog, checkEvidence, indexDocument, knowledgeReview,
  type Answer, type Connector, type DataSourceMetrics, type EvaluationCase,
  type EvaluationRun, type EvaluationResult, type QueryTrace, type Variant, type Source,
} from '../api/knowledge'

const auth = useAuthStore()
const canRead = computed(() => auth.hasPermission('agent:invoke') && auth.hasPermission('file:read'))
const manager = computed(() => auth.hasPermission('file:manage') || auth.user?.roles.includes('admin'))
const busy = ref(false)
const sources = ref<Source[]>([])
const sourceMetrics = ref<DataSourceMetrics>()
const connectors = ref<Connector[]>([])
const readableFiles = ref<AssetFileItem[]>([])
const files = computed(() => readableFiles.value.filter(f => manager.value || f.owner_id === auth.user?.user_id))
const canManage = ref(false)
const target = ref('')
const sourceName = ref('')
const alias = ref('')
const recipients = ref<Record<string, string>>({})
const selected = ref('')
const question = ref('')
const project = ref('')
const result = ref<Answer>()
const traces = ref<Awaited<ReturnType<typeof knowledgeReview.traces>>>([])
const cases = ref<EvaluationCase[]>([])
const evaluationRuns = ref<EvaluationRun[]>([])
const activeRound = ref(1)
const evalQuery = ref('')
const evalAnswer = ref('')
const evalFiles = ref<string[]>([])
const datasetRound = ref(1)
const variant = ref<Variant>('hybrid')
const variants: Record<Variant, string> = {
  hybrid: '混合检索基线', agentic_no_graph: '智能路由 · 关闭图谱', agentic: '智能路由 · 按需使用图谱',
}
const traceDetail = ref<QueryTrace>()
const inspecting = ref<{ runId: string; result: EvaluationResult }>()
const reviewLabel = ref('')
const reviewNote = ref('')
const showTrace = ref(false)
const comparison = computed(() => {
  const current = evaluationRuns.value.find(r => r.report.dataset_round === datasetRound.value)
  return current?.report.corpus_version ? evaluationRuns.value.filter(r =>
    r.report.corpus_version === current.report.corpus_version
    && r.dataset_version === current.dataset_version && r.report.model === current.report.model
    && r.report.dataset_round === datasetRound.value) : []
})
function fileName(id: string) {
  return readableFiles.value.find(f => f.id === id)?.filename ?? id
}
function rate(value?: number | null) {
  return value == null ? '—' : (value * 100).toFixed(1) + '%'
}
const evalMustAbstain = ref(false)
const reviewLabels: Record<string, string> = {
  correct: '答案与证据均正确', missed_evidence: '漏掉关键证据', wrong_route: '选错检索路径',
  bad_citation: '引错原文或页码', permission: '权限异常', should_abstain: '有疑问仍作答', other: '其他',
}
const indexed = ref('')
const tab = ref('bases')
const sourceView = ref('catalog')
const assets = computed(() => sources.value.find(s => s.kind === 'minio' && s.status === 'ready'))
const sqlSource = computed(() => sources.value.find(s =>
  s.kind === 'postgresql' && s.connection_ref === 'platform' && s.status === 'ready'))
const metricRows = computed(() => {
  const actions = sourceMetrics.value?.actions ?? {}
  return [
    ['登记', actions.register],
    ['连接测试', actions.test],
    ['结构发现', actions.discover],
    ['授权', actions.grant],
    ['撤权', actions.revoke],
  ] as const
})
const available = computed(() => connectors.value.filter(c =>
  !sources.value.some(s => s.connection_ref === c.connection_ref)))
const labels = { registered: '已登记', connected: '已连接', ready: '可用', failed: '连接失败' }
const roundNames = [
  '基础检索基线', '复杂版面与父子证据', 'Agentic 路由、图谱与权限', '消融、延迟与成本',
]
const roundGoals = [
  '从中文手册和业务资料选 8 道有据可查的题，再出 2 道资料没提过的题。先写预期，再用混合检索跑一遍，逐题核对命中文件和拒答。',
  '找同一型号的参数表、图注和扫描页。核对页码、表头、单位与双栏阅读顺序，把“文件找对、段落找错”的例子标出来。',
  '用两份中文手册出一道对比题。看子问题、图谱状态和引用。撤销一份文件的读取权限后，重查旧证据，确认内容已隐藏。',
  '固定题集和资料版本，依次跑三种策略。先检查图谱是否实际调用，再比较召回、误拒、p95 和调用次数，记录值得保留的策略。',
]

async function load() {
  result.value = undefined
  indexed.value = ''
  sources.value = []
  sourceMetrics.value = undefined
  readableFiles.value = []
  evalFiles.value = []
  showTrace.value = false
  traceDetail.value = undefined
  selected.value = ''
  const all = await catalog.list()
  canManage.value = all.can_manage
  sources.value = all.can_manage ? all.items : (await catalog.list(true)).items
  if (tab.value !== 'sources') return
  if (all.can_manage && sourceView.value === 'catalog') {
    connectors.value = await catalog.connectors()
    sourceMetrics.value = await catalog.metrics()
    alias.value = available.value.find(c => c.kind === 'minio')?.connection_ref
      ?? available.value[0]?.connection_ref ?? ''
  }
  if (sourceView.value !== 'catalog' && assets.value && canRead.value) {
    const published = await listFilesApi({ status: 'published' })
    readableFiles.value = published.items.filter(f =>
      ['text', 'document'].includes(f.media_kind))
    selected.value = files.value[0]?.id ?? ''
  }
}

async function loadEvaluation() {
  cases.value = []
  evaluationRuns.value = []
  traces.value = []
  cases.value = await knowledgeReview.cases(datasetRound.value)
  evaluationRuns.value = await knowledgeReview.runs()
  traces.value = await knowledgeReview.traces()
}

async function onTabChange(name: string | number) {
  cases.value = []
  traces.value = []
  evaluationRuns.value = []
  result.value = undefined
  showTrace.value = false
  traceDetail.value = undefined
  if (name !== 'sources') sourceView.value = 'catalog'
  if (name !== 'bases') await run(refresh)
}

async function addEvaluationCase() {
  if (!evalQuery.value.trim() || (!evalMustAbstain.value && !evalFiles.value.length)) return
  await knowledgeReview.addCase({
    round_no: datasetRound.value,
    query: evalQuery.value.trim(),
    expected_answer: evalMustAbstain.value ? undefined : evalAnswer.value.trim() || undefined,
    expected_file_ids: evalMustAbstain.value ? [] : evalFiles.value,
    must_abstain: evalMustAbstain.value,
  })
  evalQuery.value = ''
  evalAnswer.value = ''
  evalFiles.value = []
  evalMustAbstain.value = false
  await loadEvaluation()
  ElMessage.success('已保存到所选题集')
}

async function changeRound(round: number) {
  if (busy.value) return
  activeRound.value = round
  datasetRound.value = round === 4 ? 1 : round
  variant.value = round === 1 || round === 4 ? 'hybrid' : round === 2 ? 'agentic_no_graph' : 'agentic'
  await run(loadEvaluation)
}

async function runEvaluation() {
  const report = await knowledgeReview.run(activeRound.value, datasetRound.value, variant.value)
  await loadEvaluation()
  ElMessage.success(`第 ${activeRound.value} 轮跑完，共 ${report.case_count} 题`)
}

async function inspectTrace(id: string, runId?: string, item?: EvaluationResult) {
  traceDetail.value = undefined
  inspecting.value = undefined
  traceDetail.value = await knowledgeReview.trace(id)
  if (runId && item && traceDetail.value.metrics.citation_count === traceDetail.value.citations.length) {
    inspecting.value = { runId, result: item }
    reviewLabel.value = item.review_label ?? ''
    reviewNote.value = item.review_note ?? ''
  }
  showTrace.value = true
}

async function reviewCase() {
  const current = inspecting.value
  if (!current || !reviewLabel.value) return
  await knowledgeReview.review(current.result.case_id, reviewLabel.value, reviewNote.value.trim(), current.runId)
  showTrace.value = false
  await loadEvaluation()
  ElMessage.success('已保存这次运行的复盘')
}

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  try { await action() }
  catch { result.value = undefined } // HTTP interceptor shows the server's sanitized message
  finally { busy.value = false }
}

async function register() {
  const connection = available.value.find(item => item.connection_ref === alias.value)
  if (!connection || !sourceName.value.trim()) return
  try {
    await catalog.register(sourceName.value.trim(), connection)
    sourceName.value = ''
  } finally { await load() }
}

async function inspect(id: string, action: 'test' | 'discover') {
  try {
    await catalog.inspect(id, action)
    ElMessage.success(action === 'test' ? '连接成功' : '结构已更新')
  } finally { await load() }
}

async function grant(id: string, allow: boolean) {
  const user = recipients.value[id]?.trim()
  if (!user) return
  try { await catalog.grant(id, user, allow) }
  finally { sourceMetrics.value = await catalog.metrics() }
  recipients.value[id] = ''
  result.value = undefined
  ElMessage.success(allow ? '已授权数据源，文件仍需单独授权' : '已撤销数据源授权')
}

async function build() {
  if (!assets.value || !selected.value) return
  result.value = undefined
  indexed.value = ''
  const info = await indexDocument(assets.value.id, selected.value)
  indexed.value = `版本 v${info.version} · ${info.chunks} 个切片 · ${info.model} · 图谱 ${info.graph?.status ?? "未记录"}`
}

async function search() {
  if (!assets.value || !question.value.trim()) return
  result.value = undefined
  target.value = ''
  result.value = await ask(assets.value.id, question.value.trim(), project.value.trim() || undefined)
}

async function verify(id: string) {
  target.value = ''
  const live = await checkEvidence(id)
  const hit = result.value?.citations.find(c => c.id === id)
  if (hit && live.sha256 === hit.sha256 && live.text === hit.text) target.value = id
  else { result.value = undefined; ElMessage.warning('引用已变更，请重新检索') }
}

async function refresh() {
  await load()
  if (tab.value === 'sources' && sourceView.value === 'evaluation') await loadEvaluation()
}

</script>

<template>
  <section class="knowledge">
    <header>
      <div><h1>数据与知识库</h1><p>管理企业资料与访问权限，验证检索结果，查询业务数据。</p></div>
      <el-button v-if="tab !== 'bases'" :icon="Refresh" :loading="busy" @click="run(refresh)">刷新</el-button>
    </header>
    <el-tabs v-model="tab" @tab-change="onTabChange">
      <el-tab-pane label="知识库" name="bases" :disabled="busy">
        <KnowledgeWorkspace v-if="tab === 'bases'" />
      </el-tab-pane>
      <el-tab-pane label="数据问答" name="sql" :disabled="busy">
        <template v-if="tab === 'sql'">
          <p v-if="busy" role="status">正在更新数据源…</p>
          <SqlQuestion v-else-if="sqlSource" :key="sqlSource.id" :source="sqlSource" />
          <article v-else class="notice">
            <h2>暂无可用于问答的 PostgreSQL 数据源</h2>
            <p>{{ canManage ? '在数据源目录登记 platform，测试连接并发现结构，然后再来提问。' : '请联系管理员，确认已完成 platform 的结构发现并授予你数据源和业务读取权限。' }}</p>
            <el-button :disabled="busy" @click="tab = 'sources'">查看数据源目录</el-button>
          </article>
        </template>
      </el-tab-pane>
      <el-tab-pane label="数据源目录" name="sources" :disabled="busy">
        <el-radio-group v-model="sourceView" aria-label="数据源功能" :disabled="busy" class="source-switch"
          @change="onTabChange('sources')">
          <el-radio-button value="catalog">连接与授权</el-radio-button>
          <el-radio-button value="search">文件检索</el-radio-button>
          <el-radio-button value="evaluation">文件检索评估</el-radio-button>
        </el-radio-group>
        <template v-if="sourceView === 'catalog'">
          <article v-if="canManage && sourceMetrics">
            <div class="row"><h2>本租户最近 1000 条已记录事件</h2><small>当前总量 {{ sourceMetrics.total }}</small></div>
            <div class="metric-grid">
              <div v-for="([name, metric]) in metricRows" :key="name" class="metric">
                <strong>{{ name }}</strong>
                <span>次数 {{ metric?.count ?? 0 }} · 失败 {{ metric?.failed ?? 0 }}</span>
                <span>p50 {{ metric?.p50_ms ?? '—' }} ms · p95 {{ metric?.p95_ms ?? '—' }} ms</span>
                <span v-if="name === '结构发现'">最近成功发现 {{ metric?.latest_tables ?? '—' }} 张表 / {{ metric?.latest_columns ?? '—' }} 列</span>
              </div>
            </div>
            <small>统计管理员操作与已记录的业务失败，排除未授权或资源不可见的请求。耗时为服务端计时。</small>
          </article>
          <article v-if="canManage && available.length">
            <h2>登记数据源</h2>
            <form class="row" @submit.prevent="run(register)">
              <el-input v-model="sourceName" maxlength="128" placeholder="数据源名称" />
              <el-select v-model="alias" placeholder="预配置连接">
                <el-option v-for="c in available" :key="c.connection_ref" :value="c.connection_ref" :label="c.kind + ' · ' + c.connection_ref" />
              </el-select>
              <el-button type="primary" native-type="submit" :disabled="busy || !alias || !sourceName.trim()">登记</el-button>
            </form>
          </article>
          <article v-if="!sources.length && !busy">暂无已授权的数据源</article>
          <article v-for="s in sources" :key="s.id">
            <div class="row">
              <h2>{{ s.name }}</h2>
              <el-tag :type="s.status === 'ready' ? 'success' : s.status === 'failed' ? 'danger' : 'info'">{{ labels[s.status] }}</el-tag>
              <small>{{ s.kind }} · {{ s.connection_ref }}</small>
            </div>
            <div v-if="s.can_manage" class="row">
              <el-button :disabled="busy" @click="run(() => inspect(s.id, 'test'))">测试连接</el-button>
              <el-button :disabled="busy" @click="run(() => inspect(s.id, 'discover'))">发现结构</el-button>
            </div>
            <details v-for="table in s.schema" :key="table.name">
              <summary>{{ table.name }} · {{ table.columns.length }} 个字段</summary>
              <p v-for="column in table.columns" :key="column.name">{{ column.name }} · {{ column.type }}</p>
            </details>
            <div v-if="s.can_manage" class="row">
              <el-input v-model="recipients[s.id]" placeholder="同租户用户 ID" maxlength="64" />
              <el-button :disabled="busy || !recipients[s.id]?.trim()" @click="run(() => grant(s.id, true))">授权</el-button>
              <el-button :disabled="busy || !recipients[s.id]?.trim()" @click="run(() => grant(s.id, false))">撤销授权</el-button>
            </div>
          </article>
        </template>
        <template v-else-if="sourceView === 'search'">
          <article v-if="!assets || !canRead" class="notice">
            <h2>{{ !assets ? '暂时没有可用的文件数据源' : '当前账号缺少文件读取或 Agent 调用权限' }}</h2>
            <p v-if="!assets">{{ canManage ? '在数据源目录登记 MinIO，测试连接并发现结构后即可建立索引。' : '请联系管理员授予 MinIO 数据源和目标文件的读取权限。' }}</p>
            <el-button v-if="!assets" :disabled="busy" @click="sourceView = 'catalog'; onTabChange('sources')">查看连接与授权</el-button>
          </article>
          <div v-else class="grid">
            <div>
              <article>
                <h2>{{ assets.name }}</h2>
                <form class="row" @submit.prevent="run(search)">
                  <el-input v-model="question" @input="result = undefined" maxlength="512" placeholder="例如，差旅报销需要哪些凭证？" :disabled="busy" />
                  <el-button type="primary" :icon="Search" native-type="submit" :disabled="busy || !question.trim()">检索</el-button>
                </form>
                <el-input v-model="project" @input="result = undefined" clearable maxlength="64" placeholder="限定项目 ID（可选）" :disabled="busy" />
              </article>
              <article v-if="result" aria-live="polite">
                <h2>原文摘答</h2>
                <p class="trace-meta">路由 {{ result.route }} · {{ result.plan.reason }} · Agent 步数 {{ result.metrics.agent_steps }} · Neo4j {{ result.metrics.graph_status }}</p>
                <p class="trace-meta">总耗时 {{ result.metrics.total_ms }} ms · 检索 {{ result.metrics.retrieval_ms }} ms · 候选 {{ result.metrics.candidate_count }} · Trace {{ result.trace_id }}</p>
                <details class="trace-plan"><summary>展开本次 Agent 计划</summary>
                  <p>子问题：{{ result.plan.subqueries.join(' / ') || '需要先澄清' }}</p>
                  <p>最大步骤预算：{{ result.plan.max_steps }}</p>
                </details>
                <div class="excerpt">{{ result.answer }}</div>
                <small>检索模型 {{ result.model }}</small>
                <section v-for="(hit, i) in result.citations" :key="hit.id" class="evidence">
                  <strong>[{{ i + 1 }}] {{ hit.filename }} · v{{ hit.version }}</strong>
                  <p>{{ hit.project_id }} · 第 {{ hit.page }} 页 · 切片 {{ hit.position + 1 }} · 字符 [{{ hit.start }}, {{ hit.end }})</p>
                  <blockquote>{{ hit.text }}</blockquote>
                  <details><summary>查看匹配分数与文件指纹</summary>
                    <p>关键词 {{ hit.lexical_score }} · 向量 {{ hit.vector_score }} · 融合 {{ hit.fusion_score }} · 重排 {{ hit.score }}</p>
                    <code>SHA-256 {{ hit.sha256 }}</code>
                  </details>
                  <el-button link type="primary" :disabled="busy" @click="run(() => verify(hit.id))">
                    {{ target === hit.id ? '已核对当前引用与权限' : '核对引用' }}
                  </el-button>
                </section>
              </article>
            </div>
            <article v-if="manager || auth.hasPermission('file:write')">
              <h2>建立索引</h2>
              <p>选择已发布的文本或文字版 PDF。换版后请重新建立索引。</p>
              <el-select v-model="selected" placeholder="暂无可索引文件" filterable :disabled="busy" @change="indexed = ''">
                <el-option v-for="f in files" :key="f.id" :value="f.id" :label="f.filename + ' · v' + f.current_version + ' · ' + f.project_id" />
              </el-select>
              <div class="row">
                <el-button :disabled="busy || !selected" @click="run(build)">建立索引</el-button>
                <router-link to="/files">前往文件中心</router-link>
              </div>
              <small v-if="indexed" role="status">已索引 {{ indexed }}</small>
            </article>
          </div>
        </template>
        <template v-else>
          <article>
            <div class="row"><h2>文件索引评估</h2><el-button :disabled="busy" @click="run(loadEvaluation)">刷新实验记录</el-button></div>
            <el-radio-group aria-label="实战轮次" :model-value="activeRound" :disabled="busy" @change="changeRound(Number($event))">
              <el-radio-button v-for="n in 4" :key="n" :value="n">第 {{ n }} 轮</el-radio-button>
            </el-radio-group>
            <p><strong>{{ roundNames[activeRound - 1] }}</strong> · {{ roundGoals[activeRound - 1] }}</p>
            <div class="row">
              <span>使用题集</span>
              <el-select v-model="datasetRound" aria-label="使用题集" :disabled="busy" @change="run(loadEvaluation)">
                <el-option v-for="n in 4" :key="n" :value="n" :label="'第 ' + n + ' 轮题集'" />
              </el-select>
              <span>检索策略</span>
              <el-select v-model="variant" aria-label="检索策略" :disabled="busy">
                <el-option v-for="(name, key) in variants" :key="key" :value="key" :label="name" />
              </el-select>
              <el-button type="primary" :disabled="busy || !cases.length" @click="run(runEvaluation)">运行第 {{ activeRound }} 轮（{{ cases.length }} 题）</el-button>
            </div>
            <small>选定题集后可以只更换策略。每次运行保存一份报告，人工复盘按运行和题目单独记录。</small>
          </article>
          <article>
            <h2>第 {{ datasetRound }} 轮题集 · 先写下判断标准</h2>
            <form class="eval-form" @submit.prevent="run(addEvaluationCase)">
              <el-input v-model="evalQuery" maxlength="512" placeholder="问题，例如 EOS R50 的有效像素是多少？" :disabled="busy" />
              <el-input v-model="evalAnswer" maxlength="2000" :disabled="busy || evalMustAbstain" placeholder="预期原文片段（仅检查是否包含）" />
              <el-select v-model="evalFiles" multiple :multiple-limit="20" clearable filterable :disabled="busy || evalMustAbstain" placeholder="选择应命中的已索引文件，可多选">
                <el-option v-for="f in readableFiles" :key="f.id" :value="f.id" :label="f.filename + ' · v' + f.current_version + ' · ' + f.project_id" />
              </el-select>
              <div class="row">
                <el-checkbox v-model="evalMustAbstain" :disabled="busy">应拒答</el-checkbox>
                <el-button native-type="submit" :disabled="busy || !evalQuery.trim() || (!evalMustAbstain && !evalFiles.length)">保存到题集 {{ datasetRound }}</el-button>
              </div>
            </form>
            <small>可答题必须选文件。列表包含可读的已发布文件，保存时校验索引。每题取前五条引用，拒答题不计入文件召回率。</small>
            <details v-if="cases.length"><summary>查看 {{ cases.length }} 道题及预期证据</summary>
              <div v-for="item in cases" :key="item.id" class="case-row">
                <strong>{{ item.query }}</strong>
                <small>{{ item.must_abstain ? '应拒答' : '应回答' }} · {{ item.expected_file_ids.map(fileName).join('、') || '未指定文件' }}</small>
                <p v-if="item.expected_answer">预期片段 {{ item.expected_answer }}</p>
              </div>
            </details>
          </article>
          <article v-if="comparison.length">
            <h2>同题集对比 · {{ comparison[0]?.dataset_version }}</h2>
            <small>仅对比题集、语料指纹和向量模型相同的记录。图谱调用次数反映工作量，未折算费用。</small>
            <div class="compare">
              <TablePage v-slot="{ rows: pageRows }" :data="comparison" newest-by="created_at">
                <table>
                  <thead><tr><th>运行时间</th><th>策略</th><th>文件召回@5</th><th>首个命中 MRR@5</th><th>误拒率</th><th>p95（ms）</th><th>图谱调用</th></tr></thead>
                  <tbody><tr v-for="entry in pageRows" :key="entry.id">
                    <td>{{ entry.created_at ? new Date(entry.created_at).toLocaleString() : '—' }}</td>
                    <td>{{ entry.report.variant ? variants[entry.report.variant] : '未记录' }}</td>
                    <td>{{ rate(entry.report.retrieval_recall_at_5) }}</td><td>{{ entry.report.mrr_at_5 ?? '—' }}</td>
                    <td>{{ rate(entry.report.false_abstention_rate) }}</td><td>{{ entry.report.latency_p95_ms }}</td><td>{{ entry.report.graph_calls ?? '—' }}</td>
                  </tr></tbody>
                </table>
              </TablePage>
            </div>
          </article>
          <article>
            <h2>最近评估报告</h2>
            <p>文件召回看找全了多少指定文件，命中率看至少找到一份的题占比。片段匹配只检查文字，答案与证据是否一致由你复核。无样本或未记录的指标显示为 —。</p>
            <p v-if="!evaluationRuns.length">还没有运行记录。</p>
            <div v-for="entry in evaluationRuns" :key="entry.id" class="run-card">
              <strong>第 {{ entry.round_no }} 轮 · {{ entry.report.variant ? variants[entry.report.variant] : '旧版报告' }} · 题集 {{ entry.report.dataset_round ?? entry.round_no }} · {{ entry.case_count }} 题</strong>
              <small>{{ entry.created_at }} · {{ entry.report.model ?? '未记录模型' }} · 题集 {{ entry.dataset_version }} · 语料 {{ entry.report.corpus_version ?? '未记录' }}</small>
              <p>文件召回@5 {{ rate(entry.report.retrieval_recall_at_5) }} · 文件命中 {{ rate(entry.report.evidence_hit_rate) }} · MRR@5 {{ entry.report.mrr_at_5 ?? '—' }} · 片段匹配 {{ rate(entry.report.answer_match_rate) }}</p>
              <p>应答与拒答判断准确率 {{ rate(entry.report.abstention_accuracy) }} · 应拒题拒答率 {{ rate(entry.report.abstention_recall) }} · 可答题误拒率 {{ rate(entry.report.false_abstention_rate) }}</p>
              <p>p50 {{ entry.report.latency_p50_ms }} ms · p95 {{ entry.report.latency_p95_ms }} ms · 图谱调用 {{ entry.report.graph_calls ?? '—' }} 次</p>
              <details><summary>逐题复盘 · 已标注 {{ entry.report.cases.filter(c => c.review_label).length }} / {{ entry.case_count }}</summary>
                <div v-for="(item, index) in entry.report.cases" :key="item.case_id" class="case-row">
                  <strong>{{ index + 1 }}. {{ cases.find(c => c.id === item.case_id)?.query ?? '查看该次提问和引用' }}</strong>
                  <small>片段匹配 {{ item.answer_match == null ? '—' : item.answer_match ? '是' : '否' }} · 文件召回 {{ rate(item.recall_at_5) }} · 拒答判断{{ item.abstention_correct ? '正确' : '错误' }} · {{ item.latency_ms }} ms · {{ item.route }} · {{ item.graph_status }}</small>
                  <div><el-button :disabled="busy" @click="run(() => inspectTrace(item.trace_id, entry.id, item))">核对证据并复盘</el-button>
                    {{ item.review_label ? reviewLabels[item.review_label] : '待复盘' }} {{ item.review_note }}
                  </div>
                </div>
              </details>
            </div>
          </article>
          <article>
            <h2>最近查询</h2>
            <p v-if="!traces.length">当前账号还没有查询记录。</p>
            <div v-for="trace in traces" :key="trace.id" class="row">
              <strong>{{ trace.query }}</strong>
              <small>{{ trace.route }} · {{ trace.metrics.total_ms }} ms · 图谱 {{ trace.metrics.graph_status }}</small>
              <el-button link type="primary" :disabled="busy" @click="run(() => inspectTrace(trace.id))">查看路径和证据</el-button>
            </div>
          </article>
          <el-dialog v-model="showTrace" title="复核这次检索" width="min(760px, 94vw)" destroy-on-close>
            <div v-if="traceDetail" class="trace-body">
              <strong>{{ traceDetail.query }}</strong>
              <small>Trace {{ traceDetail.id }}</small>
              <p>{{ traceDetail.route }} · {{ traceDetail.plan.reason }} · 图谱 {{ traceDetail.metrics.graph_status }}</p>
              <p v-if="traceDetail.metrics.stop_reason === 'missing_field'">拒答原因 · 可见候选中未找到所问字段「{{ traceDetail.metrics.required_field }}」</p>
              <p v-else-if="traceDetail.metrics.stop_reason === 'no_evidence'">拒答原因 · 没有达到检索条件的可见证据</p>
              <p>子问题 {{ traceDetail.plan.subqueries.join(' / ') || '需要澄清' }}</p>
              <p>规划 {{ traceDetail.metrics.plan_ms }} ms · 检索 {{ traceDetail.metrics.retrieval_ms }} ms · 合计 {{ traceDetail.metrics.total_ms }} ms</p>
              <p>候选 {{ traceDetail.metrics.candidate_count }} · 当时引用 {{ traceDetail.metrics.citation_count }} · 步数 {{ traceDetail.metrics.agent_steps }}</p>
              <p v-if="traceDetail.metrics.graph_calls">图谱调用 {{ traceDetail.metrics.graph_calls }} 次 · 命中 {{ traceDetail.metrics.graph_matches }} · 耗时 {{ traceDetail.metrics.graph_ms }} ms（计入检索）</p>
              <blockquote>{{ traceDetail.answer }}</blockquote>
              <details v-for="(citation, i) in traceDetail.citations" :key="citation.id">
                <summary>[{{ i+1 }}] {{ citation.filename }} · v{{ citation.version }} · 第 {{ citation.page }} 页 · {{ citation.element_type }} · 分数 {{ citation.score }}</summary>
                <p v-if="citation.metadata?.rows">识别到 {{ citation.metadata.rows }} 行、{{ citation.metadata.columns }} 列</p>
                <p>关键词 {{ citation.lexical_score ?? '—' }} · 向量 {{ citation.vector_score ?? '—' }} · 融合 {{ citation.fusion_score ?? '—' }} · 图谱 {{ citation.graph_score ?? '—' }}</p>
                <p v-if="citation.matched_subqueries?.length">匹配子问题 {{ citation.matched_subqueries.join(' / ') }}</p>
                <blockquote>{{ citation.text }}</blockquote>
                <p v-for="(line,j) in citation.metadata?.ocr_lines" :key="j">OCR {{ line.text }} · 位置 {{ line.bbox }} · 置信度 {{ line.confidence ?? '—' }}</p>
              </details>
              <form v-if="inspecting" class="review-form" @submit.prevent="run(reviewCase)">
                <strong>这一次的回答和证据是否一致？</strong>
                <el-select v-model="reviewLabel" placeholder="选择复盘结论" :disabled="busy">
                  <el-option v-for="(name,key) in reviewLabels" :key="key" :value="key" :label="name" />
                </el-select>
                <el-input v-model="reviewNote" type="textarea" :disabled="busy" maxlength="2000" placeholder="记录页码、遗漏的条件和下一次要验证的改动" />
                <el-button type="primary" native-type="submit" :disabled="busy || !reviewLabel">保存本次复盘</el-button>
              </form>
            </div>
          </el-dialog>
        </template>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.knowledge { flex: none; width: min(1360px, 100%); box-sizing: border-box; padding: clamp(12px, 3vw, 32px); margin: 0 auto; overflow-wrap: anywhere; }
.source-switch { margin-bottom: 16px; }
header, .row { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
header { justify-content: space-between; margin-bottom: 16px; }
h1, h2 { margin: 0; font-size: 22px; }
h2 { font-size: 16px; }
p, small, summary { color: var(--kyen-muted); font-size: 14px; line-height: 1.65; margin: 6px 0; }
article { padding: 20px; background: white; border: 1px solid var(--border); border-radius: 14px; margin-bottom: 16px; min-width: 0; }
.grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(260px, 33%); gap: 18px; align-items: start; }
.row { margin: 12px 0; }
.row :is(.el-input, .el-select) { flex: 1 1 180px; }
.el-button + .el-button { margin-left: 0; }
.excerpt, blockquote { line-height: 1.8; white-space: pre-wrap; margin: 14px 0; }
blockquote { border-left: 3px solid #128472; padding-left: 12px; }
.evidence { border-top: 1px solid var(--border); padding-top: 18px; margin-top: 16px; }
.trace-meta { font-size: 12px; color: #52657a; }
.trace-plan { margin: 10px 0 14px; }
.eval-form { margin: 12px 0; display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-items: center; }
.case-row, .run-card { display: grid; gap: 8px; border-top: 1px solid var(--border); padding: 14px 0; margin-top: 8px; }
.compare { overflow-x: auto; margin-top: 12px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 10px; white-space: nowrap; border-bottom: 1px solid var(--border); }
.trace-body { overflow-wrap: anywhere; }
.trace-body small { display: block; }
.review-form { display: grid; gap: 10px; margin-top: 20px; }
.review-form .el-button { justify-self: start; }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin: 14px 0; }
.metric { display: grid; gap: 5px; padding: 12px; border: 1px solid var(--border); border-radius: 10px; font-size: 13px; color: var(--kyen-muted); }
.metric strong { color: #17283f; }
summary { cursor: pointer; }
a { color: #086c60; font-size: 14px; }
@media (max-width: 940px) { .grid { grid-template-columns: minmax(0, 1fr); gap: 0; } }
@media (max-width: 620px) { .eval-form { grid-template-columns: 1fr; } }
</style>
