export type Row = {
  id: string;
  name: string;
  status: string;
  summary?: string;
  mode?: string;
  updated?: string;
};

export type Point = {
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

export type Evidence = { run: string; start: number; end: number; message: string };
export type Conversation = {
  id: string;
  turns: Array<{
    id: string; question: string; answer: string; at: string; start: number; end: number;
  }>;
};

export type Run = Row & {
  conversation?: Conversation;
  mode: string;
  request: string;
  rev: number;
  events: Point[];

  state: {
    profile?: import("../utils/planScope").Profile;
    thread?: string;
    pos: number;
    skipped?: string[];
    [key: string]: unknown;
  };
};

export type InterruptOption = {
  label: string;
  value: string;
};

export type Interrupt = {
  node: string;
  message: string;
  options: InterruptOption[];
};

export type ChatStep = {
  id?: string;
  label: string;
  state: "done" | "active" | "failed" | "skipped" | "waiting" | "partial" | "denied" | "cancelled" | "unknown";
  elapsedMs?: number;
  parentId?: string | null;
  stage?: string;
  offsetMs?: number;
  nodeId?: string;
  dependencies?: string[];
  startedAt?: number;
  depth?: number;
};

export type ChatMessage = {
  id: number | string;
  evidence?: Evidence;
  analysisRunId?: string;
  role: "user" | "assistant";
  title: string;
  body: string;
  time: string;
  at: string;
  steps?: ChatStep[];
  live?: boolean;
  hidden?: boolean;
};
