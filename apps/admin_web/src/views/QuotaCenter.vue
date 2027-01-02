<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import PagedTable from '../components/PagedTable.vue'
import {
  getQuotaOverview, resetUserQuota, saveGlobalQuota, saveLiteLLMKey, saveLiteLLMModel,
  saveTenantQuota, saveUserQuota, type QuotaOverview, type QuotaUserRow,
} from '../api/quotas'

const data = ref<QuotaOverview>()
const loading = ref(false)
const saving = ref('')
const error = ref('')
const globalForm = reactive({ studio_minute: 24, studio_daily: 600, search_minute: 60, request_tokens: 20000, gateway_rpm: null as number | null, gateway_daily_micro_usd: null as number | null })
const tenantForm = reactive({ studio_minute: 18, studio_daily: 360, search_minute: 30, gateway_rpm: null as number | null, gateway_daily_micro_usd: null as number | null })
const keyForm = reactive({ rpm_limit: 12, tpm_limit: 20000, max_parallel_requests: 2, max_budget: 0.25, budget_duration: '1d' })
const userDrafts = reactive<Record<string, { studio_minute: number | null; studio_daily: number | null; search_minute: number | null }>>({})
const modelDrafts = reactive<Record<string, { rpm: number | null; tpm: number | null; max_parallel_requests: number | null }>>({})

const users = computed(() => data.value?.users ?? [])
const models = computed(() => data.value?.litellm.models ?? [])
const workbenchKey = computed(() => data.value?.litellm.keys?.[0])

function fillForms(overview: QuotaOverview) {
  Object.assign(globalForm, {
    studio_minute: overview.global.effective.studio_minute ?? 24,
    studio_daily: overview.global.effective.studio_daily ?? 600,
    search_minute: overview.global.effective.search_minute ?? 60,
    request_tokens: overview.global.effective.request_tokens ?? 20000,
    gateway_rpm: overview.global.configured.gateway_rpm ?? null,
    gateway_daily_micro_usd: overview.global.configured.gateway_daily_micro_usd ?? null,
  })
  Object.assign(tenantForm, {
    studio_minute: overview.tenant.effective.studio_minute ?? 18,
    studio_daily: overview.tenant.effective.studio_daily ?? 360,
    search_minute: overview.tenant.effective.search_minute ?? 30,
    gateway_rpm: overview.tenant.configured.gateway_rpm ?? overview.tenant.effective.gateway_rpm ?? null,
    gateway_daily_micro_usd: overview.tenant.configured.gateway_daily_micro_usd ?? overview.tenant.effective.gateway_daily_micro_usd ?? null,
  })
  const key = overview.litellm.keys[0]
  if (key) {
    Object.assign(keyForm, {
      rpm_limit: key.rpm_limit ?? 12,
      tpm_limit: key.tpm_limit ?? 20000,
      max_parallel_requests: key.max_parallel_requests ?? 2,
      max_budget: key.max_budget ?? 0.25,
      budget_duration: key.budget_duration ?? '1d',
    })
  }
  for (const row of overview.users) {
    userDrafts[row.user_id] = {
      studio_minute: row.override.studio_minute ?? row.effective.studio_minute,
      studio_daily: row.override.studio_daily ?? row.effective.studio_daily,
      search_minute: row.override.search_minute ?? row.effective.search_minute,
    }
  }
  for (const model of overview.litellm.models) {
    modelDrafts[model.model_name] = {
      rpm: model.rpm ?? null,
      tpm: model.tpm ?? null,
      max_parallel_requests: model.max_parallel_requests ?? null,
    }
  }
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const overview = await getQuotaOverview()
    data.value = overview
    fillForms(overview)
  } catch (cause) {
    data.value = undefined
    error.value = cause instanceof Error ? cause.message : '配额读取失败'
  } finally {
    loading.value = false
  }
}

async function run(label: string, action: () => Promise<unknown>) {
  saving.value = label
  try {
    await action()
    ElMessage.success('已保存')
    await refresh()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '保存失败')
  } finally {
    saving.value = ''
  }
}

function saveGlobal() {
  return run('global', () => saveGlobalQuota({ ...globalForm }))
}
function saveTenant() {
  return run('tenant', () => saveTenantQuota({ ...tenantForm }))
}
function saveUser(row: QuotaUserRow) {
  return run('user-' + row.user_id, () => saveUserQuota(row.user_id, userDrafts[row.user_id]))
}
function resetUser(row: QuotaUserRow) {
  return run('reset-' + row.user_id, () => resetUserQuota(row.user_id))
}
function saveKey() {
  return run('key', () => saveLiteLLMKey({ ...keyForm }))
}
function saveModel(name: string) {
  return run('model-' + name, () => saveLiteLLMModel(name, modelDrafts[name]))
}
function money(value: number | null | undefined) {
  return value == null ? '—' : `$${Number(value).toFixed(4)}`
}

