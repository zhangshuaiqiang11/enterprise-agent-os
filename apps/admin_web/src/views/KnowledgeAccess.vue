<script setup lang="ts">
import TablePage from '../components/TablePage.vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import http from '../api/http'
import type { BaseDetail } from '../api/knowledgeBases'

const kinds = { user: '个人', department: '部门', role: '角色' }
interface Rule {
  document_id: string | null
  kind: keyof typeof kinds
  subject: string
  effect: 'allow' | 'deny'
  actions?: ('read' | 'publish' | 'evaluate')[]
}
interface Subject { id: string; name: string }
interface Access {
  users: (Subject & { roles: string[]; is_owner: boolean; can_search: boolean; clearance?: number })[]
  departments: (Subject & { members: string[] })[]
  roles: Subject[]
  rules: Rule[]
  revision: number
  can_organize: boolean
  attributes?: { classification: number; allowed_departments: string[]; expires_at: string | null; allow_external: boolean }
}

const props = defineProps<{ base: BaseDetail }>()
const emit = defineEmits<{ refresh: [] }>()
const access = ref<Access>()
const busy = ref(false)
const failure = ref('')
const scope = ref('')
const kind = ref<Rule['kind']>('user')
const subject = ref('')
const effect = ref<Rule['effect']>('allow')
const actions = ref<NonNullable<Rule['actions']>>(['read'])
const actionNames = { read: '检索', publish: '发布', evaluate: '评估' }
const classification = ref(1)
const allowedDepartments = ref<string[]>([])
const expires = ref('')
const allowExternal = ref(false)
const viewer = ref('')
const department = ref('')
const departmentName = ref('')
const members = ref<string[]>([])
const url = computed(() => '/knowledge/bases/' + encodeURIComponent(props.base.id))
const documents = computed(() => new Map(props.base.documents.map(doc => [
  doc.id, doc.versions.find(v => v.version === doc.active)?.filename ?? doc.name,
])))
const subjects = computed(() => ({
  user: access.value?.users ?? [],
  department: access.value?.departments ?? [],
  role: access.value?.roles ?? [],
}))
const rule = computed<Rule>(() => ({
  document_id: scope.value === 'all' ? null : scope.value,
  kind: kind.value, subject: subject.value, effect: effect.value,
  ...(scope.value === 'all' && actions.value.some(a => a !== 'read') ? { actions: [...actions.value] } : {}),
}))
const existing = computed(() => access.value?.rules.find(item =>
  item.kind === kind.value && item.subject === subject.value && item.document_id === rule.value.document_id,
))
const ready = computed(() => (scope.value === 'all' || documents.value.has(scope.value)) &&
  subjects.value[kind.value].some(item => item.id === subject.value) &&
  (!existing.value || existing.value.effect !== effect.value ||
    [...(existing.value.actions ?? ['read'])].sort().join() !== [...(rule.value.actions ?? ['read'])].sort().join()) &&
  (scope.value !== 'all' || actions.value.length > 0))

function describe(item: Rule) {
  const name = subjects.value[item.kind].find(x => x.id === item.subject)?.name ?? item.subject
  return kinds[item.kind] + ' · ' + name
}

const preview = computed(() => {
  const data = access.value
  const user = data?.users.find(item => item.id === viewer.value)
  if (!data || !user) return []
  const departments = data.departments.filter(item => item.members.includes(user.id)).map(item => item.id)
  const matching = data.rules.filter(item => {
    if (item.kind === 'user') return item.subject === user.id
    if (item.kind === 'department') return departments.includes(item.subject)
    return user.roles.includes(item.subject)
  })
  return props.base.documents.filter(doc => doc.active != null).map(doc => {
    if (!user.can_search) return { doc, allowed: false, reason: '缺少基础检索权限' }
    const attrs = data.attributes
    if (attrs && (user.clearance ?? 1) < attrs.classification)
      return { doc, allowed: false, reason: '密级不足' }
    if (attrs?.expires_at && new Date(attrs.expires_at).getTime() <= Date.now())
      return { doc, allowed: false, reason: '知识库已到期' }
    if (attrs?.allowed_departments.length && !attrs.allowed_departments.some(id => departments.includes(id)))
      return { doc, allowed: false, reason: '部门范围不匹配' }
    if (user.is_owner) return { doc, allowed: true, reason: '知识库负责人' }
    const rules = matching.filter(item => (item.actions ?? ['read']).includes('read') &&
      (!item.document_id || item.document_id === doc.id))
    const winner = rules.find(item => item.effect === 'deny') ?? rules[0]
    const reason = winner ? (winner.document_id ? '文档' : '整库') + ' · ' + describe(winner) : '默认私有'
    return { doc, allowed: winner?.effect === 'allow', reason }
  })
})

