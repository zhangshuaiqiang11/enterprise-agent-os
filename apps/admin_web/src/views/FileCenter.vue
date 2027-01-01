<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  bindFileToTaskApi,
  cancelSandboxAuditApi,
  downloadFileBlobApi,
  getFileDetailApi,
  getSandboxAuditApi,
  grantFileAccessApi,
  listFilesApi,
  listTaskBindingsApi,
  retrySandboxAuditApi,
  runSandboxAuditApi,
  updateFileStatusApi,
  uploadFileApi,
  type AssetDetailResult,
  type AssetFileItem,
  type FileAction,
  type FileStatus,
  type SandboxAuditJob,
  type SandboxAuditStatus,
  type TaskBindingItem,
} from '../api/files'
import { useAuthStore } from '../stores/auth'
import { studioSession } from '../utils/studioSession'
import FilePreview from '../components/FilePreview.vue'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

const loading = ref(false)
const fileListError = ref(false)
let fileListGeneration = 0
const uploading = ref(false)
type AuditAction = 'submit' | 'cancel' | 'retry'
const auditing = ref<AuditAction | null>(null)

const items = ref<AssetFileItem[]>([])
const filterProject = ref(typeof route.query.project === 'string' ? route.query.project : '')
const filterKind = ref('')
const filterStatus = ref('')
const filterSource = ref('')
const visibleItems = computed(() => items.value.filter(row => {
  const knowledge = row.project_id.startsWith('kb-')
  return !filterSource.value || (filterSource.value === 'knowledge' ? knowledge : !knowledge)
}))

function formatLabel(row: AssetFileItem) {
  const extension = row.filename.split('.').pop()?.toLowerCase() ?? ''
  const formats: Record<string, string> = {
    pdf: 'PDF', docx: 'Word', xlsx: 'Excel', csv: 'CSV', json: 'JSON',
    md: 'Markdown', txt: '文本', png: 'PNG', jpg: 'JPEG', jpeg: 'JPEG',
    webp: 'WebP', wav: 'WAV', mp3: 'MP3',
  }
  return formats[extension] ?? kindLabel[row.media_kind] ?? row.media_kind
}

const uploadDialog = ref(false)
const uploadProject = ref('drama-ep03')
const uploadTargetId = ref('')
const uploadPublish = ref(true)
const selectedFile = ref<File | null>(null)

const detailDrawer = ref(false)
const detail = ref<AssetDetailResult | null>(null)
const previewFile = ref<AssetFileItem | null>(null)
const previewVersion = ref<number>()
const previewOpen = ref(false)
function openPreview(file: AssetFileItem, version?: number) {
  previewFile.value=file; previewVersion.value=version; previewOpen.value=true
}

const grantDialog = ref(false)
const grantFileId = ref('')
const grantUserId = ref('')
const grantAction = ref<FileAction>('file:read')

const bindRunId = ref('')
const bindings = ref<TaskBindingItem[]>([])
const auditJob = ref<SandboxAuditJob | null>(null)
const auditQueryError = ref(false)
const auditUnconfirmed = ref(false)
const auditRunId = computed(() => bindRunId.value.trim())
const canCancel = computed(() => auditJob.value &&
  ['queued', 'running', 'recovering'].includes(auditJob.value.status))
const outOfAttempts = computed(() => {
  const job = auditJob.value
  return job?.attempt && job.max_attempts && job.attempt >= job.max_attempts &&
    ['failed', 'denied', 'cancelled'].includes(job.status)
})
const canSubmit = computed(() => !auditJob.value || (!outOfAttempts.value &&
  ['failed', 'denied', 'cancelled'].includes(auditJob.value.status)))
let auditTimer: ReturnType<typeof setTimeout> | undefined
let auditGeneration = 0
let pageActive = true

const auditStatusLabel: Record<SandboxAuditStatus, string> = {
  queued: '排队中',
  running: '执行中',
  cancelling: '正在取消',
  recovering: '正在恢复',
  cancelled: '已取消',
  completed: '执行完成',
  failed: '执行失败',
  denied: '权限不足或文件不可用',
  partial: '沙箱状态待核实',
}

function stopAuditPolling() {
  auditGeneration += 1
  if (auditTimer !== undefined) clearTimeout(auditTimer)
  auditTimer = undefined
}

