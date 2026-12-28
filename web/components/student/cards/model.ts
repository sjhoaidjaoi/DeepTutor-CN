export type CardSourceKind = 'dialog' | 'photo' | 'research' | 'note' | 'exam' | 'manual'
export type CardMode = 'cloze' | 'feynman'
export type Confidence = 'high' | 'mid' | 'low'
export type ReviewRating = 'again' | 'hard' | 'good' | 'easy'
export type CardMasteryStatus = 'false_mastery' | 'verified' | 'due' | 'learning'

export type CardSource = {
  kind: CardSourceKind
  label: string
  page?: number
}

export type RecallCard = {
  id: string
  front: string
  back: string
  mode: CardMode
  source: CardSource
  tags: string[]
  intervalDays: number
  ease: number
  dueAt: number
  reps: number
  lapses: number
  highConfidenceMisses: number
  verifiedIndependent: boolean
  lastReviewedAt?: number
  createdAt: number
}

export type CardsState = {
  items: RecallCard[]
}

export const initialCards: CardsState = { items: [] }
export const DAY_MS = 86_400_000
export const MAX_CARDS = 1000

export const sourceKindLabels: Record<CardSourceKind, string> = {
  dialog: '课程对话',
  photo: '拍题问答',
  research: '科研工作台',
  note: '课堂笔记',
  exam: '四六级错题',
  manual: '手动创建',
}

export const statusLabels: Record<CardMasteryStatus, string> = {
  false_mastery: '假会 · 高把握误判',
  verified: '真会 · 独立复测通过',
  due: '待复习',
  learning: '巩固中',
}

export type CardDraft = {
  front: string
  back: string
  mode?: CardMode
  source: CardSource
  tags?: string[]
}

export function createCard(draft: CardDraft, now = Date.now()): RecallCard {
  const id =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : 'card-' + now + '-' + Math.random().toString(36).slice(2, 8)
  return {
    id,
    front: draft.front.trim().slice(0, 600),
    back: draft.back.trim().slice(0, 1200),
    mode: draft.mode ?? 'feynman',
    source: {
      kind: draft.source.kind,
      label: draft.source.label.trim().slice(0, 120),
      ...(draft.source.page ? { page: draft.source.page } : {}),
    },
    tags: (draft.tags ?? []).map(t => t.trim()).filter(Boolean).slice(0, 8),
    intervalDays: 0,
    ease: 2.5,
    dueAt: now,
    reps: 0,
    lapses: 0,
    highConfidenceMisses: 0,
    verifiedIndependent: false,
    createdAt: now,
  }
}

export function reviewCard(
  card: RecallCard,
  rating: ReviewRating,
  confidence: Confidence,
  usedHint: boolean,
  now = Date.now()
): RecallCard {
  const elapsed = card.lastReviewedAt ? now - card.lastReviewedAt : 0
  const independentGap = elapsed >= DAY_MS

  let ease = card.ease
  let intervalDays = card.intervalDays
  let reps = card.reps
  let lapses = card.lapses
  let highConfidenceMisses = card.highConfidenceMisses
  let verifiedIndependent = card.verifiedIndependent

  if (rating === 'again') {
    lapses += 1
    reps = 0
    intervalDays = 0.5
    ease = Math.max(1.3, Number((ease - 0.2).toFixed(2)))
    if (confidence === 'high') {
      highConfidenceMisses += 1
      verifiedIndependent = false
    } else if (independentGap) {
      verifiedIndependent = false
    }
  } else {
    if (rating === 'hard') {
      intervalDays = reps === 0 ? 1 : Math.max(1, Number((intervalDays * 1.2).toFixed(1)))
      ease = Math.max(1.3, Number((ease - 0.15).toFixed(2)))
    } else if (rating === 'good') {
      intervalDays =
        reps === 0 ? 1 : reps === 1 ? 3 : Math.max(2, Math.round(intervalDays * ease))
    } else {
      intervalDays =
        reps === 0 ? 3 : reps === 1 ? 6 : Math.max(4, Math.round(intervalDays * ease * 1.3))
      ease = Math.min(3.2, Number((ease + 0.15).toFixed(2)))
    }
    reps += 1
    if (independentGap && !usedHint && (rating === 'good' || rating === 'easy')) {
      verifiedIndependent = true
    }
  }

  return {
    ...card,
    ease,
    intervalDays,
    reps,
    lapses,
    highConfidenceMisses,
    verifiedIndependent,
    lastReviewedAt: now,
    dueAt: Math.round(now + intervalDays * DAY_MS),
  }
}

export function cardMasteryStatus(card: RecallCard, now = Date.now()): CardMasteryStatus {
  if (card.highConfidenceMisses > 0 && !card.verifiedIndependent) return 'false_mastery'
  if (card.verifiedIndependent && card.dueAt > now) return 'verified'
  if (card.dueAt <= now) return 'due'
  return 'learning'
}

export function exportAnkiTsv(cards: RecallCard[]): string {
  const esc = (s: string) => s.replace(/[\t\r\n]+/g, ' ').trim()
  return cards
    .map(c => {
      const origin = c.source.label + (c.source.page ? ` P${c.source.page}` : '')
      const tags = [sourceKindLabels[c.source.kind], ...c.tags].map(esc).join(' ')
      return `${esc(c.front)}\t${esc(c.back)} [${esc(origin)}]\t${tags}`
    })
    .join('\n')
}
