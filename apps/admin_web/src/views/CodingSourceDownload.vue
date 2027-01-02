<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { downloadCodingSourceApi } from '../api/files'

const route = useRoute()
const loading = ref(false)
const error = ref('')
const version = computed(() => String(route.params.version ?? ''))

async function download() {
  const fileId = String(route.params.fileId ?? '')
  const revision = version.value
  error.value = ''
  if (!/^f-[a-f0-9]{16}$/.test(fileId) || !/^[1-9][0-9]{0,8}$/.test(revision)) {
    error.value = '源码包地址无效。'
    return
  }
  loading.value = true
  try {
    const blob = await downloadCodingSourceApi(fileId, Number(revision))
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `coding-project-v${revision}.zip`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch {
    error.value = '无法下载源码包。请检查文件权限、版本或服务状态。'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (route.query.download === '1') void download()
})
</script>

<template>
  <main class="coding-source">
    <RouterLink to="/studio">返回工作台</RouterLink>
    <h1>项目源码</h1>
    <p>版本 {{ version }} · ZIP 内含源文件与使用说明</p>
    <el-button type="primary" :loading="loading" @click="download">下载完整源码</el-button>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
  </main>
</template>

<style scoped>
.coding-source { padding: 28px; max-width: 720px; }
a { color: #17665a; font-size: 14px; }
h1 { margin: 12px 0 4px; }
p { color: #536578; margin: 0 0 18px; }
.el-alert { margin-top: 16px; }
</style>
