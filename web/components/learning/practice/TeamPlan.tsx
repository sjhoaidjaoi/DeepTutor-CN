import { useState } from 'react'
import { BookOpen, Clock3 } from 'lucide-react'
import type { Course } from '@/lib/course-library'
import type { Transfer } from './RecallPanel'

export type Passage = {
  course: string
  course_id: string
  section?: string
  filename: string
  page: number
  quote: string
  ref: string
}

export type PlanRow = {
  course_id: string
  course: string
  title: string
  minutes: number
  goal?: string
  focus?: string
  topic?: string
  evidence?: number[]
  ref?: string
  gap?: string
}

function location(s: Passage) {
  const name = s.filename.replace(/^[a-f0-9]{12}-/, '')
  const page = s.page > 0 && /\.pdf$/i.test(name) ? `第 ${s.page} 页` : ''
  return [name, page, s.section].filter(Boolean).join(' · ')
}

export function PassageQuote({ source, number }: { source: Passage; number: number }) {
  return (
    <blockquote className="my-2 border-l-2 border-primary pl-3 [overflow-wrap:anywhere]">
      <p className="mb-1 text-xs text-muted-foreground">
        {number}. {source.course} · {location(source)}
      </p>
      {source.quote}
    </blockquote>
  )
}

type Props = {
  plan: PlanRow[]
  courses: Course[]
  current: string
  sources: Passage[]
  transfer: Transfer
  locked: boolean
}

const link = 'py-1 font-medium text-primary hover:underline disabled:opacity-50'

export function TeamPlan({ plan, courses, current, sources, transfer, locked }: Props) {
  const [confirm, setConfirm] = useState('')
  return (
    <section aria-label="复习分配" className="min-w-0 space-y-2 pt-2">
      <h4 className="font-semibold">
        复习分配 · 共 {plan.reduce((sum, row) => sum + row.minutes, 0)} 分钟
      </h4>
      <ol className="divide-y divide-border rounded-xl border border-border px-4">
        {plan.map(row => {
          const course = courses.find(c => c.id === row.course_id)
          const numbers = row.evidence ?? []
          // The server uses one-based indices into this result only.
          const valid =
            numbers.length > 0 &&
            numbers.every(n => {
              const source = sources[n - 1]
              return (
                Number.isInteger(n) &&
                n > 0 &&
                source?.course_id === row.course_id &&
                !!source.ref &&
                course?.links.some(
                  l =>
                    l.id === source.ref &&
                    !l.unavailable &&
                    l.filename === source.filename &&
                    l.page === source.page
                )
              )
            })
          const primary = valid ? sources[numbers[0] - 1] : undefined
          const ready =
            primary &&
            row.ref === primary.ref &&
            row.goal &&
            course &&
            !course.archived &&
            !course.timed_attempt
          const local = current === row.course_id
          const name = course?.course || row.course
          return (
            <li key={row.course_id} className="min-w-0 space-y-2 py-3 [overflow-wrap:anywhere]">
              <div className="flex items-start justify-between gap-3">
                <span className="font-semibold">
                  {name}
                  {row.topic && ' · ' + row.topic}
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
                  <Clock3 size={14} />
                  {row.minutes} 分钟
                </span>
              </div>
              <p>{row.title}</p>
              {row.gap && <p className="text-xs text-muted-foreground">依据不足 · {row.gap}</p>}
              {numbers.length > 0 && !valid && (
                <p role="status">教材引用已变化，请重新生成方案。</p>
              )}
              {primary && (
                <details>
                  <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">
                    <BookOpen className="mx-1 inline" size={15} />
                    查看原文 · {location(primary)}
                    {numbers.length > 1 && ` 等 ${numbers.length} 处`}
                  </summary>
                  {numbers.map(n => (
                    <PassageQuote key={n} source={sources[n - 1]} number={n} />
                  ))}
                </details>
              )}
              {ready &&
                !locked &&
                (confirm === row.course_id ? (
                  <div
                    className="rounded-lg bg-muted/60 p-3 text-sm"
                    role="group"
                    aria-label="确认规划课程"
                  >
                    <p>
                      {local ? '当前课程' : '切换至'}「{name} · {course.term}」，带入{' '}
                      {location(primary)} 和 {row.minutes} 分钟。
                    </p>
                    <p className="my-1 text-xs text-muted-foreground">
                      仅预填规划，不自动开始或转移成绩。
                    </p>
                    <div className="flex gap-4">
                      <button
                        type="button"
                        className={link}
                        onClick={() => {
                          setConfirm('')
                          transfer(
                            primary.ref,
                            {
                              goal: row.goal!,
                              focus: row.focus || undefined,
                              minutes: row.minutes,
                            },
                            row.course_id
                          )
                        }}
                      >
                        确认带入
                      </button>
                      <button type="button" className="py-1" onClick={() => setConfirm('')}>
                        取消
                      </button>
                    </div>
                  </div>
                ) : (
                  <button type="button" className={link} onClick={() => setConfirm(row.course_id)}>
                    {local ? '带入本课限时规划' : `切换至「${name}」规划`}
                  </button>
                ))}
            </li>
          )
        })}
      </ol>
    </section>
  )
}
