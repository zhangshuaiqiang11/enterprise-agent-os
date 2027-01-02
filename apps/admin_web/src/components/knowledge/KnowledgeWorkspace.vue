<script setup lang="ts">
import PagedTable from '../PagedTable.vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, FolderOpened, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { bases, can, defaultModel, modelName, models, vectorDefaults, type Base, type BaseDetail,
  type VectorStore } from '../../api/knowledgeBases'
import KnowledgeSearch from '../../views/KnowledgeSearch.vue'
import KnowledgeAccess from '../../views/KnowledgeAccess.vue'
import DocumentList from './DocumentList.vue'
import VectorSettings from './VectorSettings.vue'
import { dateTime, pending } from './format'

const route = useRoute()
const router = useRouter()
const id = computed(() => typeof route.query.base === 'string' ? route.query.base : '')
const records = ref<Base[]>([])
const canCreate = ref(false)
const canEnableExternal = ref(false)
const current = ref<BaseDetail>()
const tab = ref('documents')
const loading = ref(false)
const error = ref('')
const keyword = ref('')
const editing = ref<Base>()
const dialog = ref(false)
const name = ref('')
const model = ref(defaultModel)
const external = ref(false)
const milvusConfigured = ref(false)
const vectorStore = ref<VectorStore>('postgres')
const vectorConfig = ref(vectorDefaults())
const vectorDialog = ref(false)
const saving = ref(false)
const filtered = computed(() => records.value.filter(b =>
  (b.name + ' ' + b.owner).toLowerCase().includes(keyword.value.trim().toLowerCase())))

function open(base?: Base) {
  return router.push({ query: { ...route.query, base: base?.id } })
}

let request = 0
let poll: number | undefined
async function refresh(quiet = false) {
  window.clearTimeout(poll)
  const ticket = ++request
  loading.value = !quiet
  error.value = ''
  try {
    if (id.value) {
      const detail = await bases.detail(id.value)
      if (request !== ticket) return
      current.value = detail
      if (!can(detail, 'manage_acl') && tab.value === 'access') tab.value = 'documents'
      if (detail.manage && detail.documents.some(pending)) {
        poll = window.setTimeout(() => refresh(true), 1600)
      }
    } else {
      const data = await bases.list()
      if (request !== ticket) return
      records.value = data.items
      canCreate.value = data.can_create
      canEnableExternal.value = !!data.can_enable_external
      milvusConfigured.value = !!data.milvus_configured
    }
  } catch (e) {
    if (request !== ticket) return
    current.value = undefined
    records.value = []
    canCreate.value = false
    error.value = e instanceof Error ? e.message : '加载失败，请刷新重试'
  } finally {
    if (request === ticket) loading.value = false
  }
}

watch(id, () => {
  current.value = undefined
  tab.value = 'documents'
  dialog.value = false
  keyword.value = ''
  void refresh()
}, { immediate: true })
onUnmounted(() => {
  request++
  window.clearTimeout(poll)
})

function edit(base?: Base) {
  editing.value = base
  name.value = base?.name ?? ''
  model.value = base?.model ?? defaultModel
  external.value = false
  vectorStore.value = milvusConfigured.value ? 'milvus' : 'postgres'
  vectorConfig.value = vectorDefaults()
  dialog.value = true
}

async function save() {
  if (saving.value || !name.value.trim()) return
  saving.value = true
  try {
    if (editing.value) {
      await bases.rename(editing.value.id, name.value.trim())
      await refresh()
    } else {
      const created = await bases.create(name.value.trim(), model.value,
        external.value, vectorStore.value, vectorConfig.value)
      await open(created)
    }
    dialog.value = false
  } catch { /* HTTP interceptor displays the error. */ }
  finally { saving.value = false }
}

function editVector() {
  if (!current.value) return
  vectorStore.value = current.value.vector_store
  vectorConfig.value = { ...vectorDefaults(), ...current.value.vector_config }
  milvusConfigured.value = current.value.milvus_configured
  vectorDialog.value = true
}

async function saveVector() {
  if (!current.value || saving.value) return
  saving.value = true
  try {
    await bases.setVector(current.value.id, current.value.revision, vectorStore.value, vectorConfig.value)
    vectorDialog.value = false
    await refresh(true)
    ElMessage.success('向量存储设置已保存')
  } catch { /* HTTP interceptor displays the error. */ }
  finally { saving.value = false }
}

