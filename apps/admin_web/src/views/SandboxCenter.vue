<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Plus } from '@element-plus/icons-vue'
import { useAuthStore } from '../stores/auth'
import {
  createSandbox, deleteSandboxTemplate, getSandboxPolicy, listSandboxEvents, listSandboxSnapshots,
  listSandboxTemplates, listSandboxUsers, listSandboxes, operateSandbox, reclaimSandboxes, saveSandboxPolicy,
  saveSandboxTemplate, type SandboxItem, type SandboxList,
} from '../api/sandboxes'

const router = useRouter()
const auth = useAuthStore()
const tab = ref('overview')
const loading = ref(false)
const error = ref('')
const data = ref<SandboxList>()
const policy = ref<any>()
const templates = ref<any[]>([])
const events = ref<any[]>([])
const snapshots = ref<any[]>([])
const users = ref<Array<{ user_id: string; username: string; display_name: string }>>([])
const keyword = ref('')
const kind = ref('all')
const status = ref('all')
const createOpen = ref(false)
const creating = ref(false)
const form = ref({ name: '调试沙箱', template_id: '', image: 'python:3.12-slim', ttl_seconds: 600 })
const templateForm = ref({ name: '', image: 'python:3.12-slim', cpu: '1', memory: '512Mi', ttl_seconds: 600, enabled: true })

const kindLabel: Record<string, string> = {
  audit: '附件审计', coding_build: 'Coding 构建', coding_preview: 'Coding 预览', debug: '调试沙箱',
}
const statusLabel: Record<string, string> = {
  pending: '创建中', running: '运行中', paused: '已暂停', stopping: '停止中',
  terminated: '已回收', failed: '失败', expired: '已过期', unknown: '未知',
}
const eventLabel: Record<string, string> = {
  create: '创建', destroy: '回收', pause: '暂停', resume: '恢复', renew: '续期',
  grant: '授权', revoke: '撤销授权', inspect: '查看现场', read: '查看详情',
  'file.read': '读取文件', 'file.write': '写入文件', 'file.delete': '删除文件',
  'secret.put': '注入凭据', 'secret.revoke': '作废凭据', snapshot: '创建快照',
  reclaim: '批量回收', 'policy.update': '更新策略', 'template.save': '保存模板',
  'template.delete': '删除模板',
}
const resultLabel: Record<string, string> = { allow: '允许', deny: '拒绝', error: '失败' }
const userName = computed(() => Object.fromEntries(users.value.map(user => [user.user_id, user.display_name || user.username])))

const rows = computed(() => (data.value?.items || []).filter(item => {
  const text = `${item.name} ${item.sandbox_id || ''} ${item.owner_name}`.toLowerCase()
  return (!keyword.value || text.includes(keyword.value.toLowerCase()))
    && (kind.value === 'all' || item.kind === kind.value)
    && (status.value === 'all' || item.status === status.value)
}))

function time(value: string | null) { return value ? new Date(value).toLocaleString() : '—' }
function statusType(value: string) {
  if (value === 'running') return 'success'
  if (value === 'paused' || value === 'pending') return 'warning'
  if (value === 'failed' || value === 'expired') return 'danger'
  return 'info'
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    data.value = await listSandboxes()
    policy.value = await getSandboxPolicy()
    templates.value = await listSandboxTemplates()
    events.value = await listSandboxEvents()
    if (auth.hasPermission('sandbox:grant') || auth.hasPermission('sandbox:admin')) users.value = await listSandboxUsers()
    if (auth.hasPermission('sandbox:admin')) snapshots.value = await listSandboxSnapshots()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '沙箱列表读取失败'
  } finally {
    loading.value = false
  }
}

async function create() {
  creating.value = true
  try {
    const created = await createSandbox({
      name: form.value.name,
      template_id: form.value.template_id || undefined,
      image: form.value.image,
      ttl_seconds: form.value.ttl_seconds,
    })
    createOpen.value = false
    ElMessage.success('调试沙箱已创建')
    await router.push('/sandboxes/' + created.id)
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '创建失败')
  } finally {
    creating.value = false
  }
}

async function destroy(row: SandboxItem) {
  try {
    await ElMessageBox.confirm(`确认回收「${row.name}」？实例内临时文件会一起销毁。`, '回收沙箱', { type: 'warning' })
    await operateSandbox(row.id, 'destroy')
    ElMessage.success('已提交回收')
    await refresh()
  } catch (cause) {
    if (cause === 'cancel' || cause === 'close') return
    ElMessage.error(cause instanceof Error ? cause.message : '回收失败')
  }
}

