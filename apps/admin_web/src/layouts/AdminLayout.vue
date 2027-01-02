<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import { useRoute, useRouter } from 'vue-router'

import { SwitchButton, Fold, Expand, OfficeBuilding } from '@element-plus/icons-vue'
import { useAuthStore } from '../stores/auth'
import { getNavigation, type MenuNode } from '../api/catalog'
import { defaultNavigation, visibleNavigation } from '../utils/navigationTree'
import BrandMark from '../components/navigation/BrandMark.vue'
import AccountAvatar from '../components/navigation/AccountAvatar.vue'
import NavigationItem from '../components/navigation/NavigationItem.vue'

import {
  accountName,
  permissionNames,
  roleNames,
  tenantName,
} from '../utils/identity'

const auth = useAuthStore()

const router = useRouter()

const route = useRoute()

const collapsed = ref(false)
const menuSettings = ref<MenuNode[]>(defaultNavigation())
const entries = computed(() => visibleNavigation(menuSettings.value, auth.canManageIam, auth.canReview, auth.canSandbox))
const selectedId = ref('')
watch([() => route.path, menuSettings], () => {
  if (!menuSettings.value.some(node => node.id === selectedId.value && node.path === route.path)) {
    selectedId.value = menuSettings.value.find(node => node.path === route.path)?.id || ''
  }
}, { immediate: true })
function selectNavigation(index: string) {
  if (!index.startsWith('nav-')) return
  const node = menuSettings.value.find(item => item.id === index.slice(4))
  if (!node?.path) return
  selectedId.value = node.id
  void router.push(node.path)
}
const openGroups = computed(() => {
  const byId = new Map(menuSettings.value.map(item => [item.id, item]))
  let item = menuSettings.value.find(node => node.id === selectedId.value)
  const groups: string[] = []
  while (item?.parent_id && groups.length < 3) {
    groups.push('group-' + item.parent_id)
    item = byId.get(item.parent_id)
  }
  return groups
})
async function refreshNavigation() {
  try { menuSettings.value = (await getNavigation()).items } catch { /* Use the default navigation. */ }
}

let narrowNav: MediaQueryList | undefined

function syncNav() {
  if (narrowNav?.matches) {
    collapsed.value = true
  }
}

onMounted(() => {
  narrowNav = window.matchMedia('(max-width: 800px)')
  syncNav()
  narrowNav.addEventListener('change', syncNav)
  window.addEventListener('navigation-changed', refreshNavigation)
  void refreshNavigation()
})

onUnmounted(() => {
  narrowNav?.removeEventListener('change', syncNav)
  window.removeEventListener('navigation-changed', refreshNavigation)
})

function logout() {
  auth.logout()
  void router.replace('/login')
}

const displayName = computed(() => accountName(auth.user))

const tenantLabel = computed(() => tenantName(auth.user))

const rolesLabel = computed(() => roleNames(auth.user))

const permissionsLabel = computed(() => permissionNames(auth.user))

</script>

<template>
  <div class="admin-layout">
    <aside
      class="sidebar"
      :class="{ collapsed }"
    >
      <div class="logo">
        <BrandMark :compact="collapsed" />
      </div>

      <div
        v-if="!collapsed"
        class="menu-caption"
      >
        工作空间
      </div>

      <el-menu :collapse="collapsed" :default-active="selectedId ? 'nav-' + selectedId : ''"
        :default-openeds="openGroups" style="border-right: none" @select="selectNavigation">
        <NavigationItem v-for="entry in entries" :key="entry.id" :node="entry" />
      </el-menu>
    </aside>

    <main class="workspace">
      <header class="topbar">
        <div class="topbar-left">
          <button
            class="fold-btn"
            type="button"
            :title="collapsed ? '展开菜单' : '折叠菜单'"
            @click="collapsed = !collapsed"
          >
            <el-icon>
              <Expand v-if="collapsed" />
              <Fold v-else />
            </el-icon>
          </button>

          <span class="workspace-label">当前工作区</span>
          <span class="tenant-label"><el-icon><OfficeBuilding /></el-icon>{{ tenantLabel }}</span>
        </div>

        <div class="user-area">
          <el-popover
            placement="bottom-end"
            trigger="click"
            :width="280"
          >
            <template #reference>
              <button
                class="avatar-btn"
                type="button"
                :title="displayName"
                aria-label="查看账号信息"
              >
                <AccountAvatar :name="displayName" :identity="auth.user?.user_id" />
                <span class="account-name">{{ displayName }}</span>
                <span class="account-chevron" aria-hidden="true">⌄</span>
              </button>
            </template>

            <div class="account-card">
              <p class="account-card-title">当前登录账号</p>
              <dl>
                <div>
                  <dt>账号名称</dt>
                  <dd>{{ displayName }}</dd>
                </div>
                <div>
                  <dt>登录名</dt>
                  <dd>{{ auth.user?.username }}</dd>
                </div>
                <div>
                  <dt>所属租户</dt>
                  <dd>{{ tenantLabel }}</dd>
                </div>
                <div>
                  <dt>角色</dt>
                  <dd>{{ rolesLabel.join('、') || '未分配角色' }}</dd>
                </div>
                <div>
                  <dt>权限</dt>
                  <dd>{{ permissionsLabel.join('、') || '暂无权限' }}</dd>
                </div>
              </dl>
            </div>
          </el-popover>

          <el-button
            :icon="SwitchButton"
            text
            @click="logout"
          >
            退出
          </el-button>
        </div>
      </header>

      <router-view />
    </main>
  </div>
