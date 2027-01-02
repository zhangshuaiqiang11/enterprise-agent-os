<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { bases, type Chunk, type Doc, type Version } from '../../api/knowledgeBases'
import BuildSteps from './BuildSteps.vue'
import SplitSettings from './SplitSettings.vue'
import { labels, pending, splitOf } from './format'
import { renderMarkdownSafe } from '../../utils/markdown'

const props = defineProps<{ baseId: string; doc: Doc; canWrite: boolean; canPublish: boolean }>()
const emit = defineEmits<{ close: []; refresh: [] }>()
const number = ref(props.doc.latest)
const version = computed(() => props.doc.versions.find(v => v.version === number.value))
const tab = ref('chunks')
const loading = ref(false)
const saving = ref(false)
const failed = ref(false)
const chunks = ref<Chunk[]>([])
const page = ref(1)
const perPage = 10
const visible = computed(() => chunks.value.slice((page.value - 1) * perPage, page.value * perPage))
const settings = ref(splitOf())
const reason = ref('')
const edits = ref<Version['edits']>({})
const editing = ref<number>()
const text = ref('')
const fileUrl = ref('')
const officePages = ref<string[]>([])
const isPdf = computed(() => version.value?.filename.toLowerCase().endsWith('.pdf'))
const isImage = computed(() => /\.(png|jpe?g|webp)$/i.test(version.value?.filename ?? ''))
const isOffice = computed(() => /\.(docx|xlsx)$/i.test(version.value?.filename ?? ''))
const splitChanged = computed(() => {
  const v = version.value
  return v && (v.size !== settings.value.size || v.overlap !== settings.value.overlap || v.strategy !== settings.value.strategy)
})
const changed = computed(() => chunks.value.some(c => (edits.value[c.index] ?? c.original) !== c.text))
const empty = computed(() => Object.values(edits.value).some(value => !value.trim()))
const ready = computed(() => version.value && !pending(version.value) && version.value.status !== 'failed')
const superseded = computed(() => version.value?.status === 'draft' && number.value !== props.doc.latest)
const requiresReason = computed(() => changed.value || Object.keys(version.value?.edits ?? {}).length > 0 ||
  Object.keys(edits.value).length > 0)
const canRebuild = computed(() => !['structure', 'fixed'].includes(settings.value.strategy) &&
  !pending(props.doc) && (!empty.value || splitChanged.value) &&
  (!requiresReason.value || !!reason.value.trim()))
const canPublish = computed(() => ready.value && !superseded.value && number.value !== props.doc.active && !pending(props.doc) &&
  !changed.value && !splitChanged.value && chunks.value.length && !failed.value)
let request = 0

function resetFile() {
  if (fileUrl.value) URL.revokeObjectURL(fileUrl.value)
  fileUrl.value = text.value = ''
  officePages.value = []
}
onUnmounted(() => { request++; resetFile() })

async function preview() {
  const ticket = ++request
  const v = version.value
  failed.value = false
  loading.value = false
  if (!v || tab.value === 'steps') return
  loading.value = true
  try {
    if (tab.value === 'file' && isOffice.value && !officePages.value.length) {
      const pages = await bases.officePreview(props.baseId, props.doc, v.version)
      if (ticket === request) officePages.value = pages
    } else if (tab.value === 'file' && !fileUrl.value && !isOffice.value) {
      const blob = await bases.file(props.baseId, props.doc, v.version)
      const content = isPdf.value || isImage.value || isOffice.value ? '' : await blob.text()
      if (ticket !== request) return
      text.value = content
      fileUrl.value = URL.createObjectURL(new Blob([blob], {
        type: isPdf.value ? 'application/pdf' : isImage.value || isOffice.value ? blob.type : 'text/plain',
      }))
    } else if (tab.value === 'chunks' && ready.value && !chunks.value.length) {
      const items = await bases.chunks(props.baseId, props.doc, v.version)
      if (ticket === request) chunks.value = items
    }
  } catch {
    if (ticket === request) failed.value = true
  } finally {
    if (ticket === request) loading.value = false
  }
}

