<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from "vue";

import { ElMessage, ElMessageBox } from "element-plus";

import http, { getAccessToken } from "../api/http";

import { invokeAgentApi } from "../api/agents";

import { getReviewsApi, submitDecisionApi } from "../api/reviews";

import { useAuthStore } from "../stores/auth";

type Row = {
  id: string;
  name: string;
  status: string;
};

type Point = {
  seq: number;
  node: string;
  kind: string;
  actor: string;
  at: string;
  begin: string;
  status: string;
  span: string;
  parent: string;
  snapshot: Record<string, unknown>;
};

type Run = Row & {
  mode: string;
  request: string;
  rev: number;
  events: Point[];

  state: {
    thread?: string;
    pos: number;
    skipped?: string[];
    [key: string]: unknown;
  };
};

type GraphKind = "start" | "node" | "end";

type GraphNode = {
  id: string;
  label: string;
  kind: GraphKind;
};

type Field = {
  key: string;
  value: string;
};

type Step = {
  id: string;
  at: string;
  fields: Field[];
  status: string;
};

const auth = useAuthStore();

const list = ref<Row[]>([]);

const run = ref<Run>();

const selected = ref(0);

const active = ref("");

const busy = ref(false);

const link = ref("");

const graphId = ref("secure-review");

const view = ref<"graph" | "chat">("chat");

const chatQuery = ref("");

const threadIndex = ref<Record<string, string>>({});

const pane = ref<"interact" | "trace">("interact");

const picked = ref("prepare_review");

const raw = ref(true);

const draft = ref('{\n  "review_id": "review-001"\n}');

const language = ref<"zh-CN" | "en-US">("zh-CN");

const humanDraft = ref("");

const chatDraft = ref("");

const localTurns = ref<ChatMessage[]>([]);

const chatAsk = ref<{
  body: string;
  options: InterruptOption[];
} | null>(null);

const pendingRole = ref("");

const applyingRole = ref(false);

const autoRoleRuns = ref<Record<string, true>>(
  JSON.parse(sessionStorage.getItem("studio_auto_role") || "{}")
);

const chatNote = ref(0);

const chatStream = ref<HTMLElement>();

const labNodes = [
  "岗位确认",
  "设备选型 Skill",
  "库存工具",
  "采购审批",
  "生成建议",
];

const graphs: Record<string, GraphNode[]> = {
  plan: [],
  "secure-review": [
    { id: "__start__", label: "__start__", kind: "start" },
    { id: "prepare_review", label: "prepare_review", kind: "node" },
    { id: "human_review", label: "human_review", kind: "node" },
    { id: "__end__", label: "__end__", kind: "end" },
  ],

  "patent-planner": [
    { id: "__start__", label: "__start__", kind: "start" },
    { id: "patent-planner", label: "patent-planner", kind: "node" },
    { id: "__end__", label: "__end__", kind: "end" },
  ],

  lab: [
    { id: "__start__", label: "__start__", kind: "start" },
    ...labNodes.map((name) => ({
      id: name,
      label: name,
      kind: "node" as const,
    })),
    { id: "__end__", label: "__end__", kind: "end" },
  ],
};

const samples: Record<string, string> = {
  plan: JSON.stringify(
    {
      text: "前端新人入职，给出设备、账号和知识库建议",
      live: false,
      concurrency: 2,
      scenario: "normal",
    },
    null,
    2
  ),
  "secure-review": '{\n  "review_id": "review-001"\n}',

  "patent-planner": '{\n  "topic": "固态电池电解质"\n}',

  lab: '{\n  "mode": "normal"\n}',
};

const final = [
  "completed",
  "partial",
  "failed",
  "rejected",
  "denied",
  "cancelled",
];
const labels: Record<string, string> = {
  frontend: "前端 · 16GB",
  design: "设计 · 32GB",
  approve: "批准",
  reject: "驳回",
  pause: "暂停",
  resume: "继续",
  step: "立即推进",
  cancel: "取消任务",
};

const nodes = computed(() => graphs[graphId.value] || graphs["secure-review"]);

const point = computed(
  () => run.value?.events[(selected.value || run.value.rev) - 1]
);

const currentNode = computed(
  () =>
    nodes.value.find((item) => item.id === picked.value) ||
    nodes.value[1] ||
    nodes.value[0]
);

const sourceNode = computed(() => {
  const index = nodes.value.findIndex(
    (item) => item.id === currentNode.value?.id
  );

  return index > 0 ? nodes.value[index - 1] : undefined;
});

const targetNode = computed(() => {
  const index = nodes.value.findIndex(
    (item) => item.id === currentNode.value?.id
  );

  return index >= 0 ? nodes.value[index + 1] : undefined;
});

const threadLabel = computed(() => run.value?.id || "未开始");

const parsedDraft = computed(() => {
  try {
    return JSON.stringify(JSON.parse(draft.value), null, 2);
  } catch {
    return draft.value;
  }
});

type InterruptOption = {
  label: string;
  value: string;
};

type Interrupt = {
  node: string;
  message: string;
  options: InterruptOption[];
};

const interrupt = computed<Interrupt | null>(() => {
  const r = run.value;

  if (!r || r.mode === "handoff" || final.includes(r.status)) {
    return null;
  }

  const stored = r.state.interrupt;

  if (stored && typeof stored === "object" && !Array.isArray(stored)) {
    const item = stored as Record<string, unknown>;

    const options = Array.isArray(item.options)
      ? item.options.map((option) => {
          if (option && typeof option === "object" && "value" in option) {
            const row = option as Record<string, unknown>;
            return {
              label: String(row.label || row.value),
              value: String(row.value),
            };
          }

          return {
            label: String(option),
            value: String(option),
          };
        })
      : [];

    return {
      node: String(item.node || ""),
      message: String(item.message || "需要人工介入"),
      options,
    };
  }

  if (
    r.mode === "live" &&
    r.status === "waiting_approval" &&
    auth.canReview &&
    r.name === "secure-review" &&
    r.state.thread
  ) {
    return {
      node: "human_review",
      message:
        "请确认是否批准。可选择建议项，也可以直接输入批准、驳回或补充说明。",
      options: [
        { label: "批准", value: "approve" },
        { label: "驳回", value: "reject" },
      ],
    };
  }

  if (r.mode !== "live" && r.status === "waiting_input") {
    return {
      node: "岗位确认",
      message: "请确认岗位。可选择建议项，也可以直接输入。",
      options: [
        { label: "前端 · 16GB", value: "frontend" },
        { label: "设计 · 32GB", value: "design" },
        { label: "HR", value: "HR" },
        { label: "HRBP", value: "HRBP" },
      ],
    };
  }

  if (r.mode !== "live" && r.status === "waiting_approval" && auth.canReview) {
    return {
      node: "采购审批",
      message:
        "请确认是否批准。可选择建议项，也可以直接输入批准、驳回或补充说明。",
      options: [
        { label: "批准", value: "approve" },
        { label: "驳回", value: "reject" },
      ],
    };
  }

  return null;
});

const runtimeActions = computed(() => {
  const r = run.value;

  if (!r || r.mode === "live" || final.includes(r.status)) {
    return [];
  }

  if (r.status === "running") {
    return ["pause", "step", "cancel"];
  }

  if (r.status === "paused") {
    return ["resume", "cancel"];
  }

  if (r.status === "waiting_input" || r.status === "waiting_approval") {
    return ["cancel"];
  }

  return [];
});

const chatUserKinds = new Set([
  "frontend",
  "design",
  "input",
  "approve",
  "reject",
]);

type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  title: string;
  body: string;
  time: string;
};

function interruptPrompt(event: Point) {
  const interrupt = event.snapshot?.interrupt;

  if (interrupt && typeof interrupt === "object" && !Array.isArray(interrupt)) {
    const message = String(
      (interrupt as Record<string, unknown>).message || ""
    );

    if (message) {
      return message;
    }
  }

  if (event.status === "waiting_input" || event.node === "岗位确认") {
    return "请选择你的岗位。可选前端、设计、HR、HRBP，也可以直接输入其他岗位。";
  }

  if (
    event.status === "waiting_approval" ||
    event.node === "采购审批" ||
    event.node === "human_review"
  ) {
    return "请确认是否批准。可以直接回复批准、驳回或补充说明。";
  }

  return "";
}

