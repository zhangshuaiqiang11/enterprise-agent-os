<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'

import { useRoute, useRouter } from 'vue-router'

import {
  Grid,
  Checked,
  FolderOpened,
  Collection,
  Key,
  SwitchButton,
  Fold,
  Expand,
} from '@element-plus/icons-vue'

import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const router = useRouter()

const route = useRoute()

const collapsed = ref(false)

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
})

onUnmounted(() => {
  narrowNav?.removeEventListener('change', syncNav)
})

function logout() {
  auth.logout()
  void router.replace('/login')
}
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

      <el-menu
        router
        :collapse="collapsed"
        :default-active="route.path"
        style="border-right: none"
      >
        <el-menu-item index="/agents">
          <el-icon><Grid /></el-icon>
          <template #title>Agent 中心</template>
        </el-menu-item>

        <el-menu-item
          v-if="auth.canReview"
          index="/reviews"
        >
          <el-icon><Checked /></el-icon>
          <template #title>审批中心</template>
        </el-menu-item>
        <el-menu-item index="/files">
          <el-icon><FolderOpened /></el-icon>
          <template #title>文件与附件</template>
        </el-menu-item>
        <el-menu-item index="/knowledge">
          <el-icon><Collection /></el-icon>
          <template #title>数据与知识库</template>
        </el-menu-item>
        <el-menu-item
          v-if="auth.canManageIam"
          index="/iam"
        >
          <el-icon><Key /></el-icon>
          <template #title>权限管理</template>
        </el-menu-item>
        <el-menu-item index="/studio">
          <el-icon><Grid /></el-icon>
          <template #title>运行观测中心</template>
        </el-menu-item>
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
            {{ auth.user?.tenant_id }}
          </el-tag>
        </div>

        <div class="user-area">
          <span>
            {{ auth.user?.username }}
          </span>

          <el-tag
            v-for="role in auth.user?.roles"
            :key="role"
            size="small"
          >
            {{ role }}
          </el-tag>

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
.user-area > span:first-child {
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

@media (max-width: 800px) {
  .topbar {
    padding: 0 12px;
  }

  .user-area {
    flex: 0 0 auto;
    gap: 6px;
  }

  .user-area > span { display: none; }

  .topbar-left {
    flex: 1;
    gap: 6px;
  }
}
</style>