watch(auditRunId, () => {
  stopAuditPolling()
  bindings.value = []
  auditJob.value = null
  auditQueryError.value = false
  auditUnconfirmed.value = false
  auditing.value = null
}, { flush: 'sync' })

async function pollAudit(runId: string, generation: number) {
  try {
    const job = await getSandboxAuditApi(runId)
    if (!pageActive || generation !== auditGeneration) return
    auditJob.value = job
    auditQueryError.value = false
    auditUnconfirmed.value = false
    if (['queued', 'running', 'cancelling', 'recovering'].includes(job.status)) {
      auditTimer = setTimeout(() => void pollAudit(runId, generation), 2000)
    }
  } catch {
    if (pageActive && generation === auditGeneration) auditQueryError.value = true
  }
}

function queryAudit() {
  const runId = bindRunId.value.trim()
  if (!runId) {
    ElMessage.warning('请先填写 Studio Run ID。')
    return
  }
  stopAuditPolling()
  auditQueryError.value = false
  void pollAudit(runId, auditGeneration)
}

const canWrite = computed(
  () => auth.hasPermission('file:write') || auth.hasPermission('file:manage'),
)

const missingFilePermissions = computed(() =>
  ['file:read', 'file:write', 'file:bind', 'file:sandbox'].filter(
    (perm) => !auth.hasPermission(perm) && !auth.hasPermission('file:manage'),
  ),
)

const statusLabel: Record<FileStatus, string> = {
  draft: '草稿',
  published: '已发布',
  archived: '已归档',
}

const statusTagType: Record<FileStatus, 'info' | 'success' | 'warning'> = {
  draft: 'info',
  published: 'success',
  archived: 'warning',
}

const kindLabel: Record<string, string> = {
  text: '文本',
  document: '文档',
  image: '图片',
  audio: '音频',
}

