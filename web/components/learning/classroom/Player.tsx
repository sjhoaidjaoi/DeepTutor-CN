'use client'

import { useRef, useState, type ReactNode } from 'react'
import { exactReference } from './references'
import type { Course } from '@/lib/course-library'
import type { CourseActions } from '../practice/materialActions'
import type { Job } from './job'
import Reflection from './Reflection'

type Props = {
  selected: Job
  course: Course
  port: CourseActions
  busy: boolean
  back: () => void
  sync: () => void
  feedback: ReactNode
  opened?: () => void
}

export default function Player({
  selected,
  course,
  port,
  busy,
  back,
  sync,
  feedback,
  opened,
}: Props) {
  const reported = useRef(false)
  const [replacement, choose] = useState('')
  const original = exactReference(course, selected.book, selected.page)
  const missing = !!selected.book && !original
  const available = course.links.filter(link => !link.unavailable)
  const source = missing ? available.find(link => link.id === replacement) : original
  return (
    <div className="maic-lesson">
      <div className="maic-row maic-actions">
        <button disabled={busy} onClick={back}>
          ← 我的课堂
        </button>
        <div className="maic-heading">
          <strong>{selected.topic}</strong>
          <small>
            {course.course} · {course.term}
          </small>
        </div>
        <button disabled={busy || port.locked} onClick={sync}>
          {busy ? '正在同步错题…' : '同步错题到课程疑问'}
        </button>
        <button
          className="maic-create"
          disabled={busy || port.busy || port.locked || (missing && !source)}
          aria-describedby={missing && !source ? 'maic-missing-source' : undefined}
          onClick={() =>
            port.open('training', source ? { id: source.id, goal: '', minutes: 10 } : undefined)
          }
        >
          独立复测与复习
        </button>
      </div>
      <small>同步错题为可选操作，只加入课程疑问，不改变复测成绩。可直接进入复测。</small>
      {missing && (
        <label id="maic-missing-source">
          原教材页不可用，请重新选择
          <select
            aria-label="重新选择训练来源"
            value={source?.id ?? ''}
            onChange={e => choose(e.target.value)}
          >
            <option value="">选择训练来源</option>
            {available.map(link => (
              <option key={link.id} value={link.id}>
                {link.filename} · 第 {link.page} 页 · {link.kb} · {link.digest.slice(0, 8)}
              </option>
            ))}
          </select>
          {!available.length && (
            <button type="button" onClick={() => port.open('materials')}>
              关联教材
            </button>
          )}
        </label>
      )}
      {source && (
        <small>
          复测来源：{source.filename} · 第 {source.page} 页，预填 10 分钟，请自行选择目标。
        </small>
      )}
      {!selected.book && <small>本课堂未关联教材，进入复测后可查看并调整训练设置。</small>}
      {selected.status !== 'succeeded' && (
        <small>当前是部分内容。请返回「我的课堂」查看最新生成进度。</small>
      )}
      {feedback}
      <Reflection
        key={selected.request}
        topic={selected.topic}
        stage={selected.stage!}
        course={course.course}
        page={selected.page}
      />
      <iframe
        title="OpenMAIC 互动课堂"
        key={selected.stage}
        onLoad={() => {
          if (reported.current || selected.status !== 'succeeded') return
          reported.current = true
          opened?.()
        }}
        src={'http://127.0.0.1:19069/classroom/' + encodeURIComponent(selected.stage!)}
        allow="fullscreen; autoplay"
        referrerPolicy="no-referrer"
      />
    </div>
  )
}
