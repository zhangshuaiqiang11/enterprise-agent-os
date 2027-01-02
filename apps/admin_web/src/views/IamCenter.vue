<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  assignUserRoleApi,
  grantRolePermissionApi,
  listIamAuditsApi,
  listIamRolesApi,
  listIamUsersApi,
  revokeRolePermissionApi,
  revokeUserRoleApi,
  setKnowledgeClearanceApi,
  type IamAuditItem,
  type IamPermissionItem,
  type IamRoleItem,
  type IamUserItem,
} from '../api/iam'
import { useAuthStore } from '../stores/auth'
import { permissionName, roleName, tenantName } from '../utils/identity'

const auth = useAuthStore()

type Section = 'users' | 'roles' | 'permissions' | 'audits'
const props = defineProps<{ section: Section }>()
const activeTab = ref<Section>(props.section)
watch(() => props.section, value => { activeTab.value = value })
const headings: Record<Section, string> = { users: '用户管理', roles: '角色管理', permissions: '权限管理', audits: '审计日志' }
const heading = computed(() => headings[props.section])
const loading = ref(false)
const busyKey = ref('')

const users = ref<IamUserItem[]>([])
const roles = ref<IamRoleItem[]>([])
const permissions = ref<IamPermissionItem[]>([])
const audits = ref<IamAuditItem[]>([])

const roleDraft = ref<Record<string, string>>({})
const clearanceNames = ['公开', '内部', '机密', '绝密']

async function changeClearance(user: IamUserItem, value: number) {
  if (value === user.knowledge_clearance) return
  try {
    await ElMessageBox.confirm(`将 ${user.username} 的知识密级调整为「${clearanceNames[value]}」？`,
      '调整知识密级', { type: 'warning' })
    busyKey.value = 'clearance:' + user.user_id
    await setKnowledgeClearanceApi(user.user_id, value)
    ElMessage.success('知识密级已更新')
    await refreshAll()
  } catch { /* 取消或请求错误由拦截器显示 */ }
  finally { busyKey.value = '' }
}

async function refreshAll() {
  loading.value = true
  try {
    const [uRes, rRes, aRes] = await Promise.all([
      listIamUsersApi(),
      listIamRolesApi(),
      listIamAuditsApi(50),
    ])
    users.value = uRes.items
    roles.value = rRes.roles
    permissions.value = rRes.permissions
    audits.value = aRes.items
  } finally {
    loading.value = false
  }
}

async function addRole(user: IamUserItem) {
  const code = roleDraft.value[user.user_id]
  if (!code) {
    ElMessage.warning('请先选择要赋予的角色。')
    return
  }
  busyKey.value = `add:${user.user_id}`
  try {
    await assignUserRoleApi(user.user_id, code)
    roleDraft.value[user.user_id] = ''
    ElMessage.success(`已为 ${user.username} 绑定角色 ${code}`)
    await Promise.all([refreshAll(), auth.refreshUser()])
  } finally {
    busyKey.value = ''
  }
}

async function removeRole(user: IamUserItem, roleCode: string) {
  busyKey.value = `del:${user.user_id}:${roleCode}`
  try {
    await revokeUserRoleApi(user.user_id, roleCode)
    ElMessage.success(`已移除 ${user.username} 的角色 ${roleCode}`)
    await Promise.all([refreshAll(), auth.refreshUser()])
  } finally {
    busyKey.value = ''
  }
}

async function toggleRolePermission(role: IamRoleItem, permCode: string, checked: boolean) {
  busyKey.value = `perm:${role.code}:${permCode}`
  try {
    if (checked) {
      await grantRolePermissionApi(role.code, permCode)
      ElMessage.success(`已为角色 ${role.code} 授予 ${permCode}`)
    } else {
      await revokeRolePermissionApi(role.code, permCode)
      ElMessage.success(`已从角色 ${role.code} 撤销 ${permCode}`)
    }
    await Promise.all([refreshAll(), auth.refreshUser()])
  } finally {
    busyKey.value = ''
  }
}

onMounted(() => {
  void refreshAll()
})
</script>

