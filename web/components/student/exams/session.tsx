'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useEffect, useState, type Dispatch, type SetStateAction } from 'react'
import { CheckCircle2, Clock3, FileImage, Flag, Star, XCircle } from 'lucide-react'
import { Assistant, extract } from '../shared'
import { answerAt, finish, letter, mark, newRun, objective, type Bank, type Run } from './domain'

export function clock(seconds: number) {
  return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0')
}

import { Listening } from './Listening'
import { ExamCardButton } from './CardButton'

export function PhotoAnswer({ onUse }: { onUse: (text: string) => void }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [result, setResult] = useState('')
  async function read(file: File) {
    setBusy(true)
    setMessage('')
    setResult('')
    try {
      if (file.size > 10 * 1024 * 1024) throw new Error('请上传 10 MB 以内的图片')
      const text = await extract(file)
      if (!text.trim()) throw new Error('未识别到文字，请手动输入')
      setResult(text.slice(0, 5000))
      if (text.length > 5000) setMessage('仅显示前 5000 字。')
    } catch (e) {
      setMessage(e instanceof Error ? e.message : '识别失败')
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="ex-photo">
      <summary>
        <FileImage size={15} /> 上传纸质作答
      </summary>
      <input
        aria-label="选择答卷照片"
        type="file"
        accept="image/png,image/jpeg"
        disabled={busy}
        onChange={e => {
          const file = e.target.files?.[0]
          if (file) void read(file)
          e.target.value = ''
        }}
      />
      <span className="sv-muted">
        请先核对提取结果。手写识别可能出现误差，交卷后可选择 AI 辅助批改。
      </span>
      {busy && <p role="status">正在识别…</p>}
      {message && <p role="status">{message}</p>}
      {result && (
        <>
          <textarea
            aria-label="照片识别结果"
            value={result}
            rows={4}
            onChange={e => setResult(e.target.value)}
          />
          <button
            onClick={() => {
              onUse(result)
              setResult('')
            }}
          >
            用识别结果替换本题答案
          </button>
        </>
      )}
    </details>
  )
}

type Props = {
  run: Run
  setBank: Dispatch<SetStateAction<Bank>>
  favorites: string[]
  star: (id: string) => void
}
export function Session({ run: r, setBank, favorites, star }: Props) {
  const [now, tick] = useState(() => Date.now())
  const [confirming, confirm] = useState<'send' | 'quit' | null>(null)
  const flags = r.flags ?? []
  const i = r.index,
    q = r.questions[i]
  const done = r.finished !== undefined
  const expired = Boolean(r.deadline && now >= r.deadline)
  const remaining = Math.max(0, Math.ceil((r.deadline - now) / 1000))
  useEffect(() => {
    if (done || !r.deadline) return
    const update = () => {
      const at = Date.now()
      tick(at)
      if (at >= r.deadline) setBank(prev => finish(prev, at))
    }
    update()
    const timer = setInterval(update, 500)
    document.addEventListener('visibilitychange', update)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', update)
    }
  }, [done, r.deadline, setBank])
  const filled = r.answers.filter(a => a.trim()).length
  const wrong = r.questions.filter((item, j) =>
    objective(item) ? item.answer !== r.answers[j] : r.self?.[j] === false
  )
  const count = r.questions.filter(objective).length
  const ungraded = r.questions.filter(
    (item, j) => !objective(item) && r.self?.[j] === undefined
  ).length
  const correct = count - wrong.filter(objective).length
  const answer = r.answers[i]
  function move(index: number) {
    confirm(null)
    setBank(prev => (prev.run ? { ...prev, run: { ...prev.run, index } } : prev))
  }
  function change(text: string, at: number) {
    setBank(prev => answerAt(prev, text, at))
  }
  function leave() {
    setBank(prev => ({ ...prev, run: null }))
  }
  const passed = objective(q) ? answer === q.answer : r.self?.[i]
  const response =
    '题目\n' +
    q.stem +
    '\n' +
    q.options.map((o, k) => letter(k) + '. ' + o).join('\n') +
    '\n我的作答\n' +
    (answer || '未作答') +
    '\n参考答案\n' +
    q.answer +
    '\n参考说明\n' +
    q.explanation
  return (
    <div className="ex-wrap">
      <div className="sv-row ex-between">
        <div>
          <h2>{r.title}</h2>
          <span className="sv-muted">
            {done ? '已交卷' : '已答 ' + filled + ' / ' + r.questions.length} ·{' '}
            {done
              ? '用时 ' + clock(Math.max(0, Math.floor(((r.finished ?? now) - r.start) / 1000)))
              : '作答进度自动保存'}
          </span>
        </div>
        <div className="sv-row">
          {!!r.deadline && !done && (
            <strong className={remaining < 60 ? 'ex-warning' : ''}>
              <Clock3 size={16} /> 剩余 {clock(remaining)}
            </strong>
          )}
          {done ? (
            <button onClick={leave}>返回题库</button>
          ) : (
            <>
              <button disabled={expired} onClick={() => confirm('quit')}>
                放弃本次
              </button>
              <button className="sv-primary" onClick={() => confirm('send')}>
                提交试卷
              </button>
            </>
          )}
        </div>
      </div>
      {confirming && !done && (
        <div role="group" aria-label="交卷确认" className="sv-card sv-row">
          <span>
            {confirming === 'send'
              ? '未答 ' +
                (r.questions.length - filled) +
                ' 题，未答客观题会计入错题。交卷后不可更改。'
              : '放弃后不会计分，本次答案将清空。'}
          </span>
          <button onClick={() => confirm(null)}>继续作答</button>
          {confirming === 'send' ? (
            <button
              className="sv-primary"
              onClick={() => {
                const at = Date.now()
                setBank(prev => finish(prev, at))
                confirm(null)
              }}
            >
              确认交卷
            </button>
          ) : (
            <button
              onClick={() => {
                const at = Date.now()
                if (r.deadline && at >= r.deadline) setBank(prev => finish(prev, at))
                else leave()
              }}
            >
              确认放弃
            </button>
          )}
        </div>
      )}
      {done && (
        <div className="sv-card ex-summary">
          <div>
            <span>
              {r.deadline && r.finished === r.deadline ? '时间到，已自动交卷' : '本次结果'}
            </span>
            <h3>{count ? '客观题答对 ' + correct + ' / ' + count : '主观题对照练习'}</h3>
            <p className="sv-muted">
              {ungraded ? '另有 ' + ungraded + ' 题待自评。' : ''}主观题自评与 AI
              建议不计入客观题分数或 C1 独立复测。
            </p>
          </div>
          {wrong.length > 0 && (
            <button
              onClick={() => {
                const retry = newRun(wrong, '错题重练', Date.now())
                setBank(prev => ({ ...prev, run: retry }))
                confirm(null)
              }}
            >
              重练本次错题（{wrong.length}）
            </button>
          )}
        </div>
      )}
      <div className="ex-layout">
        <div className="sv-card ex-question">
          <div className="sv-row ex-between">
            <span className="sv-muted">
              第 {i + 1} 题 · {q.subject} · {q.chapter} · {q.difficulty} · {q.kind}
            </span>
            <div className="sv-row">
              {!done && (
                <button
                  aria-pressed={flags.includes(i)}
                  onClick={() =>
                    setBank(prev =>
                      prev.run
                        ? {
                            ...prev,
                            run: {
                              ...prev.run,
                              flags: flags.includes(i) ? flags.filter(j => j !== i) : [...flags, i],
                            },
                          }
                        : prev
                    )
                  }
                >
                  <Flag size={14} /> {flags.includes(i) ? '取消标记' : '标记'}
                </button>
              )}
              <button aria-pressed={favorites.includes(q.id)} onClick={() => star(q.id)}>
                <Star size={14} fill={favorites.includes(q.id) ? 'currentColor' : 'none'} />
                {favorites.includes(q.id) ? '已收藏' : '收藏'}
              </button>
            </div>
          </div>
          {q.passage && <p className="ex-stem">{q.passage}</p>}
          {q.kind === '听力' && <Listening key={q.id} q={q} />}
          <p className="ex-stem">{q.stem}</p>
          {objective(q) ? (
            <div role="group" aria-label="作答选项" className="ex-answers">
              {q.options.map((opt, k) => (
                <button
                  key={k}
                  aria-pressed={answer === letter(k)}
                  disabled={done || expired}
                  data-result={
                    !done
                      ? ''
                      : q.answer === letter(k)
                        ? 'right'
                        : answer === letter(k)
                          ? 'wrong'
                          : ''
                  }
                  onClick={() => change(letter(k), Date.now())}
                >
                  <b>{letter(k)}</b> <span>{opt}</span>
                  {done && letter(k) === q.answer && <CheckCircle2 size={17} />}
                </button>
              ))}
            </div>
          ) : (
            <>
              <textarea
                rows={7}
                maxLength={5000}
                disabled={done || expired}
                aria-label="我的作答"
                placeholder="在这里输入作答内容…"
                value={answer}
                onChange={e => change(e.target.value, Date.now())}
              />
              <small className="sv-muted">
                {answer.length} / 5000 字符 · {answer.trim().split(/\s+/).filter(Boolean).length}{' '}
                词（按空格分隔）
              </small>
              {!done && <PhotoAnswer key={q.id} onUse={text => change(text, Date.now())} />}
            </>
          )}
          {done && (
            <section className="ex-analysis">
              <strong>
                {passed === undefined ? (
                  '待自评'
                ) : passed ? (
                  <>
                    <CheckCircle2 size={17} /> 正确
                  </>
                ) : (
                  <>
                    <XCircle size={17} /> 需订正
                  </>
                )}
              </strong>
              {objective(q) && <p>我的作答　{answer || '未作答'}</p>}
              {q.transcript && <p>听力原文　{q.transcript}</p>}
              <p>
                <b>参考答案　</b>
                {q.answer}
              </p>
              <p>
                <b>解析　</b>
                {q.explanation}
              </p>
              {!objective(q) && passed === undefined && (
                <div className="sv-row">
                  <button
                    disabled={!answer.trim()}
                    onClick={() => setBank(prev => mark(prev, true))}
                  >
                    自评正确
                  </button>
                  <button onClick={() => setBank(prev => mark(prev, false))}>加入错题</button>
                </div>
              )}
              <div className="sv-row">
                <ExamCardButton question={q} />
              </div>
              <Assistant key={q.id} task="exams" context={response} />
            </section>
          )}
          <span className="sv-muted">
            来源　{q.source}
            {q.year ? ' · ' + q.year + ' 年' : ''}{' '}
            {q.url?.startsWith('https://') && (
              <a href={q.url} target="_blank" rel="noreferrer">
                原始页面
              </a>
            )}
          </span>
          <div className="sv-row ex-between">
            <button disabled={i === 0} onClick={() => move(i - 1)}>
              上一题
            </button>
            <span>
              {i + 1} / {r.questions.length}
            </span>
            <button
              className="sv-primary"
              disabled={i >= r.questions.length - 1}
              onClick={() => move(i + 1)}
            >
              下一题
            </button>
          </div>
        </div>
        <aside className="sv-card ex-map">
          <strong>{done ? '逐题回顾' : '答题卡'}</strong>
          <div className="ex-grid">
            {r.questions.map((item, j) => {
              const result = objective(item) ? item.answer === r.answers[j] : r.self?.[j]
              const status = done
                ? result === undefined
                  ? '待评'
                  : result
                    ? '正确'
                    : '错误'
                : r.answers[j].trim()
                  ? '已答'
                  : '未答'
              return (
                <Tooltip inlineAnchor label={status} key={item.id}>
                  <button
                    aria-label={'第 ' + (j + 1) + ' 题，' + status}
                    aria-current={i === j ? 'step' : undefined}

                    onClick={() => move(j)}
                    data-result={status}
                  >
                    {j + 1}
                    {!done && flags.includes(j) && <Flag size={12} aria-hidden />}
                  </button>
                </Tooltip>
              )
            })}
          </div>
          <p className="sv-muted">
            {done ? '绿色为正确，红色为错题，灰色为待评。' : '可按题号切换，浅色底纹表示已作答。'}
          </p>
        </aside>
      </div>
    </div>
  )
}
