import { cardMasteryStatus, type RecallCard } from './cards/model'
import type { EventRow } from './agenda'

export type MasteryState = 'false_mastery' | 'due' | 'learning' | 'verified'

export type KnowledgeNode = {
  id: string
  title: string
  course: string
  minutes: number
  state: MasteryState
  requires: string[]
  source: 'card' | 'exam' | 'custom'
}

export type C2PlanItem = {
  node: KnowledgeNode
  gain: number
  reason: string
}

export type C2PlanResult = {
  chosen: C2PlanItem[]
  deferred: C2PlanItem[]
  usedMinutes: number
  totalGain: number
  budgetMinutes: number
}

export const masteryMeta: Record<
  MasteryState,
  { label: string; color: string; bg: string; border: string }
> = {
  false_mastery: {
    label: '假会 · 高把握误判',
    color: '#b42318',
    bg: '#fef3f2',
    border: '#fecdca',
  },
  due: {
    label: '即将遗忘 / 待复测',
    color: '#175cd3',
    bg: '#eff8ff',
    border: '#b2ddff',
  },
  learning: {
    label: '巩固中',
    color: '#b54708',
    bg: '#fffaeb',
    border: '#fedf89',
  },
  verified: {
    label: '真会 · 独立通过',
    color: '#067647',
    bg: '#ecfdf3',
    border: '#abefc6',
  },
}

/** Match backend planner.py gain weights: 3 * focus + 2 * gap + 1 * due */
export function nodeGain(node: KnowledgeNode): number {
  const focus = node.state === 'false_mastery' ? 1 : 0
  const gap = node.state !== 'verified' ? 1 : 0
  const due = node.state === 'due' || node.state === 'false_mastery' ? 1 : 0
  return 3 * focus + 2 * gap + due
}

function gainReason(node: KnowledgeNode): string {
  if (node.state === 'false_mastery') return '高把握误判（优先权重 +6）'
  if (node.state === 'due') return '已到期未复测（权重 +3）'
  if (node.state === 'learning') return '尚在巩固中（权重 +2）'
  return '已独立通过，保持即可'
}

export function collectKnowledgeNodes(
  cards: RecallCard[],
  examRecords: Record<string, { wrong?: boolean; misses?: number; chapter?: string }>,
  agendaRows: EventRow[],
  customNodes: KnowledgeNode[],
  now = Date.now()
): KnowledgeNode[] {
  const nodes: KnowledgeNode[] = []

  for (const card of cards) {
    nodes.push({
      id: 'card:' + card.id,
      title: card.front.slice(0, 42),
      course: card.source.label || '记忆卡片',
      minutes: card.mode === 'feynman' ? 6 : 4,
      state: cardMasteryStatus(card, now),
      requires: [],
      source: 'card',
    })
  }

  const wrongEntries = Object.entries(examRecords).filter(([, rec]) => rec.wrong)
  if (wrongEntries.length > 0) {
    nodes.push({
      id: 'exam:cet-wrong',
      title: `四六级待订正错题（${wrongEntries.length} 道）`,
      course: '大学英语',
      minutes: Math.min(20, Math.max(5, wrongEntries.length * 3)),
      state: wrongEntries.some(([, rec]) => (rec.misses ?? 0) >= 2) ? 'false_mastery' : 'due',
      requires: [],
      source: 'exam',
    })
  }

  const activeReviews = agendaRows.filter(r => r.kind === '复习' && !r.done && r.weeks === 1)
  for (const row of activeReviews.slice(0, 4)) {
    const id = 'agenda:' + row.id
    if (nodes.some(n => n.id === id)) continue
    nodes.push({
      id,
      title: row.name.slice(0, 42),
      course: '课表复习',
      minutes: Math.min(25, Math.max(5, row.minutes || 10)),
      state: 'due',
      requires: [],
      source: 'custom',
    })
  }

  for (const node of customNodes) {
    nodes.push(node)
  }

  return nodes
}