function isChatUser(event: Point) {
  if (chatUserKinds.has(event.kind)) {
    return true;
  }

  return event.kind === "resume" && Boolean(event.snapshot?.decision);
}

function userChatBody(event: Point) {
  const state = event.snapshot || {};

  if (
    event.kind === "input" ||
    event.kind === "frontend" ||
    event.kind === "design"
  ) {
    if (state.decision) {
      const comment = String(state.comment || "");

      if (comment && !["approve", "reject"].includes(comment.toLowerCase())) {
        return comment;
      }

      return state.decision === "approve" ? "批准" : "驳回";
    }

    const role = String(
      state.role_input || state.comment || state.role || event.kind
    );

    if (role === "frontend") {
      return "前端";
    }

    if (role === "design") {
      return "设计";
    }

    return role;
  }

  const decision = String(state.decision || event.kind);

  if (decision === "approve" || event.kind === "approve") {
    return String(state.comment || "批准");
  }

  if (decision === "reject" || event.kind === "reject") {
    return String(state.comment || "驳回");
  }

  return String(state.comment || state.role_input || "已回复");
}

const roleChoices: InterruptOption[] = [
  { label: "前端 · 16GB", value: "frontend" },
  { label: "设计 · 32GB", value: "design" },
  { label: "HR", value: "HR" },
  { label: "HRBP", value: "HRBP" },
];

function spokenRole(text: string) {
  const matched = text.match(
    /(?:我就是|我是|岗位是|职位是|我担任|我做)\s*([^，,。！？?\n]+)/
  );

  if (!matched) {
    return "";
  }

  return matched[1]
    .replace(/(?:需要|想要|想问|请问).*$/, "")
    .replace(/[的呢啊呀吧\s]+$/, "")
    .trim();
}

function canonicalRole(role: string) {
  const low = role.toLowerCase();

  if (low === "hrbp" || role.toUpperCase().includes("HRBP")) {
    return "HRBP";
  }

  if (low === "hr" || role === "人事" || role === "人力资源") {
    return "HR";
  }

  if (role.includes("前端")) {
    return "frontend";
  }

  if (role.includes("设计")) {
    return "design";
  }

  return role;
}

function roleLabel(role: string) {
  if (role === "frontend") {
    return "前端";
  }

  if (role === "design") {
    return "设计";
  }

  return role || "未说明";
}

function deviceAdvice(state: Record<string, unknown>) {
  const role = roleLabel(String(state.role_input || state.role || ""));

  const ram = state.ram;

  const skill = String(state.skill || "device-v1");

  const device = ram ? `${skill}，内存 ${ram} GB` : skill;

  const reason =
    role.includes("设计") || ram === 32
      ? "设计类岗位按 32GB 配置。"
      : "这个岗位按标准办公配置。";

  const result = String(state.result || "");

  if (result === "预约领用" || state.stock === true) {
    return [
      `按岗位「${role}」，建议设备是 ${device}。`,
      reason,
      "你现在要做的是预约领用，不需要采购审批。",
      "需要准备的资料：使用人姓名和岗位。岗位已按你刚才说的记下。",
    ].join("");
  }

  if (result === "建议采购" || state.stock === false) {
    return [
      `按岗位「${role}」，建议设备是 ${device}。`,
      reason,
      "当前没有库存，下一步要提交采购审批。",
      "需要准备的资料：岗位、配置需求和审批说明。",
    ].join("");
  }

  return `按岗位「${role}」，建议设备是 ${device}。${reason}`;
}

function readChatIntent(text: string) {
  const raw = text.trim();

  const low = raw.toLowerCase();

  const said = spokenRole(raw);

  if (said) {
    return {
      kind: "role" as const,
      value: canonicalRole(said),
    };
  }

  const asks = /[？?]|怎么|如何|什么|请问|咨询|问一下|政策/.test(raw);

  const mentionsHr = /(^|[^a-z])hrbp?([^a-z]|$)|人事|人力资源/i.test(raw);

  if (asks && mentionsHr) {
    return {
      kind: "question" as const,
      value: raw,
    };
  }

  if (["hrbp"].includes(low)) {
    return { kind: "role" as const, value: "HRBP" };
  }

  if (["hr", "人事", "人力资源"].includes(low)) {
    return { kind: "ambiguous" as const, value: raw };
  }

  if (
    ["frontend", "前端", "前端工程师"].includes(low) ||
    raw.includes("前端")
  ) {
    return { kind: "role" as const, value: "frontend" };
  }

  if (["design", "设计", "设计师"].includes(low) || raw.includes("设计")) {
    return { kind: "role" as const, value: "design" };
  }

  return { kind: "plain" as const, value: raw };
}

function pushLocal(role: "user" | "assistant", body: string) {
  chatNote.value += 1;

  localTurns.value = [
    ...localTurns.value,
    {
      id: chatNote.value,
      role,
      title: role === "user" ? "你" : "助手",
      body,
      time: "刚刚",
    },
  ];
}

function clearChatLocal() {
  localTurns.value = [];

  chatAsk.value = null;

  pendingRole.value = "";

  applyingRole.value = false;
}

function setChatAsk(body: string, options: InterruptOption[]) {
  pushLocal("assistant", body);

  chatAsk.value = {
    body,
    options,
  };
}

function askHrIntent() {
  setChatAsk("你刚才说的 HR，是指你的岗位是 HR，还是想咨询 HR 相关问题？", [
    { label: "我是 HR，继续设备申请", value: "role:HR" },
    { label: "我想咨询 HR 问题", value: "ask:hr" },
    { label: "前端 · 16GB", value: "frontend" },
    { label: "设计 · 32GB", value: "design" },
    { label: "HRBP", value: "HRBP" },
  ]);
}

const chatChoices = computed(() => {
  if (chatQuery.value.trim() || applyingRole.value) {
    return [];
  }

  if (chatAsk.value?.options.length) {
    return chatAsk.value.options;
  }

  if (!interrupt.value) {
    return [];
  }

  if (
    run.value?.status === "waiting_input" ||
    interrupt.value.node === "岗位确认"
  ) {
    const seen = new Set(interrupt.value.options.map((item) => item.value));

    return [
      ...interrupt.value.options,
      ...roleChoices.filter((item) => !seen.has(item.value)),
    ];
  }

  return interrupt.value.options;
});

function assistantReply(events: Point[]) {
  const last = events.at(-1);

  if (!last) {
    return "";
  }

  if (last.kind === "interrupt") {
    if (
      pendingRole.value ||
      applyingRole.value ||
      (last.status === "waiting_input" &&
        run.value &&
        autoRoleRuns.value[run.value.id])
    ) {
      return "";
    }

    return interruptPrompt(last) || "需要你确认后才能继续。";
  }

  const ended = [...events].reverse().find((item) => item.kind === "end");

  if (ended) {
    return deviceAdvice(ended.snapshot || {});
  }

  const denied = [...events]
    .reverse()
    .find((item) => item.kind === "policy.denied");

  if (denied) {
    return "这次申请未通过，已停止。";
  }

  const returned = [...events]
    .reverse()
    .find((item) => item.kind === "agent.return");

  if (returned) {
    const phase = String(returned.snapshot?.phase || returned.status);

    if (
      returned.status === "waiting_approval" ||
      phase === "waiting_approval"
    ) {
      return "请确认是否批准。可以直接回复批准、驳回或补充说明。";
    }

    if (returned.status === "completed") {
      const result =
        returned.snapshot?.result ||
        returned.snapshot?.plan ||
        returned.snapshot?.output;

      return result
        ? `处理完成：${
            typeof result === "string" ? result : JSON.stringify(result)
          }`
        : "处理完成。";
    }

    if (returned.status === "rejected") {
      return "已驳回。";
    }

    if (returned.status === "denied") {
      return "这次请求被拒绝。";
    }

    if (returned.status === "failed") {
      return "处理失败，请稍后再试。";
    }
  }

  if (last.kind === "cancel" || last.status === "cancelled") {
    return "已取消这次对话。";
  }

  return "";
}

// =====================================================
// Planner 依赖图数据结构
// =====================================================

type Dag = {
  deps: Record<string, string[]>;

  layers: string[][];
};

// =====================================================
// 根据后端返回的层级计算节点位置
// =====================================================

