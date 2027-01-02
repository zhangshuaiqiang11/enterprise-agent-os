import { ref, computed, onMounted, onUnmounted, nextTick, watch, useTemplateRef } from "vue";

import { ElMessage, ElMessageBox } from "element-plus";
import { useRouter } from "vue-router";

import http, { getAccessToken, setAccessToken } from "../../api/http";

import { invokeAgentApi } from "../../api/agents";

import { getReviewTasksApi, getReviewsApi, submitDecisionApi, type ReviewTaskItem } from "../../api/reviews";

import { getAgentsApi } from "../../api/agents";

import { useAuthStore } from "../../stores/auth";

import ChatMessageList from "../../components/studio/ChatMessageList.vue";

import { useStudioChat } from "../../composables/useStudioChat";

import { studioSession } from "../../utils/studioSession";
import type { Conversation, Evidence, Interrupt, Point, Row, Run } from "../../types/studio";

import { approvalNotice, decisionKind, roles10, spokenChoice, stepLabel } from "../../utils/studioChat";
import { planScope, type ChatAsk } from "../../utils/planScope";

export function useTraceStudio() {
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
  const router = useRouter();

  const list = ref<Row[]>([]);

  const run = ref<Run>();

  const selected = ref(0);

  const active = ref("");

  // 每个窗口独立计忙，切换会话或新建对话时互不锁定；侧边栏仅在删除/清空期间锁定对应按钮
  const blankSeq = ref(0);

  const winKey = computed(() => active.value || `blank:${blankSeq.value}`);

  const busyMap = ref<Record<string, number>>({});

  const deleting = ref(false);

  function setBusy(key: string, on: boolean) {
    const next = (busyMap.value[key] || 0) + (on ? 1 : -1);
    if (next > 0) {
      busyMap.value = { ...busyMap.value, [key]: next };
    } else {
      const copy = { ...busyMap.value };
      delete copy[key];
      busyMap.value = copy;
    }
  }

  const busy = computed(() => Boolean(busyMap.value[winKey.value]));

  const link = ref("");

  // 普通工作台默认走通用对话，不把审批图当成空白新会话的底图。
  const graphId = ref("lab");

  const reviewTasks = ref<ReviewTaskItem[]>([]);

  const availableAgents = ref<string[]>([]);

  const view = ref<"graph" | "chat">("chat");

  const pane = ref<"interact" | "trace">("interact");

  const picked = ref("prepare_review");

  const raw = ref(true);

  const draft = ref('{\n  "review_id": ""\n}');

  const language = ref<"zh-CN" | "en-US">("zh-CN");

  const humanDraft = ref("");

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
    "secure-review": '{\n  "review_id": ""\n}',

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

  function latestChatTurn(r: Run) {
    const events = r.events || [];
    let start = events[0]?.seq ?? 1;
    for (let i = events.length - 1; i >= 0; i -= 1) {
      if (events[i].kind === "chat.user" || events[i].kind === "start") {
        start = events[i].seq;
        break;
      }
    }
    const reply = [...events].reverse().find((event) => event.kind === "chat.reply" && event.seq >= start);
    return { start, end: reply?.seq ?? events.at(-1)?.seq ?? start };
  }

  const chatTurnEvents = computed(() => {
    const r = run.value;
    if (!r || r.mode !== "chat") {
      return [];
    }
    const range = path.value ?? latestChatTurn(r);
    return (r.events || []).filter((event) => event.seq >= range.start && event.seq <= range.end);
  });

  const nodes = computed(() => {
    if (run.value?.mode === "chat") {
      const events = chatTurnEvents.value;
      return events.map((event, index) => ({
        id: String(event.seq),
        label: stepLabel(event.node),
        kind: index === 0 ? "start" : index === events.length - 1 ? "end" : "node",
      }));
    }
    return graphs[graphId.value] || graphs["secure-review"];
  });

  const point = computed(
    () => selected.value
      ? run.value?.events.find(e => e.seq === selected.value)
      : run.value?.events.at(-1)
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

  const choiceOnly = computed(() => decisionKind(run.value));
  const choiceNote = computed(() => {
    if (chatQuery.value.trim()) return "退出搜索后可查看当前任务的选项。";
    if (choiceOnly.value === "device") return "请点击设备方案。确认后将记录本次选择。";
    return auth.canReview ? approvalNotice : "当前账号不能审批，请等待有权限的处理人。";
  });

  const interrupt = computed<Interrupt | null>(() => {
    const r = run.value;

    if (!r || r.mode === "handoff" || final.includes(r.status)) {
      return null;
    }

    if (r.status === "waiting_approval") {
      if (!auth.canReview || (r.mode === "live" && (r.name !== "secure-review" || !r.state.thread))) {
        return null;
      }
      return {
        node: r.mode === "live" ? "human_review" : "采购审批",
        message: approvalNotice,
        options: [
          { label: "批准", value: "approve" },
          { label: "驳回", value: "reject" },
        ],
      };
    }
    if (choiceOnly.value === "device") {
      return {
        node: "it-support",
        message: "32G 缺货，请确认本次设备方案。",
        options: [
          { label: "先借 16G", value: "loan" },
          { label: "等待 32G", value: "wait" },
        ],
      };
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

  const full10 = computed(() => run.value?.mode === "plan" && run.value.state.full === true);
  const fault10 = ref("normal");
  const labOpen = ref(false);
  const historyOpen = ref(false);
  const narrow = ref(false);
  const focusPane = ref<"main" | "trace">("main");
  let narrowMedia: MediaQueryList | undefined;
  function syncNarrow() {
    narrow.value = narrowMedia?.matches ?? false;
    if (!narrow.value) historyOpen.value = false;
  }
  const cache = studioSession(auth.user);

  const {
    threadIndex,
    chatQuery,
    chatDraft,
    chatChoices,
    turns,
    visibleTurns,
    visibleThreads,
    liveSteps,
    thinking,
    clearChatLocal,
    askInChat,
    pushLocal,
    chatFlying,
    isPending,
    hasFlight,
    newFlightKey,
    beginFlight,
    appendFlight,
    updateFlightProgress,
    endFlight,
    failFlight,
    indexRun,
    markAutoRole,
    pickChat,
    sendChat,
  } = useStudioChat({
    run,
    interrupt,
    full10,
    busy,
    active,
    graphId,
    draft,
    list,
    sessionRead: cache.read,
    sessionWrite: cache.write,
    resume,
    confirmOption,
    submit,
    submitPlan,
    submitGeneralChat,
    ask,
    reviewTasks,
  });

  const draftKey = computed(() => "draft:" + (active.value || "new:" + graphId.value));
  chatDraft.value = cache.read(draftKey.value);
  watch(draftKey, k => { chatDraft.value = cache.read(k); }, { flush: "sync" });
  watch(chatDraft, v => { cache.write(draftKey.value, v); }, { flush: "sync" });
  const canAsk = computed(() =>
    graphId.value === "plan" &&
    run.value?.mode === "plan" &&
    ["completed", "partial"].includes(run.value.status)
  );
  const readOnlyNote = computed(() => {
    if (active.value && !run.value && !hasFlight(active.value)) return "正在读取对话，如长时间无响应请点击刷新。";
    if (run.value?.mode === "handoff" && !choiceOnly.value)
      return "此记录为已结束的独立交接演练。请点击左侧「新对话」再发起新任务。";
    return "";
  });

  async function ask(question: string) {
    const r = run.value;
    if (!r || !canAsk.value || busy.value || r.id !== active.value) return;
    if (question.length > 120) {
      ElMessage.warning("请将追问控制在 120 字内。");
      return;
    }
    if (!crypto.randomUUID) {
      ElMessage.warning("请通过 localhost 或 HTTPS 访问工作台。");
      return;
    }
    const targetId = r.id;
    const count = r.conversation?.turns.length || 0;
    const retryKey = "pending:" + targetId;
    const signature = JSON.stringify([count, question]);
    const pending = cache.read(retryKey);
    const clientId = pending.slice(32) === signature ? pending.slice(0, 32)
      : crypto.randomUUID().replaceAll("-", "");
    cache.write(retryKey, clientId + signature);
    if (chatDraft.value.trim() === question) chatDraft.value = "";
    setBusy(targetId, true);
    try {
      const { data } = await http.post<Conversation>("/studio/" + targetId + "/follow-ups", {
        question, client_id: clientId, expected_turns: count,
      });
      if (data.id !== targetId || !data.turns.some(t => t.id === clientId)) {
        ElMessage.warning("回执与当前追问不匹配，请刷新核对。");
        return;
      }
      cache.write(retryKey, "");
      cache.write("draft:" + targetId, "");
      if (active.value === targetId && run.value?.id === targetId) {
        if ((run.value.conversation?.turns.length || 0) <= data.turns.length) {
          run.value.conversation = data;
          indexRun(run.value);
        }
        if (chatDraft.value.trim() === question) chatDraft.value = "";
        chatQuery.value = "";
        chatList.value?.follow();
      }
      await history();
    } catch {
      // HTTP 拦截器提示失败。仍在原窗口时放回草稿供重试。
      if (active.value === targetId && !chatDraft.value.trim()) chatDraft.value = question;
    } finally {
      setBusy(targetId, false);
    }
  }

  const path = ref<Evidence>();
  const pathEvents = computed(() => {
    const range = path.value;
    const all = run.value?.events ?? [];
    return range ? all.filter(e => e.seq >= range.start && e.seq <= range.end) : all;
  });
  function showTurnGraph() {
    const r = run.value;
    view.value = "graph";
    focusPane.value = "main";
    if (r?.mode === "chat") {
      const range = latestChatTurn(r);
      path.value = { run: r.id, start: range.start, end: range.end, message: "" };
      pane.value = "trace";
    }
  }

  function inspectReply(range: Evidence) {
    const r = run.value;
    if (!r || r.id !== range.run || range.start > range.end ||
        ![range.start, range.end].every(n => r.events.some(e => e.seq === n))) {
      ElMessage.warning("对应事件不可用，请刷新原对话。");
      return;
    }
    path.value = range;
    jump10(range.end, true);
  }
  async function backToMessage() {
    const id = path.value?.message;
    path.value = undefined;
    view.value = "chat";
    await nextTick();
    await nextTick();
    if (id) document.getElementById("reply-" + id)?.scrollIntoView({block:"center"});
  }

  const chatList = useTemplateRef<InstanceType<typeof ChatMessageList>>("chatList");
  function onChatSubmit() {
    chatList.value?.follow();
    void sendChat();
  }
  const done10 = computed(() => {
    const states = (run.value?.state.states ?? {}) as Record<string,string>;
    return Object.keys(roles10).filter(id => states[id] === "completed").length;
  });
  async function start10() {
    if (busy.value || (run.value && !final.includes(run.value.status))) return;
    fresh();
    applyGraph("plan");
    // 范围确认选项在聊天区，确认开始后再切到图视图
    view.value = "chat";
    if (await submitPlan({text:"设计岗入职，设备、账号和知识库", full:true, live:false,
      concurrency:2, scenario:fault10.value})) view.value = "graph";
  }
  function jump10(seq: number, keepRange = false) {
    if (!keepRange) path.value = undefined;
    view.value = "graph";
    pane.value = "trace";
    auditOpen.value = false;
    focusPane.value = "trace";
    selected.value = seq;
    step07.value = seq;
    void nextTick(() => document.getElementById("evt10-" + seq)?.scrollIntoView({block:"nearest"}));
  }

  const planNodes = computed(() => {
    const dag = run.value?.state.dag as Dag | undefined;

    const states = ((path.value && point.value?.snapshot.states) ||
      run.value?.state.states || {}) as Record<string, string>;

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

  function eventBrief(e: Point) {
    const frame = e.snapshot.frame as
      | { phase?: string; message?: string; ms?: number }
      | undefined;
    const node = roles10[e.node] || e.node;
    const phase = frame?.phase || e.status;
    const message = String(frame?.message || "").trim();
    return { node, phase, message };
  }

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
      waiting_input: "#fef3c7",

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

  // Day04/06 · 只读取已审计的投影，缺失用量不得自行推断。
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
    path.value = undefined;
    view.value = "graph";
    pane.value = "trace";
    auditOpen.value = true;
    auditNode.value = node;
    focusPane.value = "trace";
  }
  watch(active, () => {
    auditOpen.value = false;
    auditNode.value = "";
  });

  function inspectPlan(id: string) {
    pane.value = "trace";
    focusPane.value = "trace";

    const hit = [...pathEvents.value]
      .reverse()
      .find((event) => event.node === id);

    if (!hit) {
      return void ElMessage.info("此节点尚无执行事件");
    }

    selected.value = hit.seq;
    if (path.value) jump10(hit.seq, true);
    else if (auditRows.value.some((row) => row.e.node === id)) showAudit(id);
    else auditOpen.value = false;
  }

  // 通用对话入口：接收任何自由输入，在同一 chat 会话内支持多轮追加，原样保存并记录意图识别 Trace
  // 每个会话独立记录“正在回复”，不占用全局 busy：回复生成期间可切换会话、新建对话并行提问
  async function submitGeneralChat(text: string, live = false) {
    const origin = active.value;
    // 只要当前停在一条已落库记录上，就追加到这条，不因为旧记录不是 chat 模式而另开对话
    const sameChatThread =
      origin && !isPending(origin) && (!run.value || run.value.id === origin)
        ? origin
        : "";
    // 已有会话用 run id；新对话服务端首轮还没有记录，先用临时 key 占位
    const key = sameChatThread || (origin && isPending(origin) && hasFlight(origin) ? origin : newFlightKey());
    if (!beginFlight(key, text)) {
      ElMessage.warning("这个对话正在回复中，请稍候，或切换到其他对话继续提问。");
      return;
    }
    // 先上屏用户消息并清空输入框（先清旧 key 的草稿，再切到占位窗口）
    chatDraft.value = "";
    if (!sameChatThread) enterPending(key);
    try {
      const res = await fetch("/api/v1/studio/chat/stream", {
        method: "POST",
        headers: {
          Authorization: "Bearer " + getAccessToken(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          text,
          time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          ...(sameChatThread ? { run_id: sameChatThread } : {}),
        }),
      });
      if (res.status === 401) {
        setAccessToken("");
        window.dispatchEvent(new Event("auth-expired"));
        throw Error("登录已过期，请重新登录");
      }
      if (!res.ok || !res.body) {
        const detail = await res.json().then((d) => d?.detail, () => "");
        throw Error(typeof detail === "string" && detail ? detail : "请求失败，请稍后重试");
      }

      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "";
      let id = "";
      let routed = false;
      let streamedReply = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += value;
        const frames = buf.split("\n\n");
        buf = frames.pop() || "";
        for (const frame of frames) {
          if (!frame.startsWith("data: ")) continue;
          const msg = JSON.parse(frame.slice(6));
          if (msg.type === "error") throw Error(msg.message);
          if (msg.type === "route") routed = true;
          else if (msg.type === "progress") updateFlightProgress(key, msg.event);
          else if (msg.type === "delta") {
            appendFlight(key, msg.text);
            streamedReply += msg.text;
          }
          else if (msg.type === "done") {
            id = msg.id;
            if (import.meta.env.DEV) console.info("[Chat metrics]", msg.metrics);
          }
        }
      }

      if (routed) {
        // 识别为入职规划：用户消息转为本地气泡，在聊天里逐步确认岗位、职级和办理范围
        endFlight(key);
        if (active.value === key) {
          if (!sameChatThread) active.value = "";
          const targetWin = winKey.value;
          pushLocal("user", text);
          const started = await submitPlan({ text, live });
          // 点“返回修改”时把原文放回输入框；若期间已改发新消息或离开窗口则不覆盖
          if (!started && winKey.value === targetWin && !hasFlight(active.value) && !chatDraft.value.trim()) {
            chatDraft.value = text;
          }
        } else {
          ElMessage.info("刚才的入职规划请求需要确认，请回到原窗口重新发送。");
        }
        return;
      }
      if (!id) throw Error("对话连接中断，请重试");
      // 仍停留在该窗口时，同步切换到服务端记录；期间已离开则只刷新列表，回来时 open 会读到完整内容
      if (active.value === key) {
        try {
          const { data } = await http.get<Run>("/studio/" + id);
          if (active.value === key) {
            const carry = chatDraft.value;
            active.value = id;
            cache.write("last", id);
            link.value = "已结束";
            show(data);
            // SQL results are delivered in the stream only. Keep the just-completed
            // result visible in this window without putting it in the thread index.
            const reply = run.value?.events.at(-1);
            if (reply?.kind === "chat.reply" && reply.snapshot.live_result_only === true &&
                reply.snapshot.raw_text === text.trim() && streamedReply) {
              reply.snapshot.answer = streamedReply;
            }
            if (carry) chatDraft.value = carry;
          }
        } catch {
          // 回复已保存；读取失败由 HTTP 拦截器提示，刷新后可见
        }
      }
      endFlight(key);
      await history();
    } catch (error) {
      const message = error instanceof Error ? error.message : "请求失败，请稍后重试";
      failFlight(key, message);
      if (active.value === key) {
        // 保留已收到的步骤和失败说明，原文可直接重试。
        if (!chatDraft.value.trim()) chatDraft.value = text;
      } else if (sameChatThread && !cache.read("draft:" + key)) {
        cache.write("draft:" + key, text);
      }
      ElMessage.error(message);
    }
  }

  // 进入新对话的临时窗口：服务端首轮回复落库前，会话还没有 run id
  function enterPending(key: string) {
    path.value = undefined;
    abort?.abort();
    clearChatLocal();
    active.value = key;
    run.value = undefined;
    selected.value = 0;
    link.value = "";
  }

  // =====================================================
  // 统一提交规划任务
  // =====================================================

  async function submitPlan(payload: Record<string, unknown>) {
    if (busy.value || run.value?.status === "running") {
      ElMessage.warning("当前任务仍在执行中，请等待完成或先点击取消。");
      return false;
    }
    if (choiceOnly.value) {
      ElMessage.warning("当前任务正在等待选项确认，请先完成确认或新建对话。");
      return false;
    }

    const targetWin = winKey.value;
    const original = run.value?.id;
    // 调接口期间仅将当前窗口置忙；等待用户点选项时释放，否则选项按钮会被禁用
    const ask: ChatAsk = async (body, options) => {
      setBusy(targetWin, false);
      try {
        return await askInChat(body, options);
      } finally {
        setBusy(targetWin, true);
      }
    };
    setBusy(targetWin, true);
    try {
      const confirmed = await planScope(payload, ask);
      if (winKey.value !== targetWin || run.value?.id !== original || graphId.value !== "plan") return false;
      const { data } = await http.post<{
        id: string;
      }>(
        "/studio/plan",
        confirmed
      );

      await history();

      if (winKey.value === targetWin) {
        chatDraft.value = "";
        void open(data.id);
      }
      return true;
    } catch (error) {
      // 用户点“返回修改”或放弃确认时保持安静；其他异常给出明确提示，不再静默吞错
      if (error !== "cancel" && error !== "close") {
        if (error instanceof Error && error.message && !error.message.includes("请求编号")) {
          ElMessage.warning(error.message);
        }
      }
      return false;
    } finally {
      setBusy(targetWin, false);
    }
  }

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
    if (r.mode === "chat") {
      return String(event.seq) === id;
    }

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

    if (r.mode === "chat") {
      const hit = r.events.find((item) => String(item.seq) === id);
      if (!hit) {
        return "idle";
      }
      if (["failed", "denied", "rejected", "cancelled"].includes(hit.status)) {
        return hit.status;
      }
      if (hit.status === "waiting" || hit.status.startsWith("waiting")) {
        return "current";
      }
      return "done";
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

    if (r.mode === "chat") {
      return pick(state, [
        "raw_text",
        "intent_label",
        "intent_source",
        "source_plan",
        "source_results",
        "database_trace_id",
        "slots",
        "layer",
        "allowed",
        "reason",
        "detail",
        "tool",
        "case_id",
        "quote_id",
        "review_id",
        "review_thread_id",
        "review_decision",
        "provider",
        "result_count",
        "error_code",
        "source",
        "outcome",
        "answer",
      ]);
    }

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

  function reviewSample() {
    const reviewId = reviewTasks.value[0]?.review_id || "";

    return JSON.stringify({ review_id: reviewId }, null, 2);
  }

  function applyGraph(id: string) {
    graphId.value = graphs[id] ? id : "lab";

    draft.value =
      graphId.value === "secure-review" ? reviewSample() : samples[graphId.value];

    picked.value = nodes.value[1]?.id || "__start__";
  }

  const graphOptions = computed(() => {
    const options = [
      { id: "secure-review", label: "审批复核" },
      { id: "patent-planner", label: "专利规划" },
      { id: "plan", label: "入职规划" },
      { id: "lab", label: "设备申请演练" },
    ];

    return options.filter((item) => {
      if (item.id === "secure-review" || item.id === "patent-planner") {
        return !availableAgents.value.length || availableAgents.value.includes(item.id);
      }

      return true;
    });
  });

  async function loadStudioScope() {
    try {
      const agents = await getAgentsApi();
      availableAgents.value = agents.items.map((item) => item.id);
    } catch {
      availableAgents.value = [];
    }

    if (auth.hasPermission("review:read")) {
      try {
        const tasks = await getReviewTasksApi();
        reviewTasks.value = tasks.items;
      } catch {
        reviewTasks.value = [];
      }
    } else {
      reviewTasks.value = [];
    }

    if (
      (graphId.value === "secure-review" || graphId.value === "patent-planner") &&
      availableAgents.value.length &&
      !availableAgents.value.includes(graphId.value)
    ) {
      applyGraph(graphOptions.value[0]?.id || "plan");
    } else if (graphId.value === "secure-review") {
      try {
        const current = JSON.parse(draft.value) as { review_id?: string };
        if (!reviewTasks.value.some((task) => task.review_id === current.review_id)) {
          draft.value = reviewSample();
        }
      } catch {
        draft.value = reviewSample();
      }
    }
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
    blankSeq.value += 1;
    clearChatLocal();
    cache.write("last", "new:" + id);
    path.value = undefined;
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

    indexRun(r);

    const row = list.value.find((item) => item.id === r.id);

    if (row) {
      row.status = r.status;
    }
  }

  function current() {
    return run.value;
  }

  async function open(id: string, keepLocal = false) {
    if (list.value.find(row => row.id === id)?.mode === "quote-analysis") {
      await router.push({ path: "/studio/quote-analysis", query: { run: id } });
      return;
    }
    // 新对话首轮仍在生成，服务端还没有这条记录，直接回到它的临时窗口
    if (isPending(id) && hasFlight(id)) {
      enterPending(id);
      return;
    }
    path.value = undefined;
    if (!keepLocal) clearChatLocal();
    humanDraft.value = "";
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

      if (data.mode === "quote-analysis") {
        await router.push({ path: "/studio/quote-analysis", query: { run: id } });
        return;
      }
      cache.write("last", id);
      const pending = cache.read("pending:" + id).slice(0, 32);
      const saved = data.conversation?.turns.find(t => t.id === pending);
      if (saved) {
        if (chatDraft.value.trim() === saved.question) chatDraft.value = "";
        cache.write("pending:" + id, "");
      }
      step07.value = null;

      if (data.mode === "handoff") {
        clearChatLocal();
      } else {
        applyGraph(
          data.mode === "plan"
            ? "plan"
            : data.mode === "live"
              ? data.name
              : "lab"
        );
      }

      if (data.mode === "plan") {
        clearChatLocal();

        pane.value = "trace";

        draft.value = JSON.stringify(
          {
            text: data.state.text || data.state.goal,
            ...(data.state.full ? { full:true } : {}),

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
    const targetWin = winKey.value;
    setBusy(targetWin, true);

    try {
      const { data } = await http.post("/studio/lab?mode=" + mode);

      markAutoRole(data.id);
      await history();
      if (winKey.value === targetWin) {
        void open(data.id, true);
      }
    } finally {
      setBusy(targetWin, false);
    }
  }

  async function invokeLive(payload: Record<string, unknown>) {
    const agent = graphId.value;
    const lang = language.value;
    const rawInput = chatDraft.value.trim();
    const label = rawInput || String(payload.topic || payload.review_id || agent);
    const key = newFlightKey();
    beginFlight(key, label, agent);
    chatDraft.value = "";
    enterPending(key);
    setBusy(key, true);
    try {
      const result = await invokeAgentApi(agent, {
        input: payload,
        language: lang,
      });

      await history();

      const targetId =
        result.run_id ||
        list.value.find((item) => item.name === agent)?.id ||
        list.value[0]?.id;

      if (active.value === key && targetId) {
        void open(targetId);
      }
      endFlight(key);

      if (result.status === "waiting_input") {
        ElMessage.success("工作流已进入人工审批");
      }
    } catch (error) {
      // 失败后留下刚发出的问题和失败说明，输入框也把原文放回去
      const message =
        error instanceof Error && error.message
          ? error.message
          : "这次发送失败，请稍后重试。";
      failFlight(key, message);
      const known = new Set(list.value.map((item) => item.id));
      try {
        await history();
      } catch {
        // 列表刷新失败时，至少保住当前窗口里的问题
      }
      if (active.value === key) {
        const created = list.value.find((item) => !known.has(item.id));
        if (created) {
          endFlight(key);
          await open(created.id);
        }
        if (rawInput) chatDraft.value = rawInput;
      }
      return false;
    } finally {
      setBusy(key, false);
    }

    return true;
  }

  async function submit() {
    if (busy.value) {
      return false;
    }

    const payload = readDraft();

    if (!payload) {
      return false;
    }
    if (graphId.value === "plan") {
      return submitPlan(payload);
    }

    if (graphId.value === "lab") {
      const mode = payload.mode === "deny" ? "deny" : "normal";

      await start(mode);
      return true;
    }

    return invokeLive(payload);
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

    const targetId = r.id;
    setBusy(targetId, true);

    try {
      if (r.status === "waiting_approval" && action !== "cancel") {
        if (!auth.canReview || (action !== "approve" && action !== "reject")) return;
        if (r.mode !== "live") {
          await ElMessageBox.confirm("本次操作为演练，将记录「" + labels[action] + "」。", "确认采购审批", {
            confirmButtonText: "确认" + labels[action], cancelButtonText: "返回",
          });
          if (run.value?.id !== r.id || run.value.rev !== r.rev || !auth.canReview) return;
        }
      }
      if (r.mode === "live") {
        if (action === "rerun" || action === "retry" || action === "fork") {
          const payload =
            action === "fork" ? readDraft() || liveInput() : liveInput();

          if (!payload) {
            return;
          }

          setBusy(targetId, false);

          await invokeLive(payload);

          return;
        }

        if (!r.state.thread || r.status !== "waiting_approval" ||
            (action !== "approve" && action !== "reject") || !auth.canReview) return;
        const decision = action;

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
            labels[decision],
          "核对审批决定",
          { confirmButtonText: "确认" + labels[decision], cancelButtonText: "返回" }
        );
        if (run.value?.id !== r.id || run.value.rev !== r.rev || !auth.canReview) return;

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

          setBusy(targetId, false);

          if (active.value === targetId) {
            void open(data.id);
          }

          return;
        }
      }
    } catch {
      // HTTP错误由已有拦截器统一提示
      // 用户关闭确认框也会进入这里
    } finally {
      setBusy(targetId, false);

      if (active.value === targetId) {
        void open(targetId);
      }
    }
  }

  // 只有按钮可以进入这个分支。聊天和流程图共享同一套判断。
  async function confirmOption(value: string) {
    const r = run.value;
    if (!r || busy.value) return;
    if (!choiceOnly.value) return resume(value);
    if (choiceOnly.value === "approval") {
      if (auth.canReview && (value === "approve" || value === "reject")) {
        await act(value);
      }
      return;
    }
    if (value !== "loan" && value !== "wait") return;
    const targetId = r.id;
    setBusy(targetId, true);
    try {
      await ElMessageBox.confirm("本次将记录「" + spokenChoice(value) + "」。", "核对设备方案", {
        confirmButtonText: "确认" + spokenChoice(value), cancelButtonText: "重新选择",
      });
    } catch {
      return;
    } finally {
      setBusy(targetId, false);
    }
    if (run.value?.id !== r.id || run.value.rev !== r.rev || choiceOnly.value !== "device") {
      ElMessage.warning("任务已变化，请核对最新状态。");
      return;
    }
    if (r.mode === "handoff") return send07("design", value);
    await act("input", { value });
  }

  async function resume(value?: string) {
    if (choiceOnly.value) return;
    const text = (value ?? humanDraft.value).trim();
    if (!text) return;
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
    blankSeq.value += 1;
    path.value = undefined;
    chatQuery.value = "";
    abort?.abort();

    active.value = "";

    run.value = undefined;

    selected.value = 0;
    chatDraft.value = "";

    link.value = "";

    // 新对话必须回到普通聊天。上一张审批图和待办选项都不能留下来。
    applyGraph("lab");
    cache.write("last", "new:lab");

    clearChatLocal();
  }

  async function removeThreads(picked: string[]) {
    // 临时占位的新对话还没有服务端记录，不可删除
    const ids = picked.filter((id) => !isPending(id));
    if (!ids.length || deleting.value) return;

    deleting.value = true;

    try {
      if (ids.length === 1) {
        await http.delete("/studio/" + ids[0]);
      } else {
        await http.post("/studio/delete", { ids });
      }

      const removed = new Set(ids);
      for (const id of ids) {
        cache.write("draft:" + id, "");
        cache.write("pending:" + id, "");
        delete threadIndex.value[id];
      }

      await history();

      if (removed.has(active.value)) {
        if (list.value.length) {
          clearChatLocal();
          void open(list.value[0].id);
        } else {
          fresh();
        }
      }

      ElMessage.success(
        ids.length === 1 ? "已删除对话" : `已删除 ${ids.length} 条对话`
      );
    } finally {
      deleting.value = false;
    }
  }

  async function clearThreads() {
    if (deleting.value) return;

    deleting.value = true;

    try {
      await http.post("/studio/delete", { clear_all: true });
      cache.clear();
      threadIndex.value = {};

      await history();

      fresh();

      ElMessage.success("已清空全部对话");
    } finally {
      deleting.value = false;
    }
  }

  watch(
    () => interrupt.value?.node,
    () => {
      humanDraft.value = "";
    }
  );

  onMounted(async () => {
    narrowMedia = window.matchMedia("(max-width: 860px)");
    syncNarrow();
    narrowMedia.addEventListener("change", syncNarrow);

    await loadStudioScope();

    await history();

    if (active.value) return;
    const last = cache.read("last");
    if (last.startsWith("new:")) {
      // 刷新后仍停在空白新对话，不把上次的审批图重新铺回来。
      fresh();
    } else if (last && list.value.some(row => row.id === last)) {
      void open(last);
    } else if (!last && list.value[0]) {
      void open(list.value[0].id);
    }
  });

  // 切到其他窗口时，后台仍在运行的任务（如入职规划）完成后自动刷新侧边栏状态
  let bgPoll: ReturnType<typeof setInterval> | null = null;
  watch(
    () => list.value.some((row) => row.status === "running" && row.id !== active.value),
    (hasBgRunning) => {
      if (hasBgRunning && !bgPoll) {
        bgPoll = setInterval(() => void history(), 2500);
      } else if (!hasBgRunning && bgPoll) {
        clearInterval(bgPoll);
        bgPoll = null;
      }
    }
  );

  onUnmounted(() => {
    active.value = "";

    abort?.abort();
    if (bgPoll) clearInterval(bgPoll);

    narrowMedia?.removeEventListener("change", syncNarrow);
  });
  // =====================================================
  // Day04-07 移交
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
  async function send07(role: string, choice?: "loan" | "wait") {
    if (busy.value) return;

    const r = run.value;
    const targetWin = winKey.value;

    setBusy(targetWin, true);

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

      // 仍在发起窗口时切换至实时观测
      if (winKey.value === targetWin) {
        void open(data.id);
      }
    } finally {
      setBusy(targetWin, false);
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

  return {
    list,
    run,
    selected,
    active,
    busy,
    deleting,
    link,
    graphId,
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
    fault10,
    labOpen,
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
    start10,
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
    graphOptions,
    reviewTasks,
    fresh,
    removeThreads,
    clearThreads,
    is07,
    step07,
    point07,
    send07,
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
  };
}
