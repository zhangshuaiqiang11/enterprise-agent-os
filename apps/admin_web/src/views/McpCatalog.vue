<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref } from 'vue'
import type { TableColumnCtx } from 'element-plus'
import { getMcpCatalogApi, type McpCatalogGroup } from '../api/agents'
import { useAuthStore } from '../stores/auth'
import PlatformGovernance from '../components/PlatformGovernance.vue'

interface ToolRow { key: string; agent_id: string; name: string; description: string; input_schema: Record<string, unknown> }
const groups = ref<McpCatalogGroup[]>([])
const loading = ref(false)
const failed = ref(false)
const search = ref('')
const table = ref<InstanceType<typeof PagedTable>>()
const auth = useAuthStore()
const manageVisible = ref(false)
const rows = computed<ToolRow[]>(() => groups.value.flatMap(g => g.tools.map(t => ({
  ...t, agent_id: g.agent_id, key: g.agent_id + ':' + t.name,
}))).filter(t => [t.name, t.description, t.agent_id].some(v => v.toLowerCase().includes(search.value.trim().toLowerCase()))))
const unavailable = computed(() => groups.value.filter(g => g.status === 'unavailable').map(g => g.agent_id))
async function refresh() {
  loading.value = true
  failed.value = false
  try { groups.value = (await getMcpCatalogApi()).items }
  catch { failed.value = true; groups.value = [] }
  finally { loading.value = false }
}
function toggle(row: ToolRow, _column: TableColumnCtx<ToolRow>, event: Event) {
  if ((event.target as HTMLElement).closest('.el-table__expand-icon')) return
  table.value?.toggleRowExpansion(row)
}
onMounted(() => { void refresh() })
</script>

<template>
  <section class="page">
    <div class="toolbar">
      <div><h1 class="page-title">MCP 目录</h1><p class="page-description">按当前账号权限发现的工具，展开行查看参数结构</p></div>
      <div class="catalog-actions">
        <el-button v-if="auth.hasPermission('iam:manage')" @click="manageVisible = true">管理 MCP 接入</el-button>
        <el-button :loading="loading" @click="refresh">刷新发现</el-button>
      </div>
    </div>
    <PlatformGovernance :open="manageVisible" @close="manageVisible = false" />
    <div class="panel catalog-panel">
      <div class="catalog-tools">
        <el-input v-model="search" clearable placeholder="搜索工具、描述或 Agent" style="max-width: 320px" />
        <span>共 {{ rows.length }} 个工具</span>
      </div>
      <el-alert v-if="failed" title="工具目录加载失败，请刷新重试" type="error" :closable="false" />
      <el-alert v-if="unavailable.length" :title="'暂时无法发现工具的 Agent：' + unavailable.join('、')" type="warning" :closable="false" />
      <PagedTable ref="table" v-loading="loading" :data="rows" :reset-key="search" row-key="key" stripe size="small"
        empty-text="当前账号暂无可发现的工具" @row-click="toggle">
        <el-table-column type="expand" width="42">
          <template #default="{ row }">
            <div class="expanded">
              <div><h4>工具描述</h4><p>{{ row.description || '暂无描述' }}</p><h4>所属 Agent</h4><p>{{ row.agent_id }}</p></div>
              <div><h4>输入参数结构</h4><pre>{{ JSON.stringify(row.input_schema, null, 2) }}</pre></div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="工具名称" min-width="180" />
        <el-table-column prop="agent_id" label="关联 Agent" min-width="150" />
        <el-table-column prop="description" label="描述" min-width="220" show-overflow-tooltip />
        <el-table-column label="状态" width="88"><template #default><el-tag type="success" size="small">已发现</el-tag></template></el-table-column>
      </PagedTable>
    </div>
  </section>
</template>

<style scoped>
.catalog-panel { padding: 16px; }
.catalog-actions { display: flex; gap: 8px; }
.catalog-tools { display: flex; align-items: center; gap: 14px; margin-bottom: 16px; color: var(--kyen-muted); font-size: 13px; }
.expanded { display: grid; grid-template-columns: minmax(160px, 1fr) minmax(220px, 2fr); gap: 20px; padding: 12px 24px; background: #f6f8fc; }
h4 { margin: 8px 0; color: var(--kyen-text); font-size: 13px; }
p { margin: 0 0 14px; color: var(--kyen-muted); overflow-wrap: anywhere; }
pre { max-height: 280px; overflow: auto; padding: 12px; border-radius: 8px; background: #eaf0f8; font-size: 12px; }
</style>
