'use client'

import { useState, type Dispatch, type SetStateAction } from 'react'
import { cetLevels } from './catalog'
import { newRun, objective, type Bank, type Question } from './domain'

const causes = ['审题偏差', '词汇不熟', '推断失误', '听辨困难', '时间不足']
const cost = (q: Question) => q.kind === '听力' ? 3 : 2

export function Cause({ id, value, setBank }: {
  id: string; value?: string; setBank: Dispatch<SetStateAction<Bank>>
}) {
  return (
    <label>记录错因
      <select value={value || ''} onChange={e => {
        const cause = e.target.value
        setBank(prev => {
          const next = { ...prev.causes }
          if (cause) next[id] = cause
          else delete next[id]
          return { ...prev, causes: next }
        })
      }}>
        <option value="">暂不分类</option>
        {causes.map(name => <option key={name}>{name}</option>)}
      </select>
    </label>
  )
}

export function prepPlan(bank: Bank, all: Question[], level: string, kind: string, cause: string, minutes: number) {
  if (!Number.isInteger(minutes) || minutes < 2 || minutes > 90) return []
  const seen = new Set<string>()
  const list = all.filter(q => q.subject === level && objective(q) && /^[A-Z]$/.test(q.answer) &&
    q.options[q.answer.charCodeAt(0)-65]?.trim() && bank.records[q.id]?.wrong &&
    (!kind || kind === q.kind) && (!cause || bank.causes?.[q.id] === cause) &&
    (q.kind !== '听力' || !!q.audio?.startsWith('https://') || !!q.transcript?.trim()))
  const score = (q: Question) => {
    const { misses, attempts } = bank.records[q.id]
    return Math.min(5, misses) + misses / Math.max(1, attempts)
  }
  let left = minutes
  return list.sort((a,b) => score(b) - score(a)).filter(q => {
    if (left < cost(q) || seen.has(q.id)) return false
    left -= cost(q)
    seen.add(q.id)
    return true
  })
}

export function startPrep(bank: Bank, plan: Question[], now: number): Bank {
  if (bank.run || !plan.length) return bank
  const title = plan[0].subject + ' · 错题专项'
  const run = { ...newRun(plan, title, now), folio:'prep-' + now }
  return { ...bank, run }
}

export function Prep({ all, bank, setBank }: {
  all: Question[]; bank: Bank; setBank: Dispatch<SetStateAction<Bank>>
}) {
  const [level, select] = useState(() => all.find(q => bank.records[q.id]?.wrong)?.subject || cetLevels[0])
  const [kind, change] = useState('')
  const [cause, mark] = useState('')
  const [minutes, budget] = useState('15')
  const [error, warn] = useState('')
  const plan = prepPlan(bank, all, level, kind, cause, Number(minutes))
  const listening = plan.filter(q => q.kind === '听力').length
  const repeated = plan.filter(q => bank.records[q.id].misses >= 2).length
  const estimated = plan.reduce((n,q) => n + cost(q),0)
  return (
    <details className="sv-card">
      <summary className="cursor-pointer font-medium">错题专项备考</summary>
      <div className="sv-row">
        <select aria-label="备考级别" value={level} onChange={e => select(e.target.value)}>
          {cetLevels.map(l => <option key={l}>{l}</option>)}
        </select>
        <select aria-label="备考题型" value={kind} onChange={e => change(e.target.value)}>
          <option value="">全部客观题</option><option>听力</option><option value="单选">阅读与选择</option>
        </select>
        <select aria-label="筛选错因" value={cause} onChange={e => mark(e.target.value)}>
          <option value="">全部错因</option>
          {causes.map(name => <option key={name}>{name}</option>)}
        </select>
        <label>可用分钟<input type="number" min={2} max={90} value={minutes} onChange={e => budget(e.target.value)} /></label>
      </div>
      {plan.length ? (
        <>
          <p>预计 {estimated} 分钟 · 听力 {listening} 题 · 阅读与选择 {plan.length-listening} 题 · 反复出错 {repeated} 题</p>
          <p className="sv-muted">按累计错误次数和错误率优先选题，时间为估算值。整套听力可用区间精听定位。</p>
          <button type="button" className="sv-primary" onClick={() => {
            const next = startPrep(bank,plan,Date.now())
            if (new Blob([JSON.stringify(next)]).size > 11*1024*1024) {
              warn('空间不足，请减少分钟数或清理旧草稿。')
              return
            }
            setBank(prev => prev === bank ? next : prev)
            document.querySelector('.sv-body')?.scrollTo?.({top:0})
          }}>开始专项训练</button>
        </>
      ) : <p>当前没有符合条件的可判分错题。请调整筛选或时间，听力每题预留 3 分钟，其他每题 2 分钟，最多 90 分钟。</p>}
      {error && <p role="alert">{error}</p>}
    </details>
  )
}
