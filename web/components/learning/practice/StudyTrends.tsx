'use client'

import { useState } from 'react'
import { study, type Course } from '@/lib/course-library'

type Trend = {
  id: string; minutes: number; recent: number; prior: number; sessions: number; helped: number
  weak: string[]; recurring: number; corrections: number; due: number; reason: string
}
type Source = Pick<Course, 'id' | 'course' | 'term'>
const btn = 'rounded-lg border border-border px-3 py-1.5 text-sm disabled:opacity-50 hover:bg-muted'

export function StudyTrends({ workspace, courses, choose }: {
  workspace: string; courses: Source[]; choose: (id: string, minutes: number) => void
}) {
  const [ids, setIds] = useState(() => courses.slice(0,12).map(c => c.id))
  const [budget, setBudget] = useState('20')
  const [rows, show] = useState<Trend[]>()
  const [busy, wait] = useState(false)
  const [error, warn] = useState('')
  const minutes = Number(budget)
  const valid = ids.length > 0 && Number.isInteger(minutes) && minutes >= 3 && minutes <= 180
  async function generate() {
    if (!valid || busy) return
    wait(true)
    warn('')
    show(undefined)
    try {
      const result = await study<{ courses: Trend[] }>(workspace, 'study-trends', { ids, minutes })
      show(result.courses)
    } catch (e) {
      warn(e instanceof Error && e.message === '409' ? '请先结束正在进行的作答，再生成建议。' : '暂时无法读取学习记录，请刷新后重试。')
    } finally { wait(false) }
  }
  return (
    <section aria-label="跨课复习" className="space-y-3 rounded-xl border border-border p-4 text-sm">
      <h3 className="font-semibold">跨课复习</h3>
      <div className="flex flex-wrap items-center gap-2">
        <label>今天有 <input aria-label="可用复习时间" className="w-16 rounded border border-border bg-transparent px-2 py-1" type="number" min={3} max={180}
          value={budget} disabled={busy} onChange={e => { setBudget(e.target.value); show(undefined) }} /> 分钟</label>
        <button className={btn} disabled={!valid || busy} type="button" onClick={generate}>
          {busy ? '正在整理…' : '生成跨课建议'}
        </button>
      </div>
      <details>
        <summary className="cursor-pointer text-muted-foreground">已选 {ids.length} 门课 · 最多 12 门</summary>
        {courses.map(c => (
          <label key={c.id} className="mt-2 flex items-center gap-2">
            <input type="checkbox" disabled={busy || (ids.length === 12 && !ids.includes(c.id))}
              checked={ids.includes(c.id)} onChange={e => {
                setIds(e.target.checked ? [...ids,c.id] : ids.filter(id => id !== c.id))
                show(undefined)
              }} />
            {c.course} · {c.term}
          </label>
        ))}
      </details>
      {!valid && <p>请至少选择一门课，时间为 3 到 180 分钟的整数。</p>}
      {error && <p role="alert">{error}</p>}
      {rows && !rows.length && <p>还没有可用记录，先在课程中完成一次练习或协作学习。</p>}
      {rows?.map(row => {
        const c = courses.find(item => item.id === row.id)
        if (!c) return null
        return (
          <article key={c.id} className="space-y-1.5 border-t border-border pt-3">
            <div className="flex flex-wrap justify-between gap-1 font-medium">
              <span>{c.course} · {c.term}</span><span>{row.minutes ? row.minutes + ' 分钟' : '下次安排'}</span>
            </div>
            <p>{row.reason}{row.weak.length > 0 && ' · ' + row.weak.join('、')}</p>
            <p className="text-xs text-muted-foreground">近 7 天作答 {row.recent} 次，前 7 天 {row.prior} 次 · 近 7 天需帮助 {row.helped} 次</p>
            <p className="text-xs text-muted-foreground">协作 {row.sessions} 次 · 反复困难 {row.recurring} 项 · 待订正 {row.corrections} 项 · 复测到期 {row.due} 项</p>
            <button type="button" className={btn} aria-label={'去复习'+c.course} onClick={() => choose(row.id, row.minutes)}>
              {row.minutes ? '去复习 · 带入 '+row.minutes+' 分钟' : '去复习'}
            </button>
          </article>
        )
      })}
      <p className="text-xs text-muted-foreground">近 90 天每课最多回看 180 条课堂记录、24 次协作。只带入建议分钟数，不自动启动计时。</p>
    </section>
  )
}
