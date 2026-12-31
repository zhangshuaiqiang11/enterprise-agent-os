<script setup lang="ts">
import {
  computed,
  onMounted,
  ref,
} from 'vue'

import { useRouter } from 'vue-router'

import { ElMessage } from 'element-plus'

import {
  getAgentsApi,
  invokeAgentApi,
  getMcpCatalogApi,
  type McpCatalogGroup,
} from '../api/agents'

import type {
  AgentInfo,
  AgentInvokeResult,
} from '../types'

const router = useRouter()

const agents = ref<AgentInfo[]>([])

const keyword = ref('')
const mcpGroups = ref<McpCatalogGroup[]>([])
const mcpLoading = ref(false)
const mcpError = ref(false)
async function loadMcp() {
  mcpLoading.value = true
  mcpError.value = false
  try { mcpGroups.value = (await getMcpCatalogApi()).items }
  catch { mcpGroups.value = []; mcpError.value = true }
  finally { mcpLoading.value = false }
}

const loading = ref(false)

const running = ref(false)

const drawerVisible = ref(false)

const currentAgent = ref<AgentInfo | null>(null)

const inputText = ref('')

const result = ref<AgentInvokeResult | null>(null)

const supportedAgents = new Set([
  'secure-review',
  'patent-planner',
])

const departmentAgents = new Set([
  'hr-onboarding-pack',
  'hr-probation-pack',
  'hr-offboarding-sweep',
  'hr-leave-replan',
  'hr-exception-route',
  'fin-three-way-match',
  'fin-expense-batch',
  'fin-close-run',
  'fin-budget-explain',
  'fin-cash-runway',
  'legal-clause-redline',
  'legal-seal-packet',
  'legal-disclosure-review',
  'legal-dispute-pack',
  'it-access-campaign',
  'it-change-window',
  'it-incident-command',
  'sales-quote-build',
  'sales-stall-rescue',
  'sales-win-to-delivery',
  'proc-po-gate',
  'admin-asset-return',
  'exec-morning-brief',
  'cs-sla-run',
])

const filteredAgents = computed(() => {
  const value = keyword.value
    .trim()
    .toLowerCase()

  return agents.value.filter((agent) =>
    [
      agent.id,
      agent.name,
      agent.description,
      agent.capability,
    ].some((text) =>
      text.toLowerCase().includes(value),
    ),
  )
})

const isPatent = computed(
  () => currentAgent.value?.id === 'patent-planner',
)

const isDepartment = computed(
  () => departmentAgents.has(currentAgent.value?.id || ''),
)

function canRun(agentId: string) {
  return supportedAgents.has(agentId) || departmentAgents.has(agentId)
}

async function loadAgents() {
  loading.value = true

  try {
    const data = await getAgentsApi()

    agents.value = data.items
  } catch {
    agents.value = []
  } finally {
    loading.value = false
  }
}

function openAgent(agent: AgentInfo) {
  if (running.value) return

  currentAgent.value = agent

  result.value = null

  inputText.value = ''

  drawerVisible.value = true
}

async function runAgent() {
  if (
    running.value ||
    !currentAgent.value
  ) {
    return
  }

  const text = inputText.value.trim()

  if (!text) {
    ElMessage.warning('请填写业务参数')
    return
  }

  running.value = true

  result.value = null

  try {
    result.value = await invokeAgentApi(
      currentAgent.value.id,
      {
        input: isPatent.value
          ? { topic: text }
          : isDepartment.value
            ? { case_id: text }
            : { review_id: text },

        language: 'zh-CN',
      },
    )

    if (result.value.status === 'waiting_input') {
      ElMessage.success(
        isDepartment.value
          ? '材料包已做好，等待人工确认'
          : '工作流已进入人工审批',
      )
    } else if (
      isDepartment.value &&
      result.value.output.outcome === 'stopped'
    ) {
      ElMessage.warning('这次没有办完，已停下来')
    } else {
      ElMessage.success('Agent 执行完成')
    }
  } catch {
    // 请求层统一显示错误
  } finally {
    running.value = false
  }
}

function openReviews() {
  drawerVisible.value = false
  void router.push('/reviews')
}

onMounted(() => { void loadAgents(); void loadMcp() })
</script>