function selectDepartment(id: string) {
  const record = access.value?.departments.find(item => item.id === id)
  department.value = record?.id ?? ''
  departmentName.value = record?.name ?? ''
  members.value = [...(record?.members ?? [])]
}

let request = 0
onUnmounted(() => { request++ })

async function load() {
  const token = ++request
  busy.value = true
  failure.value = ''
  try {
    const { data } = await http.get<Access>(url.value + '/access')
    if (token !== request) return
    access.value = data
    const attrs = data.attributes ?? props.base
    classification.value = attrs.classification ?? 1
    allowedDepartments.value = [...(attrs.allowed_departments ?? [])]
    expires.value = attrs.expires_at ? new Date(attrs.expires_at).toISOString().slice(0, 16) : ''
    allowExternal.value = !!attrs.allow_external
    selectDepartment(department.value)
    if (!data.users.some(user => user.id === viewer.value)) viewer.value = ''
  } catch (error) {
    if (token !== request) return
    access.value = undefined
    failure.value = error instanceof Error ? error.message : '权限信息加载失败'
  } finally {
    if (token === request) busy.value = false
  }
}

watch([() => props.base.id, () => props.base.manage], () => {
  request++
  access.value = undefined
  scope.value = subject.value = viewer.value = failure.value = ''
  effect.value = 'allow'
  actions.value = ['read']
  kind.value = 'user'
  selectDepartment('')
  if (props.base.manage) void load()
}, { immediate: true })
function editRule(item: Rule) {
  scope.value = item.document_id ?? 'all'
  kind.value = item.kind
  subject.value = item.subject
  effect.value = item.effect
  actions.value = [...(item.actions ?? ['read'])]
}

async function save(path: 'access' | 'departments' | 'attributes', body: object) {
  if (!props.base.manage || busy.value) return
  const token = ++request
  busy.value = true
  failure.value = ''
  try {
    await http.put(url.value + '/' + path, body)
    if (token !== request) return
    ElMessage.success('知识库设置已保存')
    subject.value = ''
    if (path === 'departments') selectDepartment('')
    emit('refresh')
    await load()
  } catch (error) {
    if (token !== request) return
    failure.value = error instanceof Error ? error.message : '保存失败，请重新加载后再试'
    busy.value = false
  }
}

function saveRule(remove?: Rule) {
  if (!access.value || (!remove && !ready.value)) return
  const rules = access.value.rules.filter(item => item !== (remove ?? existing.value))
  if (!remove) rules.push(rule.value)
  void save('access', { revision: access.value.revision, rules })
}

function saveDepartment() {
  if (!access.value?.can_organize || !departmentName.value.trim()) return
  void save('departments', {
    id: department.value || undefined, name: departmentName.value.trim(), members: members.value,
  })
}

function saveAttributes() {
  if (!access.value) return
  const date = expires.value ? new Date(expires.value + 'Z') : null
  if (date && Number.isNaN(date.getTime())) return
  void save('attributes', { revision: access.value.revision, classification: classification.value,
    allowed_departments: allowedDepartments.value, expires_at: date?.toISOString() ?? null,
    allow_external: allowExternal.value })
}
</script>

