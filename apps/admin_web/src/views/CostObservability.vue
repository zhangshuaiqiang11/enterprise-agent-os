<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { Refresh, Close } from '@element-plus/icons-vue'
import { getCostObservability, type CostObservabilityData } from '../api/catalog'

const days = ref(7)
const selectedConversation = ref('')
const data = ref<CostObservabilityData>()
const loading = ref(false)
const error = ref('')
let latestRequest = 0

const stageNames: Record<string, string> = {
  chat_intent: '意图识别',
  chat_answer: '回答生成',
  chat_title: '会话标题',
  onboarding_scope: '入职范围抽取',
  governed_model: '受控模型',
  asset_model: 'Agent 模型',
  custom_skill: '自定义 Skill',
  subagent_planning: '子代理规划',
  connector_planning: '连接器规划',
  static_web_generation: '网页生成',
  coding_source_generation: '项目源码生成',
  chat_context_compaction: '上下文压缩',
  chat_response: '整轮回复',
}

const summary = computed(() => data.value?.summary)
const records = computed(() => data.value?.records ?? [])

function stageName(value: string) { return stageNames[value] ?? value }
function money(micro: number | null | undefined) {
  return micro == null ? '未计价' : `$${(micro / 1_000_000).toFixed(6)}`
}
function number(value: number | null | undefined) {
  return value == null ? '—' : new Intl.NumberFormat('zh-CN').format(value)
}
function duration(value: number | null | undefined) {
  return value == null ? '—' : `${value.toFixed(1)} ms`
}
function time(value: string | null | undefined) {
  return value ? new Date(value).toLocaleString() : '—'
}

async function refresh() {
  const request = ++latestRequest
  loading.value = true
  error.value = ''
  try {
    const result = await getCostObservability(days.value, selectedConversation.value || undefined)
    if (request === latestRequest) data.value = result
  } catch (cause) {
    if (request === latestRequest) {
      data.value = undefined
      error.value = cause instanceof Error ? cause.message : '成本数据读取失败'
    }
  } finally {
    if (request === latestRequest) loading.value = false
  }
}

function openConversation(id: string) {
  selectedConversation.value = id
}
function openConversationRow(row: CostObservabilityData['conversations'][number]) {
  openConversation(row.id)
}
function clearConversation() {
  selectedConversation.value = ''
}

watch([days, selectedConversation], () => {
  data.value = undefined
  void refresh()
})
onMounted(() => { void refresh() })
</script>

