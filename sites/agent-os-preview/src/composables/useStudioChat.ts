import { computed, ref, watch, type ComputedRef, type Ref } from "vue";

import { ElMessage } from "element-plus";

import http from "../api/http";

import type { ReviewTaskItem } from "../api/reviews";

import type {
  ChatMessage,
  ChatStep,
  Interrupt,
  InterruptOption,
  Point,
  Row,
  Run,
} from "../types/studio";
import { applyChatProgress, savedChatProgress } from "../utils/chatProgress";

import {
  ago,
  chatStatus,
  deviceAdvice,
  interruptPrompt,
  isChatUser,
  approvalNotice,
  decisionKind,
  readChatIntent,
  roleChoices,
  roleLabel,
  spokenChoice,
  stepLabel,
  stepsOf,
  userChatBody,
} from "../utils/studioChat";

const replyDelay = 400;

const controlKinds = new Set([
  "start",
  "retry",
  "rerun",
  "fork",
  "pause",
  "resume",
  "cancel",
  "step",
]);

type Deps = {
  run: Ref<Run | undefined>;
  interrupt: ComputedRef<Interrupt | null>;
  full10: ComputedRef<boolean>;
  busy: Readonly<Ref<boolean>>;
  active: Ref<string>;
  graphId: Ref<string>;
  draft: Ref<string>;
  list: Ref<Row[]>;
  sessionRead?: (key: string) => string;
  sessionWrite?: (key: string, value: string) => void;
  resume: (value?: string) => Promise<unknown>;
  confirmOption: (value: string) => Promise<unknown>;
  submit: () => Promise<unknown>;
  reviewTasks?: Ref<ReviewTaskItem[]>;
  ask: (question: string) => Promise<void>;
  submitPlan: (payload: Record<string, unknown>) => Promise<unknown>;
  submitGeneralChat?: (text: string, live?: boolean) => Promise<unknown>;
};