</template>

<style scoped>
.admin-layout {
  display: flex;
  height: 100vh;
  overflow: hidden;
}

.sidebar {
  width: 238px;
  height: 100%;
  background: #fff;
  border-right: 1px solid var(--border);
  flex-shrink: 0;
  overflow-y: auto;
  transition: width 0.2s ease;
}

.sidebar.collapsed {
  width: 72px;
}

.sidebar :deep(.el-menu) {
  width: 100%;
}

.sidebar.collapsed :deep(.el-menu--collapse) {
  width: 72px;
}

.logo {
  padding: 24px 16px;
  display: flex;
  gap: 10px;
  align-items: center;
  font-weight: 700;
  font-size: 19px;
  color:var(--kyen-ink);
  border-bottom:1px solid var(--kyen-divider);
}

.workspace-label{font-size:13px;color:#66758c}
.tenant-label{display:flex;align-items:center;gap:8px;border-left:1px solid #dce3ee;padding-left:14px;font-weight:600;font-size:14px;color:#253653}


.topbar-left, .user-area {
  min-width: 0;
}

.topbar-left :deep(.el-tag__content),
.account-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar-left :deep(.el-tag) {
  min-width: 0;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.fold-btn {
  border: 0;
  background: transparent;
  color: var(--kyen-muted);
  width: 28px;
  height: 28px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex: none;
}

.fold-btn:hover {
  background: var(--kyen-tint);
  color: var(--kyen-ink);
}

.sidebar.collapsed .logo {
  padding: 20px 8px;
  justify-content: center;
}


.sidebar :deep(.el-menu--inline .el-menu-item) { padding-left: 48px !important; }
.sidebar :deep(.el-menu-item.is-active)::before { content:""; width:5px; height:5px; border-radius:50%; background:var(--kyen-brand); margin-right:8px; flex:none; }
.menu-caption {
  font-size: 12px;
  color: var(--kyen-subtle);
  padding: 16px 22px;
}

.workspace {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: auto;
}

.topbar {
  min-height: 58px;
  flex-shrink: 0;
  padding: 0 28px;
  background: var(--kyen-surface);
  border-bottom: 1px solid var(--kyen-border);
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.user-area {
  display: flex;
  align-items: center;
  gap: 12px;
}

.avatar-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 180px;
  padding: 4px 8px 4px 4px;
  border: 0;
  border-radius: 999px;
  background: var(--kyen-surface);
  color: var(--kyen-ink);
  cursor: pointer;
}

.account-chevron{color:var(--kyen-muted);font-size:16px}
.avatar-btn:focus-visible{outline:2px solid var(--kyen-brand);outline-offset:3px}
.avatar-btn:hover {
  background: var(--kyen-tint);
}


.account-name {
  font-size: 14px;
}

.account-card-title {
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 700;
  color: var(--kyen-ink);
}

.account-card dl {
  margin: 0;
  display: grid;
  gap: 8px;
}

.account-card dl > div {
  display: grid;
  grid-template-columns: 64px 1fr;
  gap: 8px;
  align-items: start;
}

.account-card dt {
  color: var(--kyen-muted);
  font-size: 12px;
}

.account-card dd {
  margin: 0;
  color: var(--kyen-ink);
  font-size: 13px;
  line-height: 1.5;
}

@media (max-width: 800px) {
  .topbar {
    padding: 0 12px;
  }

  .user-area {
    flex: 0 0 auto;
    gap: 6px;
  }

  .account-name { display: none; }

  .topbar-left {
    flex: 1;
    gap: 6px;
  }
}
</style>