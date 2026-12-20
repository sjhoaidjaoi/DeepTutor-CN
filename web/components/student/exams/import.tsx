'use client'

import { useRef, useState } from 'react'
import { FileUp } from 'lucide-react'
import { download, extract } from '../shared'
import {
  fingerprint,
  kinds,
  levels,
  objective,
  parseImport,
  template,
  validate,
  type Question,
} from './domain'

export function PrivateImport({
  all,
  subject,
  approve,
}: {
  all: Question[]
  subject: string
  approve: (rows: Question[]) => void
}) {
  const [text, setText] = useState('')
  const [source, setSource] = useState('私人试卷')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [rows, setRows] = useState<Question[]>([])
  const input = useRef<HTMLInputElement>(null)
  const seen = new Set(all.map(fingerprint))
  const valid = rows.map(q => {
    const key = fingerprint(q)
    const error = validate(q) || (seen.has(key) ? '题干及听力原文重复' : '')
    if (!error) seen.add(key)
    return error
  })
  async function upload(file?: File) {
    if (!file) return
    setError('')
    setBusy(true)
    try {
      if (file.size > 12 * 1024 * 1024) throw new Error('文件过大，请分段导入')
      const content = /\.(txt|md|json)$/i.test(file.name) ? await file.text() : await extract(file)
      if (content.length > 160000) throw new Error('文字超过 160000 字，请分段导入')
      if (!content.trim()) throw new Error('未提取到文字，请复制可识别的文本')
      setText(content)
      setSource(file.name.slice(0, 120))
      setRows([])
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取试卷失败')
    } finally {
      setBusy(false)
    }
  }
  function preview() {
    try {
      setRows(parseImport(text, subject || '自定义题库', source))
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : '解析失败')
    }
  }
  function change(i: number, patch: Partial<Question>) {
    setRows(prev => prev.map((q, j) => (j === i ? { ...q, ...patch } : q)))
  }
  return (
    <section className="sv-card ex-import">
      <h3>导入私人试卷</h3>
      <div className="sv-muted">
        仅加入个人题库。请上传有权使用的资料。每题按模板填写，题间单独一行写 --- 。也可粘贴 JSON
        对象或数组。PDF 和图片提取后请核对文字与公式。
      </div>
      {!rows.length ? (
        <>
          <div className="sv-row">
            <input
              hidden
              ref={input}
              aria-label="选择试卷文件"
              type="file"
              accept=".md,.txt,.json,.pdf,.png,.jpg,.jpeg"
              onChange={e => {
                void upload(e.target.files?.[0])
                e.target.value = ''
              }}
            />
            <button disabled={busy} onClick={() => input.current?.click()}>
              <FileUp size={15} /> {busy ? '正在读取…' : '选择文件'}
            </button>
            <button
              disabled={busy}
              onClick={() => {
                setText(text + (text.trim() ? '\n---\n' : '') + template)
                setError('')
              }}
            >
              插入示例题
            </button>
            <button
              onClick={() =>
                download('导入模板.txt', new Blob([template], { type: 'text/plain;charset=utf-8' }))
              }
            >
              下载模板
            </button>
          </div>
          <textarea
            aria-label="试卷正文"
            rows={9}
            disabled={busy}
            value={text}
            onChange={e => setText(e.target.value)}
            placeholder={template}
          />
          <div className="sv-row">
            <label>
              默认来源{' '}
              <input value={source} maxLength={120} onChange={e => setSource(e.target.value)} />
            </label>
            <button className="sv-primary" disabled={busy || !text.trim()} onClick={preview}>
              解析并预览
            </button>
          </div>
          <details>
            <summary>题型与字段说明</summary>
            <p>
              题型可填单选、听力、翻译、写作或简答。选项一行一个，主观题无选项，听力题需单列听力原文。难度可填基础、进阶、挑战。历年试卷可填写年份。未标科目时采用当前科目。
            </p>
            <pre>
              {JSON.stringify(
                {
                  subject: '英语四级',
                  chapter: '词汇',
                  kind: '单选',
                  difficulty: '基础',
                  stem: 'The train arrived ___ time despite the rain.',
                  options: ['in front of', 'on', 'by the', 'over'],
                  answer: 'B',
                  explanation: 'on time 表示准时。',
                  source: '个人词汇练习',
                },
                null,
                2
              )}
            </pre>
          </details>
        </>
      ) : (
        <>
          <div className="sv-row">
            <strong>请逐题核对答案和来源</strong>
            <span>
              {rows.length} 题，{valid.filter(Boolean).length} 题需处理
            </span>
            <button onClick={() => setRows([])}>返回原文</button>
          </div>
          <div className="ex-drafts">
            {rows.map((q, i) => (
              <details key={q.id} open={rows.length === 1 || Boolean(valid[i])}>
                <summary>
                  {i + 1}. {q.stem.slice(0, 70)} · {q.answer.slice(0, 30)}{' '}
                  {valid[i] && <span className="ex-warning">{valid[i]}</span>}
                </summary>
                <div className="sv-row">
                  {(
                    [
                      ['subject', '科目'],
                      ['chapter', '章节'],
                      ['source', '来源'],
                    ] as const
                  ).map(([key, label]) => (
                    <label key={key}>
                      {label}
                      <input value={q[key]} onChange={e => change(i, { [key]: e.target.value })} />
                    </label>
                  ))}
                  <label>
                    年份（可选）
                    <input
                      type="number"
                      min="1900"
                      max={new Date().getFullYear()}
                      value={q.year ?? ''}
                      onChange={e =>
                        change(i, { year: e.target.value ? Number(e.target.value) : undefined })
                      }
                    />
                  </label>
                  <label>
                    题型{' '}
                    <select
                      value={q.kind}
                      onChange={e => {
                        const kind = e.target.value as Question['kind']
                        change(i, {
                          kind,
                          options: kind === '单选' || kind === '听力' ? q.options : [],
                          transcript: kind === '听力' ? q.transcript : undefined,
                        })
                      }}
                    >
                      {!kinds.includes(q.kind) && <option>{q.kind}</option>}
                      {kinds.map(k => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    难度{' '}
                    <select
                      value={q.difficulty}
                      onChange={e =>
                        change(i, { difficulty: e.target.value as Question['difficulty'] })
                      }
                    >
                      {!levels.includes(q.difficulty) && <option>{q.difficulty}</option>}
                      {levels.map(k => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                </div>
                <label>
                  题干
                  <textarea value={q.stem} onChange={e => change(i, { stem: e.target.value })} />
                </label>
                {q.kind === '听力' && (
                  <label>
                    听力原文
                    <textarea
                      value={q.transcript || ''}
                      onChange={e => change(i, { transcript: e.target.value })}
                    />
                  </label>
                )}
                {objective(q) && (
                  <label>
                    选项（每行一项，无序号）
                    <textarea
                      rows={4}
                      value={q.options.join('\n')}
                      onChange={e => change(i, { options: e.target.value.split('\n') })}
                    />
                  </label>
                )}
                <label>
                  答案
                  <textarea
                    value={q.answer}
                    onChange={e => change(i, { answer: e.target.value })}
                  />
                </label>
                <label>
                  解析
                  <textarea
                    value={q.explanation}
                    onChange={e => change(i, { explanation: e.target.value })}
                  />
                </label>
                <button onClick={() => setRows(prev => prev.filter((_, j) => j !== i))}>
                  移除此题
                </button>
              </details>
            ))}
          </div>
          <button
            className="sv-primary"
            disabled={valid.some(Boolean)}
            onClick={() => approve(rows)}
          >
            核对无误，加入个人题库
          </button>
        </>
      )}
      {error && <div role="alert">{error}</div>}
    </section>
  )
}
