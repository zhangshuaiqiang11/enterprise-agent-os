<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { getNavigation, saveNavigation, type MenuNode, type MenuRoute } from '../api/catalog'
import { navigationTree, type NavigationBranch } from '../utils/navigationTree'

const items = ref<MenuNode[]>([])
const routes = ref<MenuRoute[]>([])
const original = ref('')
const loading = ref(false)
const saving = ref(false)
const failed = ref(false)
const dialog = ref(false)
const form = ref<MenuNode>({ id: '', parent_id: null, label: '', path: null, enabled: true })
const parentChoice = ref('__root__')
const editing = ref(false)
const collapsed = ref(new Set<string>())
const tree = computed(() => navigationTree(items.value))
const flat = computed(() => {
  const all: (Omit<NavigationBranch, 'children'> & { hasChildren: boolean })[] = []
  function visit(nodes: NavigationBranch[]) {
    for (const { children, ...node } of nodes) {
      all.push({ ...node, hasChildren: children.length > 0 })
      visit(children)
    }
  }
  visit(tree.value)
  return all
})
const visible = computed(() => {
  let hiddenBelow = 0
  return flat.value.filter(node => {
    if (hiddenBelow && node.depth > hiddenBelow) return false
    hiddenBelow = collapsed.value.has(node.id) ? node.depth : 0
    return true
  })
})
function toggleBranch(id: string) {
  const next = new Set(collapsed.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsed.value = next
}
const dirty = computed(() => JSON.stringify(items.value) !== original.value)
const parentOptions = computed(() => {
  const excluded = new Set([form.value.id])
  let changed = true
  while (changed) {
    changed = false
    for (const n of items.value) if (n.parent_id && excluded.has(n.parent_id) && !excluded.has(n.id)) {
      excluded.add(n.id); changed = true
    }
  }
  return flat.value.filter(n => n.depth < 3 && !excluded.has(n.id))
})
async function load() {
  loading.value = true
  failed.value = false
  try {
    const data = await getNavigation()
    items.value = data.items
    routes.value = data.routes
    original.value = JSON.stringify(items.value)
  } catch { failed.value = true }
  finally { loading.value = false }
}
function add(parent: string | null = null) {
  if (parent && collapsed.value.has(parent)) toggleBranch(parent)
  editing.value = false
  form.value = { id: 'custom-' + crypto.randomUUID().replaceAll('-', ''), parent_id: parent, label: '', path: null, enabled: true }
  parentChoice.value = parent || '__root__'
  dialog.value = true
}
function edit(node: MenuNode) {
  editing.value = true
  form.value = { id: node.id, parent_id: node.parent_id, label: node.label, path: node.path, enabled: node.enabled }
  parentChoice.value = node.parent_id || '__root__'
  dialog.value = true
}
function apply() {
  if (!form.value.label.trim()) { ElMessage.warning('请填写菜单名称'); return }
  const node = { ...form.value, label: form.value.label.trim(),
    parent_id: parentChoice.value === '__root__' ? null : parentChoice.value, path: form.value.path || null }
  if (editing.value) {
    const index = items.value.findIndex(n => n.id === node.id)
    if (index >= 0) items.value.splice(index, 1, node)
  } else items.value.push(node)
  dialog.value = false
}
function siblings(node: MenuNode) { return items.value.filter(n => n.parent_id === node.parent_id) }
function canMove(node: MenuNode, direction: number) {
  const group = siblings(node)
  const index = group.findIndex(n => n.id === node.id)
  return index + direction >= 0 && index + direction < group.length
}
function move(node: MenuNode, direction: number) {
  const group = siblings(node)
  const adjacent = group[group.findIndex(n => n.id === node.id) + direction]
  if (!adjacent) return
  const a = items.value.findIndex(n => n.id === node.id)
  const b = items.value.findIndex(n => n.id === adjacent.id)
  const next = [...items.value]
  ;[next[a], next[b]] = [next[b]!, next[a]!]
  items.value = next
}
async function save() {
  saving.value = true
  try {
    const data = await saveNavigation(items.value)
    items.value = data.items
    routes.value = data.routes
    original.value = JSON.stringify(items.value)
    window.dispatchEvent(new Event('navigation-changed'))
    ElMessage.success('菜单设置已保存')
  } finally { saving.value = false }
}
onMounted(() => { void load() })
</script>
<template>
  <section class="page">
    <div class="toolbar">
      <div><h1 class="page-title">菜单管理</h1><p class="page-description">按层级组织菜单，最多三级。页面权限仍由服务端校验。</p></div>
      <div class="actions">
        <el-button :disabled="!dirty" @click="load">撤销修改</el-button>
        <el-button @click="add()">添加一级菜单</el-button>
        <el-button type="primary" :disabled="!dirty" :loading="saving" @click="save">保存设置</el-button>
      </div>
    </div>
    <div class="panel catalog-panel">
      <el-alert v-if="failed" title="菜单配置加载失败" type="error" :closable="false" />
      <PagedTable v-loading="loading" :data="visible" row-key="id" stripe size="small">
        <el-table-column label="菜单名称" min-width="210">
          <template #default="{ row }">
            <span :style="{ paddingInlineStart: (row.depth - 1) * 18 + 'px' }">
              <button v-if="row.hasChildren" class="branch-toggle" :aria-expanded="!collapsed.has(row.id)"
                :aria-label="(collapsed.has(row.id) ? '展开' : '收起') + row.label" @click="toggleBranch(row.id)">
                {{ collapsed.has(row.id) ? '▸' : '▾' }}
              </button>
              {{ row.label }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="层级" width="75"><template #default="{ row }">第 {{ row.depth }} 级</template></el-table-column>
        <el-table-column label="关联页面" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.path || '目录' }}</template>
        </el-table-column>
        <el-table-column label="显示" width="85"><template #default="{ row }">
          <el-switch v-model="row.enabled" :disabled="row.id === 'menus'" @change="(value: string | number | boolean) => { const item = items.find(n => n.id === row.id); if (item) item.enabled = Boolean(value) }" />
        </template></el-table-column>
        <el-table-column label="操作" min-width="260"><template #default="{ row }">
          <el-button link type="primary" @click="edit(row)">编辑</el-button>
          <el-button v-if="row.depth < 3" link type="primary" @click="add(row.id)">添加子菜单</el-button>
          <el-button link :disabled="!canMove(row, -1)" @click="move(row, -1)">上移</el-button>
          <el-button link :disabled="!canMove(row, 1)" @click="move(row, 1)">下移</el-button>
        </template></el-table-column>
      </PagedTable>
    </div>
    <el-dialog v-model="dialog" :title="editing ? '编辑菜单' : '添加菜单'" width="min(480px, 94vw)">
      <el-form label-position="top">
        <el-form-item label="菜单名称" required><el-input v-model="form.label" maxlength="40" /></el-form-item>
        <el-form-item label="父菜单">
          <el-select v-model="parentChoice" :disabled="form.id === 'menus'" style="width: 100%">
            <el-option label="一级菜单（无父级）" value="__root__" />
            <el-option v-for="n in parentOptions" :key="n.id" :label="'　'.repeat(n.depth - 1) + n.label" :value="n.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="关联页面">
          <el-select v-model="form.path" clearable placeholder="留空作为目录" :disabled="form.id === 'menus'" style="width: 100%">
            <el-option v-for="r in routes" :key="r.path" :label="r.label + ' · ' + r.path" :value="r.path" />
          </el-select>
        </el-form-item>
        <el-form-item label="显示"><el-switch v-model="form.enabled" :disabled="form.id === 'menus'" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="dialog = false">取消</el-button><el-button type="primary" @click="apply">确定</el-button></template>
    </el-dialog>
  </section>
</template>
<style scoped>
.catalog-panel { padding: 16px; }
.branch-toggle { border: 0; background: transparent; cursor: pointer; color: inherit; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
</style>
