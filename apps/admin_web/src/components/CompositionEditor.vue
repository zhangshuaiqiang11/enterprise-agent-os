<script setup lang="ts">
import PagedTable from './PagedTable.vue'
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { compositionOptions, getComposition, saveComposition, testComposition, releaseComposition,
  type CompositionDefinition, type CompositionDetail, type CompositionOptions, type ReleaseAction } from '../api/catalog'

const props = defineProps<{ id: string; open: boolean }>()
const emit = defineEmits<{ close: []; changed: [] }>()
const defaults = (): CompositionDefinition => ({
  name:'', description:'', tools:[], skills:[], knowledge_ids:[], connector_ids:[], custom_skill_ids:[], user_ids:[], role_codes:[],
  model:null, prompt:'', max_tokens:393216, concurrency:2,
})
const detail = ref<CompositionDetail>()
const options = ref<CompositionOptions>()
const form = ref(defaults())
const mode = ref('capabilities')
const busy = ref(false)
const failed = ref('')
const testText = ref('')
const testAnswer = ref('')
const expectedText = ref('')
const version = ref(1)
const percent = ref(10)
let token=0
const selected = computed(() => detail.value?.versions.find(r=>r.version===version.value))
const dirty = computed(() => JSON.stringify(form.value)!==JSON.stringify(selected.value?.definition))
const valid = computed(() => !!form.value.name.trim() && (mode.value==='model' ? !!form.value.model : !!(form.value.tools.length || form.value.knowledge_ids.length || form.value.connector_ids?.length)))
const isPublic = computed(() => form.value.tools.some(t=>t.startsWith('public_')))
const channels = computed(() => {
  const all=detail.value?.receipts||[];
  return ['stable','canary'].map(mode=>{
    const rows=all.filter(r=>r.mode===mode && String(r.version)===(mode==='stable'?String(detail.value?.active):detail.value?.candidate));
    const times=rows.map(r=>r.metrics.elapsed_ms).sort((a,b)=>a-b);
    return {mode,count:rows.length,success:rows.filter(r=>r.status==='completed').length,p95:times.length?times[Math.ceil(times.length*.95)-1]:null};
  });
});
const status = (s:string) => ({completed:'成功',partial:'部分完成',failed:'失败',denied:'拒绝',skipped:'跳过'}[s] || s)
function select(v:number) {
  version.value=v
  const row=detail.value?.versions.find(r=>r.version===v)
  if(row) {
    form.value=JSON.parse(JSON.stringify(row.definition))
    form.value.connector_ids ||= []
    form.value.custom_skill_ids ||= []
    mode.value=form.value.model ? 'model':'capabilities'
  }
  testAnswer.value=''
}
function updateMode() {
  if (mode.value==='model') {
    form.value.tools=[]; form.value.knowledge_ids=[]; form.value.skills=[]; form.value.connector_ids=[]
  } else { form.value.model=null; form.value.prompt=''; form.value.custom_skill_ids=[] }
}
function setTools() {
  if(!form.value.tools.includes('get_quote')) form.value.skills=[]
}
async function load() {
  const seq=++token
  busy.value=true; failed.value=''; testAnswer.value=''; testText.value=''; expectedText.value=''
  detail.value=undefined; options.value=undefined; form.value=defaults(); mode.value='capabilities'
  try {
    const [choices, item]=await Promise.all([compositionOptions(),props.id ? getComposition(props.id):Promise.resolve(undefined)])
    if(seq!==token) return
    options.value=choices
    detail.value=item
    if(item) select(item.latest)
  } catch(e) { if(seq===token) failed.value='加载失败，请重试。' }
  finally { if(seq===token) busy.value=false }
}
watch(()=>[props.open,props.id],()=>{if(props.open) void load(); else token++},{immediate:true})
async function action(fn:()=>Promise<void>) {
  if(busy.value) return
  busy.value=true;failed.value=''
  try {await fn()} catch(e) { failed.value=e instanceof Error?e.message:'操作失败'; }
  finally {busy.value=false}
}
async function save() {
  await action(async()=>{
    const existing=detail.value
    detail.value=await saveComposition(existing?.id||'',form.value,existing?.revision)
    select(detail.value.latest); emit('changed'); ElMessage.success('已保存不可变草稿')
  })
}
async function test() {
  if(!detail.value || !testText.value.trim() || dirty.value) return
  await action(async()=>{
    const item=detail.value!
    testAnswer.value=''
    const result=await testComposition(item.id,item.revision,version.value,testText.value.trim(),expectedText.value.split("\n").map(t=>t.trim()).filter(Boolean))
    detail.value=result.detail
    testAnswer.value=result.answer
    if(result.passed) ElMessage.success('本版本所有绑定能力执行成功')
    else ElMessage.warning('测试未通过，请检查执行记录')
  })
}
async function release(kind:ReleaseAction) {
  if (!detail.value) return
  const labels={publish:'发布选中版本',rollback:'回滚至选中版本',canary:'开启灰度',disable:'停用 Agent',enable:'恢复 Agent'}
  try {await ElMessageBox.confirm('该操作会改变当前租户的实际可调用版本或状态。',labels[kind],{type:'warning',confirmButtonText:'确定',cancelButtonText:'取消'})} catch {return}
  await action(async()=>{
    const item=detail.value!
    detail.value=await releaseComposition(item.id,item.revision,version.value,kind,kind==='canary'?percent.value:0)
    emit('changed'); ElMessage.success(labels[kind]+'成功')
  })
}
</script>