export function solveC2Plan(
  nodes: KnowledgeNode[],
  budgetMinutes: number,
  lockedIds: string[] = []
): C2PlanResult {
  const budget = Math.max(0, Math.round(budgetMinutes))
  const byId = new Map(nodes.map(n => [n.id, n]))
  const actionable = nodes.filter(n => n.state !== 'verified' || lockedIds.includes(n.id))

  // Compute transitive prerequisite closures safely (guard against cycles)
  const closures = new Map<string, Set<string>>()
  const invalid = new Set<string>()
  const visit = (id: string, stack: Set<string>): Set<string> | null => {
    if (closures.has(id)) return closures.get(id)!
    if (invalid.has(id) || stack.has(id) || !byId.has(id)) {
      invalid.add(id)
      return null
    }
    const nextStack = new Set(stack)
    nextStack.add(id)
    const set = new Set<string>([id])
    const node = byId.get(id)!
    for (const req of node.requires) {
      if (!byId.has(req)) continue
      const sub = visit(req, nextStack)
      if (!sub) {
        invalid.add(id)
        return null
      }
      for (const x of sub) set.add(x)
    }
    closures.set(id, set)
    return set
  }
  for (const n of actionable) visit(n.id, new Set())

  // Shortlist up to 14 highest-ratio nodes for exact subset search
  const lockedSet = new Set(lockedIds.filter(id => closures.has(id)))
  const pool = actionable
    .filter(n => closures.has(n.id))
    .sort((a, b) => {
      const la = lockedSet.has(a.id) ? 1 : 0
      const lb = lockedSet.has(b.id) ? 1 : 0
      if (la !== lb) return lb - la
      const ra = nodeGain(a) / Math.max(1, a.minutes)
      const rb = nodeGain(b) / Math.max(1, b.minutes)
      if (rb !== ra) return rb - ra
      return a.minutes - b.minutes
    })
    .slice(0, 14)

  const poolSet = new Set(pool.map(n => n.id))
  let bestMask = 0
  let bestScore = -1
  let bestCost = 0

  if (pool.length > 0 && pool.length <= 14) {
    const reqMasks = pool.map(n => {
      let m = 0
      for (const req of n.requires) {
        const idx = pool.findIndex(p => p.id === req)
        if (idx >= 0) m |= 1 << idx
      }
      return m
    })
    let lockMask = 0
    pool.forEach((n, i) => {
      if (lockedSet.has(n.id)) lockMask |= 1 << i
    })
    const totalMasks = 1 << pool.length
    for (let mask = 0; mask < totalMasks; mask++) {
      if ((mask & lockMask) !== lockMask) continue
      let mins = 0
      let score = 0
      let valid = true
      for (let i = 0; i < pool.length; i++) {
        if (!(mask & (1 << i))) continue
        if ((reqMasks[i] & mask) !== reqMasks[i]) {
          valid = false
          break
        }
        mins += pool[i].minutes
        if (mins > budget) {
          valid = false
          break
        }
        score += nodeGain(pool[i])
      }
      if (!valid) continue
      if (score > bestScore || (score === bestScore && mins < bestCost)) {
        bestScore = score
        bestCost = mins
        bestMask = mask
      }
    }
  }

  const chosenIds = new Set<string>()
  pool.forEach((n, i) => {
    if (bestMask & (1 << i)) chosenIds.add(n.id)
  })

  // Topological order with gain tie-break
  const ordered: KnowledgeNode[] = []
  const pending = new Set(chosenIds)
  while (pending.size > 0) {
    const layer = [...pending]
      .filter(id => {
        const node = byId.get(id)!
        return !node.requires.some(r => pending.has(r))
      })
      .sort((a, b) => nodeGain(byId.get(b)!) - nodeGain(byId.get(a)!))
    if (!layer.length) break
    for (const id of layer) {
      ordered.push(byId.get(id)!)
      pending.delete(id)
    }
  }

  const chosen: C2PlanItem[] = ordered.map(node => ({
    node,
    gain: nodeGain(node),
    reason: gainReason(node),
  }))

  const usedMinutes = ordered.reduce((acc, n) => acc + n.minutes, 0)
  const remaining = budget - usedMinutes

  const deferred: C2PlanItem[] = nodes
    .filter(n => !chosenIds.has(n.id))
    .map(node => {
      const gain = nodeGain(node)
      let reason = ''
      if (node.state === 'verified') {
        reason = '已通过隔日独立复测，本轮暂不重复安排'
      } else if (invalid.has(node.id)) {
        reason = '先修关系存在冲突，请检查依赖'
      } else if (!poolSet.has(node.id)) {
        reason = '受候选窗口限制，优先保留更高收益任务'
      } else if (node.minutes > budget) {
        reason = `单任务需 ${node.minutes} 分钟，超出当前 ${budget} 分钟预算`
      } else if (node.requires.some(r => byId.has(r) && !chosenIds.has(r))) {
        reason = '先修知识点尚未排入本轮'
      } else if (node.minutes > remaining) {
        reason = `剩余 ${remaining} 分钟不足以完成该 ${node.minutes} 分钟任务`
      } else {
        reason = '当前组合已达到更高复习收益，暂缓至下一轮'
      }
      return { node, gain, reason }
    })

  return {
    chosen,
    deferred,
    usedMinutes,
    totalGain: chosen.reduce((acc, item) => acc + item.gain, 0),
    budgetMinutes: budget,
  }
}

