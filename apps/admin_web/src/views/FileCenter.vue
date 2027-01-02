<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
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
  listAttachmentTasksApi,
  listFilesApi,
  listTaskBindingsApi,
  retrySandboxAuditApi,
  runSandboxAuditApi,
  updateFileStatusApi,
  uploadFileApi,
  type AttachmentTask,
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
const projectScope = computed(() => typeof route.query.project === 'string' ? route.query.project : '')
const searchName = ref('')
const projectFilter = ref('')
const filterKind = ref('')
const filterStatus = ref('')
const filterSource = ref('')
const showFilters = ref(false)
const filterKey = computed(() => JSON.stringify([projectScope.value, projectFilter.value, searchName.value, filterKind.value, filterStatus.value, filterSource.value]))
const hasFilters = computed(() => Boolean(projectScope.value || projectFilter.value || searchName.value ||
  filterKind.value || filterStatus.value || filterSource.value))
const projectOptions = computed(() => [...new Set(items.value
  .filter(row => fileSource(row) === 'other')
  .map(row => row.project_id))])
const extensionsWithPreview = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp', 'wav', 'mp3', 'md', 'csv', 'docx', 'xlsx', 'txt', 'json'])

function fileExtension(row: AssetFileItem) {
  return row.filename.split('.').pop()?.toLowerCase() ?? ''
}

function isCodingFile(row: AssetFileItem) {
  return ['studio-static-web', 'studio-coding-source'].includes(row.project_id)
}

function isGeneratedHtml(row: AssetFileItem) {
  return row.project_id === 'studio-static-web' && fileExtension(row) === 'html'
}

function canPreview(row: AssetFileItem) {
  return isGeneratedHtml(row) || extensionsWithPreview.has(fileExtension(row))
}

function fileSource(row: AssetFileItem) {
  if (row.project_id.startsWith('kb-')) return 'knowledge'
  return isCodingFile(row) ? 'coding' : 'other'
}

const visibleItems = computed(() => {
  const query = searchName.value.trim().toLowerCase()
  return items.value.filter(row =>
    (!query || row.filename.toLowerCase().includes(query)) &&
    (!projectFilter.value || row.project_id === projectFilter.value) &&
    (!filterKind.value || row.media_kind === filterKind.value) &&
    (!filterStatus.value || row.status === filterStatus.value) &&
    (!filterSource.value || fileSource(row) === filterSource.value),
  )
})

function clearFilters() {
  searchName.value = projectFilter.value = filterKind.value = filterStatus.value = filterSource.value = ''
  if (projectScope.value) {
    const query = { ...route.query }
    delete query.project
    void router.replace({ query })
  }
}

function formatLabel(row: AssetFileItem) {
  const extension = fileExtension(row)
  const formats: Record<string, string> = {
    html: 'HTML', zip: 'ZIP', pdf: 'PDF', docx: 'Word', xlsx: 'Excel', csv: 'CSV', json: 'JSON',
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
  if (isGeneratedHtml(file)) {
    void router.push('/studio/web/' + encodeURIComponent(file.id) + '/' + (version ?? file.current_version))
    return
  }
  previewFile.value=file; previewVersion.value=version; previewOpen.value=true
}

const grantDialog = ref(false)
const grantFileId = ref('')
const grantUserId = ref('')
const grantAction = ref<FileAction>('file:read')

const taskDrawer = ref(false)
const taskRuns = ref<AttachmentTask[]>([])
const taskListLoading = ref(false)
const taskListError = ref(false)
const taskSearch = ref('')
const moreTasks = ref(false)
let taskRequest = 0
let taskSearchTimer: ReturnType<typeof setTimeout> | undefined
const bindingsLoading = ref(false)
const bindingsError = ref(false)
const bindingFile = ref<{ row: AssetFileItem; version: number }>()
const binding = ref(false)
const bindRunId = ref('')
const selectedRun = computed(() => taskRuns.value.find(run => run.id === bindRunId.value))
const bindingsFrozen = computed(() => !!auditJob.value &&
  ['queued', 'running', 'recovering', 'cancelling', 'completed', 'partial'].includes(auditJob.value.status),
)
function taskLabel(run: AttachmentTask) {
  const summary = run.summary && run.summary !== run.name ? ' · ' + run.summary.slice(0, 60) : ''
  const time = run.updated ? ' · ' + new Date(run.updated).toLocaleString('zh-CN') : ''
  return run.name + summary + time
}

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
  bindingsError.value = false
  auditJob.value = null
  auditQueryError.value = false
  auditUnconfirmed.value = false
  auditing.value = null
  if (auditRunId.value && taskDrawer.value) {
    void loadBindings()
    if (canSandbox.value) queryAudit()
  }
}, { flush: 'sync' })

