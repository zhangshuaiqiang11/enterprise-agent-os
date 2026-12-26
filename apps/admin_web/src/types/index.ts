export interface UserInfo {
    user_id: string
    username: string
    tenant_id: string
    roles: string[]
    permissions: string[]
  }
  
  export interface LoginRequest {
    username: string
    password: string
  }
  
  export interface LoginResult {
    access_token: string
    token_type: string
  }

  export interface CurrentUserResult {
    request_id: string
    user: UserInfo
  }
  
  export interface AgentInfo {
    id: string
    name: string
    description: string
    capability: string
    version: string
  }
  
  export interface ListResult<T> {
    total: number
    items: T[]
  }
  
  export interface AgentInvokeRequest {
    input: Record<string, unknown>
    language: 'zh-CN' | 'en-US'
  }
  
  export type TaskStatus =
    | 'queued'
    | 'running'
    | 'waiting_input'
    | 'waiting_approval'
    | 'completed'
    | 'failed'
    | 'cancelled'
  
  export interface AgentInvokeResult {
    agent_id: string
    status: TaskStatus
    thread_id: string | null
    run_id?: string | null
    output: Record<string, unknown>
    usage: Record<string, unknown>
  }
  
  export interface ReviewTask {
    thread_id: string
    review_id: string
    title: string
    created_at: string | null
    status: 'waiting_approval'
  }
  
  export type ReviewDecision =
    | 'approve'
    | 'reject'
  
  export interface ReviewResult {
    review_id: string
    thread_id: string
    decision: ReviewDecision
    reviewed_by: string
    status: 'completed'
  }