const planNodes = computed(() => {
  const dag = run.value?.state.dag as Dag | undefined;

  const states = (run.value?.state.states || {}) as Record<string, string>;

  const rows = dag ? [["planner"], ...dag.layers, ["summary"]] : [["planner"]];

  return rows.flatMap((row, i) =>
    row.map((id, j) => ({
      id,

      status: states[id] || "pending",

      x: 240 + (j - (row.length - 1) / 2) * 220,

      y: 40 + 88 * i,

      parents:
        id === "planner"
          ? []
          : id === "summary"
          ? rows[i - 1]
          : dag?.deps[id]?.length
          ? dag.deps[id]
          : ["planner"],
    }))
  );
});

// =====================================================
// 并发节点时间信息
// =====================================================

type Timing = {
  phase?: string;

  start_ms?: number;

  end_ms?: number;

  ms?: number;
};

// =====================================================
// 获取节点自身状态
// =====================================================

function eventPhase(e: Point) {
  if (run.value?.mode !== "plan") {
    return e.status;
  }

  return (e.snapshot.frame as Timing | undefined)?.phase ?? e.status;
}

// =====================================================
// 正在执行的全部Agent
// =====================================================

const activeAgents = computed(() =>
  planNodes.value

    .filter((node) => node.status === "running")

    .map((node) => node.id)

    .join(" + ")
);

// =====================================================
// 根据真实起止时间生成瀑布图
// =====================================================

const bars = computed(() => {
  const rows = (run.value?.events ?? []).flatMap((event) => {
    if (!["agent.end", "agent.error"].includes(event.kind)) {
      return [];
    }

    const frame = event.snapshot.frame as Timing | undefined;

    if (frame?.start_ms == null || frame.end_ms == null) {
      return [];
    }

    return [
      {
        id: event.node,

        seq: event.seq,

        start: frame.start_ms,

        end: frame.end_ms,

        failed: event.kind === "agent.error",
      },
    ];
  });

  const span = Math.max(
    1,

    ...rows.map((row) => row.end)
  );

  return rows

    .sort((a, b) => a.start - b.start)

    .map((row) => ({
      ...row,

      left: (100 * row.start) / span + "%",

      width: (100 * (row.end - row.start)) / span + "%",
    }));
});

// =====================================================
// 动态节点颜色
// =====================================================

function nodeColor(status: string) {
  const colors: Record<string, string> = {
    running: "#bfdbfe",

    completed: "#dcfce7",

    partial: "#fef3c7",

    failed: "#fee2e2",

    skipped: "#e2e8f0",

    cancelled: "#e2e8f0",
  };

  return colors[status] ?? "white";
}

// =====================================================
// 根据真实依赖关系自动生成连接线
// =====================================================

const planEdges = computed(() => {
  const nodes = planNodes.value;

  return nodes.flatMap((b) =>
    b.parents.map((id) => ({
      a: nodes.find((n) => n.id === id)!,

      b,
    }))
  );
});

// =====================================================
// 点击节点查看最新执行事件
// =====================================================

// Day04/06 · Read only the audited projection, never infer missing usage.
type Audit = {
  fields: string[];
  filtered: string[];
  options: string[];
  memory: string;
  tokens: {
    limit: number;
    estimate?: number;
    cap?: number;
    mode: string;
    input?: number;
    output?: number;
  };
};
type AuditFrame = { audit?: Audit; error?: string; blocked_by?: string[] };
const auditOpen = ref(false);
const auditNode = ref("");
const auditEvents = computed(() => {
  const latest = new Map<string, Point>();
  if (run.value?.mode === "plan") {
    for (const e of run.value.events) {
      const f = e.snapshot.frame as AuditFrame | undefined;
      if (f?.audit || e.kind === "agent.skip") latest.set(e.node, e);
    }
  }
  return Array.from(latest.values());
});
const auditRows = computed(() =>
  auditEvents.value.map((e) => {
    const frame = e.snapshot.frame as AuditFrame;
    return { e, frame, a: frame?.audit, t: frame?.audit?.tokens };
  })
);
const focusedAudit = computed(
  () =>
    auditRows.value.find((row) => row.e.node === auditNode.value) ??
    auditRows.value.at(-1)
);
const auditTotal = computed(() => {
  let used = 0,
    estimated = 0,
    missing = 0,
    blocked = 0;
  for (const { t } of auditRows.value) {
    if (!t) continue;
    if (t.mode === "actual") used += (t.input ?? 0) + (t.output ?? 0);
    else if (t.mode === "unknown") missing++;
    else if (t.mode === "blocked") blocked++;
    estimated += t.estimate ?? 0;
  }
  return { used, estimated, missing, blocked };
});
const auditLabel: Record<string, string> = {
  actual: "网关实报",
  unknown: "用量未知",
  offline: "离线推演",
  blocked: "预算拦截",
  pending: "等待回执",
  hit: "命中偏好",
  miss: "无有效记忆",
  override: "本次指定",
  clear: "请求清除",
  none: "不读取",
  skipped: "依赖未满足",
};
function showAudit(node = "") {
  view.value = "graph";
  pane.value = "trace";
  auditOpen.value = true;
  auditNode.value = node;
}
watch(active, () => {
  auditOpen.value = false;
  auditNode.value = "";
});

function inspectPlan(id: string) {
  pane.value = "trace";

  const hit = [...(run.value?.events || [])]
    .reverse()
    .find((event) => event.node === id);

  if (!hit) {
    return void ElMessage.info("此节点尚无执行事件");
  }

  selected.value = hit.seq;
  if (auditRows.value.some((row) => row.e.node === id)) showAudit(id);
  else auditOpen.value = false;
}

// =====================================================
// 使用真实后端事件构建Chat消息
// =====================================================

function planMessages(r: Run): ChatMessage[] {
  return r.events.flatMap((event): ChatMessage[] => {
    const frame = event.snapshot.frame as { message?: string } | undefined;

    const first = event.kind === "start";

    const body = first ? String(r.state.goal) : frame?.message;

    return body
      ? [
          {
            id: event.seq,

            role: first ? "user" : "assistant",

            title: first ? "你" : event.node,

            body,

            time: ago(event.at),
          },
        ]
      : [];
  });
}

// =====================================================
// 统一提交规划任务
// =====================================================

async function submitPlan(payload: Record<string, unknown>) {
  if (busy.value || run.value?.status === "running") {
    ElMessage.warning("请等待完成或先取消");

    return;
  }

  busy.value = true;

  try {
    const { data } = await http.post<{
      id: string;
    }>(
      "/studio/plan",

      payload
    );

    chatDraft.value = "";

    void open(data.id);

    await history();
  } catch {
    // 使用现有HTTP错误拦截器
  } finally {
    busy.value = false;
  }
}

const turns = computed<ChatMessage[]>(() => {
  if (run.value?.mode === "plan") {
    return planMessages(run.value);
  }
  const events = run.value?.events || [];

  const grouped: ChatMessage[] = [];

  let bucket: Point[] = [];

  const flush = () => {
    if (!bucket.length) {
      return;
    }

    const body = assistantReply(bucket);

    if (body) {
      const first = bucket[0];

      grouped.push({
        id: first.seq,
        role: "assistant",
        title: "助手",
        body,
        time: ago(bucket.at(-1)?.at || first.at),
      });
    }

    bucket = [];
  };

  for (const event of events) {
    if (isChatUser(event)) {
      flush();

      if (
        localTurns.value.length &&
        run.value &&
        autoRoleRuns.value[run.value.id] &&
        !event.snapshot?.decision &&
        (event.kind === "input" ||
          event.kind === "frontend" ||
          event.kind === "design")
      ) {
        continue;
      }

      grouped.push({
        id: event.seq,
        role: "user",
        title: "你",
        body: userChatBody(event),
        time: ago(event.at),
      });
    } else if (
      event.kind === "start" ||
      event.kind === "retry" ||
      event.kind === "rerun" ||
      event.kind === "fork" ||
      event.kind === "pause" ||
      event.kind === "resume" ||
      event.kind === "cancel" ||
      event.kind === "step"
    ) {
      flush();
    } else {
      bucket.push(event);
    }
  }

  flush();

  return [...localTurns.value, ...grouped];
});

const visibleTurns = computed(() => {
  const query = chatQuery.value.trim().toLowerCase();

  if (!query) {
    return turns.value;
  }

  const matched = turns.value.filter((item) =>
    item.body.toLowerCase().includes(query)
  );

  return matched.length ? matched : turns.value;
});

