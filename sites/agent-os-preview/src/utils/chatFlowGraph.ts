import type { ChatStep } from '../types/studio'

export type FlowEdge = { from: string; to: string; kind: 'call' | 'sequence' | 'dependency' }

// Parent IDs describe calls, and node dependencies come from the scheduler.
// Non-overlapping sibling intervals show observed execution order.
export function chatFlowGraph(steps: ChatStep[]) {
  const items = steps.filter((s): s is ChatStep & {id:string} => !!s.id)
  const ids = new Set(items.map(s => s.id))
  const children = new Map<string, typeof items>()
  for (const s of items) {
    const parent = s.parentId && ids.has(s.parentId) ? s.parentId : ''
    children.set(parent, [...(children.get(parent) || []), s])
  }
  const edges: FlowEdge[] = []
  const add = (from:string, to:string, kind:FlowEdge['kind']) => {
    if (from !== to && !edges.some(e => e.from === from && e.to === to)) edges.push({from,to,kind})
  }
  const visiting = new Set<string>()
  function visit(parent: string): {entries:string[]; exits:string[]} {
    const siblings = children.get(parent) || []
    if (!siblings.length) return {entries:[],exits:[]}
    const valid = siblings.filter(s => !visiting.has(s.id))
    if (!valid.length) return {entries:[],exits:[]}
    const nested = new Map<string, {entries:string[]; exits:string[]}>()
    for (const s of valid) {
      visiting.add(s.id)
      nested.set(s.id, visit(s.id))
      visiting.delete(s.id)
    }
    const nodeMap = new Map(valid.filter(s => s.nodeId).map(s => [s.nodeId!,s.id]))
    for (const s of valid) for (const dep of s.dependencies || []) {
      const source = nodeMap.get(dep)
      if (source && source !== s.id)
        for (const exit of nested.get(source)?.exits.length ? nested.get(source)!.exits : [source])
          add(exit, s.id, 'dependency')
    }
    if (valid.every(s => s.nodeId)) {
      const targets = new Set<string>(), sources = new Set<string>()
      for (const s of valid) for (const dep of s.dependencies || []) {
        const source = nodeMap.get(dep)
        if (source && source !== s.id) {
          for (const exit of nested.get(source)?.exits.length ? nested.get(source)!.exits : [source])
            add(exit, s.id, 'dependency')
          targets.add(s.id); sources.add(source)
        }
      }
      return {entries:valid.filter(s => !targets.has(s.id)).map(s => s.id),
        exits:valid.filter(s => !sources.has(s.id)).flatMap(s => nested.get(s.id)?.exits.length ? nested.get(s.id)!.exits : [s.id])}
    }
    const batches: typeof valid[] = []
    let end = -Infinity
    for (const s of valid) {
      if (s.nodeId && batches.at(-1)?.every(n=>n.nodeId)) {
        batches.at(-1)!.push(s)
        end = Math.max(end, s.offsetMs == null || s.state === 'active' ? Infinity : s.offsetMs + (s.elapsedMs || 0))
        continue
      }
      const start = s.offsetMs
      const finish = start == null || s.state === 'active' ? Infinity : start + (s.elapsedMs || 0)
      if (!batches.length || (start != null && start >= end)) {
        batches.push([s]); end = finish
      } else {
        batches[batches.length-1].push(s); end = Math.max(end, finish)
      }
    }
    function entries(batch: typeof valid) {
      const keys=new Set(batch.map(s=>s.nodeId).filter(Boolean))
      return batch.filter(s=>!s.nodeId || !(s.dependencies || []).some(d=>keys.has(d)))
    }
    function exits(batch: typeof valid) {
      const used=new Set(batch.flatMap(s=>s.dependencies || []))
      return batch.filter(s=>!s.nodeId || !used.has(s.nodeId))
        .flatMap(s=>nested.get(s.id)?.exits.length ? nested.get(s.id)!.exits : [s.id])
    }
    for (let i=1;i<batches.length;i++) {
      for (const exit of exits(batches[i-1])) for (const b of entries(batches[i]))
        add(exit,b.id,'sequence')
    }
    return {entries:entries(batches[0]).map(s=>s.id), exits:exits(batches[batches.length-1])}
  }
  visit('')
  for (const s of items) if (s.parentId && ids.has(s.parentId) && !edges.some(e => e.to === s.id && e.kind !== 'call'))
    add(s.parentId,s.id,'call')
  // Assign rows by longest incoming path. Invalid cycles remain visible in a final row.
  const pending = new Set(items.map(s=>s.id)), rank = new Map<string,number>()
  while (pending.size) {
    const ready = [...pending].filter(id => edges.filter(e=>e.to===id).every(e=>rank.has(e.from)))
    if (!ready.length) { for (const id of pending) rank.set(id, Math.max(0,...rank.values())+1); break }
    for (const id of ready) {
      rank.set(id, Math.max(0, ...edges.filter(e=>e.to===id).map(e=>(rank.get(e.from) || 0)+1)))
      pending.delete(id)
    }
  }
  const rows: typeof items[] = []
  for (const s of items) {
    const index=rank.get(s.id) || 0
    ;(rows[index] ||= []).push(s)
  }
  return {rows:rows.filter(Boolean), edges}
}
