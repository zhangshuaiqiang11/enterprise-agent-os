<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '../stores/auth'
import {
  deleteSandboxFile, getSandbox, grantSandbox, inspectSandbox, listSandboxUsers, operateSandbox,
  putSandboxSecret, readSandboxFile, renewSandbox, revokeSandbox, revokeSandboxSecret, snapshotSandbox,
  writeSandboxFile, type SandboxItem,
} from '../api/sandboxes'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const id = computed(() => String(route.params.id || ''))
const tab = ref('overview')
const loading = ref(false)
const error = ref('')
const item = ref<SandboxItem>()
const inspect = ref<any>()
const path = ref('/workspace')
const filePath = ref('')
const fileText = ref('')
const users = ref<Array<{ user_id: string; username: string; display_name: string }>>([])
const grantUser = ref('')
const grantAction = ref('sandbox:read')
const secretName = ref('')
const secretValue = ref('')

const kindLabel: Record<string, string> = {
  audit: '附件审计', coding_build: 'Coding 构建', coding_preview: 'Coding 预览', debug: '调试沙箱',
}
const statusLabel: Record<string, string> = {
  pending: '创建中', running: '运行中', paused: '已暂停', stopping: '停止中',
  terminated: '已回收', failed: '失败', expired: '已过期', unknown: '未知',
}
const grantLabel: Record<string, string> = {
  'sandbox:read': '查看', 'sandbox:inspect': '查看现场', 'sandbox:operate': '操作',
  'sandbox:destroy': '销毁', 'sandbox:secret': '凭据',
}
const userName = computed(() => Object.fromEntries(users.value.map(user => [user.user_id, user.display_name || user.username])))
function fail(cause: unknown, fallback: string) {
  ElMessage.error(cause instanceof Error ? cause.message : fallback)
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    item.value = await getSandbox(id.value)
    if (auth.hasPermission('sandbox:inspect') && item.value.status === 'running') {
      inspect.value = await inspectSandbox(id.value, path.value)
    } else {
      inspect.value = undefined
    }
    if (auth.hasPermission('sandbox:grant') || auth.hasPermission('sandbox:admin')) {
      users.value = await listSandboxUsers()
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '沙箱详情读取失败'
  } finally {
    loading.value = false
  }
}

async function openFile(file: string) {
  try {
    filePath.value = file
    const payload = await readSandboxFile(id.value, file)
    fileText.value = payload.text ?? '二进制文件，页面不展示原文。'
  } catch (cause) {
    fail(cause, '文件读取失败')
  }
}

async function saveFile() {
  try {
    await writeSandboxFile(id.value, filePath.value, fileText.value)
    ElMessage.success('文件已写入')
    await refresh()
  } catch (cause) {
    fail(cause, '文件写入失败')
  }
}

async function removeFile() {
  try {
    await deleteSandboxFile(id.value, filePath.value)
    filePath.value = ''
    fileText.value = ''
    ElMessage.success('文件已删除')
    await refresh()
  } catch (cause) {
    fail(cause, '文件删除失败')
  }
}

async function run(action: 'pause' | 'resume' | 'destroy') {
  try {
    await operateSandbox(id.value, action)
    ElMessage.success(action === 'destroy' ? '已提交回收' : '操作已提交')
    if (action === 'destroy') await router.push('/sandboxes')
    else await refresh()
  } catch (cause) {
    fail(cause, '操作失败，后端拒绝时不会记为成功')
  }
}

async function renew() {
  try {
    await renewSandbox(id.value, 600)
    ElMessage.success('已续期')
    await refresh()
  } catch (cause) {
    fail(cause, '续期失败')
  }
}

async function grant() {
  try {
    await grantSandbox(id.value, grantUser.value, grantAction.value)
    ElMessage.success('已授权')
    await refresh()
  } catch (cause) {
    fail(cause, '授权失败')
  }
}

async function revoke(userId: string, action: string) {
  try {
    await revokeSandbox(id.value, userId, action)
    await refresh()
  } catch (cause) {
    fail(cause, '撤销授权失败')
  }
}

async function saveSecret() {
  try {
    await putSandboxSecret(id.value, secretName.value, secretValue.value)
    secretValue.value = ''
    ElMessage.success('凭据已注入，页面只保留指纹')
    await refresh()
  } catch (cause) {
    fail(cause, '凭据注入失败')
  }
}

async function dropSecret(name: string) {
  try {
    await revokeSandboxSecret(id.value, name)
    await refresh()
  } catch (cause) {
    fail(cause, '凭据作废失败')
  }
}

async function takeSnapshot() {
  try {
    await snapshotSandbox(id.value, item.value?.name)
    ElMessage.success('已请求创建快照')
  } catch (cause) {
    fail(cause, '当前后端未能创建快照')
  }
}

onMounted(() => { void refresh() })
</script>

