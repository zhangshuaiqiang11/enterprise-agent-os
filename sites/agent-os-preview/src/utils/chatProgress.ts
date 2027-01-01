import type { ChatStep } from "../types/studio";

export type ChatProgressEvent = {
  id: string;
  label: string;
  status: string;
  elapsed_ms: number;
  depth?: number;
  parent_id?: string | null;
  stage?: string;
  start_ms?: number;
  node_id?: string;
  dependencies?: string[];
};

const states: Record<string, ChatStep["state"]> = {
  running: "active", completed: "done", failed: "failed", cancelled: "cancelled",
  denied: "denied", waiting: "waiting", skipped: "skipped", partial: "partial",
};

// 运行中用服务端已耗时校准本地计时，结束后以服务端测量值为准。
export function applyChatProgress(steps: ChatStep[], value: unknown, now = Date.now()): ChatStep[] {
  if (!value || typeof value !== "object") return steps;
  const event = value as Partial<ChatProgressEvent>;
  const state = typeof event.status === "string" ? states[event.status] : undefined;
  if (!state || typeof event.id !== "string" || typeof event.label !== "string" ||
      typeof event.elapsed_ms !== "number" || !Number.isFinite(event.elapsed_ms) || event.elapsed_ms < 0) return steps;
  const step: ChatStep = {
    id: event.id, label: event.label, state, elapsedMs: event.elapsed_ms,
    parentId: typeof event.parent_id === "string" ? event.parent_id : null,
    stage: typeof event.stage === "string" ? event.stage : undefined,
    offsetMs: typeof event.start_ms === "number" && Number.isFinite(event.start_ms) && event.start_ms >= 0 ? event.start_ms : undefined,
    nodeId: typeof event.node_id === "string" ? event.node_id : undefined,
    dependencies: Array.isArray(event.dependencies) ? event.dependencies.filter(d => typeof d === "string") : undefined,
    depth: Math.max(0, Math.min(4, Number(event.depth) || 0)),
    ...(state === "active" ? { startedAt: now - event.elapsed_ms } : {}),
  };
  const index = steps.findIndex(item => item.id === event.id);
  if (index < 0) return [...steps, step];
  return steps.map((item, i) => i === index ? step : item);
}

export function savedChatProgress(value: unknown): ChatStep[] {
  if (!Array.isArray(value)) return [];
  return value.reduce<ChatStep[]>((steps, event) => applyChatProgress(steps, event), []);
}

export function stepDuration(step: ChatStep, now: number): string {
  const ms = step.state === "active" && step.startedAt != null
    ? Math.max(0, now - step.startedAt) : step.elapsedMs;
  if (ms == null || !Number.isFinite(ms)) return "";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
