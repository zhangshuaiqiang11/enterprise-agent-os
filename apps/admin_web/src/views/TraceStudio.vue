<script setup lang="ts">
import PlatformGovernance from "../components/PlatformGovernance.vue";
import ChatComposer from "../components/studio/ChatComposer.vue";

import ChatMessageList from "../components/studio/ChatMessageList.vue";
import ChatExecutionGraph from "../components/studio/ChatExecutionGraph.vue";
import { savedChatProgress } from "../utils/chatProgress";

import ChatSidebar from "../components/studio/ChatSidebar.vue";

import { chatStatus, ago, roles10 } from "../utils/studioChat";

import { useTraceStudio } from "./trace-studio/useTraceStudio";

import { useAuthStore } from "../stores/auth";
import { useRouter } from "vue-router";
import { computed, ref } from "vue";
import { getAgentsApi } from "../api/agents";
import { platform } from "../api/platform";
import { customSkills } from "../api/customSkills";
import http from "../api/http";
import type { ShortcutResource } from "../utils/chatShortcuts";

const platformOpen = ref(false);
const auth = useAuthStore();
const router = useRouter();
const {
  list,
  run,
  selected,
  active,
  busy,
  deleting,
  link,
  graphId,
  graphOptions,
  view,
  pane,
  picked,
  raw,
  draft,
  language,
  humanDraft,
  final,
  labels,
  nodes,
  chatTurnEvents,
  point,
  currentNode,
  sourceNode,
  targetNode,
  threadLabel,
  parsedDraft,
  interrupt,
  runtimeActions,
  full10,
  historyOpen,
  narrow,
  focusPane,
  onChatSubmit,
  canAsk,
  readOnlyNote,
  path,
  pathEvents,
  inspectReply,
  showTurnGraph,
  backToMessage,
  done10,
  jump10,
  planNodes,
  eventPhase,
  eventBrief,
  bars,
  nodeColor,
  planEdges,
  auditOpen,
  auditNode,
  auditRows,
  focusedAudit,
  auditTotal,
  auditLabel,
  showAudit,
  inspectPlan,
  steps,
  mark,
  onGraphChange,
  onThreadChange,
  focus,
  history,
  open,
  submit,
  act,
  resume,
  confirmOption,
  choiceOnly,
  choiceNote,
  retryNode,
  forkNode,
  rerunGraph,
  fresh,
  removeThreads,
  clearThreads,
  is07,
  step07,
  point07,
  rpc07,
  chatQuery,
  chatDraft,
  chatChoices,
  turns,
  visibleTurns,
  visibleThreads,
  liveSteps,
  thinking,
  chatFlying,
  clearChatLocal,
  pickChat,
} = useTraceStudio();

const recordedChatSteps = computed(() => {
  const reply = [...chatTurnEvents.value].reverse().find(e => e.kind === "chat.reply");
  return savedChatProgress(reply?.snapshot?.progress);
});

const shortcutResources = ref<ShortcutResource[]>([]);
let lastDiscovery = 0;
let discovering = false;
async function discoverShortcuts() {
  if(discovering || Date.now()-lastDiscovery<5000) return;
  discovering = true;
  shortcutResources.value=[];
  const identity = auth.user?.user_id;
  try {
    const [agents, libraries, connectors, skills] = await Promise.allSettled([
      getAgentsApi(),
      auth.hasPermission("knowledge:read") ? http.get<{items:{id:string;name:string}[]}>("/knowledge/bases") : Promise.resolve(null),
      platform.registrations(true),
      customSkills.list(true),
    ]);
    if(identity!==auth.user?.user_id) return;
    shortcutResources.value=[
      ...(agents.status==="fulfilled"?agents.value.items.filter(a=>a.id.startsWith("asset-")).map(a=>({id:a.id,name:a.name,kind:"agent" as const})):[]),
      ...(libraries.status==="fulfilled" && libraries.value?libraries.value.data.items.map(k=>({id:k.id,name:k.name,kind:"kb" as const})):[]),
      ...(connectors.status==="fulfilled"?connectors.value.items.filter(c=>c.enabled).map(c=>({id:c.id,name:c.provider+" / "+c.name,kind:"connector" as const})):[]),
      ...(skills.status==="fulfilled"?skills.value.filter(s=>s.enabled).map(s=>({id:s.id,name:s.name,kind:"skill" as const})):[]),
      ...(auth.hasPermission("quote:read") ? [{id:"quote-brief",name:"报价答复 · quote-brief",kind:"skill" as const}] : []),
    ];
    lastDiscovery = Date.now();
  } finally { discovering=false; }
}
function selectThread(id: string) {
  historyOpen.value = false;
  if (id === active.value) return;
  clearChatLocal();
  void open(id);
}
</script>

