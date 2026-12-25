'use client'

import { useState } from 'react'
import { PassageQuote, type Passage } from './TeamPlan'

export type Unit = { question: string; refs: number[]; steps: string[]; answer: string; ok: boolean }
export type Drill = { number: number; refs: number[]; prompt: string; answer: string }

function Practice({ task }: { task: Drill }) {
  const [show, reveal] = useState(false)
  return (
    <div className="space-y-2 rounded-lg border border-border p-3">
      <p>第 {task.number} 问 · {task.prompt}</p>
      <textarea className="w-full rounded-lg border border-border bg-background p-2" rows={2}
        aria-label={'第 ' + task.number + ' 问的思路'} placeholder="先写下思路，仅本次页面可见" maxLength={1200} />
      <button type="button" className="text-sm text-primary" aria-expanded={show} onClick={() => reveal(!show)}>
        {show ? '收起答案' : '对照答案'}
      </button>
      {show && <p className="whitespace-pre-wrap rounded-lg bg-muted/60 p-2">{task.answer}</p>}
    </div>
  )
}

export function Seminar({ units, drills, sources }: { units?: Unit[]; drills?: Drill[]; sources: Passage[] }) {
  return (
    <>
      {units?.map((unit, i) => (
        <section key={i} className="space-y-2 border-t border-border py-3 [overflow-wrap:anywhere]" aria-label={'讲解第 ' + (i+1) + ' 问'}>
          <h5 className="font-medium">第 {i+1} 问 · {unit.question}</h5>
          {!unit.ok && <span className="text-xs text-amber-700 dark:text-amber-300">待补充</span>}
          <p className="whitespace-pre-wrap">{unit.answer}</p>
          {unit.steps.length > 0 && (
            <ol className="list-decimal space-y-1 pl-5 text-sm leading-relaxed">
              {unit.steps.map((step,index) => <li key={index}>{step}</li>)}
            </ol>
          )}
          {!!unit.refs.length && (
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">本问依据 · {unit.refs.join('、')}</summary>
              {unit.refs.map(n => sources[n-1] && <PassageQuote key={n} source={sources[n-1]} number={n} />)}
            </details>
          )}
        </section>
      ))}
      {drills?.map(drill => <Practice key={drill.number} task={drill} />)}
    </>
  )
}