async function reclaim() {
  try {
    const result = await reclaimSandboxes()
    ElMessage.success(`已回收 ${result.destroyed} 台到期或孤儿实例`)
    await refresh()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '批量回收失败')
  }
}

async function savePolicy() {
  try {
    policy.value = await saveSandboxPolicy({
      audit_ttl_seconds: policy.value.audit_ttl_seconds,
      build_ttl_seconds: policy.value.build_ttl_seconds,
      preview_ttl_seconds: policy.value.preview_ttl_seconds,
      debug_ttl_seconds: policy.value.debug_ttl_seconds,
      max_ttl_seconds: policy.value.max_ttl_seconds,
      user_concurrency: policy.value.user_concurrency,
      tenant_concurrency: policy.value.tenant_concurrency,
      secret_ttl_seconds: policy.value.secret_ttl_seconds,
      auto_reclaim: policy.value.auto_reclaim,
    })
    ElMessage.success('回收策略已保存')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '策略保存失败')
  }
}

async function saveTemplate() {
  try {
    await saveSandboxTemplate(templateForm.value)
    templateForm.value = { name: '', image: 'python:3.12-slim', cpu: '1', memory: '512Mi', ttl_seconds: 600, enabled: true }
    templates.value = await listSandboxTemplates()
    ElMessage.success('模板已保存')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '模板保存失败')
  }
}

async function removeTemplate(id: string) {
  try {
    await deleteSandboxTemplate(id)
    templates.value = await listSandboxTemplates()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '模板删除失败')
  }
}

onMounted(() => { void refresh() })
</script>

