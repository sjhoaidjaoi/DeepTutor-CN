import { useEffect, useRef, useState } from 'react'
import { ArrowRight, BookOpen, Check, Download, X } from 'lucide-react'
import { stamp, type Report } from './materialTest'
import './recall.css'

type Row = NonNullable<Report['feedback']>[number]
const labels = ['确定却错', '犹豫答对', '犹豫答错', '确定答对']
const tips = [
  '先说出自己的理由，再核对原文，看混淆了哪个条件。',
  '合上选项，试试能否独立说出答案。',
  '回到教材，先找定义中的关键词。',
  '隔一天再试，看看还能不能独立答对。',
]
function group(item: Row) {
  return item.correct ? (item.confidence === 2 ? 3 : 1) : item.confidence === 2 ? 0 : 2
}

// Allow only fixed copy, timestamps and numeric locations into a portable checklist.
export function checklist(plan: NonNullable<Report['plan']>) {
  const lines = ['合卷  /  我的复习清单', '按本次计划估算，完成后请回到智能自测刷新。']
  for (const [name, tasks] of [
    ['现在做', plan.scheduled],
    ['稍后安排', plan.deferred],
    ['等待复测', plan.waiting],
  ] as const) {
    if (!tasks.length) continue
    lines.push('', name)
    for (const t of tasks)
      lines.push(
        '□ 第 ' +
          Number(t.page) +
          (t.unit === '页' ? ' 页' : ' 段') +
          ' · ' +
          (t.due ? '隔日复测' : t.wrong ? '概念订正' : '独立回忆') +
          ' · 约 ' +
          Number(t.minutes) +
          ' 分钟' +
          (name === '等待复测' ? ' · 预计 ' + stamp(t.next_at) + ' 开放' : '')
      )
  }
  lines.push('', '我原来记成了 _____________________', '下次先检查 _______________________')
  return lines.join('\r\n')
}

export function TakeAway({ plan }: { plan: NonNullable<Report['plan']> }) {
  const [failed, setFailed] = useState(false)
  function download() {
    try {
      const url = URL.createObjectURL(
        new Blob(['\ufeff', checklist(plan)], { type: 'text/plain;charset=utf-8' })
      )
      const a = document.createElement('a')
      a.href = url
      a.download = '合卷-复习清单.txt'
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 10000)
    } catch {
      setFailed(true)
    }
  }
  return (
    <div className="qr-save">
      <button onClick={download}>
        <Download />
        下载复习清单
      </button>
      <p className="qt-muted">仅含页段、任务和预计时间，省略书名与答案。</p>
      {failed && <p role="alert">当前浏览器无法生成文件，请换用电脑浏览器。</p>}
    </div>
  )
}

function Cards({ rows, close }: { rows: Row[]; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [index, setIndex] = useState(0)
  const [reveal, flip] = useState(false)
  const focus = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  const item = rows[index]
  return (
    <dialog ref={ref} className="qr-dialog" aria-label="合卷回想" onCancel={close}>
      <div className="qt-row qt-spread">
        <b>
          合卷回想　{index + 1} / {rows.length}
        </b>
        <button aria-label="关闭回想" onClick={close}>
          <X />
        </button>
      </div>
      <div className="qr-front" aria-live="polite">
        <small>
          第 {item.page} {item.unit}　 /　 {reveal ? '教材原句' : '先在心里补全原句'}
        </small>
        <h2>{reveal ? item.quote : item.quote.split(item.answer).join(' ____ ')}</h2>
        {reveal && <p>{tips[group(item)]}</p>}
      </div>
      <p className="qt-muted">这是交卷后的回想练习，不改变成绩或复测时间。</p>
      <div className="qt-row qt-spread">
        <button ref={focus} onClick={() => flip(!reveal)}>
          {reveal ? '再想一次' : '核对原文'}
        </button>
        <button
          className="qt-primary"
          disabled={!reveal}
          onClick={() => {
            if (index + 1 === rows.length) close()
            else {
              setIndex(index + 1)
              flip(false)
              focus.current?.focus()
            }
          }}
        >
          {index + 1 === rows.length ? (
            <>
              回到复习单
              <Check />
            </>
          ) : (
            <>
              下一张
              <ArrowRight />
            </>
          )}
        </button>
      </div>
    </dialog>
  )
}

export function Analysis({
  rows,
  filter,
  select,
}: {
  rows: Row[]
  filter: number
  select: (n: number) => void
}) {
  const [open, setOpen] = useState(false)
  const groups = labels.map((_, i) => rows.filter(row => group(row) === i))
  const list = filter === -1 ? groups.flat() : groups[filter]
  const cards = list.filter(row => row.answer && row.quote.includes(row.answer))
  const first = groups.findIndex(g => g.length)
  return (
    <div className="qr-analysis">
      <div className="qt-row qt-spread">
        <strong>把握度与结果</strong>
        <button className="qt-link" disabled={filter === -1} onClick={() => select(-1)}>
          全部 {rows.length} 题
        </button>
      </div>
      <div className="qr-cells">
        {groups.map((g, i) => (
          <button
            key={i}
            disabled={!g.length}
            aria-pressed={filter === i}
            onClick={() => select(filter === i ? -1 : i)}
          >
            <span>{labels[i]}</span>
            <b>{g.length}</b>
          </button>
        ))}
      </div>
      <p className="qt-muted">“犹豫”包括没把握和有点把握。点数量可筛选下方原文。</p>
      <div className="qr-prompt">
        <span>{tips[filter === -1 ? first : filter]}</span>
        {!!cards.length && (
          <button onClick={() => setOpen(true)}>
            <BookOpen />
            合卷回想
          </button>
        )}
      </div>
      {open && <Cards rows={cards} close={() => setOpen(false)} />}
    </div>
  )
}
export function matches(row: Row, filter: number) {
  return filter === -1 || group(row) === filter
}