async function pollAudit(runId: string, generation: number) {
  try {
    const job = await getSandboxAuditApi(runId)
    if (!pageActive || generation !== auditGeneration) return
    auditJob.value = job
    auditQueryError.value = false
    auditUnconfirmed.value = false
    if (job && ['queued', 'running', 'cancelling', 'recovering'].includes(job.status)) {
      auditTimer = setTimeout(() => void pollAudit(runId, generation), 2000)
    }
  } catch {
    if (pageActive && generation === auditGeneration) auditQueryError.value = true
  }
}

function queryAudit() {
  const runId = bindRunId.value.trim()
  if (!runId) return
  stopAuditPolling()
  auditQueryError.value = false
  void pollAudit(runId, auditGeneration)
}

const canWrite = computed(
  () => auth.hasPermission('file:write') || auth.hasPermission('file:manage'),
)

const canBind = computed(() => auth.hasPermission('file:bind') || auth.hasPermission('file:manage'))
const canSandbox = computed(() => auth.hasPermission('file:sandbox') || auth.hasPermission('file:manage'))
const canOpenTasks = computed(() => auth.hasPermission('agent:invoke') && (canBind.value || canSandbox.value))
const canManage = computed(() => auth.hasPermission('file:manage'))
function canEditFile(row: AssetFileItem) {
  return canManage.value || (canWrite.value && row.owner_id === auth.user?.user_id)
}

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
      project_id: projectScope.value || undefined,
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
  uploadProject.value = target?.project_id ?? (projectScope.value || 'drama-ep03')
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

async function loadTaskRuns(preselected?: string) {
  const request = ++taskRequest
  taskListLoading.value = true
  taskListError.value = false
  try {
    const result = await listAttachmentTasksApi(preselected || taskSearch.value.trim())
    if (request !== taskRequest) return
    taskRuns.value = result.items
    moreTasks.value = !preselected && result.has_more
    if (preselected && taskRuns.value.some(run => run.id === preselected)) {
      bindRunId.value = preselected
    } else if (bindRunId.value && !selectedRun.value) {
      bindRunId.value = ''
    }
  } catch {
    if (request !== taskRequest) return
    taskRuns.value = []
    bindRunId.value = ''
    taskListError.value = true
  } finally {
    if (request === taskRequest) taskListLoading.value = false
  }
}

async function loadMoreTasks() {
  if (taskListLoading.value || !moreTasks.value) return
  const request = ++taskRequest
  taskListLoading.value = true
  try {
    const result = await listAttachmentTasksApi(taskSearch.value.trim(), taskRuns.value.length)
    if (request !== taskRequest) return
    taskRuns.value.push(...result.items)
    moreTasks.value = result.has_more
  } catch {
    if (request === taskRequest) taskListError.value = true
  } finally {
    if (request === taskRequest) taskListLoading.value = false
  }
}

watch(taskSearch, () => {
  if (taskSearchTimer) clearTimeout(taskSearchTimer)
  taskRequest += 1
  bindRunId.value = ''
  taskRuns.value = []
  moreTasks.value = false
  taskSearchTimer = setTimeout(() => void loadTaskRuns(), 250)
})

function openTasks(prefill?: { row: AssetFileItem; version: number }, preselected?: string) {
  bindingFile.value = prefill
  taskDrawer.value = true
  if (taskRuns.value.length === 0 || preselected) void loadTaskRuns(preselected)
  if (auditRunId.value) {
    void loadBindings()
    if (canSandbox.value) queryAudit()
  }
}

function closeTasks() {
  bindingFile.value = undefined
  stopAuditPolling()
  auditing.value = null
}

function fileAction(action: string, row: AssetFileItem) {
  if (action === 'versions') void openDetail(row)
  if (action === 'bind') openTasks({ row, version: row.current_version })
  if (action === 'upload') openUpload(row)
  if (action === 'publish') void setStatus(row, 'published')
  if (action === 'withdraw') void setStatus(row, 'draft')
  if (action === 'grant') openGrant(row)
  if (action === 'knowledge') void router.push({ path: '/knowledge', query: { base: row.project_id.slice(3) } })
}

async function loadBindings() {
  const id = auditRunId.value
  if (!id) return
  bindingsLoading.value = true
  bindingsError.value = false
  try {
    const res = await listTaskBindingsApi(id)
    if (auditRunId.value === id) bindings.value = res.items
  } catch {
    if (auditRunId.value === id) {
      bindings.value = []
      bindingsError.value = true
    }
  } finally {
    if (auditRunId.value === id) bindingsLoading.value = false
  }
}