function chatStatus(status: string) {
  const labels: Record<string, string> = {
    partial: "部分完成",
    running: "处理中",
    waiting_input: "待回复",
    waiting_approval: "待确认",
    completed: "已完成",
    rejected: "已驳回",
    denied: "未通过",
    failed: "失败",
    cancelled: "已取消",
    paused: "已暂停",
  };

  return labels[status] || status;
}

function threadText(events: Point[]) {
  return events
    .map((event) => {
      if (isChatUser(event)) {
        return userChatBody(event);
      }

      if (event.kind === "interrupt") {
        return interruptPrompt(event);
      }

      if (
        event.kind === "end" ||
        event.kind === "agent.return" ||
        event.kind === "policy.denied"
      ) {
        return assistantReply([event]);
      }

      return "";
    })
    .join("\n");
}

async function indexThreads() {
  await Promise.all(
    list.value.map(async (row) => {
      if (threadIndex.value[row.id]) {
        return;
      }

      try {
        const { data } = await http.get<Run>("/studio/" + row.id);

        threadIndex.value = {
          ...threadIndex.value,
          [row.id]: threadText(data.events || []),
        };
      } catch {
        // 单条对话检索失败时跳过，不影响其余结果
      }
    })
  );
}

const visibleThreads = computed(() => {
  const query = chatQuery.value.trim().toLowerCase();

  if (!query) {
    return list.value;
  }

  return list.value.filter((row) =>
    [
      row.name,
      row.id,
      row.status,
      chatStatus(row.status),
      threadIndex.value[row.id] || "",
    ].some((text) => text.toLowerCase().includes(query))
  );
});

const steps = computed<Step[]>(() => {
  const r = run.value;

  if (!r) {
    return [];
  }

  return nodes.value
    .map((node) => ({
      id: node.id,
      at: stamp(r, node.id),
      fields: fieldsOf(r, node.id),
      status: mark(r, node.id),
    }))
    .filter((item) => item.fields.length || item.status !== "idle");
});

let abort: AbortController | undefined;

function ago(value?: string) {
  if (!value) {
    return "";
  }

  const delta = Date.now() - Date.parse(value);

  if (!Number.isFinite(delta) || delta < 0) {
    return value;
  }

  const minutes = Math.round(delta / 60000);

  if (minutes < 1) {
    return "刚刚";
  }

  if (minutes < 60) {
    return `${minutes} 分钟前`;
  }

  const hours = Math.round(minutes / 60);

  if (hours < 24) {
    return `${hours} 小时前`;
  }

  return `${Math.round(hours / 24)} 天前`;
}

function text(value: unknown) {
  if (value == null || value === "") {
    return "";
  }

  if (typeof value === "string") {
    return value;
  }

  return JSON.stringify(value);
}

function pick(state: Record<string, unknown>, keys: string[]) {
  return keys
    .map((key) => ({
      key,
      value: text(state[key]),
    }))
    .filter((item) => item.value);
}

function trail(r: Run) {
  const index = [...r.events].map((item) => item.kind).lastIndexOf("retry");

  return index >= 0 ? r.events.slice(index) : r.events;
}

function latest(r: Run) {
  return trail(r).at(-1)?.snapshot || r.state;
}

function stamp(r: Run, id: string) {
  const hit = [...trail(r)].reverse().find((item) => owns(r, item, id));

  return hit?.at || trail(r)[0]?.at || r.events[0]?.at || "";
}

function owns(r: Run, event: Point, id: string) {
  if (id === "__start__") {
    return event.node === "入口";
  }

  if (id === "__end__") {
    return final.includes(event.status);
  }

  if (r.mode === "live") {
    if (id === "prepare_review" || id === r.name) {
      return event.kind === "agent.return" || event.node === r.name;
    }

    return event.node === id;
  }

  return event.node === id;
}

function mark(r: Run | undefined, id: string) {
  if (!r) {
    return "idle";
  }

  if (r.state.skipped?.includes(id)) {
    return "skip";
  }

  if (id === "__start__") {
    return "done";
  }

  if (id === "__end__") {
    return final.includes(r.status) ? r.status : "idle";
  }

  if (r.mode === "live") {
    if (id === "prepare_review" || id === r.name) {
      return r.events.some((item) => item.kind === "agent.return")
        ? ["failed", "denied"].includes(r.status)
          ? r.status
          : "done"
        : "current";
    }

    if (id === "human_review") {
      if (r.status === "waiting_approval") {
        return "current";
      }

      if (r.state.decision || final.includes(r.status)) {
        return r.status === "rejected" ? "rejected" : "done";
      }

      return "idle";
    }
  }

  const index = labNodes.indexOf(id);

  if (index < 0) {
    return "idle";
  }

  if (r.state.pos === index && !final.includes(r.status)) {
    return "current";
  }

  if (trail(r).some((item) => item.node === id) || r.state.pos > index) {
    return final.includes(r.status) &&
      ["failed", "denied", "rejected", "cancelled"].includes(r.status) &&
      r.state.pos === index
      ? r.status
      : "done";
  }

  return "idle";
}

function snapshotOf(r: Run, id: string) {
  const hit = [...trail(r)].reverse().find((item) => owns(r, item, id));

  if (!hit && id !== "__start__") {
    return {};
  }

  return {
    ...(hit?.snapshot || latest(r)),
  };
}

function fieldsOf(r: Run, id: string): Field[] {
  const state = snapshotOf(r, id);

  if (id === "__start__") {
    if (r.mode === "live") {
      return pick(state, ["review_id", "topic", "language"]);
    }

    return pick(
      {
        mode: r.mode,
        ...state,
      },
      ["mode", "role"]
    );
  }

  if (id === "__end__") {
    if (!final.includes(r.status)) {
      return [];
    }

    return pick(
      {
        status: r.status,
        ...state,
      },
      ["status", "result", "decision", "phase"]
    );
  }

  if (id === "prepare_review") {
    return pick(state, ["language", "phase", "review_id"]);
  }

  if (id === "human_review") {
    return pick(state, ["decision", "comment", "reviewed_by", "phase"]);
  }

  if (id === "patent-planner" || id === r.name) {
    return pick(state, ["topic", "plan", "phase", "status"]);
  }

  if (id === "岗位确认") {
    return pick(state, ["role", "role_input"]);
  }

  if (id === "设备选型 Skill") {
    return pick(state, ["skill", "ram"]);
  }

  if (id === "库存工具") {
    return pick(state, ["stock", "tool_calls"]);
  }

  if (id === "采购审批") {
    return pick(state, ["decision", "comment"]);
  }

  if (id === "生成建议") {
    return pick(state, ["result"]);
  }

  return pick(state, Object.keys(state).slice(0, 6));
}

function applyGraph(id: string) {
  graphId.value = graphs[id] ? id : "lab";

  draft.value = samples[graphId.value];

  picked.value = nodes.value[1]?.id || "__start__";
}

function selectValue(event: Event) {
  const target = event.target;

  return target instanceof HTMLSelectElement ? target.value : "";
}

function onGraphChange(event: Event) {
  const id = selectValue(event);

  if (id) {
    choose(id);
  }
}

function onThreadChange(event: Event) {
  const id = selectValue(event);

  if (id) {
    void open(id);
  }
}

function choose(id: string) {
  if (busy.value) {
    return;
  }
  clearChatLocal();
  applyGraph(id);

  active.value = "";

  run.value = undefined;

  selected.value = 0;

  abort?.abort();
}

function focus(id: string) {
  picked.value = id;

  const hit = run.value?.events.find(
    (item) => run.value && owns(run.value, item, id)
  );

  if (hit) {
    selected.value = hit.seq;
  }

  pane.value = "interact";

  void nextTick(() => {
    document.getElementById("step-" + id)?.scrollIntoView({
      block: "nearest",
      behavior: "smooth",
    });
  });
}

function readDraft() {
  try {
    const value = JSON.parse(draft.value);

    if (!value || typeof value !== "object" || Array.isArray(value)) {
      throw Error("object");
    }

    return value as Record<string, unknown>;
  } catch {
    ElMessage.warning("请输入合法的 JSON 对象");

    return;
  }
}

async function history() {
  const { data } = await http.get<Row[]>("/studio");

  list.value = data;
}

