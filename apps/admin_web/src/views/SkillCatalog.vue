<script setup lang="ts">
import PagedTable from '../components/PagedTable.vue'
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listSkills, type SkillItem } from '../api/catalog'
import { customSkills, type CustomSkill, type SkillForm } from '../api/customSkills'
const skills = ref<SkillItem[]>([])
const custom = ref<CustomSkill[]>([])
const loading = ref(false), failed = ref(false), open = ref(false), saving = ref(false)
const search = ref(''), id = ref(''), users = ref(''), roles = ref('')
const empty = (): SkillForm => ({name:'', description:'', instructions:'', users:[], roles:[], enabled:true, revision:1})
const form = ref<SkillForm>(empty())
const match = (s: {name:string;description:string}) => (s.name+' '+s.description).toLowerCase().includes(search.value.trim().toLowerCase())
const rows = computed(() => skills.value.filter(match))
const customRows = computed(() => custom.value.filter(match))
async function refresh() {
  loading.value=true; failed.value=false
  try { [skills.value,custom.value]=await Promise.all([listSkills(),customSkills.list()]) }
  catch { failed.value=true }
  finally { loading.value=false }
}
function edit(row?: CustomSkill) {
  id.value=row?.id || ''
  form.value=row ? {name:row.name,description:row.description,instructions:row.instructions || '',
    users:row.users || [],roles:row.roles || [],enabled:row.enabled,revision:row.revision} : empty()
  users.value=form.value.users?.join(',') || ''; roles.value=form.value.roles?.join(',') || ''
  open.value=true
}
const split = (s: string) => s.split(/[,，\n]/).map(x=>x.trim()).filter(Boolean)
async function save() {
  saving.value=true
  try {
    const data={...form.value,users:split(users.value),roles:split(roles.value)}
    if (id.value) await customSkills.update(id.value,data); else await customSkills.create(data)
    open.value=false; await refresh(); ElMessage.success('Skill 已保存')
  } finally { saving.value=false }
}
async function disable(row: CustomSkill) {
  await ElMessageBox.confirm('停用后，引用该 Skill 的 Agent 将需要更新配置。','停用 Skill')
  await customSkills.disable(row.id); await refresh()
}
onMounted(()=>{void refresh()})
</script>
<template>
  <section class="page">
    <div class="toolbar">
      <div><h1 class="page-title">Skill 目录</h1><p class="page-description">管理可复用的技能说明和访问范围</p></div>
      <div class="actions"><el-button :loading="loading" @click="refresh">刷新</el-button>
        <el-button type="primary" @click="edit()">添加 Skill</el-button></div>
    </div>
    <div class="panel catalog-panel">
      <el-input v-model="search" clearable placeholder="搜索技能" style="max-width:320px;margin-bottom:16px" />
      <el-alert v-if="failed" title="技能目录加载失败，请刷新重试" type="error" :closable="false" />
      <h3>自定义 Skill</h3>
      <PagedTable :data="customRows" size="small" row-key="id" stripe empty-text="暂无自定义 Skill">
        <el-table-column prop="name" label="名称" min-width="160" />
        <el-table-column prop="description" label="描述" min-width="200" />
        <el-table-column prop="revision" label="版本" width="75" />
        <el-table-column label="状态" width="85"><template #default="{row}">{{row.enabled?'启用':'停用'}}</template></el-table-column>
        <el-table-column label="操作" width="150"><template #default="{row}">
          <el-button link @click="edit(row)">修改</el-button>
          <el-button v-if="row.enabled" link type="danger" @click="disable(row)">停用</el-button>
        </template></el-table-column>
      </PagedTable>
      <h3>内置 Skill</h3>
      <PagedTable :data="rows" row-key="name" stripe size="small" empty-text="暂无内置技能">
        <el-table-column type="expand" width="42"><template #default="{row}"><p>来源 {{row.source}}</p><p>SHA-256 {{row.trusted_sha256 || '文件不可用'}}</p></template></el-table-column>
        <el-table-column prop="name" label="技能名称" min-width="160" />
        <el-table-column prop="description" label="描述" min-width="200" />
        <el-table-column label="关联 Agent" min-width="160"><template #default="{row}">{{row.agents.join('、')}}</template></el-table-column>
      </PagedTable>
    </div>
    <el-drawer v-model="open" :title="id?'修改 Skill':'添加 Skill'" size="min(560px, 95vw)">
      <el-form label-position="top">
        <el-form-item label="名称"><el-input v-model="form.name" maxlength="100" /></el-form-item>
        <el-form-item label="描述"><el-input v-model="form.description" maxlength="1000" /></el-form-item>
        <el-form-item label="技能说明"><el-input v-model="form.instructions" type="textarea" :rows="9" maxlength="8000" /></el-form-item>
        <el-form-item label="授权用户 ID，逗号分隔"><el-input v-model="users" /></el-form-item>
        <el-form-item label="授权角色代码，逗号分隔"><el-input v-model="roles" /></el-form-item>
        <el-form-item label="启用"><el-switch v-model="form.enabled" /></el-form-item>
        <el-button type="primary" :loading="saving" :disabled="!form.name.trim() || !form.instructions?.trim()" @click="save">保存</el-button>
      </el-form>
    </el-drawer>
  </section>
</template>
<style scoped>
.catalog-panel { padding: 16px; }
h3 { margin: 20px 0 12px; font-size: 15px; }
</style>