<template>
  <main class="page sandbox-page">
    <header class="sandbox-header">
      <div>
        <el-button text @click="router.push('/sandboxes')">返回列表</el-button>
        <h1 class="page-title">{{ item?.name || '沙箱详情' }}</h1>
        <p class="page-description">{{ kindLabel[item?.kind || ''] || item?.kind }} · {{ item?.sandbox_id || '尚未分配实例号' }}</p>
      </div>
      <div class="sandbox-actions">
        <el-button @click="refresh">刷新</el-button>
        <el-button v-if="auth.hasPermission('sandbox:operate')" :disabled="item?.status !== 'running'" @click="run('pause')">暂停</el-button>
        <el-button v-if="auth.hasPermission('sandbox:operate')" :disabled="item?.status !== 'paused'" @click="run('resume')">恢复</el-button>
        <el-button v-if="auth.hasPermission('sandbox:operate')" :disabled="item?.status !== 'running'" @click="renew">续期</el-button>
        <el-button v-if="auth.hasPermission('sandbox:admin')" :disabled="item?.status !== 'running'" @click="takeSnapshot">做快照</el-button>
        <el-button v-if="auth.hasPermission('sandbox:destroy')" type="danger" :disabled="!item || item.status === 'terminated'" @click="run('destroy')">回收</el-button>
      </div>
    </header>
    <el-alert v-if="error" type="error" :title="error" show-icon />
    <el-skeleton v-if="loading && !item" :rows="6" animated />

    <section v-if="item" class="sandbox-cards">
      <article class="sandbox-card" :class="{ 'is-live': item.status === 'running', 'is-danger': item.status === 'failed' || item.status === 'expired' }"><span>状态</span><strong>{{ statusLabel[item.status] || item.status }}</strong></article>
      <article class="sandbox-card"><span>所有者</span><strong>{{ item.owner_name }}</strong></article>
      <article class="sandbox-card"><span>CPU / 内存</span><strong>{{ item.cpu || '—' }} / {{ item.memory || '—' }}</strong></article>
      <article class="sandbox-card"><span>到期</span><strong>{{ item.expires_at ? new Date(item.expires_at).toLocaleString() : '—' }}</strong></article>
    </section>

    <el-tabs v-model="tab">
      <el-tab-pane label="现场" name="overview" />
      <el-tab-pane label="文件" name="files" />
      <el-tab-pane label="授权" name="grants" />
      <el-tab-pane label="凭据" name="secrets" />
    </el-tabs>

    <section v-if="tab === 'overview' && inspect" class="panel sandbox-panel">
      <h2>运行指标</h2>
      <p class="sandbox-note" v-if="inspect.metrics">CPU {{ Number(inspect.metrics.cpu_used_percentage).toFixed(1) }}% · 内存 {{ Number(inspect.metrics.memory_used_in_mib).toFixed(1) }} / {{ inspect.metrics.memory_total_in_mib }} MiB</p>
      <p class="sandbox-note" v-else>当前读不到实时指标。</p>
      <h2>网络策略</h2>
      <p class="sandbox-note">默认 {{ inspect.egress?.default_action || '未知' }}，规则 {{ inspect.egress?.rules?.length || 0 }} 条。</p>
      <h2>健康检查</h2>
      <p class="sandbox-note">{{ inspect.healthy ? '现场探测通过' : '现场探测未通过或不可用' }}</p>
      <h2>诊断</h2>
      <p class="sandbox-note">{{ inspect.diagnostics?.available ? `后端 ${inspect.live?.state || '未知'}，诊断可读。` : '当前读不到诊断信息。' }}</p>
    </section>
    <section v-else-if="tab === 'overview'" class="panel sandbox-panel">
      <p>实例未在运行，或当前账号没有 inspect 权限，因此不展示现场。</p>
    </section>

    <section v-if="tab === 'files'" class="panel sandbox-panel sandbox-files">
      <div>
        <div class="sandbox-filters">
          <el-input v-model="path" placeholder="/workspace" />
          <el-button @click="refresh">列出目录</el-button>
        </div>
        <PagedTable :data="inspect?.files || []" stripe empty-text="没有读到文件">
          <el-table-column prop="path" label="路径" min-width="220" />
          <el-table-column label="类型" width="90"><template #default="scope">{{ scope.row.entry_type === 'directory' ? '目录' : '文件' }}</template></el-table-column>
          <el-table-column prop="size" label="大小" width="90" />
          <el-table-column label="打开" width="80">
            <template #default="scope">
              <el-button v-if="scope.row.entry_type !== 'directory'" link type="primary" @click="openFile(scope.row.path)">打开</el-button>
            </template>
          </el-table-column>
        </PagedTable>
      </div>
      <div>
        <el-input v-model="filePath" placeholder="文件路径" />
        <el-input v-model="fileText" type="textarea" :rows="16" />
        <div class="sandbox-actions">
          <el-button v-if="auth.hasPermission('sandbox:operate')" type="primary" @click="saveFile">保存</el-button>
          <el-button v-if="auth.hasPermission('sandbox:operate')" type="danger" @click="removeFile">删除</el-button>
        </div>
      </div>
    </section>

    <section v-if="tab === 'grants'" class="panel sandbox-panel">
      <div v-if="auth.hasPermission('sandbox:grant')" class="sandbox-filters">
        <el-select v-model="grantUser" placeholder="选择同事" style="width: 200px">
          <el-option v-for="user in users" :key="user.user_id" :label="user.display_name" :value="user.user_id" />
        </el-select>
        <el-select v-model="grantAction" style="width: 180px">
          <el-option label="查看" value="sandbox:read" />
          <el-option label="查看现场" value="sandbox:inspect" />
          <el-option label="操作" value="sandbox:operate" />
          <el-option label="销毁" value="sandbox:destroy" />
          <el-option label="凭据" value="sandbox:secret" />
        </el-select>
        <el-button type="primary" @click="grant">授权</el-button>
      </div>
      <PagedTable :data="item?.grants || []" stripe empty-text="还没有按人授权">
        <el-table-column label="账号" min-width="140"><template #default="scope">{{ userName[scope.row.user_id] || scope.row.user_id }}</template></el-table-column>
        <el-table-column label="权限" min-width="140"><template #default="scope">{{ grantLabel[scope.row.action] || scope.row.action }}</template></el-table-column>
        <el-table-column label="授予人" min-width="140"><template #default="scope">{{ userName[scope.row.granted_by] || scope.row.granted_by }}</template></el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="scope">
            <el-button v-if="auth.hasPermission('sandbox:grant')" link type="danger" @click="revoke(scope.row.user_id, scope.row.action)">撤销</el-button>
          </template>
        </el-table-column>
      </PagedTable>
    </section>

    <section v-if="tab === 'secrets'" class="panel sandbox-panel">
      <p class="page-description">明文只在提交时发送，列表只显示名称和指纹。到期后由回收周期作废。</p>
      <div v-if="auth.hasPermission('sandbox:secret')" class="sandbox-filters">
        <el-input v-model="secretName" name="sandbox-secret-name" autocomplete="off" placeholder="凭据名" style="width: 160px" />
        <el-input v-model="secretValue" name="sandbox-secret-value" type="password" autocomplete="new-password" placeholder="凭据内容" show-password style="width: 220px" />
        <el-button type="primary" @click="saveSecret">注入或轮换</el-button>
      </div>
      <PagedTable :data="item?.secrets || []" stripe empty-text="这台沙箱还没有凭据记录">
        <el-table-column prop="name" label="名称" min-width="140" />
        <el-table-column prop="fingerprint" label="指纹" min-width="220" />
        <el-table-column label="状态" width="100"><template #default="scope">{{ ({ active: '有效', revoked: '已作废', expired: '已过期' } as Record<string, string>)[scope.row.status] || scope.row.status }}</template></el-table-column>
        <el-table-column label="到期" min-width="170"><template #default="scope">{{ scope.row.expires_at ? new Date(scope.row.expires_at).toLocaleString() : '—' }}</template></el-table-column>
        <el-table-column label="操作" width="90">
          <template #default="scope">
            <el-button v-if="auth.hasPermission('sandbox:secret')" link type="danger" @click="dropSecret(scope.row.name)">作废</el-button>
          </template>
        </el-table-column>
      </PagedTable>
    </section>
  </main>
