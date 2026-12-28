import type { CardDraft } from './model'

const QUEUE_KEY = 'cn.cards.queue.v1'
export const CARDS_QUEUED_EVENT = 'cn-cards-queued'

export function enqueueCardDraft(draft: CardDraft): boolean {
  try {
    const raw = window.sessionStorage.getItem(QUEUE_KEY)
    const list: CardDraft[] = raw ? JSON.parse(raw) : []
    const trimmed = draft.front.trim()
    if (!trimmed) return false
    const next = [
      draft,
      ...list.filter(item => item.front.trim() !== trimmed || item.source.label !== draft.source.label),
    ].slice(0, 60)
    window.sessionStorage.setItem(QUEUE_KEY, JSON.stringify(next))
    window.dispatchEvent(new Event(CARDS_QUEUED_EVENT))
    return true
  } catch {
    return false
  }
}

export function drainCardDrafts(): CardDraft[] {
  try {
    const raw = window.sessionStorage.getItem(QUEUE_KEY)
    if (!raw) return []
    window.sessionStorage.removeItem(QUEUE_KEY)
    const list = JSON.parse(raw)
    return Array.isArray(list) ? list : []
  } catch {
    return []
  }
}
