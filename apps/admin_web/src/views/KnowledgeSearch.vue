<script setup lang="ts">
import TablePage from '../components/TablePage.vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'
import http from '../api/http'
import { can, type BaseDetail } from '../api/knowledgeBases'

interface Hit {
  document_id: string
  filename: string
  version: number
  index: number
  page: number
  text: string
  context?: string | null
  edited: boolean
  lexical_rank: number | null
  vector_rank: number | null
  rank_before: number
  rank_after: number
  lexical_score: number
  vector_score: number
  fusion_score: number
  score: number
}

interface SearchResult {
  hits: Hit[]
  candidates: Hit[]
  steps: { name: string; ms: number; detail: string }[]
  answer: string
  answer_mode: 'extractive' | 'generated'
  generation_warning: string
  trace_id: string
  total_ms: number
  metrics: { precision: number; recall: number; mrr: number } | null
}

interface Evaluation {
  trace_id: string
  created_at: string
  query: string
  parameters: { top_k: number; recall_k: number; mode: keyof typeof modes; rerank: boolean; expected_ids: string[];
    generate?: boolean; include_images?: boolean }
  versions: Record<string, number>
  metrics: NonNullable<SearchResult['metrics']>
  total_ms: number
}

const props = defineProps<{ base: BaseDetail }>()
const emit = defineEmits<{ refresh: [] }>()
const url = computed(() => '/knowledge/bases/' + encodeURIComponent(props.base.id))
const published = computed(() => props.base.documents.filter(doc => doc.active != null).map(doc => ({
  id: doc.id, active: doc.active,
  name: doc.versions.find(v => v.version === doc.active)?.filename ?? doc.name,
})))
const documentNames = computed(() => new Map(published.value.map(doc => [doc.id, doc.name])))
const modes = { hybrid: '混合检索', keyword: '关键词', vector: '向量' }
const query = ref('')
const mode = ref<keyof typeof modes>('hybrid')
const topK = ref(5)
const recallK = ref(20)
const rerank = ref(true)
const generate = ref(false)
const includeImages = ref(false)
const expected = ref<string[]>([])
const busy = ref(false)
const failure = ref('')
const result = ref<SearchResult>()
const valid = computed(() => published.value.length > 0 && !!query.value.trim() && topK.value >= 1 && recallK.value >= topK.value)
const found = computed(() => new Set(result.value?.hits.map(hit => hit.document_id)))
const matched = computed(() => expected.value.filter(id => found.value.has(id)).length)
const percent = (value: number) => (value * 100).toFixed(1) + '%'
const rank = (value: number | null) => value == null ? '—' : '#' + value
const key = (hit: Hit) => [hit.document_id, hit.version, hit.index].join('/')
let request = 0

const historyOpen = ref(false)
const history = ref<Evaluation[]>([])
const sameQuestion = ref(false)
const historyBusy = ref(false)
const historyError = ref('')
const corpus = computed(() => published.value.map(doc => doc.id + '/' + doc.active).sort().join(','))
const comparable = computed(() => {
  if (!sameQuestion.value) return history.value
  const labels = new Set(expected.value)
  return history.value.filter(row => row.query === query.value.trim() &&
    row.parameters.expected_ids.length === labels.size && row.parameters.expected_ids.every(id => labels.has(id)))
})
let historyRequest = 0
onUnmounted(() => { request++; historyRequest++ })

async function loadHistory() {
  const token = ++historyRequest
  history.value = []
  historyError.value = ''
  historyBusy.value = false
  if (!historyOpen.value || !can(props.base, 'evaluate')) return
  historyBusy.value = true
  try {
    const { data } = await http.get<{ items: Evaluation[] }>(url.value + '/evaluations')
    if (token !== historyRequest) return
    history.value = data.items.filter(row => Object.keys(row.versions).length === published.value.length &&
      published.value.every(doc => row.versions[doc.id] === doc.active))
  } catch (error) {
    if (token === historyRequest) historyError.value = error instanceof Error ? error.message : '评估记录加载失败'
  } finally {
    if (token === historyRequest) historyBusy.value = false
  }
}

function restore(row: Evaluation) {
  query.value = row.query
  expected.value = [...row.parameters.expected_ids]
  topK.value = row.parameters.top_k
  recallK.value = row.parameters.recall_k
  mode.value = row.parameters.mode
  rerank.value = row.parameters.rerank
  generate.value = !!row.parameters.generate && props.base.generation_available
  includeImages.value = generate.value && !!row.parameters.include_images && props.base.vision_enabled
  sameQuestion.value = true
}

function toggleHistory(event: Event) {
  historyOpen.value = (event.currentTarget as HTMLDetailsElement).open
}
watch([() => props.base.id, () => can(props.base, 'evaluate')], () => { historyOpen.value = false })
watch([historyOpen, () => props.base.id, () => can(props.base, 'evaluate'), corpus], loadHistory)