function show(r: Run) {
  if (r.id !== active.value || (run.value && run.value.rev > r.rev)) {
    return;
  }

  run.value = r;

  threadIndex.value = {
    ...threadIndex.value,
    [r.id]: threadText(r.events || []),
  };

  const row = list.value.find((item) => item.id === r.id);

  if (row) {
    row.status = r.status;
  }
}

function current() {
  return run.value;
}

async function open(id: string) {
  abort?.abort();

  abort = new AbortController();

  const signal = abort.signal;

  active.value = id;

  selected.value = 0;

  run.value = undefined;

  link.value = "读取中";

  try {
    const { data } = await http.get<Run>("/studio/" + id);

    if (signal.aborted || active.value !== id) {
      return;
    }

    step07.value = null;

    if (data.mode === "handoff") {
      clearChatLocal();
    } else {
      applyGraph(
        data.mode === "plan" ? "plan" : data.mode === "live" ? data.name : "lab"
      );
    }

    if (data.mode === "plan") {
      clearChatLocal();

      pane.value = "trace";

      draft.value = JSON.stringify(
        {
          text: data.state.goal,

          live: data.state.live,

          concurrency: data.state.concurrency ?? 2,

          scenario: data.state.scenario ?? "normal",
          ...(data.state.token_budget != null
            ? { token_budget: data.state.token_budget }
            : {}),
        },

        null,

        2
      );
    }
    show(data);

    while (!signal.aborted) {
      const r: Run | undefined = current();

      if (!r || final.includes(r.status)) {
        link.value = "已结束";

        return;
      }

      const res = await fetch(
        "/api/v1/studio/" + id + "/stream?after=" + r.rev,

        {
          headers: {
            Authorization: "Bearer " + getAccessToken(),
          },

          signal,
        }
      );

      if (!res.ok || !res.body) {
        throw Error(String(res.status));
      }

      link.value = "实时跟踪";

      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();

      let buf = "";

      while (!signal.aborted) {
        const { done, value } = await reader.read();

        if (done) {
          break;
        }

        buf += value;

        const frames = buf.split("\n\n");

        buf = frames.pop() || "";

        for (const frame of frames) {
          const line = frame
            .split("\n")
            .find((item) => item.startsWith("data: "));

          if (line && !signal.aborted) {
            show(JSON.parse(line.slice(6)));
          }
        }
      }
    }
  } catch {
    if (!signal.aborted) {
      link.value = "连接断开，请点刷新";
    }
  }
}

async function start(mode: string) {
  busy.value = true;

  try {
    const { data } = await http.post("/studio/lab?mode=" + mode);

    if (pendingRole.value || applyingRole.value) {
      autoRoleRuns.value = {
        ...autoRoleRuns.value,
        [data.id]: true,
      };

      sessionStorage.setItem(
        "studio_auto_role",
        JSON.stringify(autoRoleRuns.value)
      );
    }

    await history();

    void open(data.id);
  } finally {
    busy.value = false;
  }
}

async function invokeLive(payload: Record<string, unknown>) {
  const result = await invokeAgentApi(graphId.value, {
    input: payload,
    language: language.value,
  });

  await history();

  const row =
    list.value.find((item) => item.name === graphId.value) || list.value[0];

  if (row) {
    void open(row.id);
  }

  if (result.status === "waiting_input") {
    ElMessage.success("工作流已进入人工审批");
  }
}

async function submit() {
  if (busy.value) {
    return;
  }

  const payload = readDraft();

  if (!payload) {
    return;
  }
  if (graphId.value === "plan") {
    return submitPlan(payload);
  }

  if (graphId.value === "lab") {
    const mode = payload.mode === "deny" ? "deny" : "normal";

    await start(mode);
    return;
  }

  busy.value = true;

  try {
    await invokeLive(payload);
  } catch {
    // HTTP错误由已有拦截器统一提示
  } finally {
    busy.value = false;
  }
}

function asDecision(value: string) {
  const text = value.trim();

  const low = text.toLowerCase();

  if (
    ["approve", "approved", "yes", "批准", "同意", "通过"].includes(low) ||
    text.includes("批准") ||
    text.includes("同意")
  ) {
    return "approve" as const;
  }

  if (
    ["reject", "rejected", "no", "驳回", "拒绝", "不通过"].includes(low) ||
    text.includes("驳回") ||
    text.includes("拒绝")
  ) {
    return "reject" as const;
  }

  return;
}

function liveInput() {
  const r = run.value;

  const stored = r?.state.input;

  if (stored && typeof stored === "object" && !Array.isArray(stored)) {
    return stored as Record<string, unknown>;
  }

  if (typeof r?.state.review_id === "string") {
    return {
      review_id: r.state.review_id,
    };
  }

  if (typeof r?.state.topic === "string") {
    return {
      topic: r.state.topic,
    };
  }

  return readDraft();
}

async function act(
  action: string,
  extra: {
    node?: string;
    value?: unknown;
  } = {}
) {
  const r = run.value;

  if (!r || busy.value) {
    return;
  }

  busy.value = true;

  try {
    if (r.mode === "live") {
      if (action === "rerun" || action === "retry" || action === "fork") {
        const payload =
          action === "fork" ? readDraft() || liveInput() : liveInput();

        if (!payload) {
          return;
        }

        busy.value = false;

        await invokeLive(payload);

        return;
      }

      const decision =
        action === "input"
          ? asDecision(String(extra.value || ""))
          : action === "approve" || action === "reject"
          ? action
          : undefined;

      if (!r.state.thread || !decision) {
        ElMessage.warning("请输入批准或驳回，也可以附带说明");
        return;
      }

      const item = (await getReviewsApi()).items.find(
        (x) => x.thread_id === r.state.thread
      );

      if (!item) {
        await ElMessageBox.alert("请到审批中心核对该任务");

        return;
      }

      await ElMessageBox.confirm(
        "真实审批 " +
          item.review_id +
          " · " +
          item.title +
          " · " +
          labels[decision]
      );

      await submitDecisionApi(r.state.thread, decision);
    } else {
      const { data } = await http.post<{ id?: string }>(
        "/studio/" + r.id + "/command",

        {
          rev: r.rev,
          action,
          node: extra.node,
          value: extra.value,
        }
      );

      if (data.id && data.id !== r.id) {
        await history();

        busy.value = false;

        void open(data.id);

        return;
      }
    }
  } catch {
    // HTTP错误由已有拦截器统一提示
    // 用户关闭确认框也会进入这里
  } finally {
    busy.value = false;

    if (active.value === r.id) {
      void open(r.id);
    }
  }
}

async function startLabChat(role = "") {
  pendingRole.value = role;

  applyingRole.value = Boolean(role);

  draft.value = JSON.stringify({ mode: "normal" }, null, 2);

  await submit();
}

async function pickChat(option: InterruptOption) {
  if (busy.value) {
    return;
  }

  if (chatAsk.value) {
    pushLocal("user", option.label);

    chatAsk.value = null;

    if (option.value === "ask:hr") {
      setChatAsk(
        "请直接说出你想问的 HR 问题。如果其实是要申请设备，也可以直接选择岗位。",
        roleChoices
      );

      return;
    }

    const role = option.value.replace(/^role:/, "");

    if (interrupt.value && run.value?.status === "waiting_input") {
      await resume(role);
      return;
    }

    await startLabChat(role);

    return;
  }

  await resume(option.value);
}

