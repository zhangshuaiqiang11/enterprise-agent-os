<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import { useRoute, useRouter } from 'vue-router'

import { SwitchButton, Fold, Expand } from '@element-plus/icons-vue'
import { useAuthStore } from '../stores/auth'
import { getNavigation, type MenuNode } from '../api/catalog'
import { defaultNavigation, visibleNavigation } from '../utils/navigationTree'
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
const entries = computed(() => visibleNavigation(menuSettings.value, auth.canManageIam, auth.canReview))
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

const avatarText = computed(() => displayName.value.slice(0, 1) || '账')
</script>

<template>
  <div class="admin-layout">
    <aside
      class="sidebar"
      :class="{ collapsed }"
    >
      <div class="logo">
        <span class="logo-icon">A</span>
        <span
          v-if="!collapsed"
          class="logo-text"
        >
          Kyen OS
        </span>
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

          <el-tag type="info">
            {{ tenantLabel }}
          </el-tag>
        </div>

        <div class="user-area">
          <el-popover
            placement="bottom-end"
            trigger="hover"
            :width="280"
            :show-after="80"
            :hide-after="120"
          >
            <template #reference>
              <button
                class="avatar-btn"
                type="button"
                :title="displayName"
              >
                <span class="avatar">{{ avatarText }}</span>
                <span class="account-name">{{ displayName }}</span>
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
  background: white;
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
  font-size: 15px;
}

.logo-text {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
}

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
  color: #64748b;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex: none;
}

.fold-btn:hover {
  background: #f1f5f9;
  color: #111827;
}

.sidebar.collapsed .logo {
  padding: 20px 8px;
  justify-content: center;
}

.logo-icon {
  display: grid;
  place-items: center;
  background: #315de9;
  color: white;
  border-radius: 9px;
  width: 34px;
  height: 34px;
}

.menu-caption {
  font-size: 12px;
  color: #94a3b8;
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
  min-height: 68px;
  flex-shrink: 0;
  padding: 0 28px;
  background: white;
  border-bottom: 1px solid var(--border);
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
  background: transparent;
  color: #111827;
  cursor: pointer;
}

.avatar-btn:hover {
  background: #f1f5f9;
}

.avatar {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: #315de9;
  color: white;
  font-size: 13px;
  font-weight: 700;
  flex: none;
}

.account-name {
  font-size: 14px;
}

.account-card-title {
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 700;
  color: #111827;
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
  color: #64748b;
  font-size: 12px;
}

.account-card dd {
  margin: 0;
  color: #111827;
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