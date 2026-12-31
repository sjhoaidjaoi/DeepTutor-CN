'use client'
import { useState, type ReactNode } from 'react'
import type { PhotoResult } from '@/lib/course-library'

export function AnswerReading({
  hidden,
  reply,
  children,
}: {
  hidden: boolean
  reply: PhotoResult
  children: ReactNode
}) {
  const [open, reveal] = useState(false)
  if (!hidden || open || reply.mode === 'unclear' || reply.mode === 'miss') return children
  const hint =
    reply.hint ||
    (reply.refs.length
      ? '先看教材第 ' + reply.refs[0].page + ' 页，找出能把题中条件和所求量联系起来的定义。'
      : '先写出已知条件和所求目标，试着用一个定义或公式把两者联系起来。')
  return (
    <section className="space-y-2 rounded-2xl bg-muted/60 p-4 text-sm">
      <h3 className="font-semibold">解题提示</h3>
      <p>{hint}</p>
      <button
        type="button"
        className="rounded-lg border bg-card px-3 py-2 text-primary"
        onClick={() => reveal(true)}
      >
        查看完整解答
      </button>
    </section>
  )
}
