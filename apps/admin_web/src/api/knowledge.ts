import http from './http'

export interface Connector {
  kind: 'postgresql' | 'sqlite' | 'minio'
  connection_ref: string
}

export interface Source extends Connector {
  id: string
  name: string
  can_manage: boolean
  status: 'registered' | 'connected' | 'ready' | 'failed'
  schema: { name: string; columns: { name: string; type: string }[] }[]
}

export interface SqlResult {
  trace_id: string
  sql: string
  scope: string
  columns: string[]
  rows: (string | number | null)[][]
  duration_ms: number
  truncated: boolean
}

export interface DataSourceMetrics {
  window: string
  total: number
  actions: Record<string, {
    count: number
    failed: number
    p50_ms: number | null
    p95_ms: number | null
    latest_at: string | null
    latest_tables: number | null
    latest_columns: number | null
  }>
}

export interface Evidence {
  id: string
  filename: string
  file_id: string
  project_id: string
  version: number
  page: number
  position: number
  start: number
  end: number
  text: string
  sha256: string
  element_type?: string
}

export interface Answer {
  answer: string
  citations: (Evidence & { lexical_score: number; vector_score: number; fusion_score: number; score: number })[]
  model: string
  mode: string
  route: 'hybrid' | 'table' | 'graph' | 'multi_hop' | 'clarify'
  plan: { route: string; subqueries: string[]; reason: string; max_steps: number }
  metrics: { plan_ms: number; retrieval_ms: number; total_ms: number; candidate_count: number; citation_count: number; agent_steps: number; graph_status: string; stop_reason?: string; required_field?: string | null }
  trace_id: string
}

export interface EvaluationCase {
  id: string
  round_no: number
  query: string
  expected_answer: string | null
  expected_file_ids: string[]
  must_abstain: boolean
  review_label: string | null
  review_note: string | null
}

export type Variant = 'hybrid' | 'agentic_no_graph' | 'agentic'

export interface QueryTrace {
  id: string
  query: string
  route: string
  plan: Answer['plan']
  answer: string
  citations: (Omit<Evidence, 'project_id' | 'sha256'> & {
    score: number
    lexical_score?: number
    vector_score?: number
    fusion_score?: number
    graph_score?: number
    matched_subqueries?: string[]
    metadata?: { rows?: number; columns?: number; ocr_lines?: {text: string; bbox: number[]; confidence?: number}[] }
  })[]
  metrics: Answer['metrics'] & { graph_calls?: number; graph_matches?: number; graph_ms?: number }
  created_at: string | null
}

export interface EvaluationResult {
  case_id: string
  trace_id: string
  recall_at_5: number | null
  evidence_hit: boolean | null
  abstention_correct: boolean
  answer_match: boolean | null
  latency_ms: number
  route?: string
  graph_status?: string
  review_label?: string | null
  review_note?: string | null
}

export interface EvaluationRun {
  id: string
  round_no: number
  dataset_version: string
  case_count: number
  report: {
    case_count: number
    variant?: Variant
    dataset_round?: number
    graph_calls?: number
    model?: string
    corpus_version?: string
    mrr_at_5?: number | null
    abstention_recall?: number | null
    false_abstention_rate?: number | null
    retrieval_recall_at_5: number | null
    evidence_hit_rate: number | null
    abstention_accuracy: number
    answer_match_rate: number | null
    latency_p50_ms: number
    latency_p95_ms: number
    cases: EvaluationResult[]
  }
  created_at: string | null
}

export const catalog = {
  async list(readyOnly = false) {
    return (await http.get<{items: Source[]; can_manage: boolean}>(
      readyOnly ? '/data-sources/catalog' : '/data-sources',
    )).data
  },
  async askSql(id: string, question: string) {
    const url = '/data-sources/' + encodeURIComponent(id) + '/ask-sql'
    return (await http.post<SqlResult>(url, { question })).data
  },
  async connectors() {
    return (await http.get<{items: Connector[]}>('/data-sources/connectors')).data.items
  },
  async metrics() {
    return (await http.get<DataSourceMetrics>('/data-sources/metrics')).data
  },
  register: (name: string, connector: Connector) =>
    http.post('/data-sources', { name, ...connector }),
  inspect: (id: string, action: 'test' | 'discover') =>
    http.post('/data-sources/' + encodeURIComponent(id) + '/' + action),
  grant(id: string, user: string, allow: boolean) {
    const url = '/data-sources/' + encodeURIComponent(id) + '/grants/' + encodeURIComponent(user)
    return allow ? http.put(url) : http.delete(url)
  },
}

export async function indexDocument(source_id: string, file_id: string) {
  return (await http.post<{chunks: number; version: number; model: string; graph?: { status: string; error_code?: string }}>(
    '/knowledge/index', { source_id, file_id }, { timeout: 180000 },
  )).data
}

export async function ask(source_id: string, query: string, project_id?: string) {
  return (await http.post<Answer>('/knowledge/search', { source_id, query, project_id })).data
}

export async function checkEvidence(id: string) {
  return (await http.get<Evidence>('/knowledge/evidence/' + encodeURIComponent(id))).data
}

export const knowledgeReview = {
  async traces() {
    return (await http.get<{items: QueryTrace[]}>('/knowledge/traces')).data.items
  },
  async trace(id: string) {
    return (await http.get<QueryTrace>('/knowledge/traces/' + encodeURIComponent(id))).data
  },
  async cases(round_no: number) {
    return (await http.get<{items: EvaluationCase[]}>('/knowledge/evaluation/cases', { params: { round_no } })).data.items
  },
  addCase(payload: {round_no: number; query: string; expected_answer?: string; expected_file_ids: string[]; must_abstain: boolean}) {
    return http.post('/knowledge/evaluation/cases', payload)
  },
  review(caseId: string, label: string, note: string, run_id: string) {
    return http.patch('/knowledge/evaluation/cases/' + encodeURIComponent(caseId) + '/review', { label, note, run_id })
  },
  async run(round_no: number, dataset_round: number, variant: Variant) {
    return (await http.post<EvaluationRun>('/knowledge/evaluation/run', { round_no, dataset_round, variant }, { timeout: 180000 })).data
  },
  async runs() {
    return (await http.get<{items: EvaluationRun[]}>('/knowledge/evaluation/runs')).data.items
  },
}