onMounted(() => { void refresh() })
</script>

<template>
  <main class="quota-page">
    <header class="quota-header">
      <div>
        <h1>配额管理</h1>
        <p>统一查看和修改用户次数、租户窗口、LiteLLM 密钥与模型限额。保存后立即作用于后续请求。</p>
      </div>
      <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
    </header>

    <el-alert v-if="error" type="error" :title="error" show-icon />
    <el-skeleton v-if="loading && !data" :rows="8" animated />

    <template v-else-if="data">
      <el-alert v-for="note in data.notes" :key="note" class="quota-note" type="info" :closable="false" :title="note" />

      <section class="quota-cards" aria-label="当前窗口用量">
        <article><span>全局今日模型次数</span><strong>{{ data.global.used.studio_daily }} / {{ data.global.effective.studio_daily }}</strong></article>
        <article><span>本租户今日模型次数</span><strong>{{ data.tenant.used.studio_daily }} / {{ data.tenant.effective.studio_daily }}</strong></article>
        <article><span>全局本分钟搜索</span><strong>{{ data.global.used.search_minute }} / {{ data.global.effective.search_minute }}</strong></article>
        <article><span>LiteLLM 累计花费</span><strong>{{ money(data.litellm.spend?.spend) }}</strong></article>
      </section>

      <el-card shadow="never" class="quota-panel">
        <template #header><div class="panel-title"><h2>全局默认</h2><span>全平台共用的次数上限和单次 Token 窗口</span></div></template>
        <el-form label-width="168px" class="quota-form">
          <el-form-item label="模型每分钟"><el-input-number v-model="globalForm.studio_minute" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="模型每天"><el-input-number v-model="globalForm.studio_daily" :min="1" :max="1000000" /></el-form-item>
          <el-form-item label="搜索每分钟"><el-input-number v-model="globalForm.search_minute" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="单次请求 Token"><el-input-number v-model="globalForm.request_tokens" :min="64" :max="1048576" /></el-form-item>
          <el-form-item label="治理网关 RPM"><el-input-number v-model="globalForm.gateway_rpm" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="治理网关日预算"><el-input-number v-model="globalForm.gateway_daily_micro_usd" :min="1" :step="10000" /><span class="hint">单位：百万分之一美元</span></el-form-item>
          <el-form-item><el-button type="primary" :loading="saving === 'global'" @click="saveGlobal">保存全局配额</el-button></el-form-item>
        </el-form>
      </el-card>

      <el-card shadow="never" class="quota-panel">
        <template #header><div class="panel-title"><h2>本租户上限</h2><span>{{ data.tenant.tenant_id }}，只影响当前事业部</span></div></template>
        <el-form label-width="168px" class="quota-form">
          <el-form-item label="模型每分钟"><el-input-number v-model="tenantForm.studio_minute" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="模型每天"><el-input-number v-model="tenantForm.studio_daily" :min="1" :max="1000000" /></el-form-item>
          <el-form-item label="搜索每分钟"><el-input-number v-model="tenantForm.search_minute" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="治理网关 RPM"><el-input-number v-model="tenantForm.gateway_rpm" :min="1" :max="100000" /></el-form-item>
          <el-form-item label="治理网关日预算"><el-input-number v-model="tenantForm.gateway_daily_micro_usd" :min="1" :step="10000" /></el-form-item>
          <el-form-item><el-button type="primary" :loading="saving === 'tenant'" @click="saveTenant">保存租户配额</el-button></el-form-item>
        </el-form>
      </el-card>

      <el-card shadow="never" class="quota-panel">
        <template #header><div class="panel-title"><h2>用户配额</h2><span>可单独提高某个账号的个人上限，也可清零当天已用次数</span></div></template>
        <PagedTable :data="users" stripe empty-text="当前租户没有用户">
          <el-table-column prop="username" label="账号" min-width="120" />
          <el-table-column label="今日模型次数" min-width="140">
            <template #default="scope">{{ scope.row.used.studio_daily }} / {{ scope.row.effective.studio_daily }}</template>
          </el-table-column>
          <el-table-column label="本分钟模型" min-width="130">
            <template #default="scope">{{ scope.row.used.studio_minute }} / {{ scope.row.effective.studio_minute }}</template>
          </el-table-column>
          <el-table-column label="个人每天" min-width="140">
            <template #default="scope"><el-input-number v-model="userDrafts[scope.row.user_id].studio_daily" :min="1" :max="1000000" size="small" /></template>
          </el-table-column>
          <el-table-column label="个人每分钟" min-width="140">
            <template #default="scope"><el-input-number v-model="userDrafts[scope.row.user_id].studio_minute" :min="1" :max="100000" size="small" /></template>
          </el-table-column>
          <el-table-column label="搜索每分钟" min-width="140">
            <template #default="scope"><el-input-number v-model="userDrafts[scope.row.user_id].search_minute" :min="1" :max="100000" size="small" /></template>
          </el-table-column>
          <el-table-column label="操作" min-width="180">
            <template #default="scope">
              <el-button link type="primary" :loading="saving === 'user-' + scope.row.user_id" @click="saveUser(scope.row)">保存</el-button>
              <el-button link type="warning" :loading="saving === 'reset-' + scope.row.user_id" @click="resetUser(scope.row)">清零今日次数</el-button>
            </template>
          </el-table-column>
        </PagedTable>
      </el-card>

      <el-card shadow="never" class="quota-panel">
        <template #header><div class="panel-title"><h2>LiteLLM 工作台密钥</h2><span>密钥明文不会出现在页面或接口响应里</span></div></template>
        <el-alert v-if="!data.litellm.available" type="warning" :title="data.litellm.error || 'LiteLLM 管理接口不可用'" :closable="false" />
        <template v-else>
          <p class="quota-meta">别名 {{ workbenchKey?.key_alias || '—' }} · 已花费 {{ money(workbenchKey?.spend) }} · 到期 {{ workbenchKey?.expires || '—' }}</p>
          <el-form label-width="168px" class="quota-form">
            <el-form-item label="每分钟请求"><el-input-number v-model="keyForm.rpm_limit" :min="1" :max="100000" /></el-form-item>
            <el-form-item label="每分钟 Token"><el-input-number v-model="keyForm.tpm_limit" :min="1" :max="10000000" /></el-form-item>
            <el-form-item label="最大并发"><el-input-number v-model="keyForm.max_parallel_requests" :min="1" :max="1000" /></el-form-item>
            <el-form-item label="预算（美元）"><el-input-number v-model="keyForm.max_budget" :min="0" :step="0.05" :precision="4" /></el-form-item>
            <el-form-item label="预算周期"><el-input v-model="keyForm.budget_duration" maxlength="16" /></el-form-item>
            <el-form-item><el-button type="primary" :loading="saving === 'key'" @click="saveKey">保存密钥限额</el-button></el-form-item>
          </el-form>
        </template>
      </el-card>

      <el-card shadow="never" class="quota-panel">
        <template #header><div class="panel-title"><h2>LiteLLM 模型限额</h2><span>改的是网关模型 RPM / TPM / 并发，不是用户次数</span></div></template>
        <PagedTable :data="models" stripe empty-text="没有读到模型限额">
          <el-table-column prop="model_name" label="模型" min-width="140" />
          <el-table-column label="RPM" min-width="140">
            <template #default="scope"><el-input-number v-model="modelDrafts[scope.row.model_name].rpm" :min="1" :max="100000" size="small" /></template>
          </el-table-column>
          <el-table-column label="TPM" min-width="160">
            <template #default="scope"><el-input-number v-model="modelDrafts[scope.row.model_name].tpm" :min="1" :max="10000000" size="small" /></template>
          </el-table-column>
          <el-table-column label="并发" min-width="140">
            <template #default="scope"><el-input-number v-model="modelDrafts[scope.row.model_name].max_parallel_requests" :min="1" :max="1000" size="small" /></template>
          </el-table-column>
          <el-table-column label="操作" width="100">
            <template #default="scope">
              <el-button link type="primary" :loading="saving === 'model-' + scope.row.model_name" @click="saveModel(scope.row.model_name)">保存</el-button>
            </template>
          </el-table-column>
        </PagedTable>
      </el-card>
    </template>
  </main>
</template>

<style scoped>
.quota-page { max-width: 1480px; margin: 0 auto; padding: 26px 30px 42px; color: var(--kyen-text, #1b2943); }
.quota-header { display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 20px; }
.quota-header h1 { margin: 0 0 6px; font-size: 26px; }
.quota-header p, .quota-meta, .hint, .panel-title span { margin: 0; color: #71809b; }
.quota-note, .quota-panel { margin: 12px 0; }
.quota-cards { display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr)); gap: 12px; margin: 18px 0; }
.quota-cards article { border: 1px solid #e4eaf3; border-radius: 12px; background: #fff; padding: 17px 18px; }
.quota-cards span { display: block; color: #71809b; font-size: 13px; margin-bottom: 10px; }
.quota-cards strong { font-size: 21px; }
.quota-form { max-width: 640px; }
.panel-title { display: flex; align-items: baseline; gap: 14px; }
.panel-title h2 { margin: 0; font-size: 17px; }
.hint { margin-left: 10px; font-size: 12px; }
@media (max-width: 900px) {
  .quota-page { padding: 18px 12px 30px; }
  .quota-header { align-items: flex-start; flex-direction: column; }
  .quota-cards { grid-template-columns: repeat(2, minmax(125px, 1fr)); }
}
</style>