async function bindFile() {
  const id = auditRunId.value
  const file = bindingFile.value
  if (!id || !file || binding.value || bindingsFrozen.value) return
  binding.value = true
  try {
    await bindFileToTaskApi({ run_id: id, file_id: file.row.id, version: file.version })
    if (id !== auditRunId.value) return
    ElMessage.success(`已将 ${file.row.filename} v${file.version} 添加到任务`)
    bindingFile.value = undefined
    await loadBindings()
  } catch {
    // The shared API client displays the server's authorization or state error.
  } finally { binding.value = false }
}

// 仅在当前用户标签页保存尚未确认的请求。丢失的响应可以在
// 刷新后重放，避免一次点击变成两次执行。
const pendingKeys = new Map<string, string>()
async function changeAudit(action: AuditAction) {
  const id = auditRunId.value
  if (!id) return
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

watch(projectScope, () => { projectFilter.value = ''; void loadFiles() })
watch(() => route.query.run, run => {
  if (canOpenTasks.value && typeof run === 'string') openTasks(undefined, run)
}, { immediate: true })

onMounted(() => {
  void loadFiles()
})

onUnmounted(() => {
  pageActive = false
  stopAuditPolling()
  if (taskSearchTimer) clearTimeout(taskSearchTimer)
  taskRequest += 1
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
        <el-button v-if="canOpenTasks" @click="openTasks()">任务附件与核对</el-button>
        <el-button @click="loadFiles">刷新</el-button>
        <el-button v-if="canWrite" type="primary" @click="openUpload()">上传文件</el-button>
      </div>
    </header>

    <el-card shadow="never" class="toolbar-card">
      <div class="filters">
        <el-input v-model="searchName" placeholder="搜索文件名" clearable style="width: 230px" />
        <el-button :type="showFilters ? 'primary' : 'default'" plain @click="showFilters = !showFilters">
          {{ showFilters ? '收起筛选' : '更多筛选' }}
        </el-button>
        <el-button v-if="hasFilters" @click="clearFilters">清除筛选</el-button>
        <el-tag v-if="projectScope" type="info">已限定来源库</el-tag>
      </div>
      <div v-if="showFilters" class="filters extra-filters">
        <el-select v-if="!projectScope && projectOptions.length" v-model="projectFilter" placeholder="归属项目" clearable style="width: 170px">
          <el-option v-for="project in projectOptions" :key="project" :label="project" :value="project" />
        </el-select>
        <el-select v-model="filterKind" placeholder="媒体类型" clearable style="width: 150px">
          <el-option v-for="(label, k) in kindLabel" :key="k" :label="label" :value="k" />
        </el-select>
        <el-select v-model="filterStatus" placeholder="发布状态" clearable style="width: 140px">
          <el-option v-for="(label, s) in statusLabel" :key="s" :label="label" :value="s" />
        </el-select>
        <el-select v-model="filterSource" placeholder="文件来源" clearable style="width: 150px">
          <el-option label="知识库原件" value="knowledge" />
          <el-option label="编码制品" value="coding" />
          <el-option label="其他文件" value="other" />
        </el-select>
      </div>
    </el-card>

    <el-alert v-if="fileListError" type="warning" :closable="false" title="文件列表未能刷新，请检查权限或连接后重试。" />
    <PagedTable v-loading="loading" :data="visibleItems" :reset-key="filterKey" newest-by="updated_at" border stripe>
      <el-table-column prop="filename" label="文件名" min-width="200" />
      <el-table-column label="来源 / 项目" width="160">
        <template #default="{ row }">
          <el-tag v-if="row.project_id.startsWith('kb-')" size="small">知识库原件</el-tag>
          <el-tag v-else-if="isCodingFile(row)" size="small" type="success">编码制品</el-tag>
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
      <el-table-column label="操作" width="220" fixed="right">
        <template #default="{ row }">
          <el-button v-if="canPreview(row)" link type="primary" @click="openPreview(row)">预览</el-button>
          <el-button link @click="downloadVersion(row)">下载</el-button>
          <el-dropdown trigger="click" @command="(action: string) => fileAction(action, row)">
            <el-button link type="primary">更多</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="versions">版本记录</el-dropdown-item>
                <el-dropdown-item v-if="fileSource(row) === 'knowledge'" command="knowledge">打开知识库</el-dropdown-item>
                <el-dropdown-item v-if="canOpenTasks && canBind && row.status === 'published' && !isCodingFile(row)" command="bind">绑定任务</el-dropdown-item>
                <el-dropdown-item v-if="canEditFile(row) && fileSource(row) === 'other'" command="upload">上传新版本</el-dropdown-item>
                <el-dropdown-item v-if="canEditFile(row) && fileSource(row) === 'other' && row.status === 'draft'" command="publish">发布</el-dropdown-item>
                <el-dropdown-item v-if="canEditFile(row) && fileSource(row) === 'other' && row.status === 'published'" command="withdraw">撤回</el-dropdown-item>
                <el-dropdown-item v-if="canEditFile(row) && !isCodingFile(row) && fileSource(row) !== 'knowledge'" command="grant">授权</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
    </PagedTable>

    <el-drawer v-model="taskDrawer" title="任务附件与沙箱核对" size="min(760px, 96vw)" @close="closeTasks">
      <div class="task-controls">
        <p v-if="bindingFile">准备绑定 {{ bindingFile.row.filename }} · v{{ bindingFile.version }}</p>
        <label for="task-search">查找任务</label>
        <el-input id="task-search" v-model="taskSearch" placeholder="输入任务名称或关键词" clearable />
        <label for="task-select">选择任务</label>
        <select id="task-select" v-model="bindRunId" :disabled="taskListLoading">
          <option value="">请选择任务</option>
          <option v-for="run in taskRuns" :key="run.id" :value="run.id">{{ taskLabel(run) }}</option>
        </select>
        <p v-if="taskListLoading" role="status">正在加载任务…</p>
        <el-alert v-if="taskListError" type="warning" title="任务列表加载失败" :closable="false" />
        <el-button v-if="taskListError" @click="loadTaskRuns()">重新加载任务</el-button>
        <el-button v-if="moreTasks" :loading="taskListLoading" @click="loadMoreTasks">加载更多任务</el-button>
        <el-button v-if="bindingFile && canBind" type="primary" :loading="binding"
          :disabled="!selectedRun || bindingsFrozen" @click="bindFile">添加附件</el-button>
        <template v-if="selectedRun && canSandbox">
          <div class="audit-actions">
            <el-button type="primary" :loading="auditing === 'submit'"
              :disabled="!!auditing || !canSubmit || !bindings.length || bindingsLoading" @click="changeAudit('submit')">
              触发沙箱核对
            </el-button>
            <el-button :disabled="!!auditing" @click="queryAudit">查询核对状态</el-button>
          </div>
        </template>
      </div>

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
      <p class="muted">任务 {{ selectedRun?.name || '' }}</p>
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
        <PagedTable :data="auditJob.report.items" size="small" border>
          <el-table-column prop="filename" label="文件名" min-width="160" />
          <el-table-column prop="version" label="版本" width="80" />
          <el-table-column label="大小" width="100">
            <template #default="{ row }">{{ formatBytes(row.size_bytes) }}</template>
          </el-table-column>
          <el-table-column label="SHA-256 校验" width="130">
            <template #default="{ row }">{{ row.sha256_verified ? '通过' : '失败' }}</template>
          </el-table-column>
          <el-table-column prop="shot_count" label="镜头数" width="90" />
        </PagedTable>
        <p v-for="item in auditJob.report.errors" :key="`${item.file_id}-${item.error}`">
          {{ item.file_id }}：{{ item.error }}
        </p>
      </template>
    </el-card>

      <el-card v-if="selectedRun" shadow="never" class="section-card">
        <template #header><b>已绑定附件 · {{ selectedRun.name }}</b></template>
        <p v-if="bindingsLoading">正在加载附件…</p>
        <el-alert v-if="bindingsError" type="warning" title="附件加载失败" :closable="false" />
        <el-button v-if="bindingsError" @click="loadBindings">重新加载附件</el-button>
        <p v-if="!bindingsLoading && !bindingsError && !bindings.length">当前任务尚未绑定附件。</p>
        <PagedTable v-if="bindings.length" :data="bindings" newest-by="bound_at" size="small" border>
          <el-table-column prop="filename" label="文件名" />
          <el-table-column label="锁定版本" width="120">
            <template #default="{ row }">
              v{{ row.pinned_version }}
              <el-tag v-if="row.version_drift" type="warning" size="small">最新 v{{ row.latest_version }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="sha256" label="SHA-256" min-width="160" show-overflow-tooltip />
        </PagedTable>
      </el-card>
    </el-drawer>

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
        <PagedTable :data="detail.versions" newest-by="created_at" size="small" border style="margin-top: 12px">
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
              <el-button v-if="canPreview(detail!.file)" link type="primary" @click="openPreview(detail!.file, row.version)">预览</el-button>
              <el-button
                link
                type="success"
                v-if="canOpenTasks && canBind && !isCodingFile(detail!.file)"
                :disabled="detail!.file.status !== 'published'"
                @click="openTasks({ row: detail!.file, version: row.version }); detailDrawer = false"
              >
                绑定
              </el-button>
            </template>
          </el-table-column>
        </PagedTable>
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
.extra-filters { margin-top: 12px; }
.task-controls { display: flex; flex-direction: column; gap: 10px; }
.task-controls select { width: 100%; padding: 9px 12px; border: 1px solid #dcdfe6; border-radius: 4px; background: white; }
.audit-actions { display: flex; gap: 8px; flex-wrap: wrap; }
</style>
