import type { Doc, Split, SplitStrategy, Version } from '../../api/knowledgeBases'

export const strategyNames: Record<SplitStrategy, string> = {
  parent_child: '父子分块', semantic: '语义切分', sentence: '句子切分',
  rule: '规则切分', fixed_token: '固定 Token', structure: '旧版结构切分', fixed: '旧版定长切分',
}

export const labels = {
  queued: '排队中', running: '处理中', draft: '待发布',
  published: '已发布', archived: '历史版本', failed: '失败',
}

export function latest(doc: Doc) {
  return doc.versions.find(v => v.version === doc.latest)
}

export function pending(item: Doc | Version) {
  return item.status === 'queued' || item.status === 'running'
}

export function splitOf(version?: Version): Split {
  const { size = 500, overlap = 50, strategy = 'parent_child' } = version ?? {}
  return { size, overlap, strategy }
}

export function elapsed(version?: Version) {
  if (!version?.steps.length) return '—'
  const ms = version.steps.reduce((sum, step) => sum + step.ms, 0)
  return ms < 1000 ? Number(ms.toFixed(2)) + ' ms' : (ms / 1000).toFixed(2) + ' s'
}

export function dateTime(value: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}
