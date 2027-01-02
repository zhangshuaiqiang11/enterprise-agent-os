<script setup lang="ts">
import PagedTable from './PagedTable.vue'
import { ref, watch, onUnmounted, computed } from 'vue'
import { useAuthStore } from '../stores/auth'
import { ElMessage, ElMessageBox } from 'element-plus'
import { platform, type Provider, type Registration, type Run, type Model, type Evidence, type WorkflowPlan } from '../api/platform'
import ExecutionGraph from './studio/ExecutionGraph.vue'
import type { ChatStep } from '../types/studio'

const auth = useAuthStore()
const admin = computed(()=>auth.hasPermission('iam:manage'))
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{close: []}>()
const tab = ref(admin.value ? 'connectors' : 'runs'), busy = ref(false)
const providers = ref<Provider[]>([]), regs = ref<Registration[]>([]), models = ref<Model[]>([])
const budget = ref<Awaited<ReturnType<typeof platform.budget>>>()
const runs = ref<Run[]>([]), current = ref<Run>(), evidence = ref<Evidence[]>([])
const provider = ref(''), discovered = ref<{name: string; description: string; schema: Record<string, unknown>}[]>([])
const editing = ref<Registration>(), editUsers = ref(''), editRoles = ref(''), editEnabled = ref(true)
const nacosResult = ref('')
const tool = ref(''), users = ref(''), roles = ref('')
const task = ref(''), selected = ref<string[]>([]), plannerModel = ref(''), planText = ref('')
const operations = ref<Awaited<ReturnType<typeof platform.operations>>>()
const templates = ref<{id:string; name:string; plan:WorkflowPlan}[]>([]), templateName=ref('')
function graphSteps(plan:WorkflowPlan, run?:Run):ChatStep[] {
  return plan.tasks.map(t=>{
    const status=run?.checkpoints?.[t.id]?.status
    const states:Record<string,ChatStep['state']> = {completed:'done', running:'active', failed:'failed', skipped:'skipped'}
    const resource=regs.value.find(r=>r.id===t.capability_id)
    return {id:t.id, nodeId:t.id, label:resource ? resource.provider+' / '+resource.name : t.capability_id,
      state:status ? states[status] || 'unknown' : 'waiting', dependencies:t.dependencies,
      elapsedMs:run?.checkpoints?.[t.id]?.elapsed_ms}
  })
}
const preview = computed(()=>{
  try {
    const p=JSON.parse(planText.value) as WorkflowPlan
    return Array.isArray(p.tasks) ? graphSteps(p) : []
  } catch { return [] }
})
const recipes = [
  {name:'项目经营分析', text:'查询授权的项目报价与相关制度，整理异常及依据，生成分析建议。'},
  {name:'员工入职准备', text:'检查授权的入职资料和部门制度，汇总账号、设备与培训准备事项。'},
  {name:'个人研究', text:'根据授权资料整理研究主题的关键证据、待核实问题与来源。'},
  {name:'研发需求分析', text:'分析授权的需求资料，整理影响范围、测试建议与风险。'}
]
const arenaType = ref('models'), arenaText = ref(''), arenaModels = ref<string[]>([]), expected = ref('')
const images = ref<string[]>([]), capture = ref(false), reviewExpected = ref(''), reviewPlan = ref('')
const agentId = ref(''), versions = ref(''), arenaRows = ref<any[]>([]), arenaId = ref(''), gateVersion = ref(1)
let timer: ReturnType<typeof setInterval> | undefined
const split = (v: string) => v.split(/[,，\n]/).map(s => s.trim()).filter(Boolean)
async function work(fn: () => Promise<void>) {
  busy.value = true
  try { await fn() } catch (e) { ElMessage.error((e as Error).message || '操作失败') } finally { busy.value = false }
}
async function refresh() {
  const [r,m,j] = await Promise.all([platform.registrations(), platform.models(), platform.runs()])
  regs.value=r.items; models.value=m.items; runs.value=j.items
  if (admin.value) {
    const [p,e] = await Promise.all([platform.providers(), platform.evidence()])
    providers.value=p.items; evidence.value=e.items
  }
}
async function loadBudget() { budget.value=await platform.budget() }
async function syncNacos() {
  const result = await platform.syncNacos()
  nacosResult.value = result.namespace + ' / ' + result.group + ' / ' + result.data_id
  ElMessage.success('目录摘要已同步并通过回读校验')
}
async function discover() {
  discovered.value=[]; tool.value=''
  if (provider.value) discovered.value=(await platform.discover(provider.value)).items
}
async function register() {
  await platform.register({provider:provider.value, name:tool.value, users:split(users.value), roles:split(roles.value)})
  await refresh(); ElMessage.success('能力已注册')
}
function editRegistration(row: Registration) {
  editing.value=row; editUsers.value=(row.users || []).join(','); editRoles.value=(row.roles || []).join(',')
  editEnabled.value=row.enabled
}
async function saveRegistration() {
  if (!editing.value) return
  await platform.update(editing.value.id, {users:split(editUsers.value), roles:split(editRoles.value),
    enabled:editEnabled.value, revision:editing.value.revision || 1})
  editing.value=undefined; await refresh(); ElMessage.success('能力授权已更新')
}
async function disable(id: string) {
  await ElMessageBox.confirm('停用后引用此能力的任务将无法继续调用。', '停用能力')
  await platform.disable(id); await refresh()
}
async function plan() {
  const result = await platform.plan(task.value, selected.value, plannerModel.value || undefined)
  planText.value=JSON.stringify(result,null,2)
}
async function discoverPlan() {
  const result = await platform.discoverPlan(task.value, plannerModel.value || undefined)
  planText.value=JSON.stringify(result,null,2)
}
async function loadOperations() { operations.value=await platform.operations() }
async function loadTemplates() { templates.value=(await platform.templates()).items }
async function saveTemplate() {
  await ElMessageBox.confirm('计划中的固定参数会向拥有对应能力和资源权限的租户成员开放。请确认已移除敏感内容。', '发布工作流模板')
  await platform.saveTemplate(templateName.value, JSON.parse(planText.value) as WorkflowPlan)
  templateName.value=''; await loadTemplates(); ElMessage.success('模板已保存')
}
async function disableTemplate(id:string) {
  await ElMessageBox.confirm('停用后模板将从目录中隐藏。已提交任务保持原记录。', '停用模板')
  await platform.disableTemplate(id); await loadTemplates()
}
function manualPlan() {
  planText.value=JSON.stringify({tasks:selected.value.map((id,i)=>({
    id:'n'+(i+1), capability_id:id, arguments:{}, dependencies:[]
  }))},null,2)
}
async function enqueue() {
  const p = JSON.parse(planText.value) as WorkflowPlan
  const run = await platform.enqueue(p)
  tab.value='runs'; await refresh(); current.value=await platform.run(run.id)
  ElMessage.success('任务已进入队列')
}
async function inspect(id: string) { current.value=await platform.run(id) }
async function action(kind: 'resume'|'pause'|'cancel'|'rerun') {
  if (!current.value) return
  const result = await platform.action(current.value.id,kind); await inspect(result.id)
  runs.value=(await platform.runs()).items
  if (kind==='rerun') ElMessage.success('已创建新的执行任务')
}
async function loadImages(event: Event) {
  const files = Array.from((event.target as HTMLInputElement).files || [])
  if (files.length > 3 || files.some(f=>!['image/png','image/jpeg','image/webp'].includes(f.type) || f.size > 1000000)) {
    ElMessage.warning('最多三张 PNG、JPEG 或 WebP，每张不超过 1 MB')
    ;(event.target as HTMLInputElement).value=''
    images.value=[]; return
  }
  images.value=await Promise.all(files.map(f=>new Promise<string>((resolve,reject)=>{
    const reader=new FileReader()
    reader.onload=()=>resolve(String(reader.result)); reader.onerror=reject; reader.readAsDataURL(f)
  })))
}
async function reviewCase(id: string, approve: boolean, workflow = false) {
  const p = approve && workflow ? JSON.parse(reviewPlan.value) as WorkflowPlan : undefined
  await platform.review(id,approve,reviewExpected.value.split('\n').map(s=>s.trim()).filter(Boolean),p)
  evidence.value=(await platform.evidence()).items
}
async function runCase(id: string) {
  const r=await platform.runCase(id)
  if (r.status==='queued') ElMessage.success('回归任务已提交')
  else ElMessage[r.passed?'success':'warning'](r.passed?'回归通过':'回归失败')
  evidence.value=(await platform.evidence()).items
}
async function arena() {
  const assertions=expected.value.split('\n').map(s=>s.trim()).filter(Boolean)
  const result = arenaType.value==='models'
    ? await platform.modelArena({text:arenaText.value, models:arenaModels.value, expected:assertions, images:images.value, capture_fixture:capture.value})
    : await platform.versionArena({agent_id:agentId.value, versions:split(versions.value).map(Number), text:arenaText.value, expected:assertions, capture_fixture:capture.value})
  arenaRows.value=result.rows; arenaId.value=result.evidence_id
  evidence.value=(await platform.evidence()).items
}
async function gate() {
  const r=await platform.gate(agentId.value,gateVersion.value,arenaId.value)
  ElMessage[r.passed?'success':'warning'](r.passed?'发布门禁通过 · '+r.cases+' 个输入':r.reasons.join('；') || '发布门禁未通过')
  evidence.value=(await platform.evidence()).items
}
watch(() => props.open, (open) => {
  if (timer) clearInterval(timer)
  if (open) {
    void work(refresh)
    timer=setInterval(() => {
      if (tab.value==='runs' && current.value && ['queued','running'].includes(current.value.status))
        void inspect(current.value.id).catch(() => {})
    },2500)
  }
}, {immediate:true})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <el-drawer :model-value="open" size="min(1000px, 98vw)" title="平台治理工作台" @close="emit('close')">
    <div class="platform" v-loading="busy">
      <el-tabs v-model="tab">
        <el-tab-pane v-if="admin" label="能力接入" name="connectors">
          <el-button :loading="busy" @click="work(syncNacos)">同步目录摘要到 Nacos</el-button>
          <p v-if="nacosResult">{{ nacosResult }}</p>
          <el-alert type="info" :closable="false" title="连接地址和只读能力由服务端配置。发现后注册到当前租户，再到编排 Agent 中绑定。" />
          <el-form label-position="top" class="form">
            <el-form-item label="连接器"><el-select v-model="provider" placeholder="选择服务端连接器" @change="work(discover)">
              <el-option v-for="p in providers" :key="p.id" :label="p.id+' · '+p.kind" :value="p.id" />
            </el-select></el-form-item>
            <el-form-item label="发现的能力"><el-select v-model="tool" placeholder="选择只读能力">
              <el-option v-for="t in discovered" :key="t.name" :label="t.name" :value="t.name" />
            </el-select></el-form-item>
            <el-form-item label="授权用户 ID（逗号分隔，可留空）"><el-input v-model="users" /></el-form-item>
            <el-form-item label="授权角色代码（逗号分隔，可留空）"><el-input v-model="roles" /></el-form-item>
            <el-button type="primary" :disabled="!provider || !tool" @click="work(register)">注册能力</el-button>
          </el-form>
          <h3>已注册能力</h3>
          <PagedTable :data="regs" size="small" row-key="id">
            <el-table-column type="expand"><template #default="{row}"><p>{{row.description}}</p><pre>{{JSON.stringify(row.schema,null,2)}}</pre><small>{{row.id}}</small></template></el-table-column>
            <el-table-column prop="provider" label="连接器" />
            <el-table-column prop="name" label="能力" />
            <el-table-column prop="kind" label="协议" width="85" />
            <el-table-column label="状态" width="85"><template #default="{row}">{{row.enabled?'启用':'停用'}}</template></el-table-column>
            <el-table-column label="操作" width="140"><template #default="{row}">
              <el-button link @click="editRegistration(row)">修改</el-button>
              <el-button v-if="row.enabled" link @click="work(()=>disable(row.id))">停用</el-button></template></el-table-column>
          </PagedTable>
          <el-dialog :model-value="!!editing" title="修改能力授权" @close="editing=undefined" append-to-body>
            <el-form label-position="top">
              <el-form-item label="用户 ID"><el-input v-model="editUsers" /></el-form-item>
              <el-form-item label="角色代码"><el-input v-model="editRoles" /></el-form-item>
              <el-form-item label="启用"><el-switch v-model="editEnabled" /></el-form-item>
              <el-button type="primary" @click="work(saveRegistration)">保存授权</el-button>
            </el-form>
          </el-dialog>
          <el-empty v-if="!providers.length" description="暂无服务端连接器配置" :image-size="60" />
        </el-tab-pane>
        <el-tab-pane label="动态编排" name="planner">
          <el-alert type="warning" :closable="false" title="自动发现当前账号的只读能力。规划会将任务和能力结构发送到模型网关，请检查计划和数据范围后提交。" />
          <el-form label-position="top" class="form">
            <el-form-item label="场景起点">
              <el-button v-for="recipe in recipes" :key="recipe.name" @click="task=recipe.text; planText=''">{{recipe.name}}</el-button>
            </el-form-item>
            <el-form-item label="任务"><el-input v-model="task" type="textarea" :rows="3" /></el-form-item>
            <el-form-item label="允许使用的能力"><el-select v-model="selected" multiple filterable :multiple-limit="8">
              <el-option v-for="r in regs.filter(r=>r.enabled)" :key="r.id" :value="r.id" :label="r.provider+' / '+r.name" />
            </el-select></el-form-item>
            <el-form-item label="规划模型"><el-select v-model="plannerModel" clearable placeholder="自动路由">
              <el-option v-for="m in models" :key="m.id" :value="m.id" :label="m.id" />
            </el-select></el-form-item>
            <el-button type="primary" :disabled="!task" @click="work(discoverPlan)">自动发现并规划</el-button>
            <el-button :disabled="!task || !selected.length" @click="work(plan)">按所选能力规划</el-button>
            <el-button :disabled="!selected.length" @click="manualPlan">手动创建计划</el-button>
            <el-form-item label="计划 JSON（可检查和编辑）"><el-input v-model="planText" type="textarea" :rows="10" /></el-form-item>
            <ExecutionGraph v-if="preview.length" :steps="preview" />
            <p>bindings 可将直接依赖节点的结果字段传入下游输入。执行前会重新校验参数和权限。</p>
            <el-button type="primary" :disabled="!planText" @click="work(enqueue)">提交持久化任务</el-button>
            <template v-if="admin">
              <el-input v-model="templateName" placeholder="模板名称" />
              <el-button :disabled="!planText || !templateName.trim()" @click="work(saveTemplate)">保存为团队模板</el-button>
            </template>
            <el-button @click="work(loadTemplates)">刷新团队模板</el-button>
            <PagedTable :data="templates" size="small">
              <el-table-column prop="name" label="团队模板" />
              <el-table-column label="操作"><template #default="{row}">
                <el-button link @click="planText=JSON.stringify(row.plan,null,2)">载入计划</el-button>
                <el-button v-if="admin" link type="danger" @click="work(()=>disableTemplate(row.id))">停用</el-button>
              </template></el-table-column>
            </PagedTable>
          </el-form>
        </el-tab-pane>
        <el-tab-pane label="任务与恢复" name="runs">
          <el-button @click="work(refresh)">刷新任务</el-button>
          <PagedTable :data="runs" newest-by="created_at" size="small" @row-click="(r:Run)=>work(()=>inspect(r.id))">
            <el-table-column prop="id" label="任务 ID" min-width="240" /><el-table-column prop="status" label="状态" />
          </PagedTable>
          <template v-if="current">
            <h3>任务检查点 · {{current.status}}</h3>
            <p v-if="current.status==='paused'">已保存完成的节点，继续后将执行剩余节点。</p>
            <p v-if="current.status==='cancelled'">任务已取消。重新执行会创建新任务，从头运行，并保留原任务记录。</p>
            <el-button v-if="['failed','paused'].includes(current.status)" type="primary" @click="work(()=>action('resume'))">继续未完成节点</el-button>
            <el-button v-if="['queued','running'].includes(current.status)" @click="work(()=>action('pause'))">暂停任务</el-button>
            <el-button v-if="['queued','running','paused'].includes(current.status)" @click="work(()=>action('cancel'))">取消任务</el-button>
            <el-button v-if="current.status==='cancelled'" type="primary" @click="work(()=>action('rerun'))">重新执行</el-button>
            <ExecutionGraph v-if="current.plan?.tasks" :steps="graphSteps(current.plan,current)" />
            <pre>{{JSON.stringify(current.checkpoints,null,2)}}</pre>
          </template>
        </el-tab-pane>
        <el-tab-pane v-if="admin" label="Agent Arena" name="arena">
          <el-form label-position="top" class="form">
            <el-form-item label="对照类型"><el-radio-group v-model="arenaType"><el-radio-button value="models">模型</el-radio-button><el-radio-button value="versions">Agent 版本</el-radio-button></el-radio-group></el-form-item>
            <el-form-item v-if="arenaType==='models'" label="对照模型"><el-select v-model="arenaModels" multiple :multiple-limit="4">
              <el-option v-for="m in models" :key="m.id" :value="m.id" :label="m.id" />
            </el-select></el-form-item>
            <template v-else>
              <el-form-item label="Agent ID"><el-input v-model="agentId" /></el-form-item>
              <el-form-item label="版本号（逗号分隔）"><el-input v-model="versions" placeholder="1,2" /></el-form-item>
            </template>
            <el-form-item v-if="arenaType==='models'" label="对照图片（可选）">
              <input type="file" accept="image/png,image/jpeg,image/webp" multiple @change="loadImages" />
            </el-form-item>
            <el-form-item label="统一测试问题"><el-input v-model="arenaText" type="textarea" :rows="3" /></el-form-item>
            <el-form-item label="预期答案片段（每行一条）"><el-input v-model="expected" type="textarea" :rows="2" /></el-form-item>
            <p class="privacy">样本保存开启后，租户管理员可以查看文本和预期答案。请勿填写敏感信息。</p>
            <el-checkbox v-model="capture" :disabled="arenaType==='models' && !!images.length">允许将失败文本和预期保存为回归样本</el-checkbox>
            <el-button type="primary" :disabled="!arenaText || (arenaType==='models' ? arenaModels.length<2 : !agentId || split(versions).length<2)" @click="work(arena)">运行对照</el-button>
          </el-form>
          <PagedTable v-if="arenaRows.length" :data="arenaRows" size="small">
            <el-table-column label="版本 / 模型" width="150"><template #default="{row}">{{row.model || row.version}}</template></el-table-column>
            <el-table-column prop="status" label="状态" width="110" /><el-table-column prop="elapsed_ms" label="耗时 ms" width="100" />
            <el-table-column prop="answer" label="输出结果" min-width="220" show-overflow-tooltip />
            <el-table-column label="断言" width="90"><template #default="{row}">{{row.checks?.matched ?? 0}} / {{row.checks?.total ?? 0}}</template></el-table-column>
          </PagedTable>
          <div v-if="arenaId && arenaType==='versions'" class="gate">
            <el-input-number v-model="gateVersion" :min="1" />
            <el-button @click="work(gate)">检查该版本发布门禁</el-button>
          </div>
        </el-tab-pane>
        <el-tab-pane v-if="admin" label="模型预算" name="budget">
          <el-button @click="work(loadBudget)">刷新预算</el-button>
          <el-empty v-if="budget && !budget.configured" description="尚未配置模型价格与预算策略" />
          <template v-if="budget?.configured">
            <h3>租户今日预算</h3>
            <p>已占用 {{(budget.reserved_micro_usd || 0)/1000000}} / {{(budget.daily_micro_usd || 0)/1000000}} USD · {{budget.rpm}} RPM</p>
            <PagedTable :data="budget.models" size="small">
              <el-table-column prop="id" label="模型" />
              <el-table-column prop="rpm" label="RPM" />
              <el-table-column label="已占用 USD"><template #default="{row}">{{row.reserved_micro_usd/1000000}}</template></el-table-column>
              <el-table-column label="日预算 USD"><template #default="{row}">{{row.daily_micro_usd/1000000}}</template></el-table-column>
            </PagedTable>
          </template>
        </el-tab-pane>
        <el-tab-pane v-if="admin" label="评估与门禁" name="evidence">
          <div class="gate"><el-button @click="work(loadOperations)">查看自治理与运行状态</el-button></div>
          <template v-if="operations">
            <el-alert :type="operations.expired_leases ? 'warning' : 'info'" :closable="false"
              :title="'自动回归 '+(operations.automation.enabled?'已启用':'未启用')+' · 过期租约 '+operations.expired_leases+' · 待审核样本 '+operations.pending_in_recent_evidence" />
            <p>任务状态 {{JSON.stringify(operations.workflow_counts)}} · 回归间隔 {{operations.automation.interval_seconds}} 秒</p>
            <p>模型建议 {{operations.model_recommendation.reason}}</p>
            <PagedTable :data="operations.model_recommendation.ranking || []" size="small">
              <el-table-column prop="model" label="模型" />
              <el-table-column prop="cases" label="样本数" />
              <el-table-column prop="mean_micro_usd" label="平均费用（微美元）" />
              <el-table-column prop="p95_ms" label="P95 毫秒" />
            </PagedTable>
            <pre>{{JSON.stringify(operations.attempts,null,2)}}</pre>
          </template>
          <div class="gate"><el-button @click="work(refresh)">刷新证据</el-button><el-button @click="work(async()=>{const r=await platform.regressions(); ElMessage.success('新增 '+r.created+' 条待审核回归候选'); await refresh()})">采集失败样本</el-button></div>
          <el-input v-model="reviewExpected" type="textarea" :rows="2" placeholder="审核通过前填写预期答案，每行一条" />
          <el-input v-model="reviewPlan" type="textarea" :rows="3" placeholder="工作流候选审核时填写脱敏的回归计划 JSON" />
          <PagedTable :data="evidence" newest-by="created_at" size="small">
            <el-table-column type="expand"><template #default="{row}">
              <pre>{{JSON.stringify(row.data,null,2)}}</pre>
              <template v-if="row.kind==='regression' && row.data.state==='pending'">
                <el-button :disabled="row.data.target_kind==='workflow' ? !reviewPlan.trim() : !row.data.fixture || !reviewExpected.trim()" @click="work(()=>reviewCase(row.id,true,row.data.target_kind==='workflow'))">审核通过</el-button>
                <el-button @click="work(()=>reviewCase(row.id,false))">拒绝</el-button>
              </template>
              <el-button v-if="row.kind==='regression' && row.data.state==='approved'" @click="work(()=>runCase(row.id))">执行回归</el-button>
            </template></el-table-column>
            <el-table-column prop="kind" label="证据类型" /><el-table-column prop="id" label="编号" min-width="240" /><el-table-column prop="created_at" label="时间" min-width="160" />
          </PagedTable>
        </el-tab-pane>
      </el-tabs>
    </div>
  </el-drawer>
</template>

<style scoped>
.platform { color: var(--kyen-text); }
.form { max-width: 680px; margin: 18px 0; }
.form .el-select { width: 100%; }
h3 { margin: 22px 0 12px; font-size: 16px; }
pre { max-height: 320px; overflow: auto; padding: 12px; border-radius: 8px; background: var(--kyen-surface-muted, #eef3f9); font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
.privacy { color: var(--kyen-muted); font-size: 12px; }
.gate { display: flex; gap: 10px; margin: 16px 0; }
</style>
