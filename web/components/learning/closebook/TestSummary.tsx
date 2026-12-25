'use client'

import { useContext, useState } from 'react'
import { ArrowRight, BookOpenCheck } from 'lucide-react'
import type { Course } from '@/lib/course-library'
import { CurrentCourse } from '../practice/materialActions'
import { homePath, useHomeTool } from '../practice/toolNavigation'
import { courseBooks } from '../practice/TextbookMenu'
import { useTest, modes, stamp, selfTestUrl } from './materialTest'
import './smartTest.css'

export function TestSummary({ planning = false }: { planning?: boolean }) {
  const port = useContext(CurrentCourse)
  const active = useHomeTool(homePath)
  if (
    !port?.current ||
    port.current.archived ||
    port.locked ||
    port.current.timed_attempt ||
    active !== (planning ? 'planning' : 'growth')
  )
    return null
  return (
    <RecordCard
      key={JSON.stringify([port.workspace, port.current.id])}
      workspace={port.workspace}
      course={port.current}
      planning={planning}
    />
  )
}

function RecordCard({
  course,
  workspace,
  planning,
}: {
  course: Course
  workspace: string
  planning: boolean
}) {
  const books = courseBooks(course)
  const [book, choose] = useState('')
  const { data, error, pending } = useTest(workspace, course, book, true)
  const plan = data?.plan
  const tasks = plan ? [...plan.scheduled, ...plan.deferred] : []
  const weak = tasks.filter(task => task.wrong)
  const last = data?.history[0]
  return (
    <section className="sv-card qt-summary">
      <div className="qt-row qt-spread">
        <h2>
          <BookOpenCheck size={19} /> {planning ? '自测复习计划' : '智能自测记录'}
        </h2>
        <a className="material-action" href={selfTestUrl(data?.book || book)}>
          {data?.questions ? '继续作答' : planning ? '查看复习单' : '进入自测'}
          <ArrowRight size={15} />
        </a>
      </div>
      <div className="qt-row">
        <span>
          {course.course} · {course.term}
        </span>
        {books.length > 0 && (
          <select
            aria-label="自测记录教材"
            value={data?.book || book}
            onChange={e => choose(e.target.value)}
          >
            <option value="">最近一本</option>
            {books.map(b => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        )}
      </div>
      {pending ? (
        <p role="status">正在读取自测记录…</p>
      ) : error ? (
        <p>{error}</p>
      ) : data?.questions ? (
        <p>有一轮未交卷的{modes[data.mode!]}，交卷后更新分析。</p>
      ) : !last || !plan ? (
        <p>完成教材自测后，这里会显示薄弱点和下一步复习安排。</p>
      ) : (
        <>
          <p>
            最近一次{modes[last.mode]}答对 {last.correct} / {last.count} 题 · 待订正 {weak.length}{' '}
            项 · 等待隔日复测 {plan.waiting.length} 项
          </p>
          {!planning && weak.length > 0 && (
            <p>
              薄弱点 ·{' '}
              {weak
                .slice(0, 6)
                .map(t => t.label)
                .join('、')}
            </p>
          )}
          {planning && (
            <>
              <p>
                {plan.budget} 分钟内安排 {plan.scheduled.length} 项，预计 {plan.minutes} 分钟
              </p>
              {plan.scheduled.map((task, i) => (
                <p key={i}>
                  {i + 1}. {task.label} · {task.reason} · {task.minutes} 分钟
                </p>
              ))}
              {plan.waiting.length > 0 && (
                <p>下一次复测 · {stamp(Math.min(...plan.waiting.map(q => q.next_at)))}</p>
              )}
            </>
          )}
          {!planning && (
            <details>
              <summary>最近 {data.history.length} 次记录</summary>
              {data.history.map((row, i) => (
                <p key={i}>
                  {stamp(row.at)} · {modes[row.mode]} · 答对 {row.correct} / {row.count} 题
                </p>
              ))}
            </details>
          )}
        </>
      )}
    </section>
  )
}
