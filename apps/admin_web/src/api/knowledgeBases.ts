import http from './http'

export const defaultModel = 'BAAI/bge-small-zh-v1.5'
export const models: Record<string, string> = {
  [defaultModel]: 'BGE 中文 · 本地',
  'text-embedding-v4': '千问 Text Embedding V4 · 网关',
}
export const modelName = (model: string) => models[model] ?? (model === 'local-ngram-512-v1' ? '旧版 n-gram' : model)
export type Capability = 'write' | 'review' | 'publish' | 'evaluate' | 'manage_acl'
export type VectorStore = 'postgres' | 'milvus'
export interface VectorConfig {
  database: string
  index_type: 'HNSW' | 'AUTOINDEX'
  m: number
  ef_construction: number
  ef: number
}
export const vectorDefaults = (): VectorConfig => ({
  database: 'default', index_type: 'HNSW', m: 16, ef_construction: 200, ef: 64,
})
export const can = (base: Base, action: Capability) => base.capabilities?.[action] ?? base.manage

export interface Base {
  id: string
  name: string
  owner: string
  model: string
  vector_store: VectorStore
  vector_config: Partial<VectorConfig>
  milvus_configured: boolean
  revision: number
  manage: boolean
  visibility: string
  count: number
  failed: number
  generation_available: boolean
  vision_enabled: boolean
  capabilities?: Record<Capability, boolean>
  classification?: number
  allowed_departments?: string[]
  expires_at?: string | null
  allow_external?: boolean
  qwen_configured?: boolean
  updated_at: string
}
export interface BaseDetail extends Base { documents: Doc[] }
export type SplitStrategy = 'parent_child' | 'semantic' | 'sentence' | 'rule' | 'fixed_token' | 'structure' | 'fixed'
export interface Split {
  size: number
  overlap: number
  strategy: SplitStrategy
}
export interface Step {
  name: string
  status: 'running' | 'done' | 'failed'
  ms: number
  detail: string
}
export interface Version extends Split {
  version: number
  filename: string
  author: string
  created_at: string
  status: 'queued' | 'running' | 'draft' | 'published' | 'archived' | 'failed'
  steps: Step[]
  count: number
  error: string
  reason: string
  edits: Record<string, string>
}
export interface Doc {
  id: string
  name: string
  active: number | null
  latest: number
  status: Version['status']
  updated_at: string
  versions: Version[]
}
export interface Chunk { index: number; page: number; text: string; original: string }

const root = '/knowledge/bases'
const basePath = (id: string) => root + '/' + encodeURIComponent(id)
const docPath = (id: string, doc: Doc) => basePath(id) + '/documents/' + encodeURIComponent(doc.id)

export const bases = {
  async list() {
    return (await http.get<{items: Base[]; can_create: boolean; can_enable_external?: boolean; milvus_configured: boolean}>(root)).data
  },
  async create(name: string, model: string, allow_external = false, vector_store: VectorStore = 'postgres',
    vector_config: VectorConfig = vectorDefaults()) {
    return (await http.post<Base>(root, { name, model, allow_external, vector_store, vector_config })).data
  },
  setVector: (id: string, revision: number, vector_store: VectorStore, vector_config: VectorConfig) =>
    http.put(basePath(id) + '/vector-store', { revision, vector_store, vector_config }),
  testVector: (id: string) => http.post(basePath(id) + '/vector-store/test'),
  rename: (id: string, name: string) => http.patch(basePath(id), { name }),
  remove: (id: string) => http.delete(basePath(id)),
  async detail(id: string) {
    return (await http.get<BaseDetail>(basePath(id))).data
  },
  upload(id: string, file: File, settings: Split, doc?: Doc) {
    const form = new FormData()
    form.append('file', file)
    form.append('size', String(settings.size))
    form.append('overlap', String(settings.overlap))
    form.append('strategy', settings.strategy)
    if (doc) {
      form.append('document_id', doc.id)
      form.append('expected', String(doc.latest))
    }
    return http.post(basePath(id) + '/documents', form, { timeout: 180000 })
  },
  async chunks(id: string, doc: Doc, version: number) {
    return (await http.get<{items: Chunk[]}>(docPath(id, doc) + '/versions/' + version + '/chunks')).data.items
  },
  async file(id: string, doc: Doc, version: number) {
    return (await http.get<Blob>(docPath(id, doc) + '/versions/' + version + '/file', { responseType: 'blob' })).data
  },
  async officePreview(id: string, doc: Doc, version: number) {
    return (await http.get<{pages:string[]}>(docPath(id, doc) + '/versions/' + version + '/preview')).data.pages
  },
  rebuild(id: string, doc: Doc, version: number, split: Split, edits: Version['edits'], reason: string) {
    return http.post(docPath(id, doc) + '/rebuild', { expected: doc.latest, version, ...split, edits, reason })
  },
  publish: (id: string, doc: Doc, version: number) =>
    http.post(docPath(id, doc) + '/publish', { expected: doc.latest, version }),
  undoPublish: (id: string, doc: Doc) =>
    http.post(docPath(id, doc) + '/undo-publish', { expected: doc.latest, version: doc.active }),
  removeDocument: (id: string, doc: Doc) => http.delete(docPath(id, doc)),
}
