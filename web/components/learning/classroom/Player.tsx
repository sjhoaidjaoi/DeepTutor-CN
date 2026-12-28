'use client'

import type { ReactNode } from 'react'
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
}

export default function Player({ selected, course, port, busy, back, sync, feedback }: Props) {
  return (
    <div className="maic-lesson">
      <div className="maic-row">
        <button
          onClick={() => {
            back()
          }}
        >
          ← 我的课堂
        </button>
        <strong>{selected.topic}</strong>
        <button disabled={busy} onClick={() => sync()}>
          同步错题到课程疑问
        </button>
        <button
          onClick={() =>
            port.open(
              'training',
              selected.book && course.links.some(l => l.id === selected.book && !l.unavailable)
                ? { id: selected.book, goal: '', minutes: 10 }
                : undefined
            )
          }
        >
          独立复测与复习
        </button>
      </div>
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
        src={'http://127.0.0.1:19069/classroom/' + encodeURIComponent(selected.stage!)}
        allow="fullscreen; autoplay"
        referrerPolicy="no-referrer"
      />
    </div>
  )
}
