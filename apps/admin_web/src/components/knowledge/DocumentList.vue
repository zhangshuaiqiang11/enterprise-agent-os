<script setup lang="ts">
import PagedTable from '../PagedTable.vue'
import { computed, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Upload } from '@element-plus/icons-vue'
import { bases, can, type BaseDetail, type Doc } from '../../api/knowledgeBases'
import BuildSteps from './BuildSteps.vue'
import SplitSettings from './SplitSettings.vue'
import VersionReview from './VersionReview.vue'
import { elapsed, labels, latest, pending, splitOf } from './format'

const props = defineProps<{ base: BaseDetail }>()
const emit = defineEmits<{ refresh: [] }>()
const reviewing = ref('')
const selected = computed(() => props.base.documents.find(doc => doc.id === reviewing.value))
const keyword = ref('')
const state = ref('')
const filtered = computed(() => props.base.documents.filter(doc =>
  doc.name.toLowerCase().includes(keyword.value.trim().toLowerCase()) && (!state.value || doc.status === state.value)))
const running = computed(() => props.base.documents.filter(pending).length)
const picker = ref<HTMLInputElement>()
const uploading = ref(false)
const settings = ref(splitOf())
const replacing = ref<Doc>()
const progress = ref('')
const failures = ref<string[]>([])
let disposed = false
onUnmounted(() => { disposed = true })

function choose(doc?: Doc) {
  replacing.value = doc
  if (picker.value) {
    picker.value.multiple = !doc
    picker.value.click()
  }
}

async function upload() {
  const files = Array.from(picker.value?.files ?? [])
  if (!files.length || uploading.value || !picker.value) return
  picker.value.value = ''
  const target = replacing.value
  const split = target ? splitOf(latest(target)) : settings.value
  if (split.strategy === 'structure' || split.strategy === 'fixed') {
    split.strategy = 'parent_child'
    ElMessage.info('旧版切分已切换为父子分块，请在发布前核对新切片')
  }
  const id = props.base.id
  failures.value = []
  uploading.value = true
  state.value = keyword.value = ''
  for (const [i, file] of files.entries()) {
    if (disposed || !props.base.manage) break
    progress.value = '正在上传 ' + (i + 1) + '/' + files.length + ' · ' + file.name
    try {
      await bases.upload(id, file, split, target)
      emit('refresh')
    } catch (error) {
      failures.value.push(file.name + ' · ' + (error instanceof Error ? error.message : '上传失败'))
    }
  }
  progress.value = ''
  uploading.value = false
  if (!disposed && files.length > failures.value.length) {
    ElMessage.success('已提交 ' + (files.length - failures.value.length) + ' 份文档，处理完成后请核对并发布')
  }
}

async function remove(doc: Doc) {
  try {
    await ElMessageBox.confirm('所有版本将停止提供检索。', '下架「' + doc.name + '」？', {
      type: 'warning', confirmButtonText: '确认下架', cancelButtonText: '取消',
    })
    await bases.removeDocument(props.base.id, doc)
    emit('refresh')
  } catch { /* cancelled or already reported */ }
}
</script>

