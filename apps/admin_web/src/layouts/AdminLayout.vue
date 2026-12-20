<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'

import {
  Grid,
  Checked,
  SwitchButton,
} from '@element-plus/icons-vue'

import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const router = useRouter()

const route = useRoute()

function logout() {
  auth.logout()
  void router.replace('/login')
}
</script>

<template>
  <div class="admin-layout">
    <aside class="sidebar">
      <div class="logo">
        <span class="logo-icon">A</span>
        Enterprise Agent OS
      </div>

      <div class="menu-caption">
        工作空间
      </div>

      <el-menu
        router
        :default-active="route.path"
        style="border-right: none"
      >
        <el-menu-item index="/agents">
          <el-icon><Grid /></el-icon>
          Agent 中心
        </el-menu-item>

        <el-menu-item
          v-if="auth.canReview"
          index="/reviews"
        >
          <el-icon><Checked /></el-icon>
          审批中心
        </el-menu-item>
      </el-menu>
    </aside>

    <main class="workspace">
      <header class="topbar">
        <div>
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
  min-height: 100vh;
}

.sidebar {
  width: 238px;
  background: white;
  border-right: 1px solid var(--border);
  flex-shrink: 0;
}

.logo {
  padding: 24px 16px;
  display: flex;
  gap: 10px;
  align-items: center;
  font-weight: 700;
  font-size: 15px;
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
}

.topbar {
  height: 68px;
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
  .admin-layout {
    display: block;
  }

  .sidebar {
    width: 100%;
  }

  .menu-caption {
    display: none;
  }

  .topbar {
    padding: 0 12px;
  }

  .user-area {
    gap: 6px;
  }
}
</style>