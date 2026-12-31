<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { listSkills, type SkillItem } from '../api/catalog'
const skills = ref<SkillItem[]>([])
const loading = ref(false)
const failed = ref(false)
const search = ref('')
const rows = computed(() => skills.value.filter(s => [s.name, s.description, ...s.agents]
  .some(v => v.toLowerCase().includes(search.value.trim().toLowerCase()))))
async function refresh() {
  loading.value = true
  failed.value = false
  try { skills.value = await listSkills() }
  catch { failed.value = true; skills.value = [] }
  finally { loading.value = false }
}
onMounted(() => { void refresh() })
</script>
<template>
  <section class="page">
    <div class="toolbar">
      <div><h1 class="page-title">Skill 目录</h1><p class="page-description">查看当前账号可访问的技能及其关联 Agent</p></div>
      <el-button :loading="loading" @click="refresh">刷新</el-button>
    </div>
    <div class="panel catalog-panel">
      <div class="catalog-tools"><el-input v-model="search" clearable placeholder="搜索技能或 Agent" style="max-width: 320px" /><span>共 {{ rows.length }} 条</span></div>
      <el-alert v-if="failed" title="技能目录加载失败，请刷新重试" type="error" :closable="false" />
      <el-table v-loading="loading" :data="rows" row-key="name" stripe size="small" empty-text="当前账号暂无可访问的技能">
        <el-table-column type="expand" width="42">
          <template #default="{ row }"><div class="details"><p>来源 {{ row.source }}</p><p>可信文件 SHA-256 {{ row.trusted_sha256 || '文件不可用' }}</p></div></template>
        </el-table-column>
        <el-table-column prop="name" label="技能名称" min-width="160" />
        <el-table-column prop="description" label="描述" min-width="200" />
        <el-table-column label="关联 Agent" min-width="160"><template #default="{ row }">{{ row.agents.join('、') }}</template></el-table-column>
        <el-table-column label="状态" width="100"><template #default="{ row }"><el-tag size="small" :type="row.available ? 'success' : 'warning'">{{ row.available ? '文件可用' : '文件缺失' }}</el-tag></template></el-table-column>
      </el-table>
    </div>
  </section>
</template>
<style scoped>
.catalog-panel { padding: 16px; }
.catalog-tools { display: flex; align-items: center; gap: 14px; margin-bottom: 16px; color: #64748b; font-size: 13px; }
.details { background: #f6f8fc; padding: 8px 24px; color: #475569; overflow-wrap: anywhere; }
</style>
