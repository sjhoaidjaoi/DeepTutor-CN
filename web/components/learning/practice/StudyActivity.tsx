'use client'
import { createContext, useContext, useState, useEffect, type ReactNode } from 'react'
import type { PracticeSummary } from '@/lib/practice-api'
import { questionBankRoute } from '@/lib/learning-routes'
import { Camera, NotebookPen, ChevronRight } from 'lucide-react'

type Draft = { question: string; draft: string; textbook: boolean }
type Activity = {
  drafts: Map<string, Draft>
  summary?: PracticeSummary
  publish: (value?: PracticeSummary) => void
  camera: HTMLButtonElement | null
  attach: (button: HTMLButtonElement | null) => void
}
export const StudyActivity = createContext<Activity | null>(null)

export function StudySession({ children }: { children: ReactNode }) {
  const [drafts] = useState(() => new Map<string, Draft>())
  const [summary, publish] = useState<PracticeSummary>()
  const [camera, attach] = useState<HTMLButtonElement | null>(null)
  return (
    <StudyActivity.Provider value={{ drafts, summary, publish, camera, attach }}>
      {children}
    </StudyActivity.Provider>
  )
}

// Only text from the mounted workspace is retained. Images and answer keys stay out of storage.
export function useQuestionDraft(workspace: string, id: string, seed?: string) {
  const drafts = useContext(StudyActivity)?.drafts
  const key = JSON.stringify([workspace, id])
  const initial = drafts?.get(key)
  const [question, setQuestion] = useState(initial?.question ?? seed?.slice(0, 500) ?? '')
  const [draft, setDraft] = useState(initial?.draft ?? '')
  const [textbook, setTextbook] = useState(initial?.textbook ?? !!seed)
  useEffect(() => {
    if (!drafts) return
    if (question || draft) drafts.set(key, { question, draft, textbook })
    else drafts.delete(key)
  }, [drafts, key, question, draft, textbook])
  useEffect(() => {
    if (!drafts) return
    function clear() {
      setQuestion('')
      setDraft('')
    }
    window.addEventListener('cn-new-dialog', clear)
    return () => window.removeEventListener('cn-new-dialog', clear)
  }, [drafts])
  return { question, setQuestion, draft, setDraft, textbook, setTextbook }
}

export function PracticeMetrics() {
  const summary = useContext(StudyActivity)?.summary
  if (!summary) return null
  return (
    <section className="sv-card" aria-label="题库复习进度">
      <h2>题库复习进度</h2>
      <div className="sv-metrics">
        <div>
          <span>今日已复习</span>
          <strong>{summary.reviewed_today}</strong> 题
        </div>
        <div>
          <span>当前到期</span>
          <strong>{summary.due}</strong> 题
        </div>
        <div>
          <span>错题本</span>
          <strong>{summary.mistakes}</strong> 题
        </div>
      </div>
      <div className="flex flex-wrap gap-4 text-sm text-primary">
        <a href="#dialog?panel=review">题库与今日复习</a>
        <a href="#dialog?panel=progress">课程进度与复测记录</a>
        <a href="#planning">学习规划</a>
      </div>
    </section>
  )
}

export function QuickPractice({ query = '', photo = false }: { query?: string; photo?: boolean }) {
  const activity = useContext(StudyActivity)
  const camera = activity?.camera
  const summary = activity?.summary
  function match(text: string) {
    return text.includes(query.trim())
  }
  return (
    <>
      {photo && camera && match('拍照答题 图片答题 拍题 相册') && (
        <button
          type="button"
          className="zl-subject"
          disabled={camera.disabled}
          onClick={() => {
            location.hash = 'dialog'
            camera.click()
          }}
        >
          <Camera size={19} />
          拍照答题
          <ChevronRight size={15} />
        </button>
      )}
      {match('我的错题 错题本') && (
        <a
          className="zl-subject"
          href={questionBankRoute(new URLSearchParams({ view: 'mistakes' }))}
        >
          <NotebookPen size={19} />
          我的错题{summary && ' · ' + summary.mistakes + ' 题'}
          <ChevronRight size={15} />
        </a>
      )}
    </>
  )
}
