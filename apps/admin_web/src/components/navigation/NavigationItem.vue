<script setup lang="ts">
import { Grid, Checked, FolderOpened, Collection, Menu, Key, User, Lock, Setting, Document, Coin, Box } from '@element-plus/icons-vue'
import type { NavigationBranch } from '../../utils/navigationTree'
defineProps<{ node: NavigationBranch }>()
const icons = { studio: Grid, reviews: Checked, files: FolderOpened, knowledge: Collection,
  catalog: Menu, costs: Coin, sandboxes: Box, users: User, roles: Key, permissions: Lock, menus: Setting, audits: Document }
function icon(id: string) { return icons[id as keyof typeof icons] || Menu }
</script>
<template>
  <el-sub-menu v-if="node.children.length" :index="'group-' + node.id">
    <template #title>
      <el-icon v-if="node.depth === 1"><component :is="icon(node.id)" /></el-icon>
      <router-link v-if="node.path" :to="node.path" class="parent-link" @click.stop>{{ node.label }}</router-link>
      <span v-else>{{ node.label }}</span>
    </template>
    <NavigationItem v-for="child in node.children" :key="child.id" :node="child" />
  </el-sub-menu>
  <el-menu-item v-else :index="'nav-' + node.id" :disabled="!node.path">
    <el-icon v-if="node.depth === 1"><component :is="icon(node.id)" /></el-icon>
    <template #title>{{ node.label }}</template>
  </el-menu-item>
</template>
<style scoped>
.parent-link { color: inherit; text-decoration: none; }
</style>
