'use client'

import { createPortal } from 'react-dom'
import { StudyComposer, chip } from './StudyChat'
import { useEffect, useRef, useState } from 'react'
import { study } from '@/lib/course-library'

type State = 'ready' | 'review' | 'matched' | 'corrected'
export type RecallCard = { course_id: string; minutes: number; state: State; revision: number }
type Exercise = {
  prompt: string
  state: State
  revision: number
  filename: string
  page: number
  ref: string
  quote?: string
  answer?: string
  retest_after?: number
  goal?: string
  focus?: string
  minutes: number
}
export type Transfer = (
  ref: string,
  lesson: { goal: string; minutes: number; focus?: string },
  courseId?: string
) => void
type Props = {
  workspace: string
  receipt: string
  names: Record<string, string>
  cards: RecallCard[]
  transfer?: Transfer
  dock?: HTMLDivElement | null
  answering?: string
  onAnswering?: (id: string) => void
}
const labels = { ready: '开始自测', review: '继续订正', matched: '与原文一致', corrected: '已订正' }
const button =
  'rounded-lg border border-border bg-background px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const done = (state: State) => state === 'matched' || state === 'corrected'

export function RecallPanel({
  workspace,
  receipt,
  names,
  cards,
  transfer,
  dock,
  answering,
  onAnswering,
}: Props) {
  const [items, setItems] = useState(cards)
  const [current, setCurrent] = useState<{ id: string; exercise: Exercise }>()
  const [answer, setAnswer] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (dock && current) box.current?.scrollIntoView({ block: 'nearest' })
  }, [current, dock])
  const count = items.filter(x => done(x.state)).length
  const active = items.find(x => x.course_id === current?.id)
  const exercise = current?.exercise
  async function send(card: RecallCard, action: 'open' | 'submit' | 'reveal') {
    if (pending) return
    const id = card.course_id
    if (dock) onAnswering?.(receipt)
    setPending(true)
    setError('')
    try {
      const response = await study<Exercise>(workspace, 'courses/' + id + '/team/recall', {
        receipt,
        action,
        revision: card.revision,
        ...(action === 'submit' ? { answer } : {}),
      })
      setItems(prev =>
        prev.map(x =>
          x.course_id === id ? { ...x, state: response.state, revision: response.revision } : x
        )
      )
      setAnswer('')
      setCurrent({ id, exercise: response })
      if (dock && response.answer) onAnswering?.('')
    } catch {
      if (dock) onAnswering?.('')
      setCurrent(undefined)
      setAnswer('')
      setError('暂时无法继续。请结束正在进行的作答，再重新打开协作记录，检查课程资料和最新进度。')
    } finally {
      setPending(false)
    }
  }
  if (!cards.length) return null
  return (
    <section
      ref={box}
      aria-label="逐课原文自测"
      className="min-w-0 space-y-2 rounded-lg border border-border p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h5 className="font-medium">逐课原文自测</h5>
        <span className="text-xs text-muted-foreground" role="status">
          已完成 {count}/{items.length}
        </span>
      </div>
      <p className="text-xs text-muted-foreground">
        按教材原文核对关键词。进度保存在协作记录中，不保存你的答案。打开练习会更新相关知识点的复测等待时间，不计入独立成绩。
      </p>
      <div className="flex flex-wrap gap-2">
        {items.map(card => (
          <button
            key={card.course_id}
            type="button"
            className={button + ' max-w-full break-all text-left'}
            disabled={pending || !!answering}
            aria-pressed={current?.id === card.course_id}
            onClick={() => void send(card, 'open')}
          >
            {names[card.course_id]} · {labels[card.state]}
          </button>
        ))}
      </div>
      {pending && <p role="status">正在核对资料…</p>}
      {error && <p role="alert">{error}</p>}
      {exercise && active && (
        <div className="min-w-0 space-y-2 break-words bg-muted/40 p-3 rounded-lg">
          <p className="text-xs text-muted-foreground">
            {names[active.course_id]} · {exercise.filename.replace(/^[a-f0-9]{12}-/, '')} · 第{' '}
            {exercise.page} 页
          </p>
          <p>{exercise.prompt}</p>
          {exercise.answer ? (
            <div className="space-y-2" aria-live="polite">
              <p className="font-medium">
                {done(exercise.state)
                  ? labels[exercise.state]
                  : '待订正 · 表述不同也可能含义相同，请对照原文。'}
              </p>
              <blockquote className="border-l-2 border-primary pl-3">
                {exercise.quote?.split(exercise.answer).map((part, i) => (
                  <span key={i}>
                    {i > 0 && <strong>{exercise.answer}</strong>}
                    {part}
                  </span>
                ))}
              </blockquote>
              {!done(exercise.state) && (
                <button
                  type="button"
                  disabled={pending}
                  className={button}
                  onClick={() => void send(active, 'open')}
                >
                  合上答案再试
                </button>
              )}
              {done(exercise.state) && items.some(x => !done(x.state)) && (
                <button
                  type="button"
                  className={button}
                  disabled={pending}
                  onClick={() => {
                    const next = items.find(x => !done(x.state))
                    if (next) void send(next, 'open')
                  }}
                >
                  继续下一门
                </button>
              )}
              {done(exercise.state) && exercise.goal && transfer && (
                <button
                  type="button"
                  className={button + ' ml-1'}
                  disabled={pending}
                  onClick={() =>
                    transfer(
                      exercise.ref,
                      {
                        goal: exercise.goal!,
                        focus: exercise.focus || undefined,
                        minutes: exercise.minutes,
                      },
                      active.course_id
                    )
                  }
                >
                  带入{names[active.course_id]}限时规划
                </button>
              )}
            </div>
          ) : dock ? (
            answering === receipt &&
            createPortal(
              <StudyComposer
                label="填入原文关键词"
                placeholder="填入原文关键词"
                limit={120}
                answer
                value={answer}
                disabled={pending}
                change={setAnswer}
                action="提交核对"
                send={() => void send(active, 'submit')}
                tools={
                  <>
                    <button
                      type="button"
                      className={chip}
                      disabled={pending}
                      onClick={() => void send(active, 'reveal')}
                    >
                      先看原文
                    </button>
                    <button
                      type="button"
                      className={chip}
                      disabled={pending}
                      onClick={() => {
                        setCurrent(undefined)
                        setAnswer('')
                        onAnswering?.('')
                      }}
                    >
                      收起
                    </button>
                  </>
                }
              />,
              dock
            )
          ) : (
            <div className="flex flex-wrap gap-2">
              <input
                className="min-w-0 w-full rounded-lg border border-border bg-background px-3 py-2"
                aria-label="填入原文关键词"
                placeholder="填入原文关键词"
                maxLength={120}
                value={answer}
                disabled={pending}
                onChange={e => setAnswer(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
                    e.preventDefault()
                    if (answer.trim()) void send(active, 'submit')
                  }
                }}
              />
              <button
                type="button"
                disabled={pending || !answer.trim()}
                className={button + ' font-medium'}
                onClick={() => void send(active, 'submit')}
              >
                提交核对
              </button>
              <button
                type="button"
                disabled={pending}
                className={button}
                onClick={() => void send(active, 'reveal')}
              >
                先看原文
              </button>
            </div>
          )}
          {exercise.retest_after && (
            <p className="text-xs text-muted-foreground">
              相关知识点本次接触后需等待至北京时间{' '}
              {new Date(exercise.retest_after).toLocaleString('zh-CN', {
                timeZone: 'Asia/Shanghai',
              })}
              ，申请独立复测仍需核验资格。
            </p>
          )}
        </div>
      )}
    </section>
  )
}