export type PositionedNode = {
  node: KnowledgeNode
  layer: number
  row: number
  x: number
  y: number
  width: number
  height: number
}

export type GraphEdge = {
  id: string
  from: string
  to: string
  x1: number
  y1: number
  x2: number
  y2: number
}

export type KnowledgeGraphLayout = {
  nodes: PositionedNode[]
  edges: GraphEdge[]
  width: number
  height: number
}

const NODE_W = 196
const NODE_H = 72
const COL_GAP = 74
const ROW_GAP = 22
const PAD_X = 24
const PAD_Y = 24

/** Cycle-safe layered topological layout for prerequisite knowledge graph SVG rendering. */
export function layoutKnowledgeGraph(nodes: KnowledgeNode[]): KnowledgeGraphLayout {
  const byId = new Map(nodes.map(n => [n.id, n]))
  const memo = new Map<string, number>()

  function layerOf(id: string, visiting: Set<string>): number {
    if (memo.has(id)) return memo.get(id)!
    if (visiting.has(id)) return 0
    const node = byId.get(id)
    if (!node) return 0
    visiting.add(id)
    let depth = 0
    for (const req of node.requires) {
      if (byId.has(req) && !visiting.has(req)) {
        depth = Math.max(depth, layerOf(req, visiting) + 1)
      }
    }
    visiting.delete(id)
    memo.set(id, depth)
    return depth
  }

  const layers = new Map<number, KnowledgeNode[]>()
  let maxLayer = 0
  for (const node of nodes) {
    const l = layerOf(node.id, new Set())
    maxLayer = Math.max(maxLayer, l)
    const bucket = layers.get(l) ?? []
    bucket.push(node)
    layers.set(l, bucket)
  }

  // If no prerequisites exist yet, wrap into balanced columns for compact display
  if (maxLayer === 0 && nodes.length > 3) {
    const cols = Math.min(3, Math.ceil(Math.sqrt(nodes.length)))
    layers.clear()
    nodes.forEach((node, idx) => {
      const col = idx % cols
      const bucket = layers.get(col) ?? []
      bucket.push(node)
      layers.set(col, bucket)
      maxLayer = Math.max(maxLayer, col)
    })
  }

  const positioned: PositionedNode[] = []
  const posById = new Map<string, PositionedNode>()
  let maxRows = 1

  for (let l = 0; l <= maxLayer; l++) {
    const bucket = layers.get(l) ?? []
    maxRows = Math.max(maxRows, bucket.length)
    bucket.forEach((node, row) => {
      const item: PositionedNode = {
        node,
        layer: l,
        row,
        x: PAD_X + l * (NODE_W + COL_GAP),
        y: PAD_Y + row * (NODE_H + ROW_GAP),
        width: NODE_W,
        height: NODE_H,
      }
      positioned.push(item)
      posById.set(node.id, item)
    })
  }

  const edges: GraphEdge[] = []
  for (const node of nodes) {
    const target = posById.get(node.id)
    if (!target) continue
    for (const req of node.requires) {
      const src = posById.get(req)
      if (!src || src.node.id === target.node.id) continue
      const forward = src.x <= target.x
      edges.push({
        id: `${req}->${node.id}`,
        from: req,
        to: node.id,
        x1: forward ? src.x + src.width : src.x,
        y1: src.y + src.height / 2,
        x2: forward ? target.x : target.x + target.width,
        y2: target.y + target.height / 2,
      })
    }
  }

  return {
    nodes: positioned,
    edges,
    width: Math.max(460, PAD_X * 2 + (maxLayer + 1) * NODE_W + maxLayer * COL_GAP),
    height: Math.max(180, PAD_Y * 2 + maxRows * NODE_H + (maxRows - 1) * ROW_GAP),
  }
}
