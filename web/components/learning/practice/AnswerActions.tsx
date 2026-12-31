'use client'

import { useContext, useRef, useState } from 'react'
import { saveStudyAnswer } from '@/lib/practice-api'
import { questionBankRoute } from '@/lib/learning-routes'
import type { Course } from '@/lib/course-library'
import { ClassroomEntry } from '../classroom/ClassroomBridge'
import { DailyReviewContext } from './DailyReviewContext'
import { PracticeSession } from './PracticeSession'

type Target = 'bank' | 'mistakes'
const chip = 'rounded-xl border bg-card px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const primary =
  'rounded-xl bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50'

export function AnswerActions({
  course,
  workspace,
  question,
  answer,
  disabled,
}: {
  course: Course
  workspace: string
  question: string
  answer: string
  disabled: boolean
}) {
  const daily = useContext(DailyReviewContext)
  const modal = useRef<HTMLDialogElement>(null)
  const [target, choose] = useState<Target>('bank')
  const [stem, edit] = useState(question)
  const [reference, revise] = useState(answer)
  const [saving, setSaving] = useState(false)
  const [mistake, mark] = useState(false)
  const [exercise, start] = useState<number>()
  const [error, tell] = useState('')
  const [paused, pause] = useState(false)
  const pending = useRef(false)
  function open(next: Target) {
    choose(next)
    tell('')
    modal.current?.showModal()
  }
  function leave() {
    if (saving) return
    modal.current?.close()
    if (exercise && target === 'bank') pause(true)
  }
  async function commit() {
    if (pending.current || !stem.trim() || !reference.trim() || disabled) return
    pending.current = true
    setSaving(true)
    tell('')
    try {
      const saved = await saveStudyAnswer(
        {
          question: stem.trim(),
          answer: reference.trim(),
          course: course.course.slice(0, 100),
          target,
        },
        workspace
      )
      if (!Number.isSafeInteger(saved.entry_id) || saved.entry_id < 1) throw Error()
      void daily?.refresh()
      if (target === 'mistakes') {
        mark(true)
        modal.current?.close()
      } else start(saved.entry_id)
    } catch {
      tell('保存失败，题干和答案仍在，请重试。')
    } finally {
      pending.current = false
      setSaving(false)
    }
  }
  return (
    <>
      <button
        type="button"
        disabled={disabled || saving}
        className={primary}
        onClick={() => open('bank')}
      >
        {paused ? '继续作答' : '自己试试'}
      </button>
      <ClassroomEntry
        label="生成互动课堂"
        course={course}
        entry={{ question: stem }}
        disabled={disabled || saving}
      />
      {mistake ? (
        <a
          className={chip}
          href={questionBankRoute(new URLSearchParams({ view: 'mistakes' }), workspace)}
        >
          已加入错题本 · 查看
        </a>
      ) : (
        <button
          type="button"
          className={chip}
          disabled={disabled || saving}
          onClick={() => open('mistakes')}
        >
          加入错题本
        </button>
      )}
      <dialog
        ref={modal}
        onCancel={e => {
          e.preventDefault()
          leave()
        }}
        aria-label={target === 'mistakes' ? '加入错题本' : '自己试试'}
        className="m-auto max-h-[90dvh] w-[min(94vw,720px)] overflow-y-auto rounded-3xl bg-card p-5 text-foreground shadow-xl backdrop:bg-background"
      >
        {exercise && (
          <div hidden={target !== 'bank'}>
            <button type="button" disabled={saving} onClick={leave} className={chip}>
              暂时离开
            </button>
            <PracticeSession
              questions={[{ id: exercise, content_workspace_id: workspace }]}
              onSaving={setSaving}
              onClose={() => {
                modal.current?.close()
                start(undefined)
                pause(false)
                void daily?.refresh()
              }}
            />
          </div>
        )}
        {(!exercise || target === 'mistakes') && (
          <div className="space-y-3">
            <h2 className="text-lg font-semibold">
              {target === 'mistakes' ? '加入错题本' : '自己试试'}
            </h2>
            <p>
              请先核对题干和参考答案。仅将文字保存到当前工作区的题库，原图不会存入题库。
              {target === 'mistakes'
                ? '错题将按复习计划安排。'
                : '开始后会隐藏解答，自评不计入独立复测通过。'}
            </p>
            <label className="block">
              题干
              <textarea
                className="block w-full rounded-lg border p-2"
                value={stem}
                disabled={saving || !!exercise || mistake}
                maxLength={3000}
                rows={3}
                onChange={e => edit(e.target.value)}
              />
            </label>
            <label className="block">
              参考答案
              <textarea
                className="block w-full rounded-lg border p-2"
                value={reference}
                disabled={saving || !!exercise || mistake}
                maxLength={20000}
                rows={5}
                onChange={e => revise(e.target.value)}
              />
            </label>
            {error && <p role="alert">{error}</p>}
            <div className="flex flex-wrap gap-3">
              <button type="button" className={chip} disabled={saving} onClick={leave}>
                取消
              </button>
              <button
                type="button"
                className={primary}
                disabled={
                  saving ||
                  disabled ||
                  !stem.trim() ||
                  !reference.trim() ||
                  stem.length > 3000 ||
                  reference.length > 20000
                }
                onClick={() => void commit()}
              >
                {saving ? '保存中…' : target === 'mistakes' ? '确认加入错题本' : '存入题库并作答'}
              </button>
            </div>
          </div>
        )}
      </dialog>
    </>
  )
}