// Never show evidence from a previous query, permission scope or corpus.
watch([() => props.base.id, () => props.base.generation_available, () => props.base.vision_enabled], () => {
  query.value = ''
  expected.value = []
  mode.value = 'hybrid'
  topK.value = 5
  recallK.value = 20
  rerank.value = true
  generate.value = props.base.generation_available
  includeImages.value = props.base.generation_available && props.base.vision_enabled
}, { immediate: true })
watch(expected, ids => { if (!ids.length) sameQuestion.value = false })
watch(topK, k => { if (k > recallK.value) recallK.value = k })
watch([
  query, mode, topK, recallK, rerank, generate, includeImages, expected,
  () => props.base.id, () => can(props.base, 'evaluate'), corpus,
], () => {
  request++
  busy.value = false
  result.value = undefined
  failure.value = ''
  const allowed = new Set(published.value.map(doc => doc.id))
  if (expected.value.length && (!can(props.base, 'evaluate') || expected.value.some(id => !allowed.has(id)))) expected.value = []
})

async function search() {
  if (busy.value || !valid.value) return
  const token = ++request
  busy.value = true
  result.value = undefined
  failure.value = ''
  try {
    const payload = {
      query: query.value.trim(), mode: mode.value, top_k: topK.value,
      recall_k: recallK.value, rerank: rerank.value,
      ...(generate.value && props.base.generation_available ? { generate: true } : {}),
      ...(generate.value && includeImages.value && props.base.vision_enabled ? { include_images: true } : {}),
      ...(can(props.base, 'evaluate') && expected.value.length ? { expected_ids: expected.value } : {}),
    }
    const { data } = await http.post<SearchResult>(url.value + '/search', payload, { timeout: 180000 })
    if (request !== token) return
    result.value = data
    if (data.metrics) void loadHistory()
  } catch (error) {
    if (request !== token) return
    failure.value = error instanceof Error ? error.message : '检索失败，请重试'
    if (error instanceof Error && 'status' in error && [403, 404, 409].includes(Number(error.status))) {
      historyRequest++
      history.value = []
      historyBusy.value = false
      emit('refresh')
    }
  } finally {
    if (request === token) busy.value = false
  }
}
</script>