<template>
  <section class="docs">
    <header>
      <h3>{{ base.manage ? '离线建库' : '已发布文档' }} · {{ base.documents.length }} 份</h3>
      <span v-if="running" role="status">{{ running }} 份处理中，自动刷新</span>
      <el-input v-model="keyword" :prefix-icon="Search" placeholder="搜索文档" clearable />
      <el-select v-if="base.manage" v-model="state" placeholder="全部状态" clearable>
        <el-option v-for="(label, key) in labels" :key="key" :value="key" :label="label" />
      </el-select>
      <template v-if="can(base, 'write')">
        <el-popover width="min(600px, 90vw)" trigger="click" placement="bottom-end" title="新文档切分参数">
          <template #reference><el-button :disabled="uploading">切分参数</el-button></template>
          <SplitSettings v-model="settings" />
        </el-popover>
        <el-button type="primary" :loading="uploading" :icon="Upload" @click="choose()">上传文档</el-button>
        <input ref="picker" hidden type="file" multiple accept=".pdf,.docx,.xlsx,.txt,.md,.csv,.json,.png,.jpg,.jpeg,.webp" @change="upload" />
      </template>
    </header>
    <p v-if="can(base, 'write')">支持 UTF-8 文本（≤ 2 MiB）、PDF/Word/Excel（≤ 20 MiB）、PNG/JPG/WebP（≤ 5 MiB）。原件进入文件与附件，处理完成并发布后可检索。</p>
    <router-link v-if="can(base, 'write')" :to="{ path: '/files', query: { project: 'kb-' + base.id } }">查看本库原件与版本 →</router-link>
    <p v-if="progress" role="status">{{ progress }}</p>
    <el-alert v-if="failures.length" type="error" title="以下文档未确认上传成功" @close="failures = []">
      <div v-for="(message, i) in failures" :key="i">{{ message }}</div>
    </el-alert>
    <PagedTable :data="filtered" :reset-key="keyword + state" newest-by="updated_at" row-key="id">
      <el-table-column v-if="base.manage" type="expand" width="38">
        <template #default="{ row }">
          <BuildSteps v-if="latest(row)" class="record" :version="latest(row)!" />
        </template>
      </el-table-column>
      <el-table-column label="文档名称" min-width="170">
        <template #default="{ row }">
          <button v-if="can(base, 'review')" class="doc" @click="reviewing = row.id">{{ row.name }}</button>
          <strong v-else>{{ row.name }}</strong>
        </template>
      </el-table-column>
      <el-table-column label="版本" width="105">
        <template #default="{ row }">
          v{{ row.latest }}
          <small v-if="row.active && row.active !== row.latest">在线 v{{ row.active }}</small>
        </template>
      </el-table-column>
      <el-table-column v-if="base.manage" label="上传人" min-width="100" show-overflow-tooltip>
        <template #default="{ row }">{{ latest(row)?.author || '—' }}</template>
      </el-table-column>
      <el-table-column label="当前阶段" min-width="132">
        <template #default="{ row }: { row: Doc }">
          <el-tag :type="row.status === 'failed' ? 'danger' : row.status === 'published' ? 'success' :
            row.status === 'draft' ? 'warning' : 'info'" size="small">
            {{ labels[row.status] }}
          </el-tag>
          <small v-if="pending(row)">{{ latest(row)?.steps.at(-1)?.name }}</small>
          <small v-if="row.status === 'failed'" class="error">{{ latest(row)?.error }}</small>
        </template>
      </el-table-column>
      <el-table-column label="切片数" align="right" width="84">
        <template #default="{ row }">{{ latest(row)?.count ?? '—' }}</template>
      </el-table-column>
      <el-table-column v-if="base.manage" label="阶段总耗时" align="right" width="110">
        <template #default="{ row }">{{ elapsed(latest(row)) }}</template>
      </el-table-column>
      <el-table-column v-if="base.manage" label="操作" width="222" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="reviewing = row.id">
            {{ row.status === 'draft' ? '预览发布' : row.status === 'failed' ? '查看重试' : '查看版本' }}
          </el-button>
          <el-button v-if="can(base, 'write')" link :disabled="uploading || pending(row)" @click="choose(row)">上传新版</el-button>
          <el-button v-if="can(base, 'write')" type="danger" link :disabled="uploading" @click="remove(row)">下架</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :image-size="70" :description="state || keyword ? '没有符合条件的文档' : base.manage ?
          '上传第一份文档，处理完成后可预览原件和切片。' : '暂无已发布文档'" />
      </template>
    </PagedTable>
    <VersionReview v-if="can(base, 'review') && selected" :key="selected.id" :base-id="base.id" :doc="selected"
      :can-write="can(base, 'write')" :can-publish="can(base, 'publish')"
      @close="reviewing = ''" @refresh="emit('refresh')" />
  </section>
</template>

<style scoped>
.docs { background: white; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
header { display: flex; flex-wrap: wrap; align-items: center; padding: 16px; gap: 10px; }
h3 { font-size: 16px; margin-right: auto; }
header span, p, small { color: var(--muted); font-size: 13px; line-height: 1.65; }
p { padding: 0 16px 12px; }
small { display: block; font-size: 12px; overflow-wrap: anywhere; }
.error { color: #c83939; }
.el-input { width: min(190px, 100%); }
.el-select { width: 120px; }
header .el-button { margin: 0; }
.doc { color: #2855b5; border: 0; background: none; cursor: pointer; font-weight: 600; text-align: left; padding: 0; overflow-wrap: anywhere; }
.doc:hover { text-decoration: underline; }
.record { padding: 12px 22px; background: #f6f8fc; }
.docs :deep(th.el-table__cell) { background: #f9fbfe; color: var(--kyen-muted); }
.docs :deep(td.el-table__cell) { padding: 12px 0; }
.docs :deep(td.el-table__expanded-cell) { padding: 0; }
@media(max-width: 650px) {
  header h3 { width: 100%; }
  .el-input { flex: 1 1 110px; }
  .docs :deep(.el-table-fixed-column--right) { position: static !important; }
}
</style>
