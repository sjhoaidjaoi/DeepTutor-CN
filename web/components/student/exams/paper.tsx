'use client'

import { useState } from 'react'
import { Download, Printer } from 'lucide-react'
import { download, word } from '../shared'
import { letter, objective, type Question } from './domain'

export type Layout = {
  size: 'A4' | 'A3'
  questions: boolean
  space: boolean
  key: 'none' | 'inline' | 'end'
  card: boolean
  detail: boolean
  sets: number
}
export const blank: Layout = {
  size: 'A4',
  questions: true,
  space: true,
  key: 'none',
  card: false,
  detail: false,
  sets: 1,
}

export type Line = { text: string; role: 'heading' | 'body' | 'space' | 'page' | 'source' }
export function compose(title: string, questions: Question[], p: Layout): Line[] {
  const out: Line[] = []
  const add = (text: string, role: Line['role'] = 'body') => out.push({ role, text })
  const page = (name: string) => {
    if (out.length) add('', 'page')
    add(name, 'heading')
  }
  const key = (q: Question, i: number) => {
    add(i + 1 + '. 参考答案  ' + q.answer)
    if (p.detail) {
      if (q.transcript) add('听力原文  ' + q.transcript)
      add('解析  ' + q.explanation)
    }
  }
  for (let n = 0; n < p.sets; n++) {
    const name = title + (p.sets > 1 ? ' · 第 ' + (n + 1) + ' 套' : '')
    const list = questions.filter((_, i) => i % p.sets === n)
    if (!list.length) continue
    if (p.questions) {
      page(name)
      add('姓名 ____________    学号 ____________    日期 ____________')
      add('共 ' + list.length + ' 题。请独立完成，听力题请在学习平台播放。', 'source')
      list.forEach((q, i) => {
        if (q.section && q.section !== list[i - 1]?.section) add(q.section, 'heading')
        if (q.passage && q.passage !== list[i - 1]?.passage) add(q.passage)
        add(i + 1 + '. [' + q.kind + '] ' + q.stem)
        q.options.forEach((o, k) => add('    ' + letter(k) + '. ' + o))
        if (p.space)
          for (let j = 0; j < (objective(q) ? 1 : q.kind === '写作' ? 8 : 4); j++) add('', 'space')
        if (p.key === 'inline') key(q, i)
        add('来源  ' + q.source + (q.year ? ' · ' + q.year + ' 年' : ''), 'source')
      })
    }
    if (p.card) {
      page(name + ' · 答题卡')
      add('姓名 ____________    学号 ____________')
      list.forEach((q, i) => {
        add(
          i +
            1 +
            '.  ' +
            (objective(q) ? q.options.map((_, j) => '[ ' + letter(j) + ' ]').join('    ') : q.kind)
        )
        if (!objective(q)) for (let j = 0; j < (q.kind === '写作' ? 8 : 4); j++) add('', 'space')
      })
    }
    if (p.key === 'end' || (!p.questions && p.key === 'inline')) {
      page(name + ' · 参考答案' + (p.detail ? '与解析' : ''))
      list.forEach(key)
    }
  }
  return out
}
export function markdown(lines: Line[]) {
  return lines
    .map(({ role, text }) =>
      role === 'heading'
        ? '# ' + text
        : role === 'space'
          ? '________________________________________'
          : role === 'page'
            ? '\n'
            : text
    )
    .join('\n\n')
}

