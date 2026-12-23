export type Row = {
  id: string;
  name: string;
  status: string;
  summary?: string;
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

export type Run = Row & {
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
  label: string;
  state: "done" | "active" | "failed";
};

export type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  title: string;
  body: string;
  time: string;
  at: string;
  steps?: ChatStep[];
  hidden?: boolean;
};
