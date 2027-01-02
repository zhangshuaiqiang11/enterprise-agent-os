<script setup lang="ts">
import TablePage from './TablePage.vue'
import { ref } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { catalog, type Source, type SqlResult } from '../api/knowledge'

const props = defineProps<{ source: Source }>()
const examples = [
  '我能查看的已发布报价有多少条',
  '已发布报价总金额',
  '已发布报价平均金额',
  '超过1000元的报价有多少条',
  '金额最高的前5条报价',
  '我的文件按类型统计',
  '我的文件有多少个',
]
const question = ref('')
const querying = ref(false)
const result = ref<SqlResult>()
const error = ref('')

function edit(value: string) {
  question.value = value
  result.value = undefined
  error.value = ''
}

async function submit() {
  const text = question.value.trim()
  if (!text || querying.value) return
  edit(text)
  querying.value = true
  try {
    result.value = await catalog.askSql(props.source.id, text)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '查询失败，请稍后重试'
  } finally {
    querying.value = false
  }
}
</script>

<template>
  <article>
    <div class="heading">
      <h2>{{ source.name }}</h2>
      <el-tag type="success">PostgreSQL · 只读</el-tag>
    </div>
    <p>仅查询你有权查看的已发布报价和你本人已发布的文件。金额单位为元，每次最多返回 50 行。</p>
    <form @submit.prevent="submit">
      <el-input
        :model-value="question" :disabled="querying" maxlength="200" clearable
        aria-label="数据问题" placeholder="例如，已发布报价总金额" @update:model-value="edit"
      />
      <el-button
        type="primary" native-type="submit" :icon="Search" :loading="querying"
        :disabled="!question.trim()"
      >{{ querying ? '查询中' : '查询' }}</el-button>
    </form>
    <div class="examples" aria-label="示例问题">
      <button v-for="item in examples" :key="item" type="button" :disabled="querying" @click="edit(item)">
        {{ item }}
      </button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
  </article>
  <article v-if="result" aria-live="polite">
    <div class="heading">
      <h2>查询结果</h2>
      <span>{{ result.rows.length }} 行 · {{ result.duration_ms }} ms</span>
      <el-tag v-if="result.truncated" type="warning">结果已截断</el-tag>
    </div>
    <p>{{ result.scope }}</p>
    <div v-if="result.rows.length" class="scroll">
      <TablePage v-slot="{ rows: pageRows }" :data="result.rows">
        <table aria-label="查询结果">
          <thead><tr><th v-for="(name, i) in result.columns" :key="i" scope="col">{{ name }}</th></tr></thead>
          <tbody>
            <tr v-for="(row, i) in pageRows" :key="i">
              <td v-for="(value, j) in row" :key="j">{{ value ?? '当前可见范围内没有匹配记录' }}</td>
            </tr>
          </tbody>
        </table>
      </TablePage>
    </div>
    <p v-else>当前可见范围内没有匹配记录。</p>
    <details>
      <summary>查看 SQL 模板</summary>
      <pre><code>{{ result.sql }}</code></pre>
    </details>
    <small>审计 ID {{ result.trace_id }}</small>
  </article>
</template>

<style scoped>
article { padding: 20px; background: white; border: 1px solid var(--border); border-radius: 14px; margin-bottom: 16px; }
.heading, form, .examples { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
h2 { margin: 0; font-size: 16px; }
span, p, small, summary { color: var(--kyen-muted); font-size: 14px; line-height: 1.65; }
form .el-input { flex: 1 1 210px; }
.examples { margin-top: 14px; gap: 8px; }
.examples button { background: #f3f8f7; border: 1px solid #d5e9e5; color: #086c60; padding: 6px 10px; border-radius: 8px; cursor: pointer; font-size: 13px; }
.examples button:hover:enabled { border-color: #128472; }
.examples button:disabled { opacity: .6; cursor: wait; }
[role="alert"] { color: #a82a2a; margin-bottom: 0; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 10px; border-bottom: 1px solid var(--border); min-width: 5em; }
th, pre { background: #f4f7fa; }
details { margin: 16px 0 8px; }
summary { cursor: pointer; color: #086c60; }
pre { white-space: pre-wrap; padding: 12px; font-size: 13px; border-radius: 8px; }
small { font-size: 12px; }
</style>