// Render locally to preserve Chinese glyphs on systems without an embedded CJK font.
export async function pdf(lines: Line[], size: Layout['size']) {
  const { jsPDF } = await import('jspdf')
  const doc = new jsPDF({ format: size, unit: 'mm', orientation: 'portrait', compress: true })
  const w = doc.internal.pageSize.getWidth(),
    h = doc.internal.pageSize.getHeight()
  const canvas = document.createElement('canvas')
  const scale = 5
  canvas.width = Math.ceil(w * scale)
  canvas.height = Math.ceil(h * scale)
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('当前浏览器无法绘制试卷，请使用打印功能')
  const left = 90,
    edge = canvas.width - left,
    base = canvas.height - left
  const reset = () => {
    ctx.fillStyle = 'white'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.fillStyle = '#1b2230'
  }
  let y = left
  reset()
  let pages = 0
  const finish = () => {
    if (++pages > 60) throw new Error('试卷超过 60 页，请减少题数或单独下载答案')
    if (pages > 1) doc.addPage()
    ctx.font = '16px sans-serif'
    ctx.fillText(String(pages), canvas.width / 2, canvas.height - 45)
    doc.addImage(canvas.toDataURL('image/jpeg', 0.91), 'JPEG', 0, 0, w, h)
    y = left
    reset()
  }
  function space(height: number) {
    if (y + height > base) finish()
    y += height
  }
  for (const { text, role } of lines) {
    if (role === 'page') {
      finish()
      continue
    }
    if (role === 'space') {
      space(42)
      ctx.fillStyle = '#c7ced6'
      ctx.fillRect(left, y, edge - left, 1)
      continue
    }
    const heading = role === 'heading',
      hint = role === 'source'
    const step = heading ? 50 : hint ? 24 : 32
    const font = (heading ? 'bold 30' : hint ? '15' : '21') + 'px "Microsoft YaHei", sans-serif'
    const put = (s: string) => {
      space(step)
      ctx.font = font
      ctx.fillStyle = hint ? '#64748b' : '#172033'
      ctx.fillText(s, left, y)
    }
    ctx.font = font
    for (const line of text.split('\n')) {
      let piece = ''
      for (const token of line.match(/[A-Za-z0-9'-]+|./gu) || []) {
        if (piece && ctx.measureText(piece + token).width > edge - left) {
          put(piece)
          piece = ''
        }
        if (ctx.measureText(token).width > edge - left) {
          for (const c of token) {
            if (ctx.measureText(piece + c).width > edge - left) {
              put(piece)
              piece = ''
            }
            piece += c
          }
        } else piece += token
      }
      put(piece)
    }
    y += hint ? 12 : 6
  }
  finish()
  return doc.output('blob')
}

function printPaper(lines: Line[], size: Layout['size']) {
  const tab = window.open('', '_blank')
  if (!tab) throw new Error('请允许浏览器打开打印预览窗口')
  tab.opener = null
  const doc = tab.document
  doc.title = '学习试卷'
  doc.documentElement.lang = 'zh-CN'
  const style = doc.createElement('style')
  style.textContent =
    '@page { size: ' +
    size +
    ' portrait; margin: 18mm } body {font:12pt/1.6 sans-serif; color:#172033; max-width: ' +
    (size === 'A4' ? 174 : 261) +
    'mm;margin:auto} p,h1{white-space:pre-wrap; overflow-wrap:anywhere; margin:4pt 0} h1{font-size:17pt;break-after:avoid} .source{font-size:10pt;color:#475569;margin-bottom:11pt}.page{break-before:page}.space{height:8mm;border-bottom:1px solid #aaa}@media print{button{display:none}}'
  doc.head.append(style)
  const trigger = doc.createElement('button')
  trigger.textContent = '打印或另存为 PDF'
  trigger.addEventListener('click', () => tab.print())
  doc.body.append(trigger)
  for (const { role, text } of lines) {
    const el = doc.createElement(role === 'heading' ? 'h1' : 'p')
    el.className = role
    el.textContent = text
    doc.body.append(el)
  }
  tab.focus()
}

export function Paper({ questions, title }: { questions: Question[]; title: string }) {
  const [layout, set] = useState(blank)
  const [busy, working] = useState(false)
  const [error, report] = useState('')
  const settings = { ...layout, sets: Math.max(1, Math.min(questions.length, layout.sets)) }
  const lines = compose(title, questions, settings)
  const run = async (kind: 'PDF' | 'Word' | 'print') => {
    working(true)
    report('')
    try {
      const safe = title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 80)
      if (kind === 'PDF') download(safe + '.pdf', await pdf(lines, settings.size))
      else if (kind === 'Word') await word(safe, markdown(lines), settings.size)
      else printPaper(lines, settings.size)
    } catch (e) {
      report(e instanceof Error ? e.message : '生成试卷失败')
    } finally {
      working(false)
    }
  }
  return (
    <section className="sv-card ex-paper">
      <div className="sv-row">
        <strong>试卷排版</strong>
        <button onClick={() => set(blank)}>空白卷</button>
        <button onClick={() => set({ ...blank, space: false, key: 'end', detail: true })}>
          教师解析版
        </button>
      </div>
      <div className="sv-row">
        <label>
          纸张{' '}
          <select
            value={layout.size}
            onChange={e => set({ ...layout, size: e.target.value as Layout['size'] })}
          >
            <option>A4</option>
            <option>A3</option>
          </select>
        </label>
        <label>
          答案{' '}
          <select
            value={layout.key}
            onChange={e => set({ ...layout, key: e.target.value as Layout['key'] })}
          >
            <option value="none">不显示</option>
            <option value="inline">随题显示</option>
            <option value="end">附在卷末</option>
          </select>
        </label>
        <label>
          分卷{' '}
          <select
            value={settings.sets}
            onChange={e => set({ ...layout, sets: Number(e.target.value) })}
          >
            {Array.from({ length: Math.min(10, questions.length) }, (_, i) => (
              <option key={i} value={i + 1}>
                {i + 1} 套
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="sv-row">
        {(
          [
            ['questions', '包含题目'],
            ['space', '答题空间'],
            ['card', '独立答题卡'],
            ['detail', '详细解析'],
          ] as const
        ).map(([key, label]) => (
          <label key={key}>
            <input
              type="checkbox"
              disabled={
                (key === 'detail' && layout.key === 'none') ||
                (key === 'space' && !layout.questions)
              }
              checked={layout[key]}
              onChange={e => set({ ...layout, [key]: e.target.checked })}
            />{' '}
            {label}
          </label>
        ))}
      </div>
      <div className="sv-muted">
        共 {questions.length} 题，按顺序轮流分入 {settings.sets} 套，合并下载。PDF
        与打印支持独立分页，Word 可自行调整分页。
      </div>
      <div className="sv-row">
        <button disabled={!lines.length || busy} onClick={() => run('print')}>
          <Printer size={15} /> 打印预览
        </button>
        <button disabled={!lines.length || busy} onClick={() => run('PDF')} className="sv-primary">
          <Download size={15} /> 下载 PDF
        </button>
        <button disabled={!lines.length || busy} onClick={() => run('Word')}>
          下载 Word
        </button>
      </div>
      {!lines.length && <p role="status">请选择题目、答题卡或参考答案。</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