<template>
  <el-drawer :model-value="open" size="min(860px, 96vw)" title="编排 Agent 资产"
    :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy" @close="emit('close')">
    <div v-loading="busy" class="composition">
      <el-alert v-if="failed" type="error" :title="failed" :closable="false" />
      <el-button v-if="!options && !busy" @click="load">重试</el-button>
      <template v-if="options">
        <div v-if="detail" class="bar">
          <el-tag :type="detail.enabled?'success':'info'">{{ detail.active ? '正式 v'+detail.active : '未发布' }} · {{detail.enabled?'启用':'停用'}}</el-tag>
          <el-tag v-if="detail.candidate" type="warning">灰度 v{{detail.candidate}} · {{detail.canary_percent}}%</el-tag>
          <el-select :model-value="version" style="max-width: 240px" @change="select">
            <el-option v-for="r in detail.versions" :key="r.version" :value="r.version"
              :label="'v'+r.version+' · '+(r.published?'已发布':r.tested?'测试通过':'草稿')" />
          </el-select>
          <el-button link @click="release(detail.enabled?'disable':'enable')">{{detail.enabled?'停用':'恢复'}}</el-button>
        </div>
        <el-form label-position="top" :disabled="busy">
          <div class="two">
            <el-form-item label="Agent 名称" required><el-input v-model="form.name" maxlength="200" /></el-form-item>
            <el-form-item label="并发上限"><el-input-number v-model="form.concurrency" :min="1" :max="4" /></el-form-item>
          </div>
          <el-form-item label="用途与描述"><el-input v-model="form.description" type="textarea" :rows="2" maxlength="1000" /></el-form-item>
          <el-radio-group v-model="mode" @change="updateMode">
            <el-radio-button value="capabilities">能力组合</el-radio-button><el-radio-button value="model">独立模型</el-radio-button>
          </el-radio-group>
          <template v-if="mode==='capabilities'">
            <el-form-item label="已注册 MCP / A2A">
              <el-select v-model="form.connector_ids" multiple filterable :multiple-limit="8"
                :disabled="!!(form.tools.length || form.skills.length || form.knowledge_ids.length)"
                placeholder="选择已授权的外部能力">
                <el-option v-for="c in options.connectors || []" :key="c.id" :value="c.id" :label="c.name" />
              </el-select>
            </el-form-item>
            <el-form-item label="MCP 工具">
              <el-select v-model="form.tools" :disabled="!!form.connector_ids?.length" multiple filterable @change="setTools" placeholder="选择已授权的只读工具">
                <el-option v-for="tool in options.tools" :key="tool.id" :value="tool.id" :label="tool.name+' · '+tool.id" />
              </el-select>
            </el-form-item>
            <el-form-item label="Skill">
              <el-select v-model="form.skills" multiple :disabled="!form.tools.includes('get_quote')" placeholder="报价答复规范">
                <el-option v-for="s in options.skills" :key="s" :value="s" :label="s" />
              </el-select>
            </el-form-item>
            <el-form-item label="知识库">
              <el-select v-model="form.knowledge_ids" :disabled="isPublic || !!form.connector_ids?.length" multiple filterable :multiple-limit="3" placeholder="仅显示本人已授权知识库">
                <el-option v-for="k in options.libraries" :key="k.id" :value="k.id" :label="k.name" />
              </el-select>
            </el-form-item>
            <p class="hint">同层独立查询并行，报价 Skill 等待报价工具成功。公网搜索仅允许单独绑定一个公开搜索工具。</p>
          </template>
          <template v-else>
            <el-alert type="warning" title="用户输入会发送至配置的模型网关。独立模型无业务工具与知识库资料访问权限。" :closable="false" />
            <div class="two">
              <el-form-item label="自定义 Skill">
                <el-select v-model="form.custom_skill_ids" multiple :multiple-limit="3" clearable>
                  <el-option v-for="s in options.custom_skills || []" :key="s.id" :value="s.id" :label="s.name" />
                </el-select>
              </el-form-item>
              <el-form-item label="模型"><el-select v-model="form.model" placeholder="服务端允许的模型"><el-option v-for="m in options.models" :key="m" :value="m" :label="m" /></el-select></el-form-item>
              <el-form-item label="输出 Token 上限"><el-input-number v-model="form.max_tokens" :min="128" :max="393216" /></el-form-item>
            </div>
            <el-form-item label="系统 Prompt"><el-input v-model="form.prompt" type="textarea" :rows="5" maxlength="4000" show-word-limit /></el-form-item>
          </template>
          <el-divider content-position="left">调用授权</el-divider>
          <p class="hint">默认仅创建人有调用资格。新增授权仍需调用者满足每项底层能力和资料权限。</p>
          <div class="two">
            <el-form-item label="授权用户"><el-select v-model="form.user_ids" multiple filterable><el-option v-for="u in options.users" :key="u.id" :value="u.id" :label="u.name" /></el-select></el-form-item>
            <el-form-item label="授权角色"><el-select v-model="form.role_codes" multiple filterable><el-option v-for="r in options.roles" :key="r.id" :value="r.id" :label="r.name" /></el-select></el-form-item>
          </div>
          <el-button type="primary" :disabled="!valid || !dirty" @click="save">保存新版本</el-button>
        </el-form>
        <template v-if="detail">
          <el-divider content-position="left">测试与发布</el-divider>
          <div class="bar">
            <el-tag :type="selected?.tested?'success':'warning'">{{ selected?.tested?'真实测试通过':'待测试' }}</el-tag>
            <span class="hint">先保存，再输入覆盖全部绑定能力的测试任务。</span>
          </div>
          <el-input v-model="testText" type="textarea" :rows="3" maxlength="2000" :disabled="dirty || busy"
            placeholder="例如：查询 quote-001 和 review-001；如绑定知识库，请填写检索问题" />
          <el-input v-model="expectedText" type="textarea" :rows="2" maxlength="1000"
            placeholder="可选断言，每行填写应出现在答案中的证据（最多 5 条）" />
          <div class="bar">
            <el-button :disabled="dirty || !testText.trim() || busy" @click="test">真实测试 v{{version}}</el-button>
            <el-button type="primary" :disabled="dirty || !selected?.tested || busy" @click="release('publish')">发布</el-button>
            <el-button :disabled="dirty || !selected?.published || !selected.tested || busy" @click="release('rollback')">回滚</el-button>
            <el-input-number v-model="percent" :min="1" :max="99" size="small" />
            <el-button :disabled="dirty || !selected?.tested || !detail.active || detail.active===version || busy" @click="release('canary')">灰度发布 {{percent}}%</el-button>
          </div>
          <pre v-if="testAnswer" class="answer">{{ testAnswer }}</pre>
          <el-divider content-position="left">最近执行记录</el-divider>
          <div class="bar">
            <small v-for="c in channels" :key="c.mode">{{c.mode==='stable'?'当前正式版':'当前灰度版'}} · 样本 {{c.count}} · 成功 {{c.success}} · P95 {{c.p95==null?'—':c.p95+' ms'}}</small>
          </div>
          <PagedTable :data="detail.receipts" size="small" empty-text="暂无执行记录">
            <el-table-column type="expand"><template #default="{row}">
              <div class="receipt"><div v-for="n in row.metrics.nodes" :key="n.id">
                {{n.id}} · {{n.capability}} · {{status(n.status)}} · {{ n.elapsed_ms == null ? "未启动" : n.elapsed_ms+" ms" }}
                <span v-if="n.error"> · {{n.error}}</span>
                <span v-if="n.dependencies.length"> · 依赖 {{n.dependencies.join(', ')}}</span>
                <span v-if="n.usage.total_tokens"> · {{n.usage.total_tokens}} tokens</span>
              </div><small v-if="row.metrics.assertions">证据断言 {{row.metrics.matched}} / {{row.metrics.assertions}}</small></div>
            </template></el-table-column>
            <el-table-column prop="version" label="版本" width="75" />
            <el-table-column prop="mode" label="渠道" width="95" />
            <el-table-column label="状态" width="105"><template #default="{row}">{{status(row.status)}}</template></el-table-column>
            <el-table-column label="耗时"><template #default="{row}">{{row.metrics.elapsed_ms}} ms</template></el-table-column>
            <el-table-column label="时间" min-width="155"><template #default="{row}">{{new Date(row.created_at).toLocaleString()}}</template></el-table-column>
          </PagedTable>
        </template>
      </template>
    </div>
  </el-drawer>
</template>
<style scoped>
.composition{display:grid;gap:15px;min-width:0}.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0}.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.el-select{width:100%}.hint{color:var(--kyen-muted);font-size:13px;line-height:1.6}.answer{padding:16px;white-space:pre-wrap;overflow-wrap:anywhere;border:1px solid #dbe4ef;border-radius:8px;background:#f8fafc;font:inherit;line-height:1.65}.receipt{padding:12px 24px;line-height:1.9;color:var(--kyen-text)}@media(max-width:600px){.two{grid-template-columns:1fr}}
</style>
