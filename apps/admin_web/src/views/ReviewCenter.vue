<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import {
  onMounted,
  ref,
} from 'vue'

import {
  ElMessage,
  ElMessageBox,
} from 'element-plus'

import {
  getReviewsApi,
  submitDecisionApi,
} from '../api/reviews'

import type {
  ReviewDecision,
  ReviewTask,
} from '../types'

const loading = ref(false)

const submitting = ref('')

const tasks = ref<ReviewTask[]>([])

async function loadTasks() {
  if (loading.value) return

  loading.value = true

  try {
    const data = await getReviewsApi()

    tasks.value = data.items
  } catch {
    tasks.value = []
  } finally {
    loading.value = false
  }
}

function formatTime(
  value: string | null,
) {
  if (!value) return '-'

  return new Date(value).toLocaleString(
    'zh-CN',
    {
      hour12: false,
    },
  )
}

async function decide(
  row: ReviewTask,
  decision: ReviewDecision,
) {
  if (submitting.value) return

  const action =
    decision === 'approve'
      ? '通过'
      : '驳回'

  try {
    await ElMessageBox.confirm(
      `确认${action}「${row.title}」？`,
      '人工审批确认',
      {
        type: 'warning',
        confirmButtonText: `确认${action}`,
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }

  if (submitting.value) return

  submitting.value = row.thread_id

  try {
    const result = await submitDecisionApi(
      row.thread_id,
      decision,
    )

    ElMessage.success(
      `审批已${action}，操作人 ${result.reviewed_by}`,
    )
  } catch {
    // 请求层显示错误，重新查询任务状态
  } finally {
    submitting.value = ''

    await loadTasks()
  }
}

onMounted(loadTasks)
</script>

<template>
  <section class="page">
    <div class="toolbar">
      <div>
        <h1 class="page-title">
          审批中心
        </h1>

        <p class="page-description">
          处理本人有权访问的待确认工作流
        </p>
      </div>

      <el-button
        :loading="loading"
        :disabled="Boolean(submitting)"
        @click="loadTasks"
      >
        刷新任务
      </el-button>
    </div>

    <div class="panel">
      <div class="toolbar">
        <h3>
          待审批任务
        </h3>

        <el-tag type="warning">
          当前加载 {{ tasks.length }} 条
        </el-tag>
      </div>

      <PagedTable
        v-loading="loading"
        :data="tasks" newest-by="created_at"
        row-key="thread_id"
        empty-text="暂无待审批任务"
      >
        <el-table-column
          prop="review_id"
          label="审批编号"
          width="140"
        />

        <el-table-column
          prop="title"
          label="业务任务"
          min-width="200"
        />

        <el-table-column
          label="工作流编号"
          min-width="180"
        >
          <template #default="{ row }">
            <el-tooltip :content="row.thread_id">
              <span>
                {{ row.thread_id.slice(0, 12) }}…
              </span>
            </el-tooltip>
          </template>
        </el-table-column>

        <el-table-column
          label="创建时间"
          min-width="190"
        >
          <template #default="{ row }">
            {{ formatTime(row.created_at) }}
          </template>
        </el-table-column>

        <el-table-column
          label="状态"
          width="120"
        >
          <template #default>
            <el-tag type="warning">
              等待审核
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column
          label="操作"
          fixed="right"
          width="180"
        >
          <template #default="{ row }">
            <el-button
              type="success"
              size="small"
              :disabled="Boolean(submitting)"
              :loading="submitting === row.thread_id"
              @click="decide(row, 'approve')"
            >
              通过
            </el-button>

            <el-button
              type="danger"
              plain
              size="small"
              :disabled="Boolean(submitting)"
              @click="decide(row, 'reject')"
            >
              驳回
            </el-button>
          </template>
        </el-table-column>
      </PagedTable>
    </div>
  </section>
</template>