<template>
  <main class="cost-page">
    <header class="cost-header">
      <div>
        <h1>成本观测</h1>
        <p>按租户查看模型用量、已配置价格和每轮回复延迟。</p>
      </div>
      <div class="cost-actions">
        <el-select v-model="days" aria-label="统计周期" style="width: 132px">
          <el-option :value="7" label="最近 7 天" />
          <el-option :value="30" label="最近 30 天" />
          <el-option :value="90" label="最近 90 天" />
        </el-select>
        <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
      </div>
    </header>

    <el-alert v-if="selectedConversation" class="cost-filter" type="info" :closable="false">
      <template #title>
        正在查看单个对话
        <el-button text :icon="Close" @click="clearConversation">清除筛选</el-button>
      </template>
    </el-alert>
    <el-alert v-if="error" type="error" :title="error" show-icon />

    <el-skeleton v-if="loading && !data" :rows="6" animated />
    <template v-else-if="data">
      <section class="cost-cards" aria-label="周期汇总">
        <article class="cost-card"><span>对话数</span><strong>{{ number(summary?.conversations) }}</strong></article>
        <article class="cost-card"><span>模型调用</span><strong>{{ number(summary?.model_calls) }}</strong></article>
        <article class="cost-card"><span>输入 Token</span><strong>{{ number(summary?.input_tokens) }}</strong></article>
        <article class="cost-card"><span>输出 Token</span><strong>{{ number(summary?.output_tokens) }}</strong></article>
        <article class="cost-card"><span>已计价费用</span><strong>{{ money(summary?.known_cost_micro_usd) }}</strong></article>
        <article class="cost-card"><span>缺少价格记录</span><strong>{{ number(summary?.unknown_cost_calls) }}</strong></article>
      </section>

      <section class="cost-latency" aria-label="延迟指标">
        <div><span>模型首 Token</span><strong>{{ duration(summary?.mean_model_ttft_ms) }}</strong></div>
        <div><span>端到端首 Token</span><strong>{{ duration(summary?.mean_e2e_first_token_ms) }}</strong></div>
        <div><span>整轮回复</span><strong>{{ duration(summary?.mean_response_ms) }}</strong></div>
      </section>

      <el-card class="cost-panel" shadow="never">
        <template #header><div class="panel-title"><h2>每日用量</h2><span>按记录时间汇总模型调用、Token、已计价金额和整轮首 Token</span></div></template>
        <PagedTable :data="data.daily" newest-by="day" stripe empty-text="所选周期暂无每日用量">
          <el-table-column prop="day" label="日期" min-width="125" />
          <el-table-column prop="model_calls" label="模型调用" width="110" />
          <el-table-column label="输入 / 输出 Token" min-width="170"><template #default="scope">{{ number(scope.row.input_tokens) }} / {{ number(scope.row.output_tokens) }}</template></el-table-column>
          <el-table-column label="已计价" width="145"><template #default="scope">{{ money(scope.row.known_cost_micro_usd) }}</template></el-table-column>
          <el-table-column prop="unknown_cost_calls" label="未计价调用" width="120" />
          <el-table-column label="平均端到端首 Token" min-width="190"><template #default="scope">{{ duration(scope.row.mean_e2e_first_token_ms) }}</template></el-table-column>
        </PagedTable>
      </el-card>

      <el-card class="cost-panel" shadow="never">
        <template #header><div class="panel-title"><h2>按阶段与模型</h2><span>每行对应一个模型阶段或整轮回复观测</span></div></template>
        <PagedTable :data="data.stages" stripe empty-text="所选周期暂无用量记录">
          <el-table-column label="阶段" min-width="150"><template #default="scope">{{ stageName(scope.row.stage) }}</template></el-table-column>
          <el-table-column prop="model" label="模型别名" min-width="130" />
          <el-table-column prop="records" label="记录数" width="95" />
          <el-table-column label="输入 / 输出 Token" min-width="170"><template #default="scope">{{ number(scope.row.input_tokens) }} / {{ number(scope.row.output_tokens) }}</template></el-table-column>
          <el-table-column label="已计价" width="145"><template #default="scope">{{ money(scope.row.known_cost_micro_usd) }}</template></el-table-column>
          <el-table-column label="平均首 Token" width="140"><template #default="scope">{{ duration(scope.row.mean_ttft_ms) }}</template></el-table-column>
          <el-table-column label="平均 TPOT" width="125"><template #default="scope">{{ duration(scope.row.mean_tpot_ms) }}</template></el-table-column>
          <el-table-column label="平均阶段耗时" width="145"><template #default="scope">{{ duration(scope.row.mean_elapsed_ms) }}</template></el-table-column>
          <el-table-column label="端到端首 Token" width="155"><template #default="scope">{{ duration(scope.row.mean_e2e_first_token_ms) }}</template></el-table-column>
        </PagedTable>
      </el-card>

      <el-card class="cost-panel" shadow="never">
        <template #header><div class="panel-title"><h2>对话明细</h2><span>点击一行查看该对话的各阶段记录</span></div></template>
        <PagedTable :data="data.conversations" newest-by="last_activity" stripe empty-text="所选周期暂无对话观测" @row-click="openConversationRow">
          <el-table-column prop="title" label="对话" min-width="220" />
          <el-table-column label="最近活动" min-width="180"><template #default="scope">{{ time(scope.row.last_activity) }}</template></el-table-column>
          <el-table-column prop="model_calls" label="模型调用" width="105" />
          <el-table-column label="输入 / 输出 Token" min-width="160"><template #default="scope">{{ number(scope.row.input_tokens) }} / {{ number(scope.row.output_tokens) }}</template></el-table-column>
          <el-table-column label="已计价费用" width="145"><template #default="scope">{{ money(scope.row.known_cost_micro_usd) }}</template></el-table-column>
          <el-table-column label="最长首 Token / 回复" min-width="195"><template #default="scope">{{ duration(scope.row.e2e_first_token_ms) }} / {{ duration(scope.row.response_ms) }}</template></el-table-column>
        </PagedTable>
      </el-card>

      <el-card class="cost-panel" shadow="never">
        <template #header><div class="panel-title"><h2>模型调用记录</h2><span>最多展示 500 条，提示词和回复正文不会存入成本表</span></div></template>
        <PagedTable :data="records" newest-by="created_at" stripe empty-text="没有匹配的调用记录">
          <el-table-column label="时间" min-width="180"><template #default="scope">{{ time(scope.row.created_at) }}</template></el-table-column>
          <el-table-column label="阶段" min-width="145"><template #default="scope">{{ stageName(scope.row.stage) }}</template></el-table-column>
          <el-table-column prop="model" label="模型" min-width="125" />
          <el-table-column label="输入 / 输出 Token" min-width="165"><template #default="scope">{{ number(scope.row.input_tokens) }} / {{ number(scope.row.output_tokens) }}</template></el-table-column>
          <el-table-column label="费用" width="135"><template #default="scope">{{ scope.row.cost_basis === 'not_applicable' ? '—' : money(scope.row.cost_micro_usd) }}</template></el-table-column>
          <el-table-column label="TTFT" width="115"><template #default="scope">{{ duration(scope.row.ttft_ms ?? scope.row.e2e_first_token_ms) }}</template></el-table-column>
          <el-table-column label="TPOT" width="115"><template #default="scope">{{ duration(scope.row.tpot_ms) }}</template></el-table-column>
          <el-table-column label="耗时" width="120"><template #default="scope">{{ duration(scope.row.elapsed_ms) }}</template></el-table-column>
          <el-table-column prop="error_code" label="状态" min-width="150">
            <template #default="scope">{{ scope.row.error_code || (scope.row.cost_basis === 'unknown' ? '缺用量或单价' : '完成') }}</template>
          </el-table-column>
        </PagedTable>
      </el-card>

      <p class="cost-footnote">费用按模型网关返回的 Token 数和当前配置单价核算。没有网关用量或单价时显示未计价。供应商账单仍以其账单记录为准。</p>
    </template>
  </main>
