<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { previewGeneratedWebApi } from '../api/files'

const route = useRoute()
const page = ref<{ title: string; html: string }>()
const error = ref('')

watch(() => [route.params.fileId, route.params.version], async ([fileId, version], _previous, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  page.value = undefined
  error.value = ''
  if (typeof fileId !== 'string' || !/^f-[a-f0-9]{16}$/.test(fileId)
    || typeof version !== 'string' || !/^[1-9][0-9]{0,8}$/.test(version)) {
    error.value = '网页地址无效。'
    return
  }
  try {
    const result = await previewGeneratedWebApi(fileId, Number(version))
    if (active) {
      page.value = result
      if (route.query.download === '1') downloadHtml()
    }
  } catch {
    if (active) error.value = '无法打开网页。请检查链接、文件权限或服务状态。'
  }
}, { immediate: true })

function downloadHtml() {
  if (!page.value) return
  const url = URL.createObjectURL(new Blob([page.value.html], { type: 'text/html;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'index.html'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
</script>

<template>
  <main class="preview">
    <header>
      <div>
        <RouterLink to="/studio">返回工作台</RouterLink>
        <h1>{{ page?.title ?? '网页预览' }}</h1>
      </div>
      <el-button v-if="page" @click="downloadHtml">下载 HTML</el-button>
    </header>
    <iframe v-if="page" :title="page.title" :srcdoc="page.html" sandbox="" referrerpolicy="no-referrer" />
    <el-alert v-else-if="error" :title="error" type="error" :closable="false" />
    <el-skeleton v-else animated :rows="5" />
  </main>
</template>

<style scoped>
.preview { display: flex; flex-direction: column; gap: 16px; padding: 20px; }
header { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
header a { color: #17665a; font-size: 14px; }
h1 { margin: 6px 0 0; font-size: 23px; }
iframe { border: 1px solid #e1e7ef; border-radius: 12px; width: 100%; min-height: 72vh; background: #fff; }
</style>