function formatBytes(size?: number | null) {
  if (!size && size !== 0) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(2)} MB`
}

function metadataSummary(meta?: Record<string, unknown>) {
  if (!meta) return '—'
  const parts: string[] = []
  if (typeof meta.shot_count === 'number') parts.push(`${meta.shot_count} 个镜头`)
  if (typeof meta.line_count === 'number') parts.push(`${meta.line_count} 行`)
  if (typeof meta.estimated_pages === 'number') parts.push(`约 ${meta.estimated_pages} 页`)
  if (typeof meta.width === 'number' && typeof meta.height === 'number') {
    parts.push(`${meta.width}×${meta.height}`)
  }
  if (typeof meta.duration_seconds === 'number') parts.push(`${meta.duration_seconds}s`)
  if (typeof meta.sample_rate === 'number') parts.push(`${meta.sample_rate}Hz`)
  return parts.join(' · ') || '基础校验通过'
}

async function loadFiles() {
  const generation = ++fileListGeneration
  fileListError.value = false
  loading.value = true
  try {
    const res = await listFilesApi({
      project_id: filterProject.value.trim() || undefined,
      media_kind: filterKind.value || undefined,
      status: filterStatus.value || undefined,
    })
    if (generation === fileListGeneration && pageActive) items.value = res.items
  } catch {
    if (generation === fileListGeneration && pageActive) {
      // A failed permission refresh must not leave previously visible assets on screen.
      items.value = []
      detail.value = null
      detailDrawer.value = false
      fileListError.value = true
    }
  } finally {
    if (generation === fileListGeneration && pageActive) loading.value = false
  }
}

function openUpload(target?: AssetFileItem) {
  uploadTargetId.value = target?.id ?? ''
  uploadProject.value = target?.project_id ?? (filterProject.value.trim() || 'drama-ep03')
  uploadPublish.value = !target
  selectedFile.value = null
  uploadDialog.value = true
}

function onPickFile(event: Event) {
  const input = event.target as HTMLInputElement
  selectedFile.value = input.files?.[0] ?? null
}

async function submitUpload() {
  if (!selectedFile.value) {
    ElMessage.warning('请先选择要上传的文件。')
    return
  }
  if (!uploadProject.value.trim()) {
    ElMessage.warning('请填写项目标识，例如 drama-ep03。')
    return
  }
  uploading.value = true
  try {
    await uploadFileApi({
      file: selectedFile.value,
      project_id: uploadProject.value.trim(),
      file_id: uploadTargetId.value || undefined,
      publish: uploadPublish.value,
    })
    ElMessage.success(uploadTargetId.value ? '新版本已上传' : '文件已上传并完成签名校验')
    uploadDialog.value = false
    await loadFiles()
  } finally {
    uploading.value = false
  }
}

async function openDetail(row: AssetFileItem) {
  detail.value = await getFileDetailApi(row.id)
  detailDrawer.value = true
}

async function setStatus(row: AssetFileItem, status: FileStatus) {
  await updateFileStatusApi(row.id, status)
  ElMessage.success(`状态已更新为「${statusLabel[status]}」`)
  await loadFiles()
}

function openGrant(row: AssetFileItem) {
  grantFileId.value = row.id
  grantUserId.value = ''
  grantAction.value = 'file:read'
  grantDialog.value = true
}

async function submitGrant() {
  if (!grantUserId.value.trim()) {
    ElMessage.warning('请填写同租户目标用户 ID。')
    return
  }
  await grantFileAccessApi(grantFileId.value, {
    user_id: grantUserId.value.trim(),
    action: grantAction.value,
  })
  ElMessage.success('ACL 授权已生效')
  grantDialog.value = false
}

async function downloadVersion(file: AssetFileItem, version?: number) {
  const { blob, sha256 } = await downloadFileBlobApi(file.id, version)
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = file.filename
  link.click()
  URL.revokeObjectURL(url)
  if (sha256) {
    ElMessage.success(`已开始安全下载（SHA-256 前缀 ${sha256.slice(0, 12)}）`)
  }
}

async function loadBindings() {
  const id = bindRunId.value.trim()
  if (!id) {
    ElMessage.warning('请先输入 Studio Run ID。')
    return
  }
  const res = await listTaskBindingsApi(id)
  if (auditRunId.value === id) bindings.value = res.items
}

async function bindFile(row: AssetFileItem, version?: number) {
  const id = bindRunId.value.trim()
  if (!id) {
    ElMessage.warning('请先在上方填写要绑定的 Studio Run ID。')
    return
  }
  await bindFileToTaskApi({
    run_id: id,
    file_id: row.id,
    version: version ?? row.current_version,
  })
  if (id !== auditRunId.value) return
  ElMessage.success(`已将 ${row.filename} v${version ?? row.current_version} 锁定绑定到任务`)
  await loadBindings()
}

// 仅在当前用户标签页保存尚未确认的请求。丢失的响应可以在
// 刷新后重放，避免一次点击变成两次执行。
const pendingKeys = new Map<string, string>()
async function changeAudit(action: AuditAction) {
  const id = auditRunId.value
  if (!id) {
    ElMessage.warning('请先填写 Studio Run ID。')
    return
  }
  if (auditing.value) return
  const taskId = auditJob.value?.run_id === id ? auditJob.value.task_id : ''
  if (action === 'submit' && !canSubmit.value) return
  if (action !== 'submit' && !taskId) return
  if (action === 'cancel' && !canCancel.value) return
  if (action === 'retry' && !auditJob.value?.can_retry) return
  const session = studioSession(auth.user)
  const scope = JSON.stringify(['audit', id, action, action === 'retry' ? taskId : null])
  function forgetKey() {
    pendingKeys.delete(scope)
    session.write(scope, '')
  }
  stopAuditPolling()
  const generation = auditGeneration
  auditQueryError.value = false
  auditing.value = action
  auditUnconfirmed.value = false
  let refresh = true
  try {
    if (action === 'cancel') {
      await cancelSandboxAuditApi(id, taskId)
    } else {
      const key = session.read(scope) || pendingKeys.get(scope) || crypto.randomUUID()
      pendingKeys.set(scope, key)
      session.write(scope, key)
      if (action === 'retry') {
        await retrySandboxAuditApi(id, taskId, key)
      } else {
        const submitted = await runSandboxAuditApi(id, key)
        if (pageActive && generation === auditGeneration) {
          auditJob.value = { ...submitted, report: null, error_code: null }
        }
      }
      forgetKey()
    }
  } catch (error) {
    // 明确的校验或权限拒绝表示这次尝试并未开始。
    const status = (error as { status?: number }).status
    if (status && [400, 403, 404, 409, 422].includes(status)) forgetKey()
    else if (pageActive && generation === auditGeneration) auditUnconfirmed.value = true
    refresh = action !== 'submit' || status === 409
  } finally {
    if (refresh && pageActive && generation === auditGeneration) await pollAudit(id, generation)
    if (pageActive && generation === auditGeneration) auditing.value = null
  }
}

onMounted(() => {
  void loadFiles()
})

onUnmounted(() => {
  pageActive = false
  stopAuditPolling()
})
</script>

<template>
  <section class="file-page">
    <header class="page-head">
      <div>
        <h2>文件与多模态附件</h2>
        <p>MinIO 对象隔离 · Magic Bytes 真类型校验 · 不可变版本 · 任务版本锁定 · OpenSandbox 核对</p>
      </div>
      <div class="head-actions">
        <el-button @click="loadFiles">刷新</el-button>
        <el-button v-if="canWrite" type="primary" @click="openUpload()">上传文件</el-button>
      </div>
    </header>

    <el-alert
      v-if="missingFilePermissions.length"
      type="warning"
      show-icon
      :closable="false"
      :title="`当前账号（${auth.user?.username || '未登录'}）缺少文件权限：${missingFilePermissions.join('、')}`"
      description="请在数据库 iam.role_permissions 中为当前角色授予对应权限后重新登录，即可上传、绑定并触发沙箱核对。"
    />

    <el-card shadow="never" class="toolbar-card">
      <div class="filters">
        <el-input v-model="filterProject" placeholder="项目 ID（如 drama-ep03）" clearable style="width: 220px" />
        <el-select v-model="filterKind" placeholder="媒体类型" clearable style="width: 150px">
          <el-option v-for="(label, k) in kindLabel" :key="k" :label="label" :value="k" />
        </el-select>
        <el-select v-model="filterStatus" placeholder="发布状态" clearable style="width: 140px">
          <el-option v-for="(label, s) in statusLabel" :key="s" :label="label" :value="s" />
        </el-select>
        <el-select v-model="filterSource" placeholder="文件来源" clearable style="width: 140px">
          <el-option label="知识库原件" value="knowledge" />
          <el-option label="其他文件" value="other" />
        </el-select>
        <el-button @click="loadFiles">筛选</el-button>
      </div>

      <div class="bind-bar">
        <el-input v-model="bindRunId" placeholder="绑定目标 Studio Run ID" clearable style="width: 280px" />
        <el-button @click="loadBindings">查看已绑定</el-button>
        <el-button type="success" :loading="auditing === 'submit'" :disabled="!!auditing || !canSubmit" @click="changeAudit('submit')">触发沙箱核对</el-button>
        <el-button :disabled="!!auditing" @click="queryAudit">查询核对状态</el-button>
        <el-button text @click="router.push('/studio')">前往运行观测中心</el-button>
      </div>
    </el-card>

    <el-alert
      v-if="auditUnconfirmed"
      type="warning"
      title="操作结果未确认，请先查询核对状态。重复发送同一请求时会沿用原请求编号。"
      :closable="false"
      show-icon
    />
    <el-alert
      v-if="auditQueryError"
      type="warning"
      title="查询审计状态失败，自动查询已暂停，可点击查询核对状态重试。"
      :closable="false"
      show-icon
    />

    <el-card v-if="auditJob" shadow="never" class="section-card">
      <template #header>
        <div class="audit-header" aria-live="polite">
          <b>沙箱核对 · {{ auditStatusLabel[auditJob.status] || auditJob.status }}</b>
          <span v-if="auditJob.attempt" class="muted">第 {{ auditJob.attempt }} 次执行<span v-if="auditJob.max_attempts">，最多 {{ auditJob.max_attempts }} 次</span></span>
          <el-button v-if="canCancel" type="danger" plain size="small" :loading="auditing === 'cancel'" :disabled="!!auditing" @click="changeAudit('cancel')">取消核对</el-button>
          <el-button v-if="auditJob.can_retry" type="primary" plain size="small" :loading="auditing === 'retry'" :disabled="!!auditing" @click="changeAudit('retry')">重试核对</el-button>
        </div>
      </template>
      <p class="muted">任务 ID：{{ auditJob.task_id }} · Run ID：{{ auditJob.run_id }}</p>
      <p v-if="auditJob.cleanup_pending">正在核查并回收沙箱，请等待处理完成。</p>
      <p v-if="auditJob.next_retry_at">预计重试时间 {{ new Date(auditJob.next_retry_at).toLocaleString('zh-CN') }}</p>
      <p v-if="outOfAttempts">已达到本次运行的执行次数上限，请确认原因后使用新的运行记录。</p>
      <p v-else-if="auditJob.error_code === 'BINDINGS_CHANGED'">附件绑定已变更。使用新版本请重新提交，重试需要先恢复原绑定。</p>
      <p v-else-if="auditJob.can_retry">重试会使用原附件和版本。如需更换附件，重新绑定后点击“触发沙箱核对”。</p>
      <p v-if="auditJob.error_code === 'SANDBOX_REPORT_INVALID'">完整性核验失败，未交付结果。请检查文件版本和审计记录。</p>
      <p v-if="auditJob.error_code">错误代码：{{ auditJob.error_code }}</p>
      <template v-if="auditJob.report">
        <p>
          校验结果：{{ auditJob.report.all_verified ? '全部校验通过' : '存在异常' }} ·
          附件数：{{ auditJob.report.file_count }} · 总大小：{{ formatBytes(auditJob.report.total_bytes) }} ·
          分镜总数：{{ auditJob.report.total_shots }}
        </p>
        <el-table :data="auditJob.report.items" size="small" border>
          <el-table-column prop="filename" label="文件名" min-width="160" />
          <el-table-column prop="version" label="版本" width="80" />
          <el-table-column label="大小" width="100">
            <template #default="{ row }">{{ formatBytes(row.size_bytes) }}</template>
          </el-table-column>
          <el-table-column label="SHA-256 校验" width="130">
            <template #default="{ row }">{{ row.sha256_verified ? '通过' : '失败' }}</template>
          </el-table-column>
          <el-table-column prop="shot_count" label="镜头数" width="90" />
        </el-table>
        <p v-for="item in auditJob.report.errors" :key="`${item.file_id}-${item.error}`">
          {{ item.file_id }}：{{ item.error }}
        </p>
      </template>
    </el-card>

    <el-alert v-if="fileListError" type="warning" :closable="false" title="文件列表未能刷新，请检查权限或连接后重试。" />
    <el-table v-loading="loading" :data="visibleItems" border stripe>
      <el-table-column prop="filename" label="文件名" min-width="200" />
      <el-table-column label="来源 / 项目" width="160">
        <template #default="{ row }">
          <el-tag v-if="row.project_id.startsWith('kb-')" size="small">知识库原件</el-tag>
          <small v-else>{{ row.project_id }}</small>
        </template>
      </el-table-column>
      <el-table-column label="类型" width="110">
        <template #default="{ row }">{{ formatLabel(row) }}</template>
      </el-table-column>
      <el-table-column label="版本" width="80">
        <template #default="{ row }">v{{ row.current_version }}</template>
      </el-table-column>
      <el-table-column label="大小" width="100">
        <template #default="{ row }">{{ formatBytes(row.latest_version?.size_bytes) }}</template>
      </el-table-column>
      <el-table-column label="多模态元数据" min-width="190">
        <template #default="{ row }">{{ metadataSummary(row.latest_version?.metadata) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="statusTagType[row.status as FileStatus]" size="small">
            {{ statusLabel[row.status as FileStatus] || row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="320" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">版本</el-button>
          <el-button link type="primary" @click="openPreview(row)">预览</el-button>
          <el-button v-if="row.project_id?.startsWith('kb-')" link type="primary"
            @click="router.push({ path: '/knowledge', query: { base: row.project_id.slice(3) } })">知识库</el-button>
          <el-button link @click="downloadVersion(row)">下载</el-button>
          <el-button link type="success" :disabled="row.status !== 'published'" @click="bindFile(row)">
            绑定任务
          </el-button>
          <el-button v-if="canWrite && !row.project_id?.startsWith('kb-')" link @click="openUpload(row)">新版本</el-button>
          <el-button
            v-if="row.status !== 'published'"
            link
            type="warning"
            @click="setStatus(row, 'published')"
          >
            发布
          </el-button>
          <el-button v-else link type="info" @click="setStatus(row, 'draft')">撤回</el-button>
          <el-button v-if="!row.project_id?.startsWith('kb-')" link @click="openGrant(row)">授权</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-card v-if="bindings.length" shadow="never" class="section-card">
      <template #header>
        <b>任务已绑定附件（Run: {{ bindRunId }}）</b>
      </template>
      <el-table :data="bindings" size="small" border>
        <el-table-column prop="filename" label="文件名" />
        <el-table-column label="锁定版本" width="120">
          <template #default="{ row }">
            v{{ row.pinned_version }}
            <el-tag v-if="row.version_drift" type="warning" size="small">最新 v{{ row.latest_version }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="sha256" label="SHA-256" min-width="220" show-overflow-tooltip />
        <el-table-column label="委派链" min-width="200">
          <template #default="{ row }">{{ row.agent_chain.join(' → ') }}</template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="uploadDialog" :title="uploadTargetId ? '上传新版本' : '上传多模态文件'" width="460px">
      <el-form label-width="90px">
        <el-form-item label="项目 ID">
          <el-input v-model="uploadProject" :disabled="Boolean(uploadTargetId)" placeholder="drama-ep03" />
        </el-form-item>
        <el-form-item label="选择文件">
          <input type="file" @change="onPickFile" />
        </el-form-item>
        <el-form-item label="立即发布">
          <el-switch v-model="uploadPublish" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitUpload">上传</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="grantDialog" title="同租户 ACL 授权" width="420px">
      <el-form label-width="90px">
        <el-form-item label="目标用户">
          <el-input v-model="grantUserId" placeholder="user-002" />
        </el-form-item>
        <el-form-item label="授权动作">
          <el-select v-model="grantAction" style="width: 100%">
            <el-option label="file:read（读取）" value="file:read" />
            <el-option label="file:bind（绑定任务）" value="file:bind" />
            <el-option label="file:sandbox（送入沙箱）" value="file:sandbox" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="grantDialog = false">取消</el-button>
        <el-button type="primary" @click="submitGrant">确认授权</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailDrawer" title="文件版本与授权记录" size="520px">
      <template v-if="detail">
        <h3>{{ detail.file.filename }}</h3>
        <p class="muted">{{ detail.file.id }} · {{ detail.file.project_id }} · {{ detail.file.mime_type }}</p>
        <el-table :data="detail.versions" size="small" border style="margin-top: 12px">
          <el-table-column label="版本" width="70">
            <template #default="{ row }">v{{ row.version }}</template>
          </el-table-column>
          <el-table-column label="大小" width="90">
            <template #default="{ row }">{{ formatBytes(row.size_bytes) }}</template>
          </el-table-column>
          <el-table-column prop="sha256" label="SHA-256" show-overflow-tooltip />
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button link @click="downloadVersion(detail!.file, row.version)">下载</el-button>
              <el-button link type="primary" @click="openPreview(detail!.file, row.version)">预览</el-button>
              <el-button
                link
                type="success"
                :disabled="detail!.file.status !== 'published'"
                @click="bindFile(detail!.file, row.version)"
              >
                绑定
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <h4 style="margin-top: 20px">ACL 授权名单</h4>
        <el-tag v-for="g in detail.grants" :key="`${g.user_id}-${g.action}`" style="margin: 0 8px 8px 0">
          {{ g.user_id }} · {{ g.action }}
        </el-tag>
      </template>
    </el-drawer>
    <FilePreview :open="previewOpen" :file="previewFile" :version="previewVersion" @close="previewOpen=false" />
  </section>
</template>

<style scoped>
.file-page {
  padding: 24px 28px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.page-head h2 {
  margin: 0 0 4px;
  font-size: 20px;
}

.page-head p,
.muted {
  margin: 0;
  color: var(--kyen-muted);
  font-size: 13px;
}

.head-actions,
.audit-header,
.filters,
.bind-bar {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.toolbar-card :deep(.el-card__body) {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.section-card {
  margin-top: 4px;
}
</style>