<template>
  <section class="studio-shell">
    <PlatformGovernance :open="platformOpen" @close="platformOpen=false" />
    <header class="studio-bar">
      <div class="brand">
        <span class="brand-mark">▣</span>

        <b>Studio</b>

        <span class="slash">/</span>

        <select
          v-if="view === 'graph' && run?.mode !== 'chat'"
          :value="graphId"
          @change="onGraphChange"
        >
          <option
            v-for="item in graphOptions"
            :key="item.id"
            :value="item.id"
          >
            {{ item.label }}
          </option>
        </select>

        <div class="tabs">
          <button :class="{ on: view === 'graph' }" @click="showTurnGraph()">
            流程图
          </button>
          <button :class="{ on: view === 'chat' }" @click="backToMessage()">
            对话
          </button>
        </div>
      </div>

      <div class="bar-actions">
        <button v-if="auth.hasPermission('agent:invoke')" class="ghost" @click="platformOpen=true">任务与编排</button>
        <button
          v-if="view === 'chat' && narrow"
          class="ghost"
          @click="historyOpen = !historyOpen"
        >
          对话列表
        </button>
      </div>

      <div v-if="view === 'graph'" class="thread-box">
        <span>Thread</span>

        <select :value="active" :disabled="busy" @change="onThreadChange">
          <option value="" disabled>
            {{ threadLabel }}
          </option>
          <option v-for="row in list" :key="row.id" :value="row.id">
            {{ row.name }} · {{ row.id.slice(0, 8) }} · {{ row.status }}
          </option>
        </select>

        <button class="icon-btn" title="新线程" @click="fresh">+</button>

        <button
          class="ghost"
          @click="
            history();
            if (active) open(active);
          "
        >
          刷新
        </button>

        <small v-if="link">{{ link }}</small>
      </div>
    </header>

    <div v-if="full10 && run" class="line10">
      <b>协作角色 · {{ done10 }}/10</b>
      <progress :value="done10" max="10" aria-label="已完成角色数"></progress>
      <span>{{ chatStatus(run.status) }}</span>
      <template v-if="view === 'graph'">
        <code>{{ run.id }}</code>
        <button class="ghost" @click="jump10(run.rev)">最新事件 #{{ run.rev }} ↗</button>
      </template>
    </div>

    <div v-if="interrupt && view === 'graph' && !is07" class="decide">
      <div>
        <b>{{ roles10[interrupt.node] || interrupt.node }} · 需要你决定</b>
        <p>{{ interrupt.message }}</p>
      </div>
      <div class="chip-row">
        <button
          v-for="option in interrupt.options"
          :key="option.value"
          class="choice"
          :disabled="busy"
          @click="confirmOption(option.value)"
        >
          {{ option.label }}
        </button>
      </div>
      <form v-if="!choiceOnly" class="decide-form" @submit.prevent="resume()">
        <input
          v-model="humanDraft"
          :disabled="busy"
          placeholder="也可以直接输入你的决定"
        />
        <button class="submit" :disabled="busy || !humanDraft.trim()">确认</button>
      </form>
    </div>

    <div v-if="narrow && view === 'graph' && !is07" class="pane-switch">
      <button :class="{ on: focusPane === 'main' }" @click="focusPane = 'main'">流程图</button>
      <button :class="{ on: focusPane === 'trace' }" @click="focusPane = 'trace'; pane = 'trace'">过程</button>
    </div>
    <!-- Day04-07 移交运行观测 -->
    <!-- ================================================= -->

    <section v-if="is07 && run && view === 'graph'" style="overflow: auto; padding: 20px">
      <h2>多 Agent 协作与控制权移交</h2>
      <button v-if="path" class="ghost" @click="backToMessage">返回原消息</button>

      <p>第 07 课 · {{ run.name }} · {{ run.status }} · rev {{ run.rev }}</p>

      <p>Trace {{ run.id }} · Request {{ run.request }}</p>

      <!-- 当前业务状态 -->

      <div
        style="
          display: flex;
          gap: 24px;
          flex-wrap: wrap;
          background: white;
          padding: 18px;
          border-radius: 12px;
          margin: 16px 0;
        "
      >
        <div>
          <small>当前负责人</small>
          <h3>{{ run.state.owner || "—" }}</h3>
        </div>

        <div>
          <small>申请内存</small>
          <h3>{{ run.state.ram || "—" }} GB</h3>
        </div>

        <div>
          <small>员工选择</small>
          <h3>{{ run.state.choice || "—" }}</h3>
        </div>

        <div>
          <small>最终方案</small>
          <h3>{{ run.state.plan || "—" }}</h3>
        </div>
      </div>

      <!-- 人工干预 -->

      <div
        v-if="run.status === 'waiting_input'"
        style="
          background: #fff7ed;
          border: 1px solid #fdba74;
          border-radius: 12px;
          padding: 18px;
          margin-bottom: 16px;
        "
      >
        <h3>等待人工回复</h3>

        <p>{{ run.state.question }}</p>

        <button
          v-for="(label, code) in {
            loan: '先借 16G',
            wait: '等待 32G',
          }"
          :key="code"
          class="ghost"
          :disabled="busy"
          style="margin-right: 12px"
          @click="confirmOption(String(code))"
        >
          {{ label }}
        </button>
      </div>

      <!-- 最终答案 -->

      <h3>{{ run.state.answer }}</h3>

      <!-- 节点时间线 -->

      <div style="background: white; padding: 18px; border-radius: 12px">
        <h3>执行时间线</h3>

        <button class="ghost" @click="step07 = null">跟随最新事件</button>

        <div style="display: flex; flex-wrap: wrap; gap: 8px; margin: 16px 0">
          <button
            v-for="e in pathEvents" :id="'evt10-' + e.seq"
            :key="e.seq"
            class="ghost"
            :style="{
              background: point07?.seq === e.seq ? '#bfdbfe' : 'white',
            }"
            @click="step07 = e.seq"
          >
            {{ e.seq }}
            · {{ e.node }} · {{ e.kind }} · {{ e.snapshot.owner }}
          </button>
        </div>
      </div>

      <!-- 当前选中节点 -->

      <div
        v-if="point07"
        style="
          margin-top: 16px;
          background: white;
          padding: 18px;
          border-radius: 12px;
        "
      >
        <h3>节点详情</h3>

        <p>
          第 {{ point07.seq }} 步 · {{ point07.status }} · 负责人
          {{ point07.snapshot.owner || "—" }}
        </p>

        <p>工单 {{ point07.snapshot.ticket || "—" }}</p>

        <h3>远程 Agent 调用</h3>

        <p v-if="!rpc07(point07).length">本事件没有远程调用记录</p>

        <div
          v-for="(x, i) in rpc07(point07)"
          :key="i"
          style="
            background: #f1f5f9;
            padding: 12px;
            margin: 8px 0;
            border-radius: 8px;
          "
        >
          <strong> {{ x.op }} → HTTP {{ x.http }} </strong>

          <span v-if="x.replay" style="color: #059669; margin-left: 12px">
            命中幂等记录
          </span>

          <p>Task ID · {{ x.task }}</p>
        </div>

        <h3>完整状态快照</h3>

        <pre
          style="
            white-space: pre-wrap;
            overflow-wrap: anywhere;
            background: #0f172a;
            color: #e2e8f0;
            padding: 18px;
            border-radius: 10px;
          "
          >{{ JSON.stringify(point07, null, 2) }}</pre
        >
      </div>
    </section>

    <!-- 保留原有 Studio 页面 -->

    <div
      v-else
      class="studio-body"
      :class="{
        'is-chat': view === 'chat',
        'show-trace': narrow && view === 'graph' && focusPane === 'trace',
        'history-open': historyOpen,
      }"
    >
      <ChatSidebar
        v-if="view === 'chat'"
        v-model:query="chatQuery"
        :threads="visibleThreads"
        :active="active"
        :busy="deleting"
        :open="historyOpen"
        @create="fresh(); historyOpen = false"
        @select="selectThread"
        @remove="removeThreads"
        @clear="clearThreads"
      />

      <div class="studio-left" :class="{ 'is-chat': view === 'chat' }">
        <!-- ========================================= -->
        <!-- 动态 Planner DAG -->
        <!-- ========================================= -->

        <ChatExecutionGraph v-if="view === 'graph' && thinking && liveSteps.length" :steps="liveSteps" :complete="false" />
        <div
          v-else-if="view === 'graph' && graphId === 'plan' && run?.mode === 'plan'"
          class="graph-pane"
          style="overflow: auto"
        >
          <svg
            :viewBox="'0 0 480 ' + Math.max(448, ...planNodes.map(n => n.y + 48))"
            width="100%"
            style="min-width: 360px; max-width: 620px; display:block; margin:auto; height:auto"
          >
            <!-- 箭头定义 -->

            <defs>
              <marker
                id="arrowPlan"
                markerWidth="8"
                markerHeight="8"
                refX="7"
                refY="4"
                orient="auto"
              >
                <path d="M0 0 L8 4 L0 8Z" fill="#64748b" />
              </marker>
            </defs>

            <!-- 动态依赖连线 -->

            <line
              v-for="{ a, b } in planEdges"
              :key="a.id + b.id"
              :class="{flow10: b.status === 'running' && a.status === 'completed'}"
              :x1="a.x"
              :y1="a.y + 26"
              :x2="b.x"
              :y2="b.y - 27"
              stroke="#64748b"
              marker-end="url(#arrowPlan)"
            />

            <!-- 动态节点 -->

            <g
              v-for="n in planNodes"
              :key="n.id"
              :transform="'translate(' + n.x + ',' + n.y + ')'"
              style="cursor: pointer"
              text-anchor="middle"
              @click="inspectPlan(n.id)"
            >
              <rect
                x="-94"
                y="-26"
                width="188"
                height="52"
                rx="10"
                :stroke="point?.node === n.id ? '#0f766e' : '#94a3b8'"
                :stroke-width="point?.node === n.id ? 3 : 1"
                :fill="nodeColor(n.status)"
              />

              <text y="-3">
                {{ full10 ? roles10[n.id] || n.id : n.id }}
              </text>

              <text y="15" font-size="12">
                {{ full10 ? n.id + " · " : "" }}{{ n.status }}
              </text>
            </g>
          </svg>
        </div>
        <ChatExecutionGraph v-else-if="view === 'graph' && run?.mode === 'chat' && recordedChatSteps.length"
          :steps="recordedChatSteps" />
        <div v-else-if="view === 'graph'" class="graph-pane">
          <p v-if="run?.mode === 'chat'" class="graph-legacy-hint">此历史记录没有保存详细执行事件，以下展示已记录的对话节点。</p>
          <div class="graph-tools">
            <span>Memory</span>
            <span>Interrupts</span>
          </div>

          <div class="graph-canvas">
            <div
              v-for="(node, index) in nodes"
              :key="node.id"
              class="graph-step"
            >
              <button
                class="gnode"
                :class="[
                  node.kind,
                  mark(run, node.id),
                  { picked: picked === node.id },
                ]"
                @click="focus(node.id)"
              >
                {{ node.label }}
              </button>

              <i v-if="index < nodes.length - 1" class="edge" />
            </div>
          </div>

          <aside v-if="currentNode" class="inspect">
            <b>{{ currentNode.label }}</b>

            <p v-if="sourceNode">
              Source
              <em>{{ sourceNode.label }}</em>
            </p>

            <p v-if="targetNode">
              Target
              <em>{{ targetNode.label }}</em>
            </p>

            <div class="inspect-actions">
              <span>Interrupt Before</span>
              <span>Interrupt After</span>
            </div>
          </aside>
        </div>

        <div v-else class="chat-pane">
          <ChatMessageList
            ref="chatList"
            :messages="visibleTurns"
            :total="turns.length"
            :thinking="thinking"
            :steps="liveSteps"
            :run-id="run?.id"
            :rev="run?.rev"
            :is-plan="graphId === 'plan'"
            :empty-hint="'直接说要办的事，比如对账、入职、审批或专利规划。不用先选模块。'"
            :can-audit="run?.mode === 'plan' && auditRows.length > 0"
            @jump="run && jump10(run.rev)"
            @path="inspectReply"
            @audit="showAudit()"
          />
          <button
            v-if="run?.mode === 'plan' && run.status === 'running'"
            class="ghost"
            :disabled="busy"
            @click="act('cancel')"
          >
            取消规划
          </button>
          <div v-if="canAsk" class="follow-panel">
            <div class="follow-caption">
              <b>追问本次入职</b>
              <span>只查记录 · 新需求请点新对话</span>
            </div>
            <div class="follow-options">
              <button v-for="q in (full10 ? ['我上次选了什么？', '设备办到哪了？', '为什么要等32G？'] : ['岗位和职级', '本次办理范围', '账号进度'])"
                :key="q" type="button" :disabled="busy"
                @click="chatDraft = q">{{ q }}</button>
            </div>
          </div>
          <ChatComposer
            v-model="chatDraft"
            :choices="chatChoices"
            :notice="choiceOnly ? choiceNote : readOnlyNote"
            :busy="busy || chatFlying || deleting"
            :threads="!run || run.mode === 'chat' ? list : undefined"
            :permissions="auth.user?.permissions"
            :resources="shortcutResources"
            @discover="discoverShortcuts"
            :active="active"
            :placeholder="!run || run.mode === 'chat' ? '说说要办的事，输入 @ 查会话或选操作' : '直接说要办的事，Shift+Enter 换行'"
            @history="selectThread"
            @catalog="router.push($event)"
            @submit="onChatSubmit"
            @pick="pickChat"
          />
        </div>

        <div v-if="view === 'graph' && graphId !== 'plan' && run?.mode !== 'chat'" class="input-pane">
          <div class="input-head">
            <b>Input</b>

            <button class="ghost" @click="raw = !raw">
              {{ raw ? "View Rendered" : "View JSON" }}
            </button>
          </div>

          <textarea
            v-if="raw"
            v-model="draft"
            spellcheck="false"
            :disabled="busy"
          />

          <pre v-else>{{ parsedDraft }}</pre>

          <div class="input-foot">
            <label>
              JSON
              <select v-model="language">
                <option value="zh-CN">zh-CN</option>
                <option value="en-US">en-US</option>
              </select>
            </label>

            <div class="input-actions">
              <button class="submit" :disabled="busy" @click="submit">
                {{ busy ? "Running" : "Submit" }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <aside v-if="view === 'graph'" class="studio-right">
        <div class="right-head">
          <div class="tabs">
            <button
              :class="{ on: pane === 'interact' }"
              v-if="graphId !== 'plan' || run?.mode === 'chat'"
              @click="pane = 'interact'"
            >
              节点
            </button>
            <button
              v-if="graphId === 'plan' && run?.mode === 'plan'"
              :class="{ on: auditOpen }"
              @click="showAudit()"
            >
              上下文
            </button>
            <button
              :class="{ on: pane === 'trace' && !auditOpen }"
              @click="
                pane = 'trace';
                auditOpen = false;
              "
            >
              过程
            </button>
          </div>

          <span
            class="turn"
            :class="{ live: run && !final.includes(run.status) }"
          >
            {{ path ? '#' + path.start + '–' + path.end : run ? 'REV ' + run.rev : 'READY' }}
          </span>
        </div>

        <div
          v-if="graphId === 'plan' && auditOpen"
          class="right-body governance"
        >
          <p v-if="!auditRows.length" class="empty">
            {{
              run
                ? "这条记录暂无上下文审计数据。请检查后端版本或等待规划完成。"
                : "提交入职规划后，在这里检查各节点的输入和预算。"
            }}
          </p>
          <template v-else-if="focusedAudit">
            <header class="gov-head">
              <div>
                {{ run?.state.live ? "已报告用量" : "离线模拟 · 无模型调用" }}
                <b
                  >{{ run?.state.live ? auditTotal.used : 0 }}
                  <small>/ {{ run?.state.token_budget ?? "—" }} Token</small></b
                >
              </div>
              <span>输入估算合计 {{ auditTotal.estimated }}</span>
            </header>
            <div class="gov-meter">
              <i
                :style="{
                  width:
                    Math.min(
                      100,
                      (100 * auditTotal.used) /
                        Math.max(1, Number(run?.state.token_budget ?? 1))
                    ) + '%',
                }"
              />
            </div>
            <p v-if="auditTotal.missing || auditTotal.blocked" class="gov-warn">
              {{ auditTotal.blocked }} 个预算拦截 ·
              {{ auditTotal.missing }} 个用量未知，未计入实报
            </p>
            <nav aria-label="选择审计节点">
              <button
                v-for="r in auditRows"
                :key="r.e.node"
                :aria-pressed="focusedAudit.e.node === r.e.node"
                @click="auditNode = r.e.node"
              >
                {{ r.e.node }}
              </button>
            </nav>
            <div class="gov-title">
              <strong>{{ focusedAudit.e.node }}</strong>
              <button
                @click="
                  selected = focusedAudit.e.seq;
                  auditOpen = false;
                "
              >
                事件 #{{ focusedAudit.e.seq }} ↗
              </button>
            </div>
            <p v-if="focusedAudit.frame?.error" class="gov-warn">
              {{ focusedAudit.frame.error }}
            </p>
            <p v-if="focusedAudit.frame?.blocked_by">
              上游未完成 · {{ focusedAudit.frame.blocked_by.join("、") }}
            </p>
            <template v-if="focusedAudit.a && focusedAudit.t">
              <section
                v-for="group in [
                  { label: '已准入字段', data: focusedAudit.a.fields },
                  { label: '已过滤字段', data: focusedAudit.a.filtered },
                  { label: '可选目录项', data: focusedAudit.a.options },
                ]"
                :key="group.label"
              >
                <b>{{ group.label }}</b>
                <div>
                  <span v-for="key in group.data" :key="key">{{ key }}</span>
                  <small v-if="!group.data.length">无</small>
                </div>
              </section>
              <section>
                <b>独立记忆</b>
                <p>
                  {{
                    auditLabel[focusedAudit.a.memory] ?? focusedAudit.a.memory
                  }}
                </p>
                <small v-if="focusedAudit.a.memory !== 'none'"
                  >租户 / 用户 / 环境 / 岗位 / {{ focusedAudit.e.node }}</small
                >
              </section>
              <section>
                <b
                  >Token 配额 ·
                  {{
                    auditLabel[focusedAudit.t.mode] ?? focusedAudit.t.mode
                  }}</b
                >
                <dl>
                  <dt>节点限额</dt>
                  <dd>{{ focusedAudit.t.limit }}</dd>
                  <dt>输入估算</dt>
                  <dd>{{ focusedAudit.t.estimate ?? "—" }}</dd>
                  <dt>输出上限</dt>
                  <dd>{{ focusedAudit.t.cap ?? "—" }}</dd>
                  <dt>实报输入 / 输出</dt>
                  <dd>
                    {{ focusedAudit.t.input ?? "—" }} /
                    {{ focusedAudit.t.output ?? "—" }}
                  </dd>
                </dl>
              </section>
            </template>
          </template>
        </div>
        <div
          v-else-if="pane === 'interact' && graphId !== 'plan'"
          class="right-body"
        >
          <p v-if="!run" class="empty">
            在左侧输入 JSON 并 Submit，即可看到节点资料和执行过程。
          </p>

          <section
            v-for="step in steps"
            :id="'step-' + step.id"
            :key="step.id"
            class="step"
            :class="{ picked: picked === step.id }"
            @click="focus(step.id)"
          >
            <small>{{ ago(step.at) }}</small>

            <header>
              <i :data-state="step.status" />
              <b>{{ step.id }}</b>
            </header>

            <dl v-for="field in step.fields" :key="field.key">
              <dt>{{ ({ source_plan: '资料来源计划', source_results: '各来源结果', database_trace_id: '数据库审计编号' } as Record<string, string>)[field.key] || field.key }}</dt>
              <dd>{{ field.value }}</dd>
            </dl>
          </section>
        </div>

        <div v-else class="right-body">
          <div v-if="path" class="source-toolbar">
            <b>本条消息依据 · {{ pathEvents.length }} 个事件</b>
            <button type="button" class="ghost" @click="backToMessage">返回原消息</button>
            <button type="button" class="ghost" @click="path = undefined">全部事件</button>
          </div>
          <p v-if="run" class="trace-meta">
            运行状态 · {{ chatStatus(run.status) }} · rev {{ run.rev }}
            <small>记录 {{ run.id.slice(0, 8) }}</small>
          </p>
          <!-- ===================================== -->
          <!-- Agent并发执行时间瀑布图 -->
          <!-- ===================================== -->

          <div v-if="!path && run?.mode === 'plan' && bars.length">
            <b> 各分支用时 · ms </b>

            <button
              v-for="b in bars"
              :key="b.seq"
              class="trace-item"
              style="display: block; width: 100%"
              @click="selected = b.seq"
            >
              {{ b.id }}

              ·

              {{ b.start }}–{{ b.end }}

              ·

              {{ b.end - b.start }} ms

              <span
                style="display: block; background: #edf2f7; margin-top: 5px"
              >
                <i
                  :style="{
                    display: 'block',

                    height: '7px',

                    minWidth: '2px',

                    marginLeft: b.left,

                    width: b.width,

                    background: b.failed ? '#dc2626' : '#0f766e',
                  }"
                />
              </span>
            </button>
          </div>
          <button
            v-for="event in pathEvents"
            :key="event.seq"
            :id="'evt10-' + event.seq"
            class="trace-item"
            :class="{ picked: point?.seq === event.seq }"
            @click="selected = event.seq"
          >
            {{ event.seq }} · {{ event.node }} · {{ event.kind }}
            <small>
              {{ eventPhase(event) }}
            </small>
          </button>

          <section v-if="point" class="event-brief">
            <b>#{{ point.seq }} · {{ eventBrief(point).node }}</b>
            <small class="ref-line">Span {{ point.span }} · {{ point.kind }}</small>
            <small class="ref-line">Request {{ run?.request }}</small>
            <p>{{ eventBrief(point).phase }}</p>
            <p v-if="eventBrief(point).message">{{ eventBrief(point).message }}</p>
            <details>
              <summary>原始记录</summary>
              <pre>{{ JSON.stringify(point, null, 2) }}</pre>
            </details>
          </section>
        </div>

        <div v-if="run" class="intervene">
          <div v-if="interrupt && view !== 'graph'" class="interrupt-box">
            <b>{{ interrupt.node }} · 需要人工介入</b>

            <p>{{ interrupt.message }}</p>

            <div class="chip-row">
              <button
                v-for="option in interrupt.options"
                :key="option.value"
                class="ghost"
                :disabled="busy"
                @click="confirmOption(option.value)"
              >
                {{ option.label }}
              </button>
            </div>

            <textarea
              v-if="!choiceOnly"
              v-model="humanDraft"
              :disabled="busy"
              placeholder="请补充岗位信息"
            />

            <button v-if="!choiceOnly" class="submit" :disabled="busy" @click="resume()">
              Resume
            </button>
          </div>

          <div v-if="run.mode === 'plan'">
            <button
              v-if="run.status === 'running'"
              class="ghost"
              :disabled="busy"
              @click="act('cancel')"
            >
              取消规划
            </button>
          </div>

          <div v-else class="node-ops">
            <button class="ghost" :disabled="busy" @click="retryNode">
              从此节点重试
            </button>

            <button class="ghost" :disabled="busy" @click="forkNode">
              Fork
            </button>

            <button class="ghost" :disabled="busy" @click="rerunGraph">
              重跑
            </button>

            <button
              v-for="action in runtimeActions"
              :key="action"
              class="ghost"
              :disabled="busy"
              @click="act(action)"
            >
              {{ labels[action] }}
            </button>
          </div>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped src="./trace-studio/TraceStudio.css"></style>
