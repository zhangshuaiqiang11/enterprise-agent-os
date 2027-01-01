import http from './http'

export interface Provider { id: string; kind: string; allowed: string[] }
export interface Registration { id: string; provider: string; name: string; kind: string; enabled: boolean; digest: string; description: string; schema: Record<string, unknown>; users: string[]; roles: string[]; revision?: number }
export interface Task { id: string; capability_id: string; arguments: Record<string, unknown>; dependencies: string[]; bindings?: Record<string, {node:string; pointer:string}> }
export interface WorkflowPlan { tasks: Task[] }
export interface Run { id: string; status: string; created_at?: string; plan?: WorkflowPlan; checkpoints?: Record<string, {status: string; result?: unknown; elapsed_ms?: number}> }
export interface Model { id: string; modalities: string[]; rpm: number; daily_micro_usd: number }
export interface Evidence { id: string; kind: string; data: Record<string, any>; created_at: string }
const get = async <T>(path: string) => (await http.get<T>('/platform' + path)).data
const post = async <T>(path: string, body?: unknown) => (await http.post<T>('/platform' + path, body, { timeout: 150000 })).data
export const platform = {
  syncNacos: () => post<{data_id:string; group:string; namespace:string; sha256:string}>('/nacos/sync'),
  providers: () => get<{items: Provider[]}>('/providers'),
  discover: (id: string) => get<{items: {name: string; description: string; schema: Record<string, unknown>}[]}>('/providers/' + encodeURIComponent(id) + '/discover'),
  registrations: (usable=false) => get<{items: Registration[]}>('/registrations' + (usable?'?usable=true':'')),
  register: (body: {provider: string; name: string; users: string[]; roles: string[]}) => post<Registration>('/registrations', body),
  update: async (id: string, body: {users:string[];roles:string[];enabled:boolean;revision:number}) => (await http.put<Registration>('/platform/registrations/'+id,body)).data,
  disable: (id: string) => post<Registration>('/registrations/' + id + '/disable'),
  plan: (text: string, capability_ids: string[], model?: string) => post<WorkflowPlan>('/plan', {text, capability_ids, model}),
  discoverPlan: (text: string, model?: string) => post<WorkflowPlan>('/plan/discover', {text, model}),
  templates: () => get<{items:{id:string; name:string; plan:WorkflowPlan}[]}>('/templates'),
  saveTemplate: (name:string, plan:WorkflowPlan) => post<{id:string;name:string}>('/templates', {name,plan}),
  disableTemplate: (id:string) => post<{enabled:boolean}>('/templates/'+id+'/disable'),
  operations: () => get<{automation:{enabled:boolean; interval_seconds:number; limit_per_tenant:number}; workflow_counts:Record<string,number>; expired_leases:number; pending_in_recent_evidence:number; attempts:any[]; model_recommendation:{ready:boolean; reason:string; ranking?:any[]}}>('/operations'),
  enqueue: (plan: WorkflowPlan) => post<Run>('/runs', plan),
  runs: () => get<{items: Run[]}>('/runs'),
  run: (id: string) => get<Run>('/runs/' + id),
  action: (id: string, action: 'resume'|'pause'|'cancel'|'rerun') => post<Run>('/runs/' + id + '/' + action),
  budget: () => get<{configured: boolean; rpm?: number; daily_micro_usd?: number; reserved_micro_usd?: number; models: any[]}>('/budget'),
  models: () => get<{items: Model[]}>('/models'),
  modelArena: (body: unknown) => post<{evidence_id: string; rows: any[]}>('/arena/models', body),
  versionArena: (body: unknown) => post<{evidence_id: string; rows: any[]}>('/arena/versions', body),
  gate: (agent_id: string, version: number, evidence_id: string) => post<{id: string; passed: boolean; reasons:string[]; cases:number}>('/gates', {agent_id, version, evidence_id}),
  evidence: () => get<{items: Evidence[]}>('/evidence'),
  regressions: () => post<{created: number}>('/regressions'),
  review: (id: string, approve: boolean, expected: string[], plan?: WorkflowPlan) => post<{state: string}>('/regressions/' + id + '/review', {approve, expected, plan}),
  runCase: (id: string) => post<{passed?: boolean; status?: string}>('/regressions/' + id + '/run'),
}
