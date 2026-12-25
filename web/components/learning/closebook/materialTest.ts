import { useCallback, useEffect, useRef, useState } from 'react'
import { study, type Course } from '@/lib/course-library'

export type Mode = 'first' | 'correction' | 'delayed'
export const modes = { first: '教材自测', correction: '薄弱点订正', delayed: '隔日复测' }
export const certainty = ['没把握', '有点把握', '很确定']
export type Reply = { text: string; confidence: number }
export type Task = {
  label: string
  reason: string
  minutes: number
  page: number
  unit: string
  wrong: boolean
  due: boolean
  next_at: number
}
type Plan = {
  minutes: number
  budget: number
  spent: number
  scheduled: Task[]
  deferred: Task[]
  waiting: Task[]
}
export type Question = { prompt: string; page: number; unit: string; choices: string[] }
export type Report = {
  book: string
  size: number
  revision: string
  now: number
  history: { at: number; correct: number; count: number; mode: Mode }[]
  mode?: Mode
  blind?: boolean
  questions?: Question[]
  feedback?: {
    answer: string
    quote: string
    section: string
    comparison?: { answer: string; page: number; quote: string }
    goals?: string[]
    ref: string
    page: number
    unit: string
    correct: boolean
    confidence: number
    mistakes: number
  }[]
  plan?: Plan
}
type Command = {
  action: 'start' | 'submit' | 'cancel' | 'review' | 'plan'
  answers?: Reply[]
  count?: number
  minutes?: number
}
const problems: Record<string, string> = {
  '404': '课程或教材已不可用，请到我的资料检查关联。',
  '410': '原文件已变动或不可用。请重新上传可阅读的教材。',
  '409': '进度已更新，或有未完成的独立练习。请先结束练习再刷新进度。',
  '422': '没找到适合出题的完整句子。请换用含有清晰定义、概念或事实的文字教材。',
}
export function stamp(at: number) {
  return new Date(at).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}
export function selfTestUrl(book?: string) {
  return '#closebook' + (book ? '?book=' + encodeURIComponent(book) : '')
}

export function useTest(workspace: string, course: Course, book: string, enabled: boolean) {
  const [data, show] = useState<Report | null>(null)
  const [pending, wait] = useState(true)
  const [error, fail] = useState('')
  const ticket = useRef(0)
  const writing = useRef(false)
  const path = 'courses/' + course.id + '/self-test'
  const load = useCallback(async () => {
    if (writing.current) return
    const id = ++ticket.current
    wait(true)
    fail('')
    try {
      const result = await study<Report | null>(workspace, path, { action: 'view', book })
      if (id === ticket.current) show(result)
    } catch (err) {
      if (id === ticket.current) {
        show(null)
        fail(problems[(err as Error).message] || '暂时无法读取自测记录，请稍后重试。')
      }
    } finally {
      if (id === ticket.current) wait(false)
    }
  }, [workspace, path, book])
  useEffect(() => {
    if (enabled) void load()
  }, [enabled, load, course.revision])
  useEffect(() => {
    return () => {
      ticket.current++
    }
  }, [])
  async function send(command: Command) {
    if (writing.current || pending || !data || !enabled) return false
    writing.current = true
    const id = ++ticket.current
    wait(true)
    fail('')
    try {
      const result = await study<Report>(workspace, path, {
        ...command,
        book: data.book,
        revision: data.revision,
      })
      if (id !== ticket.current) return false
      show(result)
      return true
    } catch (err) {
      const code = (err as Error).message
      if (id === ticket.current) {
        if (['410', '404', '409'].includes(code)) show(null)
        fail(problems[code] || '操作暂未确认，请刷新进度核对，已交卷的记录不会重复计入。')
      }
      return false
    } finally {
      writing.current = false
      if (id === ticket.current) wait(false)
    }
  }
  return { data, pending, error, send, load }
}
