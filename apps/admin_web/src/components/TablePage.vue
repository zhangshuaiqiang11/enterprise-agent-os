<script setup lang="ts" generic="Row">
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  data: readonly Row[]
  newestBy?: keyof Row
  resetKey?: string
}>()
defineSlots<{ default(props: { rows: Row[] }): unknown }>()

const pageSize = 10
const page = ref(1)
const ordered = computed(() => {
  const key = props.newestBy
  if (key === undefined) return props.data
  return props.data.map(row => {
    const value = row[key]
    const time = typeof value === 'string' ? Date.parse(value) : Number.NaN
    return { row, time: Number.isFinite(time) ? time : -Infinity }
  }).sort((a, b) => a.time === b.time ? 0 : b.time - a.time).map(entry => entry.row)
})
watch(() => props.resetKey, () => { page.value = 1 })
watch(() => props.data.length, length => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(length / pageSize)))
})
const rows = computed(() => ordered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
</script>

<template>
  <slot :rows="rows" />
  <el-pagination v-if="data.length > pageSize" v-model:current-page="page"
    aria-label="表格分页" class="table-pagination" :page-size="pageSize" :total="data.length"
    layout="total, prev, pager, next" />
</template>

<style scoped>
.table-pagination { justify-content: flex-end; margin-top: 12px; flex-wrap: wrap; }
</style>