async function testVector() {
  if (!current.value || saving.value) return
  saving.value = true
  try {
    await bases.testVector(current.value.id)
    ElMessage.success('Milvus 连接成功')
  } catch { /* HTTP interceptor displays the error. */ }
  finally { saving.value = false }
}

async function remove(base: Base) {
  try {
    await ElMessageBox.confirm('下架后，所有人都无法再检索该库中的文档。', '下架「' + base.name + '」？', {
      type: 'warning', confirmButtonText: '确认下架', cancelButtonText: '取消',
    })
    await bases.remove(base.id)
    ElMessage.success('知识库已下架')
    await refresh()
  } catch { /* cancelled or already reported */ }
}
</script>

<template>
  <section class="workspace-body">
    <div v-if="!id && !error" class="library-summary" aria-label="可访问知识库概览">
      <div><span>可访问知识库</span><strong>{{ loading ? '—' : records.length }}</strong></div>
      <div><span>文档总数</span><strong>{{ loading ? '—' : records.reduce((n, b) => n + b.count, 0) }}</strong></div>
      <div><span>异常文档</span><strong :class="{ warning: records.some(b => b.failed) }">{{ loading ? '—' : records.reduce((n, b) => n + b.failed, 0) }}</strong></div>
    </div>
    <div class="controls">
      <template v-if="id">
        <el-button :icon="ArrowLeft" @click="open()">全部知识库</el-button>
        <template v-if="current">
          <h2>{{ current.name }}</h2>
          <span>{{ modelName(current.model) }} · {{ current.vector_store === 'milvus' ? 'Milvus' : 'PostgreSQL' }} · {{ current.visibility }}</span>
        </template>
      </template>
      <template v-else>
        <h2>全部知识库 <span>{{ records.length }}</span></h2>
        <el-input v-model="keyword" :prefix-icon="Search" placeholder="搜索库名或负责人" clearable />
      </template>
      <div class="actions">
        <el-button v-if="current && can(current, 'write')" @click="editVector">向量存储设置</el-button>
        <el-button :icon="Refresh" :loading="loading" @click="refresh()">刷新</el-button>
        <el-button v-if="!id && canCreate" type="primary" :icon="Plus" @click="edit()">新建知识库</el-button>
      </div>
    </div>
    <el-alert v-if="error" type="error" :closable="false" :title="error" show-icon />
    <PagedTable v-else-if="!id" v-loading="loading" :data="filtered" :reset-key="keyword" newest-by="updated_at" row-key="id" class="catalog">
      <el-table-column label="知识库名称" min-width="210">
        <template #default="{ row }">
          <button class="base-link" @click="open(row)">
            <el-icon><FolderOpened /></el-icon>
            <span>{{ row.name }}</span>
          </button>
          <small>{{ modelName(row.model) }}</small>
        </template>
      </el-table-column>
      <el-table-column prop="owner" label="负责人" min-width="110" show-overflow-tooltip />
      <el-table-column prop="visibility" label="可见范围" width="110" />
      <el-table-column prop="count" label="文档数" width="86" align="right" />
      <el-table-column label="异常数" width="86" align="right">
        <template #default="{ row }"><span :class="{ danger: row.failed }">{{ row.failed }}</span></template>
      </el-table-column>
      <el-table-column label="更新时间" min-width="175">
        <template #default="{ row }">{{ dateTime(row.updated_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="178" fixed="right">
        <template #default="{ row }">
          <el-button type="primary" link @click="open(row)">进入</el-button>
          <template v-if="can(row, 'write')">
            <el-button link @click="edit(row)">重命名</el-button>
            <el-button link type="danger" @click="remove(row)">下架</el-button>
          </template>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty v-if="!loading" :image-size="80" :description="keyword ? '未找到匹配的知识库' :
          canCreate ? '新建一个私有知识库，上传文档后核对切片并发布。' : '暂无可访问的知识库，请联系负责人授权。'" />
      </template>
    </PagedTable>
    <el-skeleton v-else-if="!current" animated :rows="4" />
    <template v-else>
      <el-radio-group v-model="tab" aria-label="库内功能" class="sections">
        <el-radio-button value="documents">文档与建库</el-radio-button>
        <el-radio-button value="search">在线检索与评估</el-radio-button>
        <el-radio-button v-if="can(current, 'manage_acl')" value="access">设置与授权</el-radio-button>
      </el-radio-group>
      <DocumentList v-if="tab === 'documents'" :base="current" @refresh="refresh(true)" />
      <KnowledgeSearch v-else-if="tab === 'search'" :base="current" @refresh="refresh(true)" />
      <KnowledgeAccess v-else-if="can(current, 'manage_acl')" :base="current" @refresh="refresh(true)" />
    </template>
    <el-dialog v-model="dialog" :title="editing ? '重命名知识库' : '新建知识库'" width="min(560px, 94vw)"
      :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item label="知识库名称">
          <el-input v-model="name" maxlength="100" placeholder="例如，摄影项目报价制度" :disabled="saving" />
        </el-form-item>
        <el-form-item v-if="!editing" label="Embedding（向量嵌入模型）">
          <el-select v-model="model" :disabled="saving">
            <el-option v-for="(label, key) in models" :key="key" :value="key" :label="label" />
          </el-select>
          <small>新库默认私有。创建后模型固定，切换模型需另建知识库。</small>
        </el-form-item>
        <el-checkbox v-if="!editing" v-model="external" :disabled="!canEnableExternal">
          允许向配置的模型网关发送资料（OCR、嵌入、答案生成）
        </el-checkbox>
        <small v-if="!editing && model === 'text-embedding-v4'">需配置千问网关授权，费用取决于网关服务。</small>
        <VectorSettings v-if="!editing" v-model:store="vectorStore" v-model:config="vectorConfig"
          :configured="milvusConfigured" :disabled="saving" />
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="dialog = false">取消</el-button>
        <el-button type="primary" :loading="saving"
          :disabled="!name.trim() || (!editing && model === 'text-embedding-v4' && (!external || !canEnableExternal))" @click="save">
          {{ editing ? '保存' : '创建并进入' }}
        </el-button>
      </template>
    </el-dialog>
    <el-dialog v-model="vectorDialog" title="向量存储设置" width="min(560px, 94vw)">
      <el-form label-position="top">
        <el-alert v-if="current?.count" type="info" :closable="false"
          title="已有文档的知识库需新建后重新建库，索引参数不能直接切换。" />
        <VectorSettings v-model:store="vectorStore" v-model:config="vectorConfig"
          :configured="milvusConfigured" :disabled="saving || !!current?.count" />
      </el-form>
      <template #footer>
        <el-button v-if="current?.vector_store === 'milvus'" :loading="saving" @click="testVector">测试已保存连接</el-button>
        <el-button v-if="!current?.count" type="primary" :loading="saving" @click="saveVector">保存设置</el-button>
        <el-button @click="vectorDialog = false">关闭</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.library-summary{display:flex;gap:0;flex-wrap:wrap;background:#fff;border:1px solid var(--kyen-border);border-radius:12px;margin-bottom:22px;padding:16px 8px;box-shadow:0 3px 10px #203b600a}
.library-summary > div{padding:0 24px;display:grid;gap:4px;border-right:1px solid #e4eaf3}
.library-summary > div:last-child{border:0}
.library-summary span{font-size:12px;color:var(--kyen-muted)}
.library-summary strong{font-size:25px;line-height:1.25;color:#19345d;font-variant-numeric:tabular-nums}
.library-summary .warning{color:#b45309}
.workspace-body { min-width: 0; padding: 4px 0 20px; }
.controls, .base-link, .actions { display: flex; align-items: center; gap: 12px; }
.controls { flex-wrap: wrap; margin-bottom: 18px; }
.controls .el-input { width: min(240px, 100%); }
.actions { margin-left: auto; }
.actions .el-button { margin: 0; }
h2 { font-size: 18px; }
.controls span, small { font-size: 13px; color: var(--muted); font-weight: 400; }
.catalog { border: 1px solid var(--border); border-radius: 12px; }
.catalog :deep(td.el-table__cell) { padding: 13px 0; }
.catalog :deep(th.el-table__cell) { background: #f9fbfe; color: var(--kyen-muted); }
.base-link { background: none; border: 0; padding: 0; font-weight: 600; cursor: pointer; color: var(--kyen-ink); text-align: left; gap: 8px; }
.base-link:hover, .base-link .el-icon { color: var(--el-color-primary); }
.base-link span { overflow-wrap: anywhere; }
.danger { color: #c83939; font-weight: 600; }
.sections { margin-bottom: 18px; }
@media(max-width: 600px) {
  .sections :deep(.el-radio-button__inner) { padding: 8px; font-size: 12px; }
}
</style>