<template>
  <main class="page sandbox-page">
    <header class="sandbox-header">
      <div>
        <h1 class="page-title">沙箱管理</h1>
        <p class="page-description">查看审计、构建、预览和调试实例，按人授权，并按到期时间回收。</p>
      </div>
      <div class="sandbox-actions">
        <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
        <el-button v-if="auth.hasPermission('sandbox:destroy') || auth.hasPermission('sandbox:admin')" @click="reclaim">回收到期实例</el-button>
        <el-button v-if="auth.hasPermission('sandbox:create')" type="primary" :icon="Plus" @click="createOpen = true">创建调试沙箱</el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :title="error" show-icon />
    <el-alert
      v-else-if="data && !data.opensandbox.reachable"
      type="warning"
      :title="data.opensandbox.error || 'OpenSandbox 暂不可达，列表仍显示平台台账。'"
      show-icon
    />

    <el-tabs v-model="tab" class="sandbox-tabs">
      <el-tab-pane label="总览" name="overview" />
      <el-tab-pane label="实例" name="instances" />
      <el-tab-pane label="回收策略" name="policy" />
      <el-tab-pane label="模板" name="templates" />
      <el-tab-pane label="审计" name="events" />
    </el-tabs>

    <section v-if="tab === 'overview'" class="sandbox-cards" aria-label="沙箱汇总">
      <article class="sandbox-card"><span>全部实例</span><strong>{{ data?.summary.total ?? '—' }}</strong></article>
      <article class="sandbox-card is-live"><span>运行中</span><strong>{{ data?.summary.running ?? '—' }}</strong></article>
      <article class="sandbox-card"><span>已过期</span><strong>{{ data?.summary.expired ?? '—' }}</strong></article>
      <article class="sandbox-card is-danger"><span>失败</span><strong>{{ data?.summary.failed ?? '—' }}</strong></article>
      <article class="sandbox-card"><span>孤儿实例</span><strong>{{ data?.summary.orphan ?? '—' }}</strong></article>
      <article class="sandbox-card"><span>现场存活</span><strong>{{ data?.opensandbox.live_count ?? '—' }}</strong></article>
    </section>
    <section v-if="tab === 'overview'" class="sandbox-split">
      <article class="panel sandbox-panel"><h2>按用途</h2>
        <div class="sandbox-kinds">
          <span>附件审计 <b>{{ data?.summary.audit ?? 0 }}</b></span>
          <span>构建 <b>{{ data?.summary.coding_build ?? 0 }}</b></span>
          <span>预览 <b>{{ data?.summary.coding_preview ?? 0 }}</b></span>
          <span>调试 <b>{{ data?.summary.debug ?? 0 }}</b></span>
        </div>
      </article>
      <article class="panel sandbox-panel"><h2>当前后端</h2>
        <p class="sandbox-note">Docker 隔离。单台最长 600 秒。空闲自动暂停需要 fast-sandbox，当前未启用。</p>
        <p class="sandbox-note">{{ data?.isolation?.summary || '一次运行一台沙箱。租户和账号只决定谁能看，不共用沙箱。' }}</p>
        <p class="sandbox-note">OpenSandbox {{ data?.opensandbox.reachable ? '可达' : '暂不可达' }}，现场 {{ data?.opensandbox.live_count ?? 0 }} 台。</p>
      </article>
    </section>

    <section v-if="tab === 'instances'" class="panel sandbox-panel">
      <div class="sandbox-filters">
        <el-input v-model="keyword" clearable placeholder="搜索名称、实例号或所有者" style="width: 260px" />
        <el-select v-model="kind" style="width: 150px">
          <el-option label="全部用途" value="all" />
          <el-option v-for="(label, key) in kindLabel" :key="key" :label="label" :value="key" />
        </el-select>
        <el-select v-model="status" style="width: 140px">
          <el-option label="全部状态" value="all" />
          <el-option v-for="(label, key) in statusLabel" :key="key" :label="label" :value="key" />
        </el-select>
      </div>
      <PagedTable :data="rows" newest-by="created_at" stripe empty-text="当前没有可见沙箱" @row-click="(row: SandboxItem) => router.push('/sandboxes/' + row.id)">
        <el-table-column prop="name" label="名称" min-width="180" />
        <el-table-column label="用途" width="120"><template #default="scope">{{ kindLabel[scope.row.kind] || scope.row.kind }}</template></el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="scope"><el-tag :type="statusType(scope.row.status)" effect="plain">{{ statusLabel[scope.row.status] || scope.row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column prop="owner_name" label="所有者" width="120" />
        <el-table-column label="到期" min-width="170"><template #default="scope">{{ time(scope.row.expires_at) }}</template></el-table-column>
        <el-table-column label="孤儿" width="80"><template #default="scope">{{ scope.row.orphan ? '是' : '否' }}</template></el-table-column>
        <el-table-column label="操作" width="160">
          <template #default="scope">
            <el-button link type="primary" @click.stop="router.push('/sandboxes/' + scope.row.id)">详情</el-button>
            <el-button v-if="auth.hasPermission('sandbox:destroy') && scope.row.status !== 'terminated'" link type="danger" @click.stop="destroy(scope.row)">回收</el-button>
          </template>
        </el-table-column>
      </PagedTable>
    </section>

    <section v-if="tab === 'policy' && policy" class="panel sandbox-panel">
      <h2>到期与配额</h2>
      <p class="page-description">TTL 上限跟 OpenSandbox 服务端 600 秒对齐。密钥回收周期单独计算。</p>
      <el-form label-width="160px" class="sandbox-form" :disabled="!auth.hasPermission('sandbox:admin')">
        <el-form-item label="审计 TTL（秒）"><el-input-number v-model="policy.audit_ttl_seconds" :min="30" :max="600" /></el-form-item>
        <el-form-item label="构建 TTL（秒）"><el-input-number v-model="policy.build_ttl_seconds" :min="30" :max="600" /></el-form-item>
        <el-form-item label="预览 TTL（秒）"><el-input-number v-model="policy.preview_ttl_seconds" :min="30" :max="600" /></el-form-item>
        <el-form-item label="调试 TTL（秒）"><el-input-number v-model="policy.debug_ttl_seconds" :min="30" :max="600" /></el-form-item>
        <el-form-item label="密钥回收周期（秒）"><el-input-number v-model="policy.secret_ttl_seconds" :min="30" :max="600" /></el-form-item>
        <el-form-item label="每人并发上限"><el-input-number v-model="policy.user_concurrency" :min="1" :max="50" /></el-form-item>
        <el-form-item label="租户并发上限"><el-input-number v-model="policy.tenant_concurrency" :min="1" :max="50" /></el-form-item>
        <el-form-item label="自动回收"><el-switch v-model="policy.auto_reclaim" /></el-form-item>
        <el-form-item v-if="auth.hasPermission('sandbox:admin')">
          <el-button type="primary" @click="savePolicy">保存策略</el-button>
        </el-form-item>
      </el-form>
    </section>

    <section v-if="tab === 'templates'" class="panel sandbox-panel">
      <h2>镜像模板</h2>
      <el-form v-if="auth.hasPermission('sandbox:admin')" inline class="sandbox-filters">
        <el-input v-model="templateForm.name" placeholder="模板名称" />
        <el-input v-model="templateForm.image" placeholder="镜像" style="width: 280px" />
        <el-button type="primary" @click="saveTemplate">保存模板</el-button>
      </el-form>
      <PagedTable :data="templates" stripe empty-text="还没有模板">
        <el-table-column prop="name" label="名称" min-width="140" />
        <el-table-column prop="image" label="镜像" min-width="260" />
        <el-table-column prop="cpu" label="CPU" width="80" />
        <el-table-column prop="memory" label="内存" width="90" />
        <el-table-column prop="ttl_seconds" label="TTL" width="80" />
        <el-table-column label="操作" width="100">
          <template #default="scope">
            <el-button v-if="auth.hasPermission('sandbox:admin')" link type="danger" @click="removeTemplate(scope.row.id)">删除</el-button>
          </template>
        </el-table-column>
      </PagedTable>
      <h2 class="sandbox-sub">快照</h2>
      <p class="page-description">快照依赖当前 OpenSandbox 后端。Docker 环境创建失败时会如实返回，不会假装成功。</p>
      <PagedTable :data="snapshots" stripe empty-text="当前没有快照或后端未提供快照列表">
        <el-table-column prop="id" label="快照" min-width="180" />
        <el-table-column prop="name" label="名称" min-width="140" />
        <el-table-column prop="sandbox_id" label="来源实例" min-width="180" />
        <el-table-column label="状态" width="120"><template #default="scope">{{ ({ Ready: '就绪', Creating: '创建中', Failed: '失败' } as Record<string, string>)[scope.row.status] || scope.row.status }}</template></el-table-column>
      </PagedTable>
    </section>

    <section v-if="tab === 'events'" class="panel sandbox-panel">
      <PagedTable :data="events" newest-by="created_at" stripe empty-text="还没有沙箱审计记录">
        <el-table-column label="时间" min-width="170"><template #default="scope">{{ time(scope.row.created_at) }}</template></el-table-column>
        <el-table-column label="动作" min-width="140"><template #default="scope">{{ eventLabel[scope.row.action] || scope.row.action }}</template></el-table-column>
        <el-table-column label="结果" width="90"><template #default="scope">{{ resultLabel[scope.row.result] || scope.row.result }}</template></el-table-column>
        <el-table-column label="操作人" min-width="120"><template #default="scope">{{ userName[scope.row.actor_user_id] || scope.row.actor_user_id }}</template></el-table-column>
        <el-table-column prop="instance_id" label="实例" min-width="180" />
      </PagedTable>
    </section>

    <el-dialog v-model="createOpen" title="创建调试沙箱" width="min(480px, 94vw)">
      <el-form label-width="96px">
        <el-form-item label="名称"><el-input v-model="form.name" /></el-form-item>
        <el-form-item label="模板">
          <el-select v-model="form.template_id" clearable placeholder="可选">
            <el-option v-for="item in templates" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="镜像"><el-input v-model="form.image" /></el-form-item>
        <el-form-item label="TTL"><el-input-number v-model="form.ttl_seconds" :min="30" :max="600" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="create">创建</el-button>
      </template>
    </el-dialog>
  </main>