async function sendChat() {
  const text = chatDraft.value.trim();

  if (!text || busy.value) {
    return;
  }
  if (graphId.value === "plan") {
    const live = text.startsWith("/live ");
    return submitPlan({
      text: live ? text.slice(6) : text,
      live,
    });
  }
  chatDraft.value = "";

  if (chatAsk.value) {
    pushLocal("user", text);

    const intent = readChatIntent(text);

    const askingHr = chatAsk.value.body.includes("HR 问题");

    chatAsk.value = null;

    if (intent.kind === "role") {
      if (interrupt.value && run.value?.status === "waiting_input") {
        await resume(intent.value);
        return;
      }

      await startLabChat(intent.value);
      return;
    }

    if (askingHr || intent.kind === "question" || /咨询|问题|问/.test(text)) {
      setChatAsk(
        "这个问题我先记下了。当前对话主要用于设备申请，没法直接办理 HR 流程。如果要继续申请设备，请选择岗位。",
        roleChoices
      );

      return;
    }

    if (
      intent.kind === "ambiguous" ||
      /我是\s*hr|岗位.*hr|hr.*岗位/i.test(text)
    ) {
      await startLabChat(intent.kind === "ambiguous" ? "HR" : "HR");
      return;
    }

    askHrIntent();

    return;
  }

  if (interrupt.value) {
    if (run.value?.status === "waiting_input") {
      const intent = readChatIntent(text);

      if (intent.kind === "question") {
        pushLocal("user", text);

        setChatAsk(
          "你是在确认岗位，还是想先问 HR 问题？如果是岗位，请直接选择或说出岗位名称。",
          [{ label: "我想咨询 HR 问题", value: "ask:hr" }, ...roleChoices]
        );

        return;
      }

      if (intent.kind === "role") {
        await resume(intent.value);
        return;
      }

      if (intent.kind === "ambiguous") {
        await resume("HR");
        return;
      }
    }

    await resume(text);

    return;
  }

  pushLocal("user", text);

  if (graphId.value === "lab") {
    const intent = readChatIntent(text);

    if (intent.kind === "ambiguous") {
      askHrIntent();
      return;
    }

    if (intent.kind === "question") {
      setChatAsk(
        "这是设备申请对话。请把具体的 HR 问题发过来；如果要申请设备，请选择岗位。",
        [{ label: "我想咨询 HR 问题", value: "ask:hr" }, ...roleChoices]
      );

      return;
    }

    if (intent.kind === "role") {
      await startLabChat(intent.value);
      return;
    }

    await startLabChat();

    return;
  }

  if (text.startsWith("{")) {
    draft.value = text;
  } else if (graphId.value === "secure-review") {
    draft.value = JSON.stringify({ review_id: text }, null, 2);
  } else if (graphId.value === "patent-planner") {
    draft.value = JSON.stringify({ topic: text }, null, 2);
  }

  await submit();
}

async function resume(value?: string) {
  const text = (value ?? humanDraft.value).trim();

  if (!text) {
    ElMessage.warning("请选择建议项，或直接输入人工结果");
    return;
  }

  await act("input", { value: text });

  humanDraft.value = "";
}

async function retryNode() {
  if (!run.value) {
    return;
  }

  await act("retry", { node: picked.value });
}

async function forkNode() {
  if (!run.value) {
    return;
  }

  await act("fork", { node: picked.value });
}

async function rerunGraph() {
  if (!run.value) {
    return;
  }

  await act("rerun");
}

function fresh() {
  abort?.abort();

  active.value = "";

  run.value = undefined;

  selected.value = 0;

  link.value = "";

  draft.value = samples[graphId.value];

  clearChatLocal();
}

watch(
  () => interrupt.value?.node,
  () => {
    humanDraft.value = "";
  }
);

watch(
  () => [
    pendingRole.value,
    interrupt.value?.node,
    run.value?.status,
    busy.value,
  ],
  async () => {
    if (
      !pendingRole.value ||
      busy.value ||
      run.value?.status !== "waiting_input" ||
      !interrupt.value
    ) {
      return;
    }

    const role = pendingRole.value;

    pendingRole.value = "";

    applyingRole.value = true;

    try {
      await resume(role);
    } finally {
      applyingRole.value = false;
    }
  }
);

watch(chatQuery, (query) => {
  if (query.trim()) {
    void indexThreads();
  }
});

watch(
  () => [view.value, run.value?.rev, turns.value.length],
  async () => {
    if (view.value !== "chat") {
      return;
    }

    await nextTick();

    const box = chatStream.value;

    if (box) {
      box.scrollTop = box.scrollHeight;
    }
  }
);

onMounted(async () => {
  await history();

  if (!active.value && list.value[0]) {
    void open(list.value[0].id);
  }
});

onUnmounted(() => {
  active.value = "";

  abort?.abort();
});
// =====================================================
// Day04-07 Handoff
// =====================================================

const is07 = computed(() => run.value?.mode === "handoff");

// 当前选中的观测事件
const step07 = ref<number | null>(null);

// 默认展示最新事件
const point07 = computed(() => {
  const events = run.value?.events ?? [];

  return events.find((e) => e.seq === step07.value) ?? events.at(-1);
});

// 发起任务或恢复任务
async function send07(role: string, choice?: string) {
  if (busy.value) return;

  const r = run.value;

  busy.value = true;

  try {
    const { data } =
      choice && r
        ? await http.post("/studio/" + r.id + "/handoff", {
            choice,
            rev: r.rev,
          })
        : await http.post("/studio/handoff/start", {
            role,
          });

    // 更新历史任务列表
    await history();

    // 使用已有 SSE 实时观测
    void open(data.id);
  } finally {
    busy.value = false;
  }
}

// 获取当前节点的远程调用记录
function rpc07(e: Point) {
  return (e.snapshot.rpc ?? []) as {
    op: string;

    task: string;

    http: number | string;

    replay: boolean;
  }[];
}
</script>


