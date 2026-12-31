import type { ChatStep, InterruptOption, Point, Run } from "../types/studio";

export const roles10: Record<string, string> = {
  hr:"报到", device:"设备选型", account:"账号方案", kb:"知识指南",
  security:"访问控制", finance:"预算核算", training:"培训安排", compliance:"合规核对",
  "device-advisor":"库存查询", "it-support":"工单接管",
};

const stepNames: Record<string, string> = {
  ...roles10,
  planner: "制定计划",
  summary: "汇总结果",
  start: "接收申请",
  delegate: "HR 委派",
  handoff: "转交 IT 工单",
  ask: "询问员工",
  resolve: "处理方案",
  finish: "结果回传",
  HR: "HR 归档",
  test: "自动化验收",
  human_review: "人工复核",
  入口: "接收提问",
  用户提问: "接收提问",
};

export const stepLabel = (node: string) => stepNames[node] || node;

const chatUserKinds = new Set([
  "frontend",
  "design",
  "input",
  "approve",
  "reject",
]);

export function interruptPrompt(event: Point) {
  if (event.status === "waiting_approval") return approvalNotice;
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

  if (event.node === "采购审批" || event.node === "human_review") {
    return approvalNotice;
  }

  return "";
}

export function isChatUser(event: Point) {
  if (chatUserKinds.has(event.kind)) {
    return true;
  }

  return event.kind === "resume" && Boolean(event.snapshot?.decision);
}

export function userChatBody(event: Point) {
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

  if (state.comment === "approve" || state.comment === "reject") {
    return decision === "approve" ? "批准" : "驳回";
  }

  if (decision === "approve" || event.kind === "approve") {
    return String(state.comment || "批准");
  }

  if (decision === "reject" || event.kind === "reject") {
    return String(state.comment || "驳回");
  }

  return String(state.comment || state.role_input || "已回复");
}

export const roleChoices: InterruptOption[] = [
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

  const candidate = matched[1]
    .replace(/(?:需要|想要|想问|请问|想了解|咨询|统计|核对|检查|查询).*$/, "")
    .replace(/[的呢啊呀吧\s]+$/, "")
    .trim();

  // 排除动词短语，避免「我做个咨询」「我做一下测试」被误判为岗位
  if (
    !candidate ||
    /^(?:个|一下|一点|一些|完|好|这|那|咨询|测试|检查|核对|统计|查询|入职)/.test(
      candidate
    )
  ) {
    return "";
  }

  return candidate;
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

export function roleLabel(role: string) {
  if (role === "frontend") {
    return "前端";
  }

  if (role === "design") {
    return "设计";
  }

  if (role === "test") {
    return "第 07 课验收";
  }

  return role || "未说明";
}

export function deviceAdvice(state: Record<string, unknown>) {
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

  if (state.decision === "approve") {
    return "审批已通过，建议采购" + device + "。尚无采购或领用回执。";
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

export function readChatIntent(text: string) {
  const raw = text.trim();

  const low = raw.toLowerCase();

  const asks =
    /[？?]|怎么|如何|什么|为什么|多少|请问|咨询|问一下|政策|流程是什么|报销/.test(
      raw
    );

  // 文化传媒/多模态文件核对意图优先识别，避免被误投给审批或入职图
  if (/(分镜|附件|配音|角色图片|minio|沙箱核对|交付清单)/i.test(raw)) {
    return {
      kind: "file_audit" as const,
      value: raw,
    };
  }

  const mentionsHr = /(^|[^a-z])hrbp?([^a-z]|$)|人事|人力资源/i.test(raw);

  // 先识别疑问句，避免「我是HR，请问年假怎么休」或「前端报销政策」被当成岗位声明
  if (asks && mentionsHr) {
    return {
      kind: "question" as const,
      value: raw,
    };
  }

  if (asks) {
    return {
      kind: "question" as const,
      value: raw,
    };
  }

  const said = spokenRole(raw);

  if (said) {
    return {
      kind: "role" as const,
      value: canonicalRole(said),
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

export function spokenChoice(value: string) {
  if (value === "loan") {
    return "先借 16G";
  }

  if (value === "wait") {
    return "等待 32G";
  }

  if (value === "bad") {
    return "填写无效选项";
  }

  return value;
}

export const approvalNotice = "请点「批准」或「驳回」并再次确认。文字不会提交审批。";

export function decisionKind(r?: Run) {
  if (r?.status === "waiting_approval") return "approval";
  if (r?.status === "waiting_input" && (r.mode === "handoff" ||
      (r.mode === "plan" && r.state.full === true))) return "device";
  return "";
}

export function chatStatus(status: string) {
  const labels: Record<string, string> = {
    partial: "部分完成",
    queued: "排队中",
    cancelling: "正在取消",
    recovering: "正在恢复",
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

export function ago(value?: string) {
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

export function stepsOf(events: Point[], running: boolean): ChatStep[] {
  const steps: ChatStep[] = [];

  for (const event of events) {
    if (!event.node) {
      continue;
    }

    const isAgent = event.kind.startsWith("agent.");
    const offline = isAgent && event.snapshot?.live === false;
    const label = (isAgent ? "子代理 · " : "") + stepLabel(event.node) + (offline ? " · 离线演练" : "");
    const id = event.node;

    const frame = event.snapshot?.frame as { phase?: string; ms?: number; summary_ms?: number } | undefined;
    const phase = frame?.phase;
    const status = phase || event.status;
    const state: ChatStep["state"] =
      event.kind === "agent.skip" || status === "skipped" ? "skipped" :
      event.kind === "agent.error" || status === "failed" ? "failed" :
      status === "denied" || status === "rejected" ? "denied" :
      status === "partial" ? "partial" :
      status === "cancelled" ? "cancelled" :
      event.kind === "interrupt" || status.startsWith("waiting") || status === "pending" ? "waiting" :
      (phase === "running" || event.kind === "agent.start") && running ? "active" : "done";
    const duration = event.kind === "plan.end" ? frame?.summary_ms :
      ["agent.end", "agent.error", "plan.ready", "plan.error"].includes(event.kind) ? frame?.ms : undefined;
    const at = Date.parse(event.at);
    const step: ChatStep = {
      id, label, state,
      ...(typeof duration === "number" && duration >= 0 ? { elapsedMs: duration } : {}),
      ...(state === "active" && Number.isFinite(at) ? { startedAt: at } : {}),
    };
    const index = steps.findIndex(item => item.id === id);
    if (index < 0) steps.push(step);
    else steps[index] = step;
  }

  return steps;
}