</template>

<style scoped>
.sandbox-page { max-width: 1480px; }
.sandbox-header { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; margin-bottom: 18px; }
.sandbox-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.sandbox-tabs { margin: 8px 0 16px; }
.sandbox-cards { display: grid; grid-template-columns: repeat(6, minmax(120px, 1fr)); gap: 12px; margin-bottom: 16px; }
.sandbox-card, .sandbox-panel { background: var(--kyen-surface); border: 1px solid var(--kyen-border); border-radius: 14px; padding: 16px 18px; box-shadow: 0 3px 10px #203b6010; }
.sandbox-card { border-top: 3px solid var(--kyen-brand); }
.sandbox-card.is-live { border-top-color: var(--kyen-success); }
.sandbox-card.is-danger { border-top-color: var(--kyen-danger); }
.sandbox-card span { display: block; color: var(--kyen-muted); font-size: 13px; margin-bottom: 8px; }
.sandbox-card strong { color: var(--kyen-ink); font-size: 22px; }
.sandbox-split { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.sandbox-panel h2, .sandbox-sub { margin: 0 0 10px; font-size: 17px; color: var(--kyen-ink); }
.sandbox-sub { margin-top: 22px; }
.sandbox-filters { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.sandbox-form { max-width: 520px; margin-top: 12px; }
.sandbox-kinds { display: flex; flex-wrap: wrap; gap: 10px; }
.sandbox-kinds span { background: var(--kyen-tint); color: var(--kyen-text); border-radius: 999px; padding: 6px 12px; font-size: 13px; }
.sandbox-kinds b { color: var(--kyen-brand); margin-left: 4px; }
.sandbox-note { margin: 0 0 8px; color: var(--kyen-muted); line-height: 1.7; }
@media (max-width: 1050px) { .sandbox-cards { grid-template-columns: repeat(3, minmax(120px, 1fr)); } }
@media (max-width: 720px) {
  .sandbox-header, .sandbox-split { display: flex; flex-direction: column; }
  .sandbox-cards { grid-template-columns: repeat(2, minmax(120px, 1fr)); }
}
</style>