export function useStudioChat(deps: Deps) {
  const { run, interrupt, full10, busy, graphId, draft, list } = deps;

  const chatQuery = ref("");

  const threadIndex = ref<Record<string, string>>({});

  const chatDraft = ref("");

  const localTurns = ref<ChatMessage[]>([]);

  const chatAsk = ref<{
    body: string;
    options: InterruptOption[];
  } | null>(null);

  const pendingRole = ref("");

  const applyingRole = ref(false);

  function readAutoRoleRuns(): Record<string, true> {
    try {
      const raw = deps.sessionRead
        ? deps.sessionRead("auto_role")
        : "";
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? parsed
        : {};
    } catch {
      return {};
    }
  }

  const autoRoleRuns = ref<Record<string, true>>(readAutoRoleRuns());

  const chatNote = ref(0);

  function graphLabel(name: string) {
    const labels: Record<string, string> = {
      "secure-review": "审批复核",
      "patent-planner": "专利规划",
      plan: "入职规划",
      lab: "设备申请演练",
    };

    return labels[name] || name;
  }

  const typing = computed(() => localTurns.value.some((item) => item.hidden));

  function pushLocal(role: "user" | "assistant", body: string) {
    chatNote.value += 1;

    const id = chatNote.value;

    const hidden = role === "assistant";

    localTurns.value = [
      ...localTurns.value,
      {
        id: "local-" + id,
        role,
        title: role === "user" ? "你" : "助手",
        body,
        time: "刚刚",
        at: new Date().toISOString(),
        hidden,
      },
    ];

    if (hidden) {
      setTimeout(() => {
        localTurns.value = localTurns.value.map((item) =>
          item.id === "local-" + id ? { ...item, hidden: false } : item
        );
      }, replyDelay);
    }
  }

  // 进行中的自由对话回复，按会话 key 独立记录，互不阻塞：
  // 已有会话用其 run id；新对话首轮服务端还没有记录，用 pending-N 占位。
  type Flight = {
    text: string;
    at: string;
    reply: string;
    replyAt: string;
    name: string;
    steps: ChatStep[];
    failed?: boolean;
  };

  const flights = ref<Record<string, Flight>>({});

  let flightSeq = 0;

  function isPending(id: string) {
    return id.startsWith("pending-");
  }

  function hasFlight(id: string) {
    return Boolean(flights.value[id]);
  }

  function newFlightKey() {
    flightSeq += 1;

    return "pending-" + flightSeq;
  }

  function beginFlight(key: string, text: string, name = "智能对话") {
    if (flights.value[key] && !flights.value[key].failed) {
      return false;
    }

    flights.value[key] = {
      text,
      at: new Date().toISOString(),
      reply: "",
      replyAt: "",
      name,
      steps: [],
    };

    return true;
  }

  function appendFlight(key: string, delta: string) {
    const flight = flights.value[key];

    if (flight) {
      flight.reply += delta;
      flight.replyAt ||= new Date().toISOString();
    }
  }

  function updateFlightProgress(key: string, event: unknown) {
    const flight = flights.value[key];
    if (flight) flight.steps = applyChatProgress(flight.steps, event);
  }

  function endFlight(key: string) {
    delete flights.value[key];
  }

  function failFlight(key: string, reply: string) {
    const flight = flights.value[key];

    if (!flight) {
      return;
    }

    flight.reply = reply;
    flight.replyAt = new Date().toISOString();
    flight.failed = true;
    flight.steps = flight.steps.map(step => step.state === "active"
      ? { id: step.id, label: step.label, depth: step.depth, state: "unknown" } : step);
  }

  const chatFlying = computed(() => {
    const flight = flights.value[deps.active.value];

    return Boolean(flight && !flight.failed);
  });

  const flightTurns = computed<ChatMessage[]>(() => {
    const flight = flights.value[deps.active.value];

    if (!flight) {
      return [];
    }

    const out: ChatMessage[] = [
      {
        id: "flight-q",
        role: "user",
        title: "你",
        body: flight.text,
        time: "刚刚",
        at: flight.at,
      },
    ];

    if (flight.reply) {
      out.push({
        id: "flight-a",
        role: "assistant",
        title: "助手",
        body: flight.reply,
        time: "刚刚",
        at: flight.replyAt,
        steps: flight.steps,
        live: !flight.failed,
      });
    }

    return out;
  });

  // 等待用户在输入框上方选项中作答的提问（如入职范围确认）；离开或改发文字视为放弃
  let askResolve: ((value: string | null) => void) | null = null;

  function settleAsk(value: string | null) {
    const resolve = askResolve;
    askResolve = null;
    resolve?.(value);
  }

  function askInChat(body: string, options: InterruptOption[]) {
    settleAsk(null);
    setChatAsk(body, options);

    return new Promise<string | null>((resolve) => {
      askResolve = resolve;
    });
  }

  function clearChatLocal() {
    settleAsk(null);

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
    if (chatQuery.value.trim() || applyingRole.value || typing.value) {
      return [];
    }

    if (decisionKind(run.value) === "device") {
      return [
        { label: "先借 16G", value: "loan" },
        { label: "等待 32G", value: "wait" },
      ];
    }
    if (decisionKind(run.value) === "approval") return interrupt.value?.options ?? [];
    if (chatAsk.value?.options.length) return chatAsk.value.options;

    if (
      graphId.value === "secure-review" &&
      !run.value &&
      deps.reviewTasks?.value.length
    ) {
      return deps.reviewTasks.value.map((task) => ({
        label: `${task.title}（${task.review_id}）`,
        value: "review:" + task.review_id,
      }));
    }

    if (!interrupt.value) {
      return [];
    }

    if (full10.value) return interrupt.value.options;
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
          autoRoleRuns.value[run.value.id] &&
          localTurns.value.length)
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
        return approvalNotice;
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
        if (returned.snapshot?.http_error === 404) {
          return "没有找到这张审批单。请选择本租户的审批任务后再发。";
        }

        return "这次没有处理成功，请检查输入后再试。";
      }
    }

    if (last.kind === "cancel" || last.status === "cancelled") {
      return "已取消这次对话。";
    }

    return "";
  }

  function evidence(r: Run, points: Point[], end: Point) {
    return {
      run: r.id,
      start: points[0]?.seq ?? end.seq,
      end: end.seq,
      message: "event-" + end.seq,
    };
  }

  function handoffMessages(r: Run): ChatMessage[] {
    const out: ChatMessage[] = [];
    let bucket: Point[] = [];
    let badChoice = false;

    for (const event of r.events || []) {
      if (event.kind === "start") {
        const role = String(event.snapshot?.role || r.state.role || "");
        out.push({
          id: event.seq,
          role: "user",
          title: "你",
          body:
            role === "test"
              ? "开始第 07 课全量验收"
              : `申请入职设备（岗位：${roleLabel(role)}）`,
          time: ago(event.at),
          at: event.at,
        });
        continue;
      }

      if (event.kind === "resume") {
        const submitted = String(event.snapshot?.submitted || "");
        badChoice = submitted === "bad";
        out.push({
          id: event.seq,
          role: "user",
          title: "你",
          body: spokenChoice(submitted || "已回复"),
          time: ago(event.at),
          at: event.at,
        });
        continue;
      }

      bucket.push(event);

      let body = "";

      if (event.kind === "等待员工选择") {
        const q = String(
          event.snapshot?.question || r.state.question || "请选择设备方案。"
        );
        body = badChoice ? `选项无效，请重新选择：${q}` : q;
        badChoice = false;
      } else if (event.kind === "已归档") {
        body = String(
          event.snapshot?.answer ||
            event.snapshot?.plan ||
            r.state.answer ||
            "HR 已归档"
        );
      } else if (event.kind === "全部断言通过") {
        const rpc = Array.isArray(event.snapshot?.rpc)
          ? event.snapshot.rpc.length
          : 0;
        body = rpc
          ? `第 07 课全量验收通过，共完成 ${rpc} 次远程调用校验。`
          : "第 07 课全量验收通过。";
      } else if (event.status === "failed") {
        body = `执行失败：${event.kind}`;
      }

      if (body) {
        const steps = stepsOf(bucket, false);
        out.push({
          id: "event-" + event.seq,
          evidence: evidence(r, bucket, event),
          role: "assistant",
          title: "助手",
          body,
          time: ago(event.at),
          at: event.at,
          ...(steps.length ? { steps } : {}),
        });
        bucket = [];
      }
    }

    return out;
  }

  function formatPlanEnd(
    r: Run,
    frame: Record<string, unknown> | undefined,
    notes: string[]
  ) {
    const answer = String(r.state.answer || "").trim();
    if (answer) {
      return answer;
    }

    const outputs = (frame?.outputs || {}) as Record<string, string>;
    const errors = (frame?.errors || {}) as Record<string, string>;
    const skipped = (frame?.skipped || {}) as Record<string, string[]>;
    const lines = [
      ...Object.entries(outputs).map(([k, v]) => `${stepLabel(k)}：${v}`),
      ...Object.keys(errors).map((k) => `${stepLabel(k)}：执行异常，未生成建议`),
      ...Object.keys(skipped).map((k) => `${stepLabel(k)}：因前置步骤未完成已跳过`),
    ];

    if (lines.length) {
      return lines.join("\n");
    }

    const msg = String(frame?.message || "").trim();
    if (msg && !msg.startsWith("只读建议")) {
      return msg.replace(/，缓存已核对$/, "");
    }

    return notes.join("\n") || msg;
  }

  function planMessages(r: Run): ChatMessage[] {
    const out: ChatMessage[] = [];
    let bucket: Point[] = [];
    let notes: string[] = [];

    for (const event of r.events || []) {
      const frame = event.snapshot?.frame as Record<string, unknown> | undefined;

      if (event.kind === "start") {
        // 永远原样展示用户输入的原始提问，不用结构化规划槽位覆盖用户的消息气泡
        const original = String(
          r.state.raw_text ||
            event.snapshot?.raw_text ||
            r.state.text ||
            event.snapshot?.text ||
            r.state.goal ||
            ""
        ).trim();
        out.push({
          id: event.seq,
          role: "user",
          title: "你",
          body: original || "已提交入职规划",
          time: ago(event.at),
          at: event.at,
        });
        continue;
      }

      if (event.kind === "resume") {
        const raw = spokenChoice(String(frame?.message || "").trim());
        out.push({
          id: event.seq,
          role: "user",
          title: "你",
          body: raw || "已回复",
          time: ago(event.at),
          at: event.at,
        });
        bucket = [event];
        notes = [];
        continue;
      }

      bucket.push(event);

      if (
        event.kind === "agent.end" &&
        ["hr", "account", "device", "kb"].includes(event.node)
      ) {
        const msg = String(frame?.message || "").trim();
        if (msg && !msg.startsWith("{") && !msg.startsWith("[")) {
          notes.push(`${stepLabel(event.node)}：${msg}`);
        }
      }

      let body = "";

      if (event.kind === "interrupt") {
        const q = String(frame?.message || "需要你确认后才能继续。").trim();
        body = notes.length ? `${notes.join("\n")}\n\n${q}` : q;
      } else if (event.kind === "policy.denied" || event.status === "denied") {
        body = String(frame?.message || "计划未通过校验。");
      } else if (event.kind === "memory.review" || event.kind === "run.error") {
        body = String(frame?.message || "本次执行未完全成功，请查看处理过程。");
      } else if (
        event.kind === "plan.end" ||
        event.kind === "cancel" ||
        event.status === "cancelled" ||
        event.status === "failed"
      ) {
        body = event.status === "cancelled"
          ? "已取消这次入职规划。"
          : r.state.full && event.kind === "plan.end"
            ? String(frame?.message || "本轮已结束，请查看处理过程。")
            : formatPlanEnd(r, frame, notes);
      }

      if (body) {
        if (event.kind === "plan.end" && !r.state.full) {
          body += "\n以上为入职建议，未执行开户或发放。";
          if (r.state.profile?.review) body += "\n管理权限须核实任命、团队范围及审批结果。";
        }
        const steps = stepsOf(bucket, false);
        out.push({
          id: "event-" + event.seq,
          evidence: evidence(r, bucket, event),
          role: "assistant",
          title: "助手",
          body,
          time: ago(event.at),
          at: event.at,
          ...(steps.length ? { steps } : {}),
        });
        bucket = [];
        notes = [];
      }
    }

    if (r.conversation?.id === r.id) {
      for (const t of r.conversation.turns) {
        const time = ago(t.at);
        out.push(
          { id: "q-" + t.id, role: "user", title: "你", body: t.question, time, at: t.at },
          { id: "a-" + t.id, role: "assistant", title: "本次记录", body: t.answer, time, at: t.at,
            evidence: { run: r.id, start: t.start, end: t.end, message: "a-" + t.id } }
        );
      }
    }
    return out;
  }

  function generalChatMessages(r: Run): ChatMessage[] {
    const out: ChatMessage[] = [];
    let bucket: Point[] = [];

    for (const event of r.events || []) {
      if (event.kind === "start" || event.kind === "chat.user") {
        const rawText = String(
          event.snapshot?.raw_text ||
            event.snapshot?.text ||
            event.snapshot?.case_id ||
            (event.kind === "start"
              ? r.state.raw_text || r.state.text || r.state.case_id
              : "") ||
            ""
        );
        out.push({
          id: event.seq,
          role: "user",
          title: "你",
          body: rawText,
          time: ago(event.at),
          at: event.at,
        });
        bucket = [event];
        continue;
      }

      bucket.push(event);

      if (event.kind === "chat.reply") {
        const answer = String(event.snapshot?.answer || r.state.answer || "");
        const steps = Array.isArray(event.snapshot?.progress)
          ? savedChatProgress(event.snapshot.progress) : stepsOf(bucket, false);
        out.push({
          id: "event-" + event.seq,
          evidence: evidence(r, bucket, event),
          role: "assistant",
          // 气泡正文保持干净对话感；意图识别结果收纳到「本轮执行路径」和「处理过程」里查看
          title: "助手",
          body: answer,
          ...(event.snapshot?.tool === "quote_analysis" && event.snapshot?.outcome === "queued" &&
              typeof event.snapshot?.analysis_run_id === "string" && /^[a-f0-9]{32}$/.test(event.snapshot.analysis_run_id)
              ? { analysisRunId: event.snapshot.analysis_run_id } : {}),
          time: ago(event.at),
          at: event.at,
          ...(steps.length ? { steps } : {}),
        });
        bucket = [];
      }
    }

    return out;
  }

  function turnsForRun(r: Run | undefined, includeLocalSkip = false): ChatMessage[] {
    if (!r) {
      return [];
    }

    if (r.mode === "chat") {
      return generalChatMessages(r);
    }

    if (r.mode === "plan") {
      return planMessages(r);
    }

    if (r.mode === "handoff") {
      return handoffMessages(r);
    }

    const events = r.events || [];

    const grouped: ChatMessage[] = [];

    let bucket: Point[] = [];

    const flush = () => {
      if (!bucket.length) {
        return;
      }

      const body = assistantReply(bucket);

      if (body) {
        const first = bucket[0];

        const steps = stepsOf(bucket, false);

        grouped.push({
          id: "event-" + bucket[bucket.length - 1].seq,
          evidence: evidence(r, bucket, bucket[bucket.length - 1]),
          role: "assistant",
          title: "助手",
          body,
          time: ago(bucket.at(-1)?.at || first.at),
          at: bucket.at(-1)?.at || first.at,
          ...(steps.length ? { steps } : {}),
        });
      }

      bucket = [];
    };

    for (const event of events) {
      if (r.mode === "live" && event.kind === "start") {
        const target = String(
          event.snapshot?.review_id || event.snapshot?.topic || ""
        ).trim();
        if (target) {
          grouped.push({
            id: event.seq,
            role: "user",
            title: "你",
            body: target,
            time: ago(event.at),
            at: event.at,
          });
        }
        continue;
      }

      if (isChatUser(event)) {
        flush();

        if (
          includeLocalSkip &&
          localTurns.value.length &&
          autoRoleRuns.value[r.id] &&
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
          at: event.at,
        });

        if (r.mode === "live" && event.kind === "resume") {
          grouped.push({
            id: "event-" + event.seq,
            evidence: evidence(r, [event], event),
            role: "assistant",
            title: "助手",
            body:
              event.status === "completed"
                ? "已批准，复核完成。"
                : "已驳回该复核请求。",
            time: ago(event.at),
            at: event.at,
          });
        }
      } else if (controlKinds.has(event.kind)) {
        flush();
      } else {
        bucket.push(event);
      }
    }

    flush();

    return grouped;
  }

  function serverTurns(): ChatMessage[] {
    return turnsForRun(run.value, true);
  }

  const turns = computed<ChatMessage[]>(() => [
    ...[...serverTurns(), ...localTurns.value]
      .sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0))
      .filter((item) => !item.hidden),
    // 进行中的回复永远排在最后，不参与按时间排序，避免浏览器与服务端时钟差导致错位
    ...flightTurns.value,
  ]);

  const visibleTurns = computed(() => {
    const query = chatQuery.value.trim().toLowerCase();

    if (!query) {
      return turns.value;
    }

    const matched = turns.value.filter((item) =>
      item.body.toLowerCase().includes(query)
    );

    return matched;
  });

  const liveSteps = computed(() => {
    const flight = flights.value[deps.active.value];
    if (flight) return flight.steps;
    const r = run.value;

    if (!r || r.status !== "running") {
      return [];
    }

    let start = 0;

    r.events.forEach((event, index) => {
      if (isChatUser(event) || controlKinds.has(event.kind)) {
        start = index + 1;
      }
    });

    return stepsOf(r.events.slice(start), r.status === "running");
  });

  const thinking = computed(() => {
    const flight = flights.value[deps.active.value];

    // 当前窗口有进行中的回复：出第一个字之前显示“正在思考”，之后由气泡接管
    if (flight) {
      return !flight.reply && !flight.failed;
    }

    return busy.value || run.value?.status === "running" || typing.value;
  });

  function indexRun(r: Run) {
    threadIndex.value = {
      ...threadIndex.value,
      [r.id]: turnsForRun(r)
        .map((item) => item.body)
        .join("\n"),
    };
  }

  async function indexThreads() {
    await Promise.all(
      list.value.map(async (row) => {
        if (threadIndex.value[row.id]) {
          return;
        }

        try {
          const { data } = await http.get<Run>("/studio/" + row.id);

          indexRun(data);
        } catch {
          // 单条对话检索失败时跳过，不影响其余结果
        }
      })
    );
  }

  // 侧边栏数据：新对话首轮占位行 + 正在回复的会话标记为“处理中”
  const threadRows = computed<Row[]>(() => [
    ...Object.entries(flights.value)
      .filter(([key]) => isPending(key))
      .map(([key, flight]) => ({
        id: key,
        name: graphLabel(flight.name),
        status: flight.failed ? "failed" : "running",
        summary: Array.from(flight.text.replace(/\s+/g, "")).slice(0, 10).join(""),
        updated: flight.at,
      })),
    ...list.value.map((row) =>
      flights.value[row.id]
        ? { ...row, name: graphLabel(row.name), status: flights.value[row.id].failed ? "failed" : "running" }
        : { ...row, name: graphLabel(row.name) }
    ),
  ]);

  const visibleThreads = computed(() => {
    const query = chatQuery.value.trim().toLowerCase();

    if (!query) {
      return threadRows.value;
    }

    return threadRows.value.filter((row) =>
      [
        row.name,
        row.id,
        row.status,
        chatStatus(row.status),
        row.summary || "",
        roleLabel(row.summary || ""),
        threadIndex.value[row.id] || "",
      ].some((text) => text.toLowerCase().includes(query))
    );
  });

  watch(chatQuery, (query) => {
    if (query.trim()) {
      void indexThreads();
    }
  });

  function markAutoRole(id: string) {
    if (!pendingRole.value && !applyingRole.value) {
      return;
    }

    autoRoleRuns.value = {
      ...autoRoleRuns.value,
      [id]: true,
    };

    deps.sessionWrite?.("auto_role", JSON.stringify(autoRoleRuns.value));
  }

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
        await deps.resume(role);
      } finally {
        applyingRole.value = false;
      }
    }
  );

  async function startLabChat(role = "") {
    pendingRole.value = role;

    applyingRole.value = Boolean(role);

    draft.value = JSON.stringify({ mode: "normal" }, null, 2);

    await deps.submit();
  }

  async function pickChat(option: InterruptOption) {
    if (busy.value) {
      return;
    }

    if (decisionKind(run.value)) return deps.confirmOption(option.value);

    if (option.value.startsWith("review:")) {
      chatDraft.value = option.value.slice("review:".length);
      await sendChat();
      return;
    }

    if (askResolve) {
      pushLocal("user", option.label);
      chatAsk.value = null;
      settleAsk(option.value);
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
        await deps.resume(role);
        return;
      }

      await startLabChat(role);

      return;
    }

    await deps.resume(option.value);
  }

  async function sendChat() {
    const text = chatDraft.value.trim();

    if (!text || busy.value) {
      return;
    }

    // 有待作答的选项提问时直接改发文字，视为放弃该提问，按新消息处理
    if (askResolve) {
      chatAsk.value = null;
      settleAsk(null);
    }

    // 回车、粘贴及旧输入框事件都不能提交待确认动作。
    if (decisionKind(run.value)) {
      ElMessage.info("当前任务正在等待点击选项确认，文字不会直接提交。");
      return;
    }

    // 仅当当前图仍是 plan 且处于已完成/部分完成态时，才走只读追问分支
    if (
      graphId.value === "plan" &&
      run.value?.mode === "plan" &&
      ["completed", "partial"].includes(run.value.status)
    ) {
      return deps.ask(text);
    }
    if (run.value?.mode === "handoff" && run.value.status !== "waiting_input") {
      ElMessage.info("当前交接演练已结束，请点击左侧「新对话」再发起任务。");
      return;
    }
    const specialRun = Boolean(
      run.value && ["plan", "handoff", "lab"].includes(run.value.mode),
    );

    if (!specialRun && deps.submitGeneralChat) {
      const live = text.startsWith("/live ");
      const rawText = live ? text.slice(6).trim() : text;
      if (!rawText) {
        ElMessage.warning("请输入具体内容。");
        return;
      }
      // 业务对话不再让用户先选模块。意图识别和权限判定都在服务端完成。
      return deps.submitGeneralChat(rawText, live);
    }

    if (graphId.value === "plan" || run.value?.mode === "chat") {
      const live = text.startsWith("/live ");
      const rawText = live ? text.slice(6).trim() : text;
      if (!rawText) {
        ElMessage.warning("请输入具体内容。");
        return;
      }
      // 意图识别在服务端对话流内完成（大模型语义判断），识别为入职规划时再转入 DAG 确认
      if (deps.submitGeneralChat) {
        return deps.submitGeneralChat(rawText, live);
      }
      return deps.submitPlan({
        text: rawText,
        live,
      });
    }

    const intentPreview = readChatIntent(text);
    if (intentPreview.kind === "file_audit" && deps.submitGeneralChat) {
      return deps.submitGeneralChat(text);
    }

    // 仅对需要原样 JSON 提交的模式预校验语法，避免提交前清空用户输入丢失文本
    if (text.startsWith("{")) {
      try {
        JSON.parse(text);
      } catch {
        ElMessage.warning("JSON 格式不正确，请检查逗号、引号或括号。");
        return;
      }
    }

    if (chatAsk.value) {
      chatDraft.value = "";
      pushLocal("user", text);

      const intent = readChatIntent(text);

      const askingHr = chatAsk.value.body.includes("HR 问题");

      chatAsk.value = null;

      if (intent.kind === "role") {
        if (interrupt.value && run.value?.status === "waiting_input") {
          await deps.resume(intent.value);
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

      // 明确表达「我是 HR」才进入 HR 岗位流程，单独输入 HR 继续二次确认避免误判
      if (/我是\s*hr|岗位.*hr|hr.*岗位/i.test(text)) {
        await startLabChat("HR");
        return;
      }

      askHrIntent();

      return;
    }

    if (interrupt.value) {
      chatDraft.value = "";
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
          await deps.resume(intent.value);
          return;
        }

        if (intent.kind === "ambiguous") {
          askHrIntent();
          return;
        }
      }

      await deps.resume(text);

      return;
    }

    if (graphId.value === "lab") {
      chatDraft.value = "";
      pushLocal("user", text);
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
      const tasks = deps.reviewTasks?.value || [];
      const matched = tasks.find(
        (task) => task.review_id === text || task.title === text
      );
      const reviewId = matched?.review_id || (/^review-\d+$/.test(text) ? text : "");

      if (!reviewId) {
        const hint = tasks.length
          ? tasks.map((task) => `${task.title}（${task.review_id}）`).join("、")
          : "当前账号没有可复核的审批单";
        ElMessage.warning(`审批复核要发审批单号，不能把普通聊天内容当成单号。可用：${hint}`);
        return;
      }

      draft.value = JSON.stringify({ review_id: reviewId }, null, 2);
    } else if (graphId.value === "patent-planner") {
      draft.value = JSON.stringify({ topic: text }, null, 2);
    }

    const ok = await deps.submit();
    // 只有提交成功且输入框还是刚才那句话时，才清空，避免失败丢稿
    if (ok !== false && chatDraft.value.trim() === text) {
      chatDraft.value = "";
    }
  }

  return {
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
  };
}
