<script setup lang="ts">
import TablePage from './TablePage.vue'
import { computed, ref, watch, onUnmounted } from 'vue'
import { downloadFileBlobApi, previewOfficeApi, type AssetFileItem } from '../api/files'
import { renderMarkdownSafe } from '../utils/markdown'
import { csvRows } from '../utils/csvPreview'

const props = defineProps<{ file: AssetFileItem | null; version?: number; open: boolean }>()
const emit = defineEmits<{ close: [] }>()
const url = ref(''), content = ref(''), pages = ref<string[]>([]), error = ref(''), loading = ref(false)
const ext = computed(() => props.file?.filename.split('.').pop()?.toLowerCase() || '')
const rows = computed(() => ext.value === 'csv' ? csvRows(content.value) : [])
let generation = 0
function clear() {
  generation++
  if (url.value) URL.revokeObjectURL(url.value)
  url.value=''; content.value=''; pages.value=[]; error.value=''; loading.value=false
}
watch(() => [props.open, props.file?.id, props.version], async () => {
  clear()
  if (!props.open || !props.file) return
  const ticket = generation
  loading.value=true
  try {
    if (['docx','xlsx'].includes(ext.value)) {
      const result = await previewOfficeApi(props.file.id, props.version)
      if (ticket === generation) pages.value=result.pages
    } else {
      const { blob } = await downloadFileBlobApi(props.file.id, props.version)
      if (ticket !== generation) return
      if (['md','txt','csv','json'].includes(ext.value)) content.value=await blob.text()
      else url.value=URL.createObjectURL(blob)
    }
  } catch { if (ticket === generation) error.value='预览加载失败，请检查文件权限或稍后重试。' }
  finally { if (ticket === generation) loading.value=false }
}, {immediate:true})
onUnmounted(clear)
</script>

<template>
  <el-dialog :model-value="open" :title="file ? '预览 · ' + file.filename : '文件预览'" width="min(1000px, 94vw)"
    @close="emit('close')" destroy-on-close>
    <div class="preview-body" v-loading="loading">
      <p v-if="error">{{ error }}</p>
      <template v-else-if="!loading">
        <iframe v-if="ext==='pdf' && url" :src="url" title="PDF 预览" />
        <img v-else-if="['png','jpg','jpeg','webp'].includes(ext) && url" :src="url" alt="图片预览" />
        <audio v-else-if="['wav','mp3'].includes(ext) && url" :src="url" controls />
        <div v-else-if="ext==='md'" class="markdown-body" v-html="renderMarkdownSafe(content)" />
        <TablePage v-slot="{ rows: pageRows }" :data="rows" v-else-if="ext==='csv'">
          <table><tbody><tr v-for="(row,i) in pageRows" :key="i">
            <td v-for="(cell,j) in row" :key="j">{{ cell }}</td>
          </tr></tbody></table>
        </TablePage>
        <template v-else-if="['docx','xlsx'].includes(ext)">
          <p class="hint">文本预览，最多显示 30 个工作表。复杂排版、图表和公式样式可能与原件不同。</p>
          <section v-for="(page,i) in pages" :key="i">
            <h4 v-if="ext==='xlsx'">工作表 {{ i+1 }}</h4><pre>{{ page }}</pre>
          </section>
        </template>
        <pre v-else-if="['txt','json'].includes(ext)">{{ content }}</pre>
        <p v-else-if="url">此类型暂无在线预览器。</p>
      </template>
    </div>
  </el-dialog>
</template>
<style scoped>
.preview-body { min-height: 180px; max-height: 72vh; overflow: auto; padding: 12px; background: #fff; }
iframe { width: 100%; height: 65vh; border: 0; }
img { display: block; max-width: 100%; max-height: 65vh; margin: auto; object-fit: contain; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.6; }
.hint { color: #64748b; font-size: 13px; }
table { border-collapse: collapse; } td { border: 1px solid #dce3ed; padding: 6px 10px; white-space: pre-wrap; }
</style>
