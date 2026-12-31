<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getAgentsApi, invokeAgentApi } from '../api/agents'
import { listManagedAgents, listAgentTemplates, createManagedAgent, updateManagedAgent,
  disableManagedAgent, type ManagedAgentInfo, type AgentTemplate } from '../api/catalog'
import type { AgentInvokeResult } from '../types'
const router = useRouter()
const agents = ref<ManagedAgentInfo[]>([])
const runnable = ref(new Set<string>())
const templates = ref<AgentTemplate[]>([])
const keyword = ref('')
const statusFilter = ref('all')
const loading = ref(false)
const loadError = ref(false)
const saving = ref(false)
const running = ref(false)
const drawerVisible = ref(false)
const currentAgent = ref<ManagedAgentInfo | null>(null)
const inputText = ref('')
const result = ref<AgentInvokeResult | null>(null)
const editorVisible = ref(false)
const editingId = ref('')
const form = ref({ name: '', description: '', template_id: '' })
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
  const q = keyword.value.trim().toLowerCase()
  return agents.value.filter(a => [a.id, a.name, a.description, a.capability].some(v => v.toLowerCase().includes(q))
    && (statusFilter.value === 'all' || a.enabled === (statusFilter.value === 'enabled')))
})
const effectiveId = computed(() => currentAgent.value?.template_id || currentAgent.value?.id || '')
const isPatent = computed(() => effectiveId.value === 'patent-planner')
const isDepartment = computed(() => departmentAgents.has(effectiveId.value))
async function loadAgents() {
  loading.value = true
  loadError.value = false
  try {
    const [items, choices] = await Promise.all([listManagedAgents(), listAgentTemplates()])
    agents.value = items
    templates.value = choices
    try {
      runnable.value = new Set((await getAgentsApi()).items.map(a => a.id))
    } catch { runnable.value = new Set() }
  } catch { loadError.value = true }
  finally { loading.value = false }
}
function openEditor(agent?: ManagedAgentInfo) {
  editingId.value = agent?.id || ''
  form.value = { name: agent?.name || '', description: agent?.description || '', template_id: agent?.template_id || '' }
  editorVisible.value = true
}
async function saveAgent() {
  const name = form.value.name.trim()
  if (!name || (!editingId.value && !form.value.template_id)) {
    ElMessage.warning('请填写名称并选择模板')
    return
  }
  saving.value = true
  try {
    if (editingId.value) await updateManagedAgent(editingId.value, { name, description: form.value.description.trim() })
    else await createManagedAgent({ ...form.value, name, description: form.value.description.trim() })
    editorVisible.value = false
    ElMessage.success('Agent 已保存')
    await loadAgents()
  } finally { saving.value = false }
}
async function changeStatus(agent: ManagedAgentInfo) {
  try {
    await ElMessageBox.confirm(agent.enabled ? '停用后将无法调用，历史记录会保留，之后可以恢复。' : '恢复后将重新检查模板授权。', agent.enabled ? '删除 Agent' : '恢复 Agent', { type: 'warning', confirmButtonText: '确定', cancelButtonText: '取消' })
  } catch { return }
  if (agent.enabled) await disableManagedAgent(agent.id)
  else await updateManagedAgent(agent.id, { enabled: true })
  ElMessage.success(agent.enabled ? 'Agent 已停用' : 'Agent 已恢复')
  await loadAgents()
}
function openAgent(agent: ManagedAgentInfo) {
  if (running.value) return
  currentAgent.value = agent
  result.value = null
  inputText.value = ''
  drawerVisible.value = true
}
async function runAgent() {
  if (running.value || !currentAgent.value) return
  const text = inputText.value.trim()
  if (!text) { ElMessage.warning('请填写业务参数'); return }
  running.value = true
  result.value = null
  try {
    result.value = await invokeAgentApi(currentAgent.value.id, {
      input: isPatent.value ? { topic: text } : isDepartment.value ? { case_id: text } : { review_id: text },
      language: 'zh-CN',
    })
    if (result.value.status === 'waiting_input') ElMessage.success('工作流等待人工确认')
    else ElMessage.success('Agent 执行完成')
  } finally { running.value = false }
}
function openReviews() { drawerVisible.value = false; void router.push('/reviews') }
onMounted(() => { void loadAgents() })
</script>

<template>
  <section class="page">
    <div class="toolbar">
      <div>
        <h1 class="page-title">Agent 中心</h1>
        <p class="page-description">管理当前租户的 Agent、模板与运行入口</p>
      </div>
      <div class="actions">
        <el-button :loading="loading" @click="loadAgents">刷新</el-button>
        <el-button type="primary" @click="openEditor()">添加 Agent</el-button>
      </div>
    </div>
    <div class="panel catalog-panel">
      <div class="catalog-tools">
        <el-input v-model="keyword" clearable placeholder="搜索名称、编号或能力" style="max-width: 320px" />
        <el-select v-model="statusFilter" style="width: 125px">
          <el-option label="全部状态" value="all" />
          <el-option label="已启用" value="enabled" />
          <el-option label="已停用" value="disabled" />
        </el-select>
        <span class="count">共 {{ filteredAgents.length }} 条</span>
      </div>
      <el-alert v-if="loadError" title="列表加载失败，请刷新重试" type="error" :closable="false" />
      <el-table v-loading="loading" :data="filteredAgents" row-key="id" stripe size="small" empty-text="暂无匹配的 Agent">
        <el-table-column label="Agent" min-width="210">
          <template #default="{ row }">
            <strong class="agent-name">{{ row.name }}</strong>
            <div class="identifier">{{ row.id }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" min-width="200" show-overflow-tooltip />
        <el-table-column prop="capability" label="能力" min-width="125" show-overflow-tooltip />
        <el-table-column label="类型" width="100">
          <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.managed ? '自建' : '内置' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }"><el-tag size="small" :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '启用' : '停用' }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="205" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="!runnable.has(row.id)" @click="openAgent(row)">运行</el-button>
            <template v-if="row.managed">
              <el-button link type="primary" @click="openEditor(row)">编辑</el-button>
              <el-button link :type="row.enabled ? 'danger' : 'primary'" @click="changeStatus(row)">{{ row.enabled ? '删除' : '恢复' }}</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <el-dialog v-model="editorVisible" :title="editingId ? '编辑 Agent' : '添加 Agent'" width="min(480px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="名称" required><el-input v-model="form.name" maxlength="200" /></el-form-item>
        <el-form-item v-if="!editingId" label="执行模板" required>
          <el-select v-model="form.template_id" placeholder="选择已授权模板" style="width: 100%">
            <el-option v-for="t in templates" :key="t.id" :label="t.name" :value="t.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" type="textarea" :rows="3" maxlength="1000" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editorVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveAgent">保存</el-button>
      </template>
    </el-dialog>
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
.catalog-panel { padding: 16px; }
.catalog-tools, .actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.catalog-tools { margin-bottom: 16px; }
.count, .identifier, .thread-id { color: #64748b; font-size: 12px; }
.agent-name { color: #25324a; font-weight: 600; }
.identifier { margin-top: 3px; overflow-wrap: anywhere; }
.thread-id { line-height: 1.8; margin-top: 20px; overflow-wrap: anywhere; }
</style>