<template>
  <section class="studio-shell">
    <header class="studio-bar">
      <div class="brand">
        <span class="brand-mark">▣</span>

        <b>Studio</b>

        <span class="slash">/</span>

        <select
          v-if="!is07"
          :value="graphId"
          :disabled="busy"
          @change="onGraphChange"
        >
          <option value="secure-review">secure-review</option>
          <option value="patent-planner">patent-planner</option>
          <option value="plan">入职规划 DAG</option>
          <option value="lab">设备申请演练</option>
        </select>

        <button
          v-for="(label, role) in {
            frontend: '前端',
            design: '设计',
            test: '全量验收',
          }"
          :key="role"
          class="ghost"
          :disabled="busy"
          @click="send07(String(role))"
        >
          07 · {{ label }}
        </button>

        <div v-if="!is07" class="tabs">
          <button :class="{ on: view === 'graph' }" @click="view = 'graph'">
            Graph
          </button>
          <button :class="{ on: view === 'chat' }" @click="view = 'chat'">
            Chat
          </button>
        </div>
      </div>

      <div v-if="view === 'graph' || is07" class="thread-box">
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

    <!-- ================================================= -->
    <!-- Day04-07 Handoff 运行观测 -->
    <!-- ================================================= -->

    <section v-if="is07 && run" style="overflow: auto; padding: 20px">
      <h2>多 Agent 协作与控制权移交</h2>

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
            bad: '填写无效选项',
            loan: '先借 16G',
            wait: '等待 32G',
          }"
          :key="code"
          class="ghost"
          :disabled="busy"
          style="margin-right: 12px"
          @click="send07('design', String(code))"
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
            v-for="e in run.events"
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

    <div v-else class="studio-body" :class="{ 'is-chat': view === 'chat' }">
      <aside v-if="view === 'chat'" class="chat-side">
        <button class="new-chat" :disabled="busy" @click="fresh">新对话</button>

        <input
          v-model="chatQuery"
          class="chat-search"
          type="search"
          placeholder="检索对话或消息"
        />

        <button
          v-for="row in visibleThreads"
          :key="row.id"
          class="thread-item"
          :class="{ pick: active === row.id }"
          :disabled="busy"
          @click="
            clearChatLocal();
            open(row.id);
          "
        >
          <b>{{ row.name }}</b>
          <small>{{ chatStatus(row.status) }}</small>
        </button>

        <p v-if="!visibleThreads.length" class="empty">没有匹配的对话</p>
      </aside>

      <div class="studio-left" :class="{ 'is-chat': view === 'chat' }">
        <!-- ========================================= -->
        <!-- 动态 Planner DAG -->
        <!-- ========================================= -->

        <div
          v-if="view === 'graph' && graphId === 'plan'"
          class="graph-pane"
          style="overflow: auto"
        >
          <svg
            viewBox="0 0 480 448"
            width="100%"
            style="min-width: 360px; max-width: 620px"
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
                stroke="#94a3b8"
                :fill="nodeColor(n.status)"
              />

              <text y="-3">
                {{ n.id }}
              </text>

              <text y="15" font-size="12">
                {{ n.status }}
              </text>
            </g>
          </svg>
        </div>
        <div v-else-if="view === 'graph'" class="graph-pane">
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
          <div ref="chatStream" class="chat-stream">
            <div v-if="!turns.length" class="chat-empty">
              <b>开始对话</b>
              <p>直接输入你的问题或业务编号。需要确认时，在下方回复即可。</p>
            </div>

            <div v-else-if="!visibleTurns.length" class="chat-empty">
              <b>没有匹配的消息</b>
              <p>换一个检索词，或清空检索后继续查看完整对话。</p>
            </div>

            <article
              v-for="item in visibleTurns"
              :key="item.id"
              class="chat-row"
              :class="item.role"
            >
              <span class="chat-avatar">
                {{ item.role === "user" ? "你" : "助" }}
              </span>

              <div class="chat-bubble">
                <header>
                  <b>{{ item.title }}</b>
                  <small>{{ item.time }}</small>
                </header>

                <p>{{ item.body }}</p>
              </div>
            </article>

            <article
              v-if="run && run.status === 'running'"
              class="chat-row assistant"
            >
              <span class="chat-avatar">助</span>
              <div class="chat-bubble pending">
                <p>
                  {{
                    run.mode === "plan" && activeAgents
                      ? "执行中 · " + activeAgents
                      : "正在执行…"
                  }}
                </p>
              </div>
            </article>

            <div v-if="chatChoices.length" class="chat-choices">
              <button
                v-for="option in chatChoices"
                :key="option.value"
                class="choice"
                :disabled="busy"
                @click="pickChat(option)"
              >
                {{ option.label }}
              </button>
            </div>
          </div>
          <button
            v-if="run?.mode === 'plan' && auditRows.length"
            class="audit-link"
            @click="showAudit()"
          >
            查看上下文与 Token ↗
          </button>
          <button
            v-if="run?.mode === 'plan' && run.status === 'running'"
            class="ghost"
            :disabled="busy"
            @click="act('cancel')"
          >
            取消规划
          </button>
          <form class="composer" @submit.prevent="sendChat">
            <textarea
              v-model="chatDraft"
              rows="1"
              :disabled="busy"
              placeholder="给 Studio 发消息"
              @keydown.enter.exact.prevent="sendChat"
            />

            <button class="send" :disabled="busy || !chatDraft.trim()">
              ↑
            </button>
          </form>
        </div>

        <div v-if="view === 'graph'" class="input-pane">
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
              v-if="graphId !== 'plan'"
              @click="pane = 'interact'"
            >
              Interact
            </button>
            <button
              v-if="graphId === 'plan'"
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
              Trace
            </button>
          </div>

          <span
            class="turn"
            :class="{ live: run && !final.includes(run.status) }"
          >
            {{ run ? "TURN 1" : "READY" }}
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
              <dt>{{ field.key }}</dt>
              <dd>{{ field.value }}</dd>
            </dl>
          </section>
        </div>

        <div v-else class="right-body">
          <p v-if="run">
            Trace {{ run.id }}
            <br />
            Request {{ run.request }}
            <br />
            {{ run.status }} · rev {{ run.rev }}
          </p>
          <!-- ===================================== -->
          <!-- Agent并发执行时间瀑布图 -->
          <!-- ===================================== -->

          <div v-if="run?.mode === 'plan' && bars.length">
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
            v-for="event in run?.events || []"
            :key="event.seq"
            class="trace-item"
            :class="{ picked: point?.seq === event.seq }"
            @click="selected = event.seq"
          >
            {{ event.seq }} · {{ event.node }} · {{ event.kind }}
            <small>
              {{ eventPhase(event) }}
            </small>
          </button>

          <pre v-if="point">{{ JSON.stringify(point, null, 2) }}</pre>
        </div>

        <div v-if="run" class="intervene">
          <div v-if="interrupt" class="interrupt-box">
            <b>{{ interrupt.node }} · 需要人工介入</b>

            <p>{{ interrupt.message }}</p>

            <div class="chip-row">
              <button
                v-for="option in interrupt.options"
                :key="option.value"
                class="ghost"
                :disabled="busy"
                @click="resume(option.value)"
              >
                {{ option.label }}
              </button>
            </div>

            <textarea
              v-model="humanDraft"
              :disabled="busy"
              placeholder="也可以直接输入，例如：设计岗，需要 32GB；或 批准，预算已确认"
            />

            <button class="submit" :disabled="busy" @click="resume()">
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


<style scoped>
.governance {
  font-size: 13px;
  color: #30435c;
  background: white;
  overflow-wrap: anywhere;
}
.gov-head,
.gov-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.gov-head b {
  display: block;
  font-size: 23px;
  margin: 5px 0;
}
.governance small,
.gov-head span,
.governance dt {
  font-size: 12px;
  color: #526781;
  font-weight: 400;
}
.gov-meter,
.gov-meter i {
  height: 6px;
  border-radius: 3px;
  background: #e9eef5;
}
.gov-meter i {
  display: block;
  background: #0f766e;
}
.governance nav {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin: 18px 0;
}
.governance button,
.audit-link {
  cursor: pointer;
  color: #1d4ed8;
  background: #eff6ff;
  border: none;
  padding: 6px 9px;
  border-radius: 6px;
}
.governance button[aria-pressed="true"] {
  background: #1d4ed8;
  color: white;
}
.gov-title strong {
  font-size: 17px;
}
.governance section {
  padding: 12px 0;
  border-top: 1px solid #e5eaf2;
  margin-top: 10px;
}
.governance section b {
  display: block;
  margin-bottom: 6px;
}
.governance section span {
  display: inline-block;
  padding: 4px 7px;
  margin: 3px 5px 0 0;
  background: #f1f5f9;
  border-radius: 5px;
  font-family: monospace;
}
.governance dl {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 6px;
  font-variant-numeric: tabular-nums;
}
.governance dd {
  margin: 0;
  text-align: right;
}
.governance p {
  margin: 5px 0;
}
.gov-warn {
  color: #92400e;
  background: #fffbeb;
  padding: 8px;
}
.audit-link {
  align-self: center;
  margin: 6px 0;
}

.studio-shell {
  height: calc(100vh - 68px);
  display: flex;
  flex-direction: column;
  background: #f4f6f8;
  color: #1f2937;
}

.studio-bar,
.right-head,
.input-head,
.input-foot,
.brand,
.thread-box,
.tabs,
.input-actions,
.inspect-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.studio-bar {
  justify-content: space-between;
  padding: 10px 16px;
  background: white;
  border-bottom: 1px solid #e6eaf0;
}

.brand-mark {
  color: #64748b;
}

.slash {
  color: #94a3b8;
}

.studio-bar select,
.input-foot select {
  border: 1px solid #dbe3ee;
  background: white;
  border-radius: 8px;
  padding: 6px 10px;
}

.tabs button,
.ghost,
.icon-btn,
.gnode,
.trace-item {
  border: 0;
  background: transparent;
  cursor: pointer;
}

.tabs button {
  padding: 6px 8px;
  color: #94a3b8;
}

.tabs button.on {
  color: #2563eb;
  box-shadow: inset 0 -2px 0 #2563eb;
}

.thread-box span,
.thread-box small,
.graph-tools,
.empty,
.step small {
  color: #64748b;
  font-size: 12px;
}

.icon-btn,
.ghost,
.submit {
  border: 1px solid #dbe3ee;
  background: white;
  border-radius: 8px;
  padding: 6px 10px;
}

.submit {
  background: #2563eb;
  border-color: #2563eb;
  color: white;
}

.studio-body {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(280px, 0.9fr);
}

.studio-body.is-chat {
  grid-template-columns: 260px minmax(0, 1fr);
}

.chat-side {
  min-height: 0;
  overflow: auto;
  padding: 16px 12px;
  background: #f8fafc;
  border-right: 1px solid #e6eaf0;
}

.new-chat,
.chat-search,
.thread-item {
  width: 100%;
}

.new-chat {
  border: 0;
  border-radius: 10px;
  background: #111827;
  color: white;
  padding: 10px 12px;
  cursor: pointer;
  margin-bottom: 10px;
}

.chat-search {
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  padding: 8px 10px;
  margin-bottom: 12px;
  background: white;
}

.thread-item {
  display: block;
  text-align: left;
  border: 0;
  background: transparent;
  border-radius: 10px;
  padding: 10px;
  cursor: pointer;
  margin-bottom: 4px;
}

.thread-item b,
.thread-item small {
  display: block;
}

.thread-item small {
  color: #64748b;
  margin-top: 4px;
}