<template>
  <section class="search-panel">
    <form class="panel" @submit.prevent="search">
      <div class="line">
        <el-input v-model="query" class="grow" :disabled="busy" clearable maxlength="512" @input="expected = []"
          aria-label="检索问题" placeholder="输入问题，例如摄影项目的报价包含哪些费用？" />
        <el-button native-type="submit" type="primary" :icon="Search" :loading="busy" :disabled="!valid">
          {{ can(base, 'evaluate') && expected.length ? '检索并评估' : '开始检索' }}
        </el-button>
      </div>
      <details class="tuning">
        <summary>检索设置 · {{ modes[mode] }} · Top {{ topK }} · {{ rerank ? '重排' : '未重排' }}</summary>
        <div class="line options">
          <el-radio-group v-model="mode" :disabled="busy" aria-label="检索方式" size="small">
            <el-radio-button v-for="(label, id) in modes" :key="id" :value="id">{{ label }}</el-radio-button>
          </el-radio-group>
          <label>每路召回 K <el-input-number v-model="recallK" :min="topK || 1" :max="100" :precision="0"
            :disabled="busy" size="small" aria-label="召回 K" /></label>
          <label>Top K <el-input-number v-model="topK" :min="1" :max="20" :precision="0"
            :disabled="busy" size="small" aria-label="Top K" /></label>
          <label><el-switch v-model="rerank" :disabled="busy" aria-label="重排" size="small" /> 重排</label>
        </div>
      </details>
      <div v-if="base.generation_available" class="line options">
        <label><el-switch v-model="generate" :disabled="busy" size="small" aria-label="生成答案" /> 生成答案</label>
        <label v-if="base.vision_enabled && generate">
          <el-switch v-model="includeImages" :disabled="busy" size="small" aria-label="融合命中页图片" /> 融合命中页图片
        </label>
      </div>
      <small v-if="generate">生成会将已授权的命中证据发送至配置的模型网关。开启图片融合时也会发送命中页图片。</small>
      <details v-if="can(base, 'evaluate')" class="labels">
        <summary>相关性标注{{ expected.length ? ' · 已选 ' + expected.length + ' 份文档' : '（可选）' }}</summary>
        <el-select v-model="expected" multiple :multiple-limit="100" clearable filterable collapse-tags collapse-tags-tooltip
          aria-label="本题应命中的文档" :disabled="busy || !query.trim()" no-data-text="暂无已发布文档"
          placeholder="选填 · 选择本题应命中的已发布文档，可多选">
          <el-option v-for="doc in published" :key="doc.id" :value="doc.id" :label="doc.name + ' · v' + doc.active" />
        </el-select>
      </details>
      <p v-if="failure" role="alert">{{ failure }}</p>
      <p v-else-if="!published.length">当前库暂无可检索的已发布文档。</p>
    </form>
    <template v-if="result">
      <section class="panel" aria-live="polite">
        <h3>{{ result.answer_mode === 'generated' ? '生成答案与引用' : '原文摘答与证据' }}</h3>
        <small>命中 {{ result.hits.length }} 条切片 · {{ result.total_ms }} ms</small>
        <p v-if="result.generation_warning" role="alert">{{ result.generation_warning }}</p>
        <div v-if="result.answer" class="answer">{{ result.answer }}</div>
        <p v-if="!result.hits.length">未检索到相关证据。</p>
        <article v-for="(hit, index) in result.hits" :key="key(hit)">
          <div class="line">
            <strong>[{{ index + 1 }}]　{{ hit.filename }} · v{{ hit.version }}</strong>
            <small>第 {{ hit.page }} 页 · 切片 {{ hit.index + 1 }}</small>
            <el-tag v-if="hit.edited" size="small" type="warning">已修订</el-tag>
          </div>
          <blockquote>{{ hit.text }}</blockquote>
          <details v-if="hit.context && hit.context !== hit.text"><summary>查看父块上下文</summary><blockquote>{{ hit.context }}</blockquote></details>
        </article>
      </section>
      <section v-if="can(base, 'evaluate') && expected.length && result.metrics" class="panel">
        <div class="line">
          <h3>本题评估</h3>
          <span>Recall@{{ topK }} <strong>{{ percent(result.metrics.recall) }}</strong></span>
          <span>Precision@{{ topK }} <strong>{{ percent(result.metrics.precision) }}</strong></span>
          <span>MRR <strong>{{ result.metrics.mrr.toFixed(3) }}</strong></span>
        </div>
        <p>前 {{ topK }} 条切片按文档去重，共返回 {{ found.size }} 份，命中 {{ matched }} 份。
          召回率看 {{ expected.length }} 份标注文档中找到了多少，精确率看返回的文档中有多少相关。没有命中时三项均为零。MRR 取首个相关切片的排名倒数。</p>
        <div class="line">
          <template v-for="doc in published" :key="doc.id">
            <el-tag v-if="expected.includes(doc.id)" :type="found.has(doc.id) ? 'success' : 'warning'">
              {{ found.has(doc.id) ? '命中' : '遗漏' }} · {{ doc.name }}
            </el-tag>
          </template>
        </div>
      </section>
      <details class="panel diagnostics">
        <summary>检索过程 · {{ result.steps.length }} 步 · {{ result.total_ms }} ms</summary>
        <ol class="steps">
          <li v-for="(step, i) in result.steps" :key="i">
            <strong>{{ step.name }}</strong> <span>{{ step.ms }} ms</span>
            <small>{{ step.detail }}</small>
          </li>
        </ol>
        <small>Trace {{ result.trace_id }}</small>
      </details>
      <details v-if="result.candidates.length" class="panel diagnostics">
        <summary>候选排名 · {{ result.candidates.length }} 条</summary>
        <p>按融合名次排列。每列显示名次和得分，— 表示该路未召回。展开文档名可核对切片内容。</p>
        <div class="scroll">
          <TablePage v-slot="{ rows: pageRows }" :data="result.candidates">
            <table>
              <thead><tr><th>文档与切片</th><th>BM25</th><th>向量</th><th>融合</th><th>{{ rerank ? '重排' : '最终' }}</th></tr></thead>
              <tbody>
                <tr v-for="hit in pageRows" :key="key(hit)">
                  <td>
                    <details>
                      <summary>{{ hit.filename }} · v{{ hit.version }} · 第 {{ hit.page }} 页 · #{{ hit.index + 1 }}</summary>
                      <el-tag v-if="hit.edited" size="small" type="warning">已修订</el-tag>
                      <blockquote>{{ hit.text }}</blockquote>
                    </details>
                  </td>
                  <td>{{ rank(hit.lexical_rank) }}<small v-if="hit.lexical_rank != null">{{ hit.lexical_score.toFixed(4) }}</small></td>
                  <td>{{ rank(hit.vector_rank) }}<small v-if="hit.vector_rank != null">{{ hit.vector_score.toFixed(4) }}</small></td>
                  <td>{{ rank(hit.rank_before) }}<small>{{ hit.fusion_score.toFixed(4) }}</small></td>
                  <td :class="{ selected: hit.rank_after <= topK }">{{ rank(hit.rank_after) }}<small>{{ hit.score.toFixed(4) }}</small></td>
                </tr>
              </tbody>
            </table>
          </TablePage>
        </div>
      </details>
    </template>
    <details v-if="can(base, 'evaluate')" class="panel evaluations" :open="historyOpen" @toggle="toggleHistory">
      <summary>评估记录<span v-if="historyOpen"> · {{ historyBusy ? '加载中…' : '当前语料最近 ' + history.length + ' 次' }}</span></summary>
      <div class="line history">
        <el-checkbox v-model="sameQuestion" :disabled="!expected.length">仅看当前问题和相同标注</el-checkbox>
        <el-button link type="primary" :loading="historyBusy" @click="loadHistory">刷新记录</el-button>
        <small>回填会替换上方问题、标注和检索参数，方便调整后再测。</small>
      </div>
      <p v-if="historyError" role="alert">{{ historyError }}</p>
      <p v-else-if="!historyBusy && !comparable.length">没有匹配的评估记录。选择相关文档后检索即可记录。</p>
      <div v-else-if="comparable.length" class="scroll">
        <TablePage v-slot="{ rows: pageRows }" :data="comparable" newest-by="created_at">
          <table class="runs">
            <thead><tr><th>问题与标注</th><th>每路召回 / Top K</th><th>Recall@K</th><th>Precision@K</th><th>MRR</th><th>耗时</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="row in pageRows" :key="row.trace_id">
                <td>
                  <details>
                    <summary>{{ row.query }}</summary>
                    <small v-for="id in row.parameters.expected_ids" :key="id">
                      {{ documentNames.get(id) }} · v{{ row.versions[id] }}
                    </small>
                    <small>Trace {{ row.trace_id }}</small>
                  </details>
                  <small>{{ new Date(row.created_at).toLocaleString('zh-CN') }}</small>
                </td>
                <td>{{ row.parameters.recall_k }} / {{ row.parameters.top_k }}
                  <small>{{ modes[row.parameters.mode] }} · {{ row.parameters.rerank ? '重排' : '未重排' }}</small>
                </td>
                <td>{{ percent(row.metrics.recall) }}</td>
                <td>{{ percent(row.metrics.precision) }}</td>
                <td>{{ row.metrics.mrr.toFixed(3) }}</td>
                <td>{{ row.total_ms }} ms</td>
                <td><el-button link type="primary" :disabled="busy" @click="restore(row)">回填</el-button></td>
              </tr>
            </tbody>
          </table>
        </TablePage>
      </div>
    </details>
  </section>
