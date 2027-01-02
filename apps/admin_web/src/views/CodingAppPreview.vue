<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  createCodingAppPreviewSession,
  getCodingAppRun,
  restartCodingApp,
  stopCodingApp,
  type CodingAppRun,
} from '../api/codingApps'

const route = useRoute()
const router = useRouter()
const run = ref<CodingAppRun>()
const previewUrl = ref('')
const busy = ref(false)
const error = ref('')
let renewalTimer: ReturnType<typeof setInterval> | undefined

watch(() => route.params.runId, async (value, _oldValue, onCleanup) => {
  let active = true
  if (renewalTimer) clearInterval(renewalTimer)
  onCleanup(() => {
    active = false
    if (renewalTimer) clearInterval(renewalTimer)
  })
  run.value = undefined
  previewUrl.value = ''
  error.value = ''
  if (typeof value !== 'string' || !/^[a-f0-9]{32}$/.test(value)) {
    error.value = '项目预览地址无效。'
    return
  }
  busy.value = true
  try {
    const current = await getCodingAppRun(value)
    if (!active) return
    run.value = current
    if (current.status !== 'running') {
      error.value = current.failure_code
        ? '项目状态为' + current.status + '，错误代码 ' + current.failure_code + '。'
        : '项目预览已停止或到期。'
      return
    }
    const session = await createCodingAppPreviewSession(value)
    if (!active) return
    previewUrl.value = session.preview_url
    renewalTimer = setInterval(async () => {
      try {
        const renewed = await createCodingAppPreviewSession(value)
        if (active) previewUrl.value = renewed.preview_url
      } catch {
        if (active) {
          previewUrl.value = ''
          error.value = '预览授权已过期，请重新启动项目。'
        }
      }
    }, session.renew_after_seconds * 1000)
  } catch {
    if (active) {
      try {
        const latest = await getCodingAppRun(value)
        if (active) {
          run.value = latest
          error.value = latest.status === 'expired' || latest.status === 'stopped'
            ? '项目预览已停止或到期。'
            : '项目不存在、无权访问或预览服务暂不可用。'
        }
      } catch {
        if (active) error.value = '项目不存在、无权访问或预览服务暂不可用。'
      }
    }
  } finally {
    if (active) busy.value = false
  }
}, { immediate: true })

async function restart() {
  const value = route.params.runId
  if (typeof value !== 'string') return
  busy.value = true
  error.value = ''
  try {
    const next = await restartCodingApp(value)
    await router.replace('/studio/apps/' + next.run_id)
  } catch {
    error.value = '项目重新构建失败，原始源码仍保存在文件库。'
  } finally {
    busy.value = false
  }
}

async function stop() {
  const value = route.params.runId
  if (typeof value !== 'string') return
  busy.value = true
  try {
    run.value = await stopCodingApp(value)
    previewUrl.value = ''
    error.value = '项目已停止，隔离运行资源已回收。'
  } catch {
    error.value = '停止请求没有完成，请刷新状态后重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="coding-app-preview">
    <header>
      <div>
        <RouterLink to="/studio">返回工作台</RouterLink>
        <h1>私有应用预览</h1>
        <p v-if="run">状态 {{ run.status }} <span v-if="run.status === 'running'">· 运行实例将在 10 分钟后回收</span></p>
      </div>
      <div class="actions">
        <a v-if="previewUrl" :href="previewUrl" target="_blank" rel="noreferrer">新窗口打开</a>
        <el-button v-if="run?.status === 'running'" :loading="busy" type="danger" plain @click="stop">停止运行</el-button>
        <el-button v-if="error && run?.status !== 'running'" :loading="busy" type="primary" @click="restart">重新构建并预览</el-button>
      </div>
    </header>
    <el-skeleton v-if="busy && !run" animated :rows="5" />
    <el-alert v-if="error" :title="error" type="warning" :closable="false" show-icon />
    <iframe
      v-if="previewUrl"
      :key="previewUrl"
      :src="previewUrl"
      title="生成的私有应用"
      sandbox="allow-scripts allow-forms allow-same-origin"
      referrerpolicy="no-referrer"
    />
  </main>
</template>

<style scoped>
.coding-app-preview { display: flex; flex-direction: column; gap: 16px; padding: 20px; min-height: 75vh; }
header, .actions { display: flex; align-items: center; gap: 14px; }
header { justify-content: space-between; flex-wrap: wrap; }
header a { color: #17665a; }
h1 { margin: 6px 0; font-size: 23px; }
p { margin: 0; color: #687995; }
iframe { width: 100%; flex: 1; min-height: 72vh; border: 1px solid #e1e7ef; border-radius: 12px; background: #fff; }
</style>