.thread-item.pick {
  background: white;
  box-shadow: inset 0 0 0 1px #dbe3ee;
}

.studio-left {
  min-width: 0;
  display: grid;
  grid-template-rows: minmax(0, 1fr) 240px;
  border-right: 1px solid #e6eaf0;
}

.studio-left.is-chat {
  grid-template-rows: minmax(0, 1fr);
  border-right: 0;
}

.graph-pane,
.chat-pane,
.input-pane,
.studio-right {
  min-height: 0;
}

.graph-pane {
  position: relative;
  background: radial-gradient(#d7dee8 1px, transparent 1px);
  background-size: 18px 18px;
}

.graph-tools {
  position: absolute;
  top: 14px;
  right: 16px;
  display: flex;
  gap: 8px;
}

.graph-tools span,
.inspect {
  background: white;
  border: 1px solid #e6eaf0;
  border-radius: 10px;
}

.graph-tools span {
  padding: 6px 10px;
}

.graph-canvas {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 0;
}

.graph-step {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.gnode {
  min-width: 148px;
  padding: 8px 18px;
  border-radius: 999px;
  background: #f3d5ea;
  color: #7a3d6d;
  font-weight: 600;
}

.gnode.start,
.gnode.end {
  background: #eceff3;
  color: #475569;
}

.gnode.picked {
  outline: 2px solid #2563eb;
}

.gnode.current {
  box-shadow: 0 0 0 4px #dbeafe;
}

.gnode.skip {
  text-decoration: line-through;
  opacity: 0.55;
}

.edge {
  width: 2px;
  height: 28px;
  background: #94a3b8;
  position: relative;
}

.edge::after {
  content: "";
  position: absolute;
  left: -4px;
  bottom: -1px;
  border: 5px solid transparent;
  border-top-color: #94a3b8;
}

.inspect {
  position: absolute;
  top: 56px;
  right: 16px;
  width: 220px;
  padding: 12px;
}

.inspect p {
  display: flex;
  justify-content: space-between;
  margin: 8px 0;
  font-size: 12px;
  color: #64748b;
}

.inspect em {
  font-style: normal;
  background: #f3d5ea;
  color: #7a3d6d;
  border-radius: 999px;
  padding: 2px 8px;
}

.inspect-actions span {
  flex: 1;
  text-align: center;
  background: #f8fafc;
  border-radius: 8px;
  padding: 6px 0;
  font-size: 12px;
}

.chat-pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: linear-gradient(#fbfcfe, #f4f6f8);
}

.chat-stream {
  flex: 1;
  overflow: auto;
  padding: 28px 18% 12px;
}

.chat-empty {
  max-width: 460px;
  margin: 12vh auto 0;
  text-align: center;
}

.chat-empty b {
  display: block;
  margin-bottom: 8px;
  font-size: 28px;
}

.chat-empty p {
  color: #64748b;
  line-height: 1.7;
}

.chat-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  margin: 0 0 18px;
}

.chat-row.user {
  flex-direction: row-reverse;
}

.chat-avatar {
  flex: none;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #111827;
  color: white;
  font-size: 12px;
}

.chat-row.user .chat-avatar {
  background: #e5e7eb;
  color: #111827;
}

.chat-bubble {
  max-width: min(680px, 100%);
  color: #111827;
}

.chat-row.user .chat-bubble {
  background: #f3f4f6;
  border-radius: 18px;
  padding: 10px 14px;
}

.chat-bubble header {
  display: flex;
  gap: 8px;
  align-items: baseline;
  margin-bottom: 4px;
}

.chat-bubble small {
  color: #94a3b8;
  font-size: 12px;
}

.chat-bubble p {
  margin: 0;
  line-height: 1.7;
  white-space: pre-wrap;
}

.chat-bubble.pending p {
  color: #64748b;
}

.chat-bubble details {
  margin-top: 8px;
}

.chat-bubble summary {
  cursor: pointer;
  color: #64748b;
  font-size: 12px;
}

.chat-bubble pre {
  margin: 8px 0 0;
  padding: 10px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e6eaf0;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.chat-choices {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0 0 18px 38px;
}

.choice {
  border: 1px solid #dbe3ee;
  background: white;
  color: #111827;
  border-radius: 999px;
  padding: 8px 12px;
  cursor: pointer;
}

.choice:hover {
  border-color: #2563eb;
  color: #2563eb;
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  margin: 0 18% 18px;
  padding: 10px 10px 10px 16px;
  background: white;
  border: 1px solid #e5e7eb;
  border-radius: 24px;
  box-shadow: 0 8px 30px #0f172a0d;
}

.composer textarea {
  flex: 1;
  border: 0;
  resize: none;
  min-height: 24px;
  max-height: 140px;
  padding: 8px 0;
  outline: none;
  font: 15px/1.5 inherit;
  background: transparent;
}

.send {
  width: 34px;
  height: 34px;
  border: 0;
  border-radius: 50%;
  background: #111827;
  color: white;
  cursor: pointer;
}

.send:disabled {
  background: #e5e7eb;
  color: #94a3b8;
  cursor: default;
}

.right-body {
  overflow: auto;
  padding: 16px;
}

.step,
.trace-item,
.input-pane pre,
.right-body pre {
  background: white;
  border: 1px solid #e6eaf0;
  border-radius: 10px;
}

.step {
  padding: 12px;
  margin-bottom: 12px;
}

.input-pane {
  display: flex;
  flex-direction: column;
  background: white;
  border-top: 1px solid #e6eaf0;
}

.input-head,
.input-foot {
  justify-content: space-between;
  padding: 10px 14px;
}

.input-pane textarea,
.input-pane pre {
  flex: 1;
  margin: 0 14px;
  border: 0;
  resize: none;
  font: 13px/1.6 ui-monospace, SFMono-Regular, Menlo, monospace;
}

.input-pane pre,
.right-body pre {
  white-space: pre-wrap;
  overflow: auto;
  padding: 10px;
}

.studio-right {
  display: flex;
  flex-direction: column;
  background: #fbfcfe;
  min-height: 0;
}

.right-body {
  flex: 1;
}

.intervene {
  border-top: 1px solid #e6eaf0;
  background: white;
  padding: 12px 16px 16px;
}

.interrupt-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
}

.interrupt-box p,
.chip-row {
  margin: 0;
}

.chip-row,
.node-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.interrupt-box textarea {
  min-height: 72px;
  border: 1px solid #dbe3ee;
  border-radius: 8px;
  padding: 8px 10px;
  resize: vertical;
  font: 13px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace;
}

.right-head {
  justify-content: space-between;
  padding: 10px 16px;
  border-bottom: 1px solid #e6eaf0;
  background: white;
}

.turn {
  font-size: 12px;
  letter-spacing: 0.08em;
  color: #94a3b8;
}

.turn.live {
  color: #2563eb;
}

.step {
  cursor: pointer;
}

.step.picked,
.trace-item.picked {
  border-color: #2563eb;
}

.step header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 6px 0 10px;
}

.step header i {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #cbd5e1;
}

.step header i[data-state="done"],
.step header i[data-state="completed"] {
  background: #22c55e;
}

.step header i[data-state="current"],
.step header i[data-state="waiting_approval"] {
  background: #f59e0b;
}

.step header i[data-state="rejected"],
.step header i[data-state="failed"],
.step header i[data-state="denied"] {
  background: #ef4444;
}

.step dl {
  margin: 0 0 8px 26px;
}

.step dt {
  color: #64748b;
  font-size: 12px;
}

.step dd {
  margin: 2px 0 0;
}

.trace-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  margin-bottom: 8px;
}

@media (max-width: 1100px) {
  .studio-shell {
    height: auto;
  }

  .studio-body,
  .studio-left {
    grid-template-columns: 1fr;
    grid-template-rows: 420px 240px;
  }

  .studio-body.is-chat {
    grid-template-columns: 1fr;
    grid-template-rows: auto minmax(520px, 1fr);
  }

  .studio-left.is-chat {
    grid-template-rows: minmax(520px, 1fr);
  }

  .chat-side {
    max-height: 220px;
  }

  .chat-stream,
  .composer {
    margin-left: 12px;
    margin-right: 12px;
  }

  .chat-stream {
    padding-left: 12px;
    padding-right: 12px;
  }

  .inspect {
    left: auto;
    right: 16px;
    top: 56px;
  }
}
</style>