<template>
  <section v-if="base.manage" class="access-panel">
    <section class="panel">
      <div class="line">
        <h3>检索权限</h3>
        <el-button text :icon="Refresh" :loading="busy" @click="load">刷新</el-button>
      </div>
      <p>默认仅负责人可见。发布和评估可按整库委派，需同时具有对应角色权限和整库检索授权。文档拒绝规则优先。</p>
      <p v-if="failure" role="alert">{{ failure }}</p>
      <template v-if="access">
        <form class="rule-form" @submit.prevent="saveRule()">
          <el-select v-model="scope" aria-label="授权范围" placeholder="选择整库或单份文档" filterable :disabled="busy">
            <el-option label="整个知识库" value="all" />
            <el-option v-for="doc in base.documents" :key="doc.id" :label="documents.get(doc.id)" :value="doc.id" />
          </el-select>
          <el-select v-model="kind" aria-label="对象类型" :disabled="busy" @change="subject = ''">
            <el-option v-for="(name, id) in kinds" :key="id" :label="name" :value="id" />
          </el-select>
          <el-select v-model="subject" aria-label="授权对象" :placeholder="'选择' + kinds[kind]" filterable :disabled="busy">
            <el-option v-for="item in subjects[kind]" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
          <div class="line">
            <el-radio-group v-model="effect" aria-label="检索权限" :disabled="busy">
              <el-radio-button value="allow">允许</el-radio-button>
              <el-radio-button value="deny">拒绝</el-radio-button>
            </el-radio-group>
            <el-button type="primary" native-type="submit" :disabled="busy || !ready">
              {{ existing ? '更新规则' : '添加规则' }}
            </el-button>
          </div>
          <el-checkbox-group v-if="scope === 'all'" v-model="actions" :disabled="busy" aria-label="授权动作">
            <el-checkbox v-for="(label, key) in actionNames" :key="key" :value="key">{{ label }}</el-checkbox>
          </el-checkbox-group>
        </form>
        <div v-if="access.rules.length" class="scroll">
          <TablePage v-slot="{ rows: pageRows }" :data="access.rules">
            <table>
              <thead><tr><th>生效范围</th><th>对象</th><th>权限</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="item in pageRows" :key="[item.document_id, item.kind, item.subject].join('/')">
                  <td>{{ item.document_id ? documents.get(item.document_id) ?? item.document_id : '整个知识库' }}</td>
                  <td>{{ describe(item) }}</td>
                  <td><el-tag :type="item.effect === 'allow' ? 'success' : 'danger'">{{ item.effect === 'allow' ? '允许' : '拒绝' }}</el-tag>
                    {{ (item.actions ?? ['read']).map(a => actionNames[a]).join('、') }}</td>
                  <td>
                    <el-button link type="primary" :disabled="busy" @click="editRule(item)">编辑</el-button>
                    <el-popconfirm :title="item.effect === 'deny' ? '移除拒绝规则后，其他授权可能生效。确认移除？' : '确认移除这条允许规则？'"
                      width="240" confirm-button-text="移除" cancel-button-text="取消" @confirm="saveRule(item)">
                      <template #reference><el-button link type="danger" :disabled="busy">移除</el-button></template>
                    </el-popconfirm>
                  </td>
                </tr>
              </tbody>
            </table>
          </TablePage>
        </div>
        <p v-else>尚未添加检索规则。</p>
      </template>
    </section>
    <section v-if="access" class="panel">
      <h3>属性策略</h3>
      <p>用户密级必须达到知识库密级。设置部门后仅允许所选部门成员访问。有效期按 UTC 填写。</p>
      <div class="line">
        <span>知识库密级</span>
        <el-select v-model="classification" :disabled="busy">
          <el-option v-for="(label, index) in ['公开', '内部', '机密', '绝密']" :key="index" :label="label" :value="index" />
        </el-select>
      </div>
      <div class="line">
        <span>允许部门</span>
        <el-select v-model="allowedDepartments" multiple clearable filterable :disabled="busy" placeholder="留空表示不限部门">
          <el-option v-for="d in access.departments" :key="d.id" :label="d.name" :value="d.id" />
        </el-select>
      </div>
      <div class="line"><span>到期时间 UTC</span><el-input v-model="expires" type="datetime-local" :disabled="busy" /></div>
      <el-checkbox v-model="allowExternal" :disabled="busy">允许向配置的模型网关发送文档与查询</el-checkbox>
      <el-button type="primary" :loading="busy" @click="saveAttributes">保存属性策略</el-button>
    </section>
    <section v-if="access" class="panel">
      <div class="line">
        <h3>个人可见范围</h3>
        <el-select v-model="viewer" class="person" aria-label="预览用户" clearable filterable placeholder="选择用户" :disabled="busy">
          <el-option v-for="user in access.users" :key="user.id" :value="user.id" :label="user.name" />
        </el-select>
        <strong v-if="viewer">可检索 {{ preview.filter(item => item.allowed).length }} / {{ preview.length }} 份</strong>
      </div>
      <p>仅按当前已保存的规则模拟已发布文档。实际检索时，服务端会再次校验权限。</p>
      <div v-if="viewer && preview.length" class="scroll">
        <TablePage v-slot="{ rows: pageRows }" :data="preview">
          <table>
            <thead><tr><th>已发布文档</th><th>检索</th><th>判定依据</th></tr></thead>
            <tbody>
              <tr v-for="item in pageRows" :key="item.doc.id">
                <td>{{ documents.get(item.doc.id) }} · v{{ item.doc.active }}</td>
                <td><el-tag :type="item.allowed ? 'success' : 'info'">{{ item.allowed ? '允许' : '拒绝' }}</el-tag></td>
                <td>{{ item.reason }}</td>
              </tr>
            </tbody>
          </table>
        </TablePage>
      </div>
    </section>
    <section v-if="access?.can_organize" class="panel">
      <h3>部门成员</h3>
      <p>成员变动会影响本租户中所有使用该部门授权的知识库。移出部门后，个人和角色授权仍可能生效。</p>
      <div class="line">
        <el-select class="compact" :model-value="department || undefined" aria-label="选择部门" filterable
          clearable placeholder="新建部门" :disabled="busy" @change="selectDepartment">
          <el-option v-for="item in access.departments" :key="item.id" :value="item.id" :label="item.name + ' · ' + item.members.length + ' 人'" />
        </el-select>
        <el-input v-model="departmentName" class="compact" aria-label="部门名称" placeholder="部门名称" maxlength="80" :disabled="busy" />
        <el-select v-model="members" class="grow" aria-label="部门成员" multiple :multiple-limit="2000" clearable filterable placeholder="选择部门成员" :disabled="busy">
          <el-option v-for="user in access.users" :key="user.id" :value="user.id" :label="user.name" />
        </el-select>
        <el-popconfirm title="确认保存此部门和完整成员名单？" width="240" confirm-button-text="保存" cancel-button-text="取消" @confirm="saveDepartment">
          <template #reference>
            <el-button :disabled="busy || !departmentName.trim()">{{ department ? '更新部门' : '新建部门' }}</el-button>
          </template>
        </el-popconfirm>
      </div>
    </section>
  </section>
</template>

<style scoped>
.access-panel, .panel { display: grid; gap: 14px; min-width: 0; font-size: 14px; overflow-wrap: anywhere; }
.panel { padding: 18px; grid-template-columns: minmax(0, 1fr); }
h3 { font-size: 16px; }
p { color: var(--kyen-muted); font-size: 13px; line-height: 1.7; }
[role="alert"] { color: #b42318; }
.line { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.rule-form { display: grid; grid-template-columns: minmax(0, 1fr) 100px minmax(0, 1fr) auto; gap: 10px; }
.person { width: min(240px, 100%); }
.compact { flex: 1 1 150px; }
.grow { flex: 2 1 240px; }
.scroll { overflow: auto; max-height: 320px; }
table { width: 100%; min-width: 430px; border-collapse: collapse; font-size: 13px; }
th, td { padding: 10px; text-align: left; border-bottom: 1px solid var(--border); }
th { position: sticky; top: 0; background: #f5f8fc; z-index: 1; }
tr > :first-child { width: 38%; }
@media (max-width: 1100px) { .rule-form { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 700px) { .rule-form { grid-template-columns: minmax(0, 1fr); } }
</style>