</template>

<style scoped>
.cost-page { max-width: 1480px; margin: 0 auto; padding: 26px 30px 42px; color: var(--kyen-text, #1b2943); }
.cost-header { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 20px; }
.cost-header h1 { margin: 0 0 6px; font-size: 26px; }
.cost-header p { margin: 0; color: #71809b; }
.cost-actions { display: flex; gap: 10px; align-items: center; }
.cost-filter { margin-bottom: 16px; }
.cost-cards { display: grid; grid-template-columns: repeat(6, minmax(130px, 1fr)); gap: 12px; margin: 18px 0; }
.cost-card, .cost-latency > div { border: 1px solid #e4eaf3; border-radius: 12px; background: #fff; padding: 17px 18px; }
.cost-card span, .cost-latency span { display: block; color: #71809b; font-size: 13px; margin-bottom: 10px; }
.cost-card strong { font-size: 21px; overflow-wrap: anywhere; }
.cost-latency { display: grid; grid-template-columns: repeat(3, minmax(180px, 1fr)); gap: 12px; margin-bottom: 18px; }
.cost-latency strong { font-size: 18px; }
.cost-panel { margin: 16px 0; border-radius: 12px; }
.panel-title { display: flex; align-items: baseline; gap: 14px; }
.panel-title h2 { margin: 0; font-size: 17px; }
.panel-title span, .cost-footnote { color: #71809b; font-size: 13px; }
.cost-footnote { line-height: 1.7; }
@media (max-width: 1050px) { .cost-cards { grid-template-columns: repeat(3, minmax(125px, 1fr)); } }
@media (max-width: 680px) {
  .cost-page { padding: 18px 12px 30px; }
  .cost-header { align-items: flex-start; flex-direction: column; }
  .cost-cards { grid-template-columns: repeat(2, minmax(125px, 1fr)); }
  .cost-latency { grid-template-columns: 1fr; }
  .panel-title { align-items: flex-start; flex-direction: column; gap: 4px; }
}
</style>