</template>

<style scoped>
.sandbox-page { max-width: 1480px; }
.sandbox-header { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; margin-bottom: 18px; }
.sandbox-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.sandbox-cards { display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr)); gap: 12px; margin-bottom: 16px; }
.sandbox-card, .sandbox-panel { background: var(--kyen-surface); border: 1px solid var(--kyen-border); border-radius: 14px; padding: 16px 18px; box-shadow: 0 3px 10px #203b6010; }
.sandbox-card { border-top: 3px solid var(--kyen-brand); }
.sandbox-card.is-live { border-top-color: var(--kyen-success); }
.sandbox-card.is-danger { border-top-color: var(--kyen-danger); }
.sandbox-card span { display: block; color: var(--kyen-muted); font-size: 13px; margin-bottom: 8px; }
.sandbox-card strong { color: var(--kyen-ink); font-size: 18px; }
.sandbox-panel h2 { margin: 16px 0 8px; font-size: 16px; color: var(--kyen-ink); }
.sandbox-panel h2:first-child { margin-top: 0; }
.sandbox-filters { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.sandbox-files { display: grid; grid-template-columns: 1.1fr .9fr; gap: 16px; }
.sandbox-note { margin: 0; color: var(--kyen-text); line-height: 1.7; }
@media (max-width: 900px) {
  .sandbox-header, .sandbox-files { display: flex; flex-direction: column; }
  .sandbox-cards { grid-template-columns: repeat(2, minmax(140px, 1fr)); }
}
</style>