<template>
  <section class="iam-page">
    <header class="page-head">
      <div>
        <h2>{{ heading }}</h2>
        <p>当前租户 {{ tenantName(auth.user) }} · 变更自动写入审计日志</p>
      </div>
      <el-button :loading="loading" @click="refreshAll">刷新</el-button>
    </header>

    <el-tabs v-model="activeTab" class="section-tabs">
      <el-tab-pane v-if="section === 'users'" label="用户与角色" name="users">
        <PagedTable v-loading="loading" :data="users" newest-by="created_at" border stripe>
          <el-table-column prop="user_id" label="用户 ID" width="120" />
          <el-table-column prop="username" label="用户名" width="130" />
          <el-table-column label="知识密级" width="130">
            <template #default="{ row }">
              <el-select :model-value="row.knowledge_clearance ?? 1" size="small"
                :disabled="!!busyKey || row.user_id === auth.user?.user_id"
                @change="changeClearance(row, $event)">
                <el-option v-for="(label, index) in clearanceNames" :key="index" :label="label" :value="index" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="已绑定角色" min-width="230">
            <template #default="{ row }">
              <el-tag
                v-for="r in row.roles"
                :key="r"
                closable
                :disable-transitions="true"
                style="margin: 2px 6px 2px 0"
                @close="removeRole(row, r)"
              >
                {{ roleName(r, auth.user) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="当前生效权限" min-width="260">
            <template #default="{ row }">
              <el-tag
                v-for="p in row.permissions"
                :key="p"
                type="info"
                size="small"
                style="margin: 2px 4px 2px 0"
              >
                {{ permissionName(p, auth.user) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="授予角色" width="230" fixed="right">
            <template #default="{ row }">
              <div class="assign-box">
                <el-select
                  v-model="roleDraft[row.user_id]"
                  placeholder="选择角色"
                  size="small"
                  style="width: 130px"
                >
                  <el-option
                    v-for="r in roles.filter((item) => !row.roles.includes(item.code))"
                    :key="r.code"
                    :label="r.name"
                    :value="r.code"
                  />
                </el-select>
                <el-button
                  size="small"
                  type="primary"
                  :loading="busyKey === `add:${row.user_id}`"
                  @click="addRole(row)"
                >
                  授予
                </el-button>
              </div>
            </template>
          </el-table-column>
        </PagedTable>
      </el-tab-pane>

      <el-tab-pane v-if="section === 'roles'" label="角色权限矩阵" name="roles">
        <p class="section-note">角色名称使用平台默认目录，权限调整仅对当前租户生效。</p>
        <PagedTable v-loading="loading" :data="roles" border stripe>
          <el-table-column prop="code" label="角色编码" width="150" />
          <el-table-column prop="name" label="角色名称" width="150" />
          <el-table-column label="权限勾选（实时生效）" min-width="460">
            <template #default="{ row }">
              <div class="perm-grid">
                <el-checkbox
                  v-for="perm in permissions"
                  :key="perm.code"
                  :model-value="row.permissions.includes(perm.code)"
                  :disabled="busyKey === `perm:${row.code}:${perm.code}` || (row.code === 'iam_admin' && perm.code === 'iam:manage')"
                  @change="(val: string | number | boolean) => toggleRolePermission(row, perm.code, Boolean(val))"
                >
                  {{ perm.name }}
                </el-checkbox>
              </div>
            </template>
          </el-table-column>
        </PagedTable>
      </el-tab-pane>

      <el-tab-pane v-if="section === 'permissions'" label="权限目录" name="permissions">
        <p class="section-note">权限编码由平台注册。进入角色管理可调整当前租户的角色授权。</p>
        <PagedTable v-loading="loading" :data="permissions" border stripe size="small">
          <el-table-column prop="code" label="权限编码" min-width="200" />
          <el-table-column prop="name" label="权限名称" min-width="200" />
          <el-table-column label="关联角色" min-width="240">
            <template #default="{ row }">{{ roles.filter(r => r.permissions.includes(row.code)).map(r => r.name).join('、') || '暂无' }}</template>
          </el-table-column>
        </PagedTable>
      </el-tab-pane>
      <el-tab-pane v-if="section === 'audits'" label="变更审计日志" name="audits">
        <PagedTable v-loading="loading" :data="audits" newest-by="created_at" border stripe size="small">
          <el-table-column prop="created_at" label="时间" width="190" />
          <el-table-column prop="actor_user_id" label="操作人" width="110" />
          <el-table-column prop="action" label="动作" width="180" />
          <el-table-column label="目标" width="160">
            <template #default="{ row }">{{ row.target_type }}:{{ row.target_id }}</template>
          </el-table-column>
          <el-table-column label="详情" min-width="220">
            <template #default="{ row }">{{ JSON.stringify(row.detail) }}</template>
          </el-table-column>
          <el-table-column prop="request_id" label="Request ID" width="180" show-overflow-tooltip />
        </PagedTable>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.section-tabs :deep(.el-tabs__header) { display: none; }
.section-note { color: var(--kyen-muted); font-size: 13px; margin: 0 0 12px; }

.iam-page {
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
}

.page-head h2 {
  margin: 0 0 4px;
  font-size: 20px;
}

.page-head p {
  margin: 0;
  color: var(--kyen-muted);
  font-size: 13px;
}

.assign-box {
  display: flex;
  gap: 6px;
  align-items: center;
}

.perm-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 6px 12px;
}
</style>