<template>
  <section class="page">
    <div class="toolbar">
      <div>
        <h1 class="page-title">
          Agent 中心
        </h1>

        <p class="page-description">
          当前工作空间已授权的智能体
        </p>
      </div>

      <el-button
        :loading="loading"
        @click="loadAgents(); loadMcp()"
      >
        刷新列表
      </el-button>
    </div>

    <div class="panel toolbar">
      <el-input
        v-model="keyword"
        clearable
        placeholder="搜索 Agent 名称、编号或能力"
        style="max-width: 380px"
      />

      <span class="count">
        共 {{ filteredAgents.length }} 个 Agent
      </span>
    </div>

    <div
      v-loading="loading"
      class="agent-grid"
    >
      <article
        v-for="agent in filteredAgents"
        :key="agent.id"
        class="panel agent-card"
      >
        <div class="card-header">
          <div class="agent-icon">
            {{ agent.name.slice(0, 1) }}
          </div>

          <el-tag type="info">
            v{{ agent.version }}
          </el-tag>
        </div>

        <h3>{{ agent.name }}</h3>

        <p class="description">
          {{ agent.description }}
        </p>

        <div class="capability">
          {{ agent.capability }}
        </div>

        <div class="card-footer">
          <span>{{ agent.id }}</span>

          <el-button
            type="primary"
            :disabled="!canRun(agent.id)"
            @click="openAgent(agent)"
          >
            {{
              canRun(agent.id)
                ? '发起任务'
                : '待接入表单'
            }}
          </el-button>
        </div>
      </article>
    </div>

    <el-empty
      v-if="!loading && !filteredAgents.length"
      description="暂无可用 Agent"
    />

    <div class="panel mcp-panel" v-loading="mcpLoading">
      <h2>MCP 工具目录</h2>
      <p v-if="mcpError">工具目录连接失败，请刷新重试。</p>
      <p v-else-if="!mcpLoading && !mcpGroups.length">当前账号没有 MCP 工具权限。</p>
      <div v-for="group in mcpGroups" :key="group.agent_id" class="mcp-group">
        <strong>{{ group.agent_id }}</strong>
        <el-tag :type="group.status === 'available' ? 'success' : 'warning'">
          {{ group.status === 'available' ? '已发现' : '服务不可用' }}
        </el-tag>
        <el-table v-if="group.tools.length" :data="group.tools" size="small" style="width: 100%">
          <el-table-column prop="name" label="工具" min-width="190" />
          <el-table-column prop="description" label="用途" min-width="220" />
        </el-table>
      </div>
    </div>

    <el-drawer
      v-model="drawerVisible"
      :title="currentAgent?.name"
      size="min(560px, 95vw)"
      :close-on-click-modal="!running"
      :close-on-press-escape="!running"
      :show-close="!running"
    >
      <el-form label-position="top">
        <el-form-item
          :label="isPatent ? '技术主题' : isDepartment ? '业务单号' : '审批编号'"
        >
          <el-input
            v-model="inputText"
            :type="isPatent ? 'textarea' : 'text'"
            :rows="6"
            :maxlength="isPatent ? 2000 : 100"
            :placeholder="
              isPatent
                ? '请输入需要分析的技术主题'
                : isDepartment
                  ? (currentAgent?.description.split('示例单号 ')[1] || '请输入业务单号')
                  : '例如 review-001'
            "
          />
        </el-form-item>

        <el-button
          type="primary"
          :loading="running"
          @click="runAgent"
        >
          {{ running ? '执行中' : '开始执行' }}
        </el-button>
      </el-form>

      <div v-if="result">
        <el-divider />

        <el-alert
          :title="
            result.status === 'waiting_input'
              ? (isDepartment
                ? '材料包已交出，等待人工确认'
                : '工作流已暂停，等待人工确认')
              : (isDepartment && result.output.outcome === 'stopped'
                ? '已停止，没有假装办完'
                : '执行完成')
          "
          :type="
            result.status === 'waiting_input'
              ? 'warning'
              : 'success'
          "
          :closable="false"
        />

        <p
          v-if="result.thread_id"
          class="thread-id"
        >
          Thread ID
          <br />
          {{ result.thread_id }}
        </p>

        <div class="result">{{
          result.output.summary ??
          result.output.plan ??
          JSON.stringify(result.output, null, 2)
        }}</div>

        <el-descriptions
          v-if="Object.keys(result.usage).length"
          :column="1"
          border
          style="margin-top: 18px"
        >
          <el-descriptions-item label="输入 Token">
            {{ result.usage.prompt_tokens ?? '-' }}
          </el-descriptions-item>

          <el-descriptions-item label="输出 Token">
            {{ result.usage.completion_tokens ?? '-' }}
          </el-descriptions-item>

          <el-descriptions-item label="总 Token">
            {{ result.usage.total_tokens ?? '-' }}
          </el-descriptions-item>
        </el-descriptions>

        <el-button
          v-if="result.status === 'waiting_input' && !isDepartment"
          type="primary"
          style="margin-top: 20px"
          @click="openReviews"
        >
          前往审批中心
        </el-button>
      </div>
    </el-drawer>
  </section>
</template>

<style scoped>
.mcp-panel { margin-top: 24px; padding: 20px; }
.mcp-group { margin-top: 16px; }
.mcp-group > .el-tag { margin-left: 8px; }
.agent-grid {
  display: grid;
  grid-template-columns:
    repeat(auto-fit, minmax(min(310px, 100%), 1fr));
  gap: 20px;
}

.agent-card {
  display: flex;
  flex-direction: column;
  gap: 16px;
  transition: border-color 0.2s;
}

.agent-card:hover {
  border-color: #8ba8ff;
}

.agent-icon {
  display: grid;
  place-items: center;
  width: 46px;
  height: 46px;
  color: #315de9;
  background: #edf2ff;
  font-size: 20px;
  border-radius: 12px;
}

.card-header,
.card-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.card-footer {
  border-top: 1px solid #edf0f5;
  padding-top: 18px;
  font-size: 12px;
  color: #64748b;
}

.description {
  font-size: 14px;
  color: #64748b;
  line-height: 1.75;
  flex: 1;
}

.capability {
  font-family: monospace;
  color: #315de9;
  font-size: 13px;
}

.count,
.thread-id {
  color: #64748b;
  font-size: 13px;
}

.thread-id {
  line-height: 1.8;
  margin-top: 20px;
  overflow-wrap: anywhere;
}
</style>