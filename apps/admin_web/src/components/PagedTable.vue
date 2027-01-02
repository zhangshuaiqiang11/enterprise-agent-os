<script setup lang="ts">
import { ref } from 'vue'
import type { TableInstance } from 'element-plus'
import TablePage from './TablePage.vue'

defineOptions({ inheritAttrs: false })
defineProps<{ data: any[]; newestBy?: string; resetKey?: string }>()
const table = ref<TableInstance>()
defineExpose({ toggleRowExpansion: (row: unknown) => table.value?.toggleRowExpansion(row as Record<string, unknown>) })
</script>

<template>
  <div class="paged-table">
    <TablePage v-slot="{ rows }" :data="data" :newest-by="newestBy" :reset-key="resetKey">
      <el-table ref="table" :data="rows" v-bind="$attrs">
        <slot />
        <template v-if="$slots.empty" #empty><slot name="empty" /></template>
      </el-table>
    </TablePage>
  </div>
</template>
