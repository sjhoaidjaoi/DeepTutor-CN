'use client'

import { useState, type Dispatch, type SetStateAction } from 'react'
import { Assistant } from '../shared'
import type { Bank, Revision } from './domain'
import { inspectEnglish, revisionPrompt, saveRevision } from './revision'

type Save = Dispatch<SetStateAction<Bank>>

function Checks({ row, compare }: { row: Revision; compare?: boolean }) {
  const result = inspectEnglish(row, row.draft)
  const original = compare ? inspectEnglish(row, row.original) : undefined
  const issues = result.lines.filter(line => line.notes.length)
  return (
    <div className="cet-checks">
      <p>
        <strong>本机检查</strong> · {result.words} 词 · {result.lines.length} 句 ·
        {original ? ' 原稿 ' + original.count + ' 处 → 当前 ' : ' '}
        {result.count} 处提示
      </p>
      {result.tips.map(tip => <p key={tip}>{tip}</p>)}
      {issues.map(line => (
        <div key={line.index}>
          <b>第 {line.index} 句</b>　{line.sentence}
          <p>{line.notes.join('，')}。</p>
        </div>
      ))}
      <small>仅核对可识别的语言形式。请结合原题检查内容和表达，提示数不计入成绩。</small>
    </div>
  )
}

function Editor({ row, setBank, inBook }: { row: Revision; setBank: Save; inBook?: boolean }) {
  const [confirm, ask] = useState(false)
  const [assistant, preview] = useState(false)
  function update(value: Partial<Revision>) {
    preview(false)
    ask(false)
    setBank(prev => prev.revisions?.some(r => r.id === row.id)
      ? saveRevision(prev, { ...row, ...value }) : prev)
  }
  return (
    <div className="cet-revision">
      {inBook && (
        <details>
          <summary>查看原题与初稿</summary>
          <p>{row.stem}</p>
          <blockquote>{row.original}</blockquote>
        </details>
      )}
      <label>
        <strong>订正稿</strong>
        <textarea
          aria-label="订正稿"
          rows={6}
          maxLength={5000}
          readOnly={row.done}
          value={row.draft}
          onChange={e => update({ draft: e.target.value })}
        />
      </label>
      <Checks row={row} compare />
      <div className="sv-row">
        <button className="sv-primary" disabled={!row.draft.trim()} onClick={() => update({ done: !row.done })}>
          {row.done ? '继续修改' : '完成订正'}
        </button>
        <button disabled={!row.draft.trim()} aria-expanded={assistant} onClick={() => preview(!assistant)}>
          {assistant ? '收起批改' : 'AI 批改预览'}
        </button>
        {inBook && (confirm ? (
          <>
            <span>将删除这次初稿和订正稿，保留成绩。</span>
            <button onClick={() => setBank(prev => ({
              ...prev, revisions: prev.revisions?.filter(r => r.id !== row.id),
            }))}>确认删除</button>
            <button onClick={() => ask(false)}>取消</button>
          </>
        ) : <button onClick={() => ask(true)}>删除本次订正</button>)}
      </div>
      {assistant && <Assistant task="exams" context={revisionPrompt(row)} customPreview />}
    </div>
  )
}

export function RevisionStart({ row, saved, setBank, full }: {
  row: Revision; saved?: Revision; setBank: Save; full: boolean
}) {
  if (saved) return <Editor row={saved} setBank={setBank} />
  return (
    <div className="cet-revision">
      <Checks row={row} />
      <div className="sv-row">
        <button className="sv-primary" disabled={full} onClick={() => setBank(prev => saveRevision(prev, row))}>
          开始订正
        </button>
        <small>{full ? '订正本已满，请先清理旧记录。' : '将题目与初稿存入本工作区，二稿随改随存，保留原成绩。'}</small>
      </div>
    </div>
  )
}

export function RevisionBook({ bank, setBank, expanded = false }: {
  bank: Bank; setBank: Save; expanded?: boolean
}) {
  const [open, toggle] = useState(expanded)
  const rows = bank.revisions ?? []
  const first = rows.find(r => !r.done) ?? rows[0]
  const [id, choose] = useState(first?.id)
  const row = rows.find(r => r.id === id) ?? first
  if (!row) return null
  return (
    <section className="sv-card cet-book" aria-label="我的订正本">
      <button aria-expanded={open} onClick={() => toggle(!open)}>
        写作与翻译订正 · {rows.filter(r => !r.done).length} 待完成 / {rows.length} 篇
      </button>
      {open && (
        <>
          <select aria-label="选择订正记录" value={row.id} onChange={e => choose(e.target.value)}>
            {rows.map(r => (
              <option key={r.id} value={r.id}>
                {r.done ? '已完成' : '待订正'} · {r.title} · {new Date(r.at).toLocaleString('zh-CN')}
              </option>
            ))}
          </select>
          <Editor row={row} setBank={setBank} key={row.id} inBook />
        </>
      )}
    </section>
  )
}