watch(() => props.doc.latest, latest => { number.value = latest })
watch([number, () => version.value?.status], () => {
  resetFile()
  settings.value = splitOf(version.value)
  edits.value = { ...version.value?.edits }
  editing.value = undefined
  reason.value = ''
  page.value = 1
  chunks.value = []
  const target = ready.value ? 'chunks' : 'steps'
  if (tab.value === target) void preview()
  else tab.value = target
}, { immediate: true })
watch(tab, preview)

async function rebuild() {
  if (saving.value || !version.value || !canRebuild.value) return
  const v = version.value
  const doc = props.doc
  const split = { ...settings.value }
  const revised = splitChanged.value ? {} : { ...edits.value }
  const note = reason.value.trim()
  saving.value = true
  try {
    if (splitChanged.value && requiresReason.value) {
      await ElMessageBox.confirm('切分位置会改变，新版本将从原件重新切分，已有切片修订不会带入。', '确认调整切分参数？',
        { type: 'warning', confirmButtonText: '重新切分', cancelButtonText: '取消' })
    }
    await bases.rebuild(props.baseId, doc, v.version, split, revised, note)
    ElMessage.success('已提交重建，完成后请核对新版本')
    emit('refresh')
  } catch { /* cancelled or already reported */ }
  finally { saving.value = false }
}

async function publish() {
  if (saving.value || !canPublish.value) return
  const doc = props.doc
  const target = number.value
  const action = version.value?.status === 'archived' ? '回滚至' : '发布'
  saving.value = true
  try {
    await ElMessageBox.confirm(doc.active ? '将替换当前在线版本 v' + doc.active + '，有权限的成员可立即检索此版本。'
      : '有权限的成员可立即检索此版本。', action + ' v' + target + '？', {
      confirmButtonText: '确认' + action + ' v' + target, cancelButtonText: '取消',
    })
    await bases.publish(props.baseId, doc, target)
    ElMessage.success('v' + target + ' 已上线')
    emit('refresh')
    emit('close')
  } catch { /* cancelled or already reported */ }
  finally { saving.value = false }
}

async function undoPublish() {
  if (saving.value) return
  saving.value = true
  try {
    await ElMessageBox.confirm('将恢复上一次在线版本，当前版本及审计记录会保留。', '撤销本次发布？',
      { type: 'warning', confirmButtonText: '确认撤销', cancelButtonText: '取消' })
    await bases.undoPublish(props.baseId, props.doc)
    ElMessage.success('已恢复上一在线版本')
    emit('refresh'); emit('close')
  } catch { /* cancelled or already reported */ }
  finally { saving.value = false }
}
</script>

