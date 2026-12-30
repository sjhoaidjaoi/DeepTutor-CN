import { apiFetch } from '@/lib/api'
import { scopedUrl } from '@/lib/workspace-scope'

export type Material = { kb: string; filename: string; page: number; digest: string }
export type Preview = { text: string; image: string | null; count: number | null; digest: string }
export type Citation = Material & { id: string; doubt_id: string; unavailable?: boolean }
export type Course = {
  recent?: boolean
  team_stream_available?: boolean
  team_model_available?: boolean
  cloud_available?: boolean
  photo_available?: boolean
  dialog_model?: string
  dialog_models?: { conversation?: string; reasoning?: string }
  streaming?: boolean
  grading_available?: boolean
  timed_attempt?: boolean
  id: string
  course: string
  term: string
  revision: number
  archived: number
  links: Citation[]
}
export type Catalog = { courses: Course[]; libraries: Record<string, string> }
export type Drill = {
  status: 'open' | 'closed' | 'expired' | 'skipped'
  slot?: string
  role: string
  item_version?: number
  rule_version?: string
  revision: number
  reason: string
  reviewed: boolean
  opened: number
  closed?: number
  appealed: boolean
  appeal_reason?: string
  withdrawn: boolean
  grade?: 'correct' | 'incorrect' | 'partial' | 'unknown'
  answer?: string
  timeline: { kind: string; at: number }[]
  citation_id?: string
  source_invalid?: boolean
  goal?: string
  id: string
  condition: string
  eligible: boolean
  pending_review: boolean
  helped: boolean
  item: {
    prompt?: string
    array?: number[]
    target?: number
    ops?: string
    capacity?: number
    rule?: string
  }
}
export type Execution = {
  state: 'ready' | 'running' | 'paused' | 'finished' | 'ended'
  revision: string
  condition: string
  spent_ms: number
  remaining_ms: number
  window_ms: number | null
  deadline_ms: number | null
  deadline_remaining_ms?: number | null
  total: number
  completed: string[]
  skipped: string[]
  startable: string[]
  blocked: string[]
  source_invalid: boolean
}
export type CourseProgress = {
  open_questions: number
  references: number
  invalid: number
  answered: number
  verified: number
  pending: number
  needs_retest: number
  needs_review: number
  queue: { state: Execution['state']; remaining: number; completed: number; skipped: number } | null
}
export type Session = {
  evidence_counts?: Record<'passed' | 'pending' | 'practice' | 'unavailable', number>
  comparison?: {
    trigger: 'budget' | 'preview' | 'incorrect' | 'skipped' | 'pending_review'
    condition: string
    applied?: boolean
    before_total: number
    after_total: number
    before_budget?: number
    budget: number
    remaining: number
    tasks: { condition: string; minutes: number; before: number | null; after: number | null; reason: string }[]
  } | null
  execution?: Execution | null
  diff?: { added: string[]; removed: string[]; reordered: boolean }
  personal?: string[]
  gains?: Record<string, number>
  coverage?: string[]
  is_exact?: boolean
  candidates?: number
  retained?: number
  minimum?: number | null
  conflict?: string
  source_invalid: boolean
  omissions: Record<string, string>
  due?: string[]
  remediation?: string[]
  reasons?: Record<string, string>
  goals: Record<string, string>
  plan: string[]
  saved: string[]
  blocked: string[]
  feasible: boolean
  budget: number
  preview_id: string
  prefs: {
    goal: string
    citation_id: string
    minutes: number
    deadline_ms: number | null
    locked: string[]
    focus: string[]
    exclude: string[]
  }
  minutes: Record<string, number>
  status: Record<string, string>
  active: Drill | null
  last: Drill | null
  history: Drill[]
  objectives: Record<
    string,
    {
      conditions: string[]
      days: number
      multi_condition: boolean
      counterexample: boolean
      next_ms: number | null
      unseen: string[]
    }
  >
  explanation: { id: string; solution: string; steps: string[] } | null
}

export type PhotoVerification = {
  roles: string[]
  summary: string
  verified_facts: string
  dual_view: boolean
  deterministic_check: boolean
  cross_model: boolean
}

export type PhotoResult = {
  recognized?: string
  hint?: string
  answer: string
  continuation?: string
  roles?: string[]
  summary?: string
  verification?: PhotoVerification
  mode: 'general' | 'textbook' | 'miss' | 'unclear' | 'transcript'
  refs: { filename: string; page: number; quote: string }[]
}

export async function askPhoto(
  workspace: string, course: string, image: string, book: string, question: string, signal: AbortSignal,
  stage: (value: string) => void, continuation?: string, onText?: (chunk: string, reset: boolean) => void,
  reading?: { transcribe: true } | { checked: string },
  guidance?: "steps" | "hint"
): Promise<PhotoResult> {
  const url = scopedUrl('/api/question-notebook/practice/cn/v1/courses/' + course + '/photo-question', workspace)
  const res = await apiFetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Study-Photo': 'confirmed', 'X-Study-Joint': 'confirmed' },
    body: JSON.stringify({ image: image.split(',')[1] || '', book, question, continuation, guidance, ...reading }),
    signal,
    cache: 'no-store',
  })
  if (!res.ok) throw new Error(String(res.status))
  if (!res.body || !res.headers.get('content-type')?.includes('ndjson')) throw new Error('502')
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) throw new Error('502')
      const lines = (buffer + value).split('\n')
      buffer = lines.pop()!
      for (const line of lines) {
        if (!line.trim()) continue
        const event = JSON.parse(line)
        if (event.error) throw new Error(String(event.error))
        if (event.stage) stage(event.stage)
        if (event.reset || typeof event.delta === "string") onText?.(event.delta || "", !!event.reset)
        if (event.result) return event.result
      }
    }
  } finally {
    reader.releaseLock()
  }
}

export async function uploadLesson(scope: string, course: Course, file: File) {
  const target = scopedUrl(
    '/api/question-notebook/practice/cn/v1/courses/' +
      course.id +
      '/materials?revision=' +
      course.revision,
    scope
  )
  const body = new FormData()
  body.append('file', file)
  const res = await apiFetch(target, { method: 'POST', body })
  if (!res.ok) throw new Error(String(res.status))
  return res.json() as Promise<{ pages: number; added: number; filename: string; kb: string }>
}

export async function study<T>(scope: string, path: string, body?: object): Promise<T> {
  const target = scopedUrl('/api/question-notebook/practice/cn/v1/' + path, scope)
  const res = await apiFetch(target, {
    cache: 'no-store',
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  })
  if (!res.ok) throw new Error(String(res.status))
  return res.json()
}

export async function streamLesson<T>(
  scope: string,
  path: string,
  body: object,
  signal: AbortSignal,
  progress: (task: T) => void,
  content: (text: string) => void
): Promise<T> {
  const target = scopedUrl('/api/question-notebook/practice/cn/v1/' + path + '/stream', scope)
  const res = await apiFetch(target, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  })
  if (!res.ok || !res.body) throw new Error(String(res.status))
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) throw new Error('incomplete')
      pending += decoder.decode(value, { stream: true })
      const frames = pending.split(/\r?\n\r?\n/)
      pending = frames.pop() ?? ''
      for (const line of frames) {
        if (!line.startsWith('data: ')) continue
        const frame = JSON.parse(line.slice(6))
        if (frame.type === 'error') throw new Error(String(frame.status))
        if (frame.type === 'final') return frame.task
        if (frame.type === 'discard') content('')
        else if (frame.type === 'delta' || frame.type === 'content') content(frame.text)
        else if (frame.type === 'progress' || frame.type === 'start') progress(frame.task)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}