</template>

<style scoped>
.search-panel, .panel { display: grid; gap: 14px; min-width: 0; overflow-wrap: anywhere; font-size: 14px; }
.panel { grid-template-columns: minmax(0, 1fr); padding: 18px; }
.line, label { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.options { column-gap: 20px; }
.grow { flex: 1 1 240px; min-width: 0; }
.history { margin: 10px 0; }
details.panel { display: block; }
details[open] > summary { margin-bottom: 10px; }
.tuning, .labels { color: var(--kyen-text); font-size: 13px; }
.diagnostics > summary, .evaluations > summary { font-weight: 600; }
summary:hover { color: var(--el-color-primary); }
h3 { font-size: 16px; }
p, small { display: block; color: var(--kyen-muted); line-height: 1.6; font-size: 13px; }
[role="alert"] { color: #b42318; }
.steps { margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(160px, 100%), 1fr)); gap: 8px; list-style: none; }
li { background: #f5f8fc; padding: 12px; border-radius: 8px; line-height: 1.8; }
li span { color: #275db3; white-space: nowrap; }
.scroll { overflow: auto; max-height: 340px; }
table { width: 100%; min-width: 490px; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
th, td { text-align: right; padding: 8px 10px; border-bottom: 1px solid var(--border); width: 16%; }
th { position: sticky; top: 0; background: #f5f8fc; }
th:first-child, td:first-child { width: 36%; text-align: left; }
.runs { min-width: 760px; }
.runs :is(th, td) { width: auto; white-space: nowrap; }
.runs :is(th, td):first-child { width: 32%; white-space: normal; }
summary { cursor: pointer; line-height: 1.6; }
.selected { color: #245ab2; font-weight: 600; }
article { border-top: 1px solid var(--border); padding-top: 14px; }
.answer, blockquote { white-space: pre-wrap; line-height: 1.8; }
blockquote { margin: 8px 0 0; border-left: 3px solid #b2d0f9; padding-left: 12px; color: #405369; }
:deep(.el-tag) { max-width: 100%; }
:deep(.el-tag__content) { overflow: hidden; text-overflow: ellipsis; }
</style>