<template>
  <el-drawer :model-value="true" append-to-body size="min(820px, 100vw)" :title="doc.name"
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving" @close="emit('close')">
    <section v-if="version" class="review">
      <div class="row">
        <el-select v-model="number" aria-label="选择文档版本" :disabled="saving" class="versions">
          <el-option v-for="v in doc.versions" :key="v.version" :value="v.version"
            :label="'v' + v.version + ' · ' + labels[v.status] + ' · ' + v.filename" />
        </el-select>
        <strong>{{ doc.active ? '当前在线 v' + doc.active : '尚未发布' }}</strong>
        <span>{{ version.count }} 个切片</span>
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane label="切片预览与修订" name="chunks" :disabled="!ready" />
        <el-tab-pane label="原件" name="file" />
        <el-tab-pane label="处理记录" name="steps" />
      </el-tabs>
      <BuildSteps v-if="tab === 'steps'" :version="version" />
      <el-skeleton v-else-if="loading" animated :rows="5" />
      <el-button v-else-if="failed" @click="preview">重新加载预览</el-button>
      <div v-else-if="tab === 'file' && isOffice">
        <p>文本预览，复杂排版与图表以原件为准。</p>
        <pre v-for="(page,i) in officePages" :key="i">{{ page }}</pre>
      </div>
      <div v-else-if="tab === 'file' && fileUrl">
        <a :href="fileUrl" :download="version.filename">下载原件 · {{ version.filename }}</a>
        <iframe v-if="isPdf" :src="fileUrl" title="PDF 原件预览" />
        <img v-else-if="isImage" :src="fileUrl" :alt="version.filename" style="display:block; max-width:100%; max-height:65vh; object-fit:contain" />
        <div v-else-if="version.filename.toLowerCase().endsWith('.md')" class="markdown-body" v-html="renderMarkdownSafe(text)" />
        <pre v-else>{{ text }}</pre>
      </div>
      <template v-else-if="tab === 'chunks'">
        <p v-if="superseded">已有更新的版本。请先基于此草稿重建，再核对并发布。</p>
        <p v-if="version.reason">修订原因 · {{ version.reason }}</p>
        <section v-for="chunk in visible" :key="chunk.index" class="chunk">
          <div class="row">
            <strong>切片 {{ chunk.index + 1 }} · 第 {{ chunk.page }} 页</strong>
            <span v-if="edits[chunk.index] !== undefined">已修订</span>
            <el-button v-if="canWrite" link type="primary" :disabled="saving || splitChanged" @click="editing = editing === chunk.index ? undefined : chunk.index">
              {{ editing === chunk.index ? '收起编辑' : '修订切片' }}
            </el-button>
            <el-button v-if="edits[chunk.index] !== undefined" link :disabled="saving" @click="delete edits[chunk.index]">恢复原文</el-button>
          </div>
          <el-input v-if="editing === chunk.index" type="textarea" :rows="5" :model-value="edits[chunk.index] ?? chunk.original"
            :disabled="saving || splitChanged" :maxlength="2000" show-word-limit
            @update:model-value="edits[chunk.index] = $event" />
          <pre v-else>{{ edits[chunk.index] ?? chunk.original }}</pre>
          <details v-if="edits[chunk.index] !== undefined"><summary>对照原文</summary><pre>{{ chunk.original }}</pre></details>
        </section>
        <el-pagination v-model:current-page="page" hide-on-single-page :page-size="perPage" layout="prev, pager, next"
          :pager-count="5" :total="chunks.length" />
      </template>
    </section>
    <template v-if="version && !pending(doc)" #footer>
      <section class="footer">
        <SplitSettings v-if="canWrite" v-model="settings" />
        <p v-if="splitChanged">重建将从原件重新切分，清除新版本中的切片修订。</p>
        <p v-else-if="empty">修订文本不能为空。</p>
        <el-input v-if="canWrite" v-model="reason" :maxlength="300" :disabled="saving" :placeholder="requiresReason ? '修订原因（必填）' : '修订原因（修改切片时必填）'" />
        <div class="row">
          <el-button v-if="props.canPublish && doc.active === number" :disabled="saving" @click="undoPublish">撤销本次发布</el-button>
          <el-button v-if="canWrite" :loading="saving" :disabled="!canRebuild" @click="rebuild">
            {{ version.status === 'failed' ? '重试建库' : '重建新版本' }}
          </el-button>
          <el-button v-if="props.canPublish && ready && !superseded && doc.active !== number" type="primary" :disabled="!canPublish || saving" @click="publish">
            {{ version.status === 'archived' ? '回滚至' : '发布' }} v{{ number }}
          </el-button>
        </div>
      </section>
    </template>
  </el-drawer>
</template>

<style scoped>
.review, .footer { color: var(--kyen-text); font-size: 14px; line-height: 1.65; overflow-wrap: anywhere; }
.row { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.versions { flex: 1 1 240px; }
.chunk { padding: 12px 0; border-bottom: 1px solid var(--border); }
.chunk .row { margin-bottom: 6px; }
span, details { color: var(--muted); font-size: 13px; }
summary { cursor: pointer; }
pre { font: inherit; white-space: pre-wrap; margin: 8px 0; }
iframe { display: block; width: 100%; height: 55vh; margin-top: 10px; border: 1px solid var(--border); }
.footer { display: grid; gap: 12px; text-align: left; }
.footer .row { justify-content: flex-end; }
.footer p { color: #ac4f06; }
.el-button { margin: 0; }
.el-pagination { margin-top: 12px; }
</style>
