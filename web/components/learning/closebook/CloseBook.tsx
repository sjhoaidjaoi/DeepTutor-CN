'use client'

import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  CircleDashed,
  Clock3,
  Download,
  FileUp,
  ListChecks,
  MessageSquareText,
  RotateCcw,
  ScanEye,
  X,
} from 'lucide-react'
import {
  add,
  bank,
  confidence,
  counter,
  correctMiss,
  due,
  empty,
  passed,
  phases,
  restore,
  save,
  schedule,
  topics,
  verdict,
  type History,
  type Problem,
  type Task,
} from './engine'
import './closebook.css'

type Props = { ask?: (text: string) => void; initialPlan?: { rows: History; minutes: number } }
const letter = (i: number) => 'ABCD'[i]
const stamp = (ms: number) =>
  new Date(ms).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
const ink = ['var(--mark)', 'var(--sample)', '#64748b', 'var(--other)']

function Diagram({ q, show, neutral }: { q: Problem; show: boolean; neutral: boolean }) {
  const [idx, setIdx] = useState(0)
  const view = q.views[idx]
  const { marks, labels } = q
  const space = marks.filter(k => view.space.includes(k)).length
  const match = marks.filter(k => view.match.includes(k)).length
  return (
    <aside className="hj-board" aria-label="样本空间">
      <div className="hj-boardhead">
        <span>
          <ScanEye size={19} />
          {show ? '切换观察范围' : '样本空间'}
        </span>
        <span>{show ? '分母实验' : '10 × 10'}</span>
      </div>
      {show && (
        <div className="hj-views">
          {q.views.map((v, i) => (
            <button type="button" key={v.name} aria-pressed={i === idx} onClick={() => setIdx(i)}>
              {v.name}
            </button>
          ))}
        </div>
      )}
      <svg
        className="hj-plot"
        viewBox="0 0 300 294"
        role="img"
        aria-label={
          show
            ? view.name + '，' + match + ' / ' + space
            : neutral
              ? '100 个等分格，提交后揭示分布'
              : labels.join('，')
        }
      >
        {marks.map((k, i) => {
          const x = (i % 10) * 28 + 24,
            y = Math.floor(i / 10) * 28 + 21
          const inSpace = view.space.includes(k),
            included = view.match.includes(k)
          const color = neutral && !show ? '#b4c1d3' : ink[k]
          return (
            <g
              key={i}
              transform={'translate(' + x + ' ' + y + ')'}
              opacity={show && !inSpace ? 0.24 : 1}
            >
              {(show && !inSpace) || (neutral && !show) ? (
                <circle r="8.3" stroke={color} fill="none" strokeWidth="1.6" />
              ) : (
                <circle r="9.4" fill={show ? (included ? ink[0] : 'var(--sample)') : color} />
              )}
              {(show ? included : !neutral && k === 0) && (
                <path
                  d="M-3.6 0h7.2M0-3.6v7.2"
                  stroke="#fff"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                />
              )}
              {!show && !neutral && k === 2 && <circle r="3.4" fill="#fff" />}
            </g>
          )
        })}
      </svg>
      {show ? (
        <div className="hj-equation" aria-live="polite">
          <b>
            {match} / {space} <i>=</i> {+((match * 100) / space).toFixed(2)}%
          </b>
          <p>{view.detail}</p>
        </div>
      ) : neutral ? (
        <p className="hj-neutral">先独立判断，交卷后再展开图解。</p>
      ) : (
        <div className="hj-key">
          {labels.map((s, i) => (
            <span key={s}>
              <i style={{ background: ink[i] }}>{['＋', '', '•', ''][i]}</i>
              {s}
            </span>
          ))}
        </div>
      )}
    </aside>
  )
}

function Correction({
  t,
  p,
  done,
  finish,
}: {
  t: number
  p: number
  done: boolean
  finish: (v: number) => void
}) {
  const [hint, setHint] = useState(false)
  const task = counter(t, p)
  if (done) return <p className="hj-rule">反向小问答对了，原题仍保留错题记录。</p>
  return (
    <form
      className="hj-fix"
      onSubmit={e => {
        e.preventDefault()
        const v = Number(new FormData(e.currentTarget).get('percent'))
        if (v === task.answer) finish(v)
        else setHint(true)
      }}
    >
      <b>反向订正</b>
      <p>{task.label}</p>
      <div>
        <input
          name="percent"
          aria-label="反向小问答案"
          type="number"
          min={0}
          max={100}
          step="any"
          required
        />{' '}
        % <button>核对</button>
      </div>
      {hint && <p role="status">{task.hint}</p>}
    </form>
  )
}

function Plan({
  history,
  minutes,
  setMinutes,
  now,
  go,
}: {
  history: History
  minutes: number
  setMinutes: (n: number) => void
  now: number
  go: (t: number, p: number) => void
}) {
  const { ready, later, waiting, left } = schedule(history, minutes, now)
  function group(title: string, tasks: Task[], active = false) {
    if (!tasks.length) return null
    return (
      <section className="hj-group">
        <h3>{title}</h3>
        {tasks.map(({ t, p, action, minutes: cost, why, waitUntil }) => (
          <div key={t} className="hj-row">
            <div>
              <strong>
                {topics[t]} <small>{waitUntil ? stamp(waitUntil) + ' 开放' : cost + ' 分钟'}</small>
              </strong>
              <p>{why}</p>
            </div>
            {active ? (
              <button className="hj-link" onClick={() => go(t, p)}>
                {action}
                <ArrowRight />
              </button>
            ) : (
              <span>{action}</span>
            )}
          </div>
        ))}
      </section>
    )
  }
  return (
    <div className="hj-layout hj-plan">
      <div className="hj-copy">
        <div className="hj-eyebrow">
          <Clock3 /> 限时复习
        </div>
        <h2>还剩几分钟？</h2>
        <p>优先处理很确定却做错的题。时间不够的项目会留在下方。</p>
        <div className="hj-budgets">
          {[3, 6, 10, 15].map(n => (
            <button aria-pressed={minutes === n} key={n} onClick={() => setMinutes(n)}>
              {n} 分钟
            </button>
          ))}
        </div>
        <div
          className="hj-meter"
          aria-label={'预计用时 ' + (minutes - left) + ' 分钟，共 ' + minutes + ' 分钟'}
        >
          {Array.from({ length: minutes }, (_, i) => (
            <i key={i} data-on={i < minutes - left} />
          ))}
        </div>
        <p aria-live="polite">
          预计用时 <b>{minutes - left}</b> 分钟 · 留出 <b>{left}</b> 分钟
        </p>
        <div className="hj-note">
          <ListChecks />
          已判断 {history.filter(r => r.length).length} / 3 个知识点，
          {
            history.filter((r, t) => r.some((a, p) => a.confidence === 2 && !passed(t, p, a)))
              .length
          }{' '}
          个出现过高把握误判。
        </div>
      </div>
      <div className="hj-list">
        {group('现在做', ready, true)}
        {group('这次放不下', later)}
        {group('留到隔日', waiting)}
        {!ready.length && !later.length && !waiting.length && (
          <p>
            {history.every((row, t) => passed(t, 2, row[2]))
              ? '三项隔日复测均已答对。'
              : '三项复测和订正都完成了。'}
            可以回看解题过程。
          </p>
        )}
        {history.some(r => r.length > 0) && (
          <section className="hj-group">
            <h3>判断记录</h3>
            {history.map((row, t) =>
              row.length ? (
                <div className="hj-log" key={t}>
                  <b>{topics[t]}</b>
                  <div>
                    {row.map((a, p) => (
                      <button key={p} onClick={() => go(t, p)}>
                        {phases[p]}
                        {passed(t, p, a) ? <Check aria-label="正确" /> : <X aria-label="错误" />}
                        {a.correction !== undefined ? '已订正' : ''}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null
            )}
          </section>
        )}
        <p className="hj-caption">用时是建议值。隔日复测从换题交卷起计算 24 小时，结果仅供自测。</p>
      </div>
    </div>
  )
}

export default function CloseBook({ ask, initialPlan }: Props) {
  const [history, setHistory] = useState<History>(initialPlan?.rows ?? empty)
  const [minutes, setMinutes] = useState(initialPlan?.minutes ?? 6)
  const [now, tick] = useState(() => Date.now())
  const [screen, setScreen] = useState({ t: 0, p: 0, plan: !!initialPlan })
  const [drafts, draft] = useState<Record<string, { choice: number; certainty: number }>>({})
  const [message, notice] = useState('')
  const [review, setReview] = useState<number[]>([])
  const root = useRef<HTMLDivElement>(null)
  const upload = useRef<HTMLInputElement>(null)
  const { t, p, plan } = screen
  const row = history[t],
    a = row[p],
    q = bank[t][p],
    key = t + '-' + p
  const { choice, certainty } = drafts[key] ?? { choice: -1, certainty: -1 }
  const wait = due(row)
  const available = wait !== null && now >= wait
  const correct = a && passed(t, p, a)
  const count = history.reduce((n, r) => n + r.length, 0)
  const result = q.choices[q.correct]

  useEffect(() => {
    const sync = () => tick(Date.now())
    const id = window.setInterval(sync, 10000)
    window.addEventListener('focus', sync)
    return () => {
      window.clearInterval(id)
      window.removeEventListener('focus', sync)
    }
  }, [])
  function top() {
    const pane = root.current
    if (!pane) return
    if (pane.parentElement?.classList.contains('home-knowledge')) pane.parentElement.scrollTop = 0
    else window.scrollTo(0, 0)
    pane.querySelector<HTMLElement>('.hj-stage')?.focus({ preventScroll: true })
  }
  function go(topic: number, phase: number, openPlan = false) {
    tick(Date.now())
    notice('')
    setScreen({ t: topic, p: phase, plan: openPlan })
    top()
  }
  function home(i: number) {
    const r = history[i]
    const at = due(r)
    go(
      i,
      review.includes(i) && r.length === 1
        ? 1
        : at !== null && now >= at
          ? 2
          : Math.max(0, r.length - 1)
    )
  }
  function submit() {
    if (a || choice < 0 || certainty < 0) return
    const at = Date.now()
    try {
      setHistory(add(history, t, p, { choice, confidence: certainty, at }))
      tick(at)
      notice('')
      top()
    } catch {
      notice('请检查本机时间，复测尚未到期或时间早于上次作答。')
    }
  }
  function download() {
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([save(history)], { type: 'application/json' }))
    link.download = '智能自测-概率论-' + Date.now() + '.json'
    link.click()
    const url = link.href
    setTimeout(() => URL.revokeObjectURL(url), 2000)
    notice('已请求下载。文件只含题号、作答、把握度和答题时间，请妥善保管。')
  }
  async function read(file: File) {
    try {
      if (file.size > 8192) throw Error()
      const h = restore(await file.text(), Date.now())
      if (
        !window.confirm(
          '用文件里的 ' + h.flat().length + ' 次判断替换本页进度？尚未导出的进度会丢失。'
        )
      )
        return
      setHistory(h)
      draft({})
      setReview([])
      go(0, 0, true)
      notice('已载入本地记录，可以从复习单继续。')
    } catch {
      notice('无法读取这份进度，请检查文件格式和本机时间。原进度已保留。')
    }
  }
  const next = history.findIndex(r => !r.length)
  const prompt = a
    ? [
        '请当我的概率论助教，用一个新的例子追问我，先别给答案。',
        q.stem + q.ask,
        '我选了 ' +
          q.choices[a.choice].value +
          '（' +
          confidence[a.confidence] +
          '），正确结果是 ' +
          result.value +
          '。',
        q.choices[a.choice].reason,
      ].join('\n')
    : ''
  return (
    <div className="hj" ref={root}>
      <div className="hj-shell">
        <header className="hj-head">
          <div className="hj-brand">
            <svg viewBox="0 0 44 44" width="41" height="41" aria-hidden>
              <path
                d="M3 8q10 0 17 6v24q-7-6-17-6zM41 8q-10 0-17 6v24q7-6 17-6z"
                fill="currentColor"
              />
              <path d="M10 7l9 5 13-10v9L20 21l-10-6z" fill="var(--mark)" />
            </svg>
            概率论专项<span>知翎</span>
          </div>
          <nav>
            <button aria-pressed={!plan} onClick={() => go(t, p)}>
              <BookOpen />
              自测
            </button>
            <button aria-pressed={plan} onClick={() => go(t, p, true)}>
              <ListChecks />
              复习单
            </button>
          </nav>
        </header>
        <div role="region" aria-label="智能自测" className="hj-stage" tabIndex={-1}>
          {!plan && (
            <div className="hj-topics" aria-label="概率论知识点">
              <b>概率论</b>
              {topics.map((name, i) => (
                <button aria-pressed={i === t} key={name} onClick={() => home(i)}>
                  {history[i].length ? <CheckCircle2 /> : <CircleDashed />}
                  {name}
                </button>
              ))}
            </div>
          )}
          {message && (
            <div className="hj-msg" role="status">
              {message}
              <button aria-label="关闭提示" onClick={() => notice('')}>
                <X />
              </button>
            </div>
          )}
          {plan ? (
            <Plan history={history} minutes={minutes} setMinutes={setMinutes} now={now} go={go} />
          ) : (
            <div className="hj-layout">
              <section className="hj-copy">
                <div className="hj-eyebrow">
                  <span>{'0' + (p + 1)}</span> {phases[p]} <i />{' '}
                  {a ? '对照解析' : p === 0 ? '先选答案，再说有多确定' : '请独立作答'}
                </div>
                {!a ? (
                  <form
                    onSubmit={e => {
                      e.preventDefault()
                      submit()
                    }}
                  >
                    <h2>{q.title}</h2>
                    <p>{q.stem}</p>
                    <p className="hj-ask">{q.ask}</p>
                    <fieldset className="hj-options">
                      <legend>选择答案</legend>
                      {q.choices.map((c, i) => (
                        <label key={i}>
                          <input
                            type="radio"
                            name="answer"
                            value={i}
                            checked={choice === i}
                            onChange={() => draft({ ...drafts, [key]: { choice: i, certainty } })}
                          />
                          <span>{letter(i)}</span>
                          {c.value}
                          {choice === i && <Check />}
                        </label>
                      ))}
                    </fieldset>
                    <fieldset className="hj-confidence">
                      <legend>你有多确定？</legend>
                      {confidence.map((s, i) => (
                        <label key={i}>
                          <input
                            type="radio"
                            name="confidence"
                            value={i}
                            checked={certainty === i}
                            onChange={() => draft({ ...drafts, [key]: { choice, certainty: i } })}
                          />
                          <i>
                            {[1, 2, 3].map(n => (
                              <u key={n} data-on={n <= i + 1} />
                            ))}
                          </i>
                          {s}
                        </label>
                      ))}
                    </fieldset>
                    <div className="hj-actions">
                      <button
                        className="hj-primary"
                        type="submit"
                        disabled={choice < 0 || certainty < 0}
                      >
                        查看判断 <ArrowRight />
                      </button>
                      {p === 0 ? (
                        <span>答案提交后保留首次判断</span>
                      ) : (
                        <span>交卷前不显示图解</span>
                      )}
                    </div>
                  </form>
                ) : (
                  <div key={key} className="hj-result" aria-live="polite">
                    <h2>{verdict(t, p, a)}</h2>
                    <div className="hj-answer">
                      <span>
                        你的选择 <b data-ok={!!correct}>{q.choices[a.choice].value}</b> ·{' '}
                        {confidence[a.confidence]}
                      </span>
                      <span>
                        正确答案 <b>{result.value}</b>
                      </span>
                    </div>
                    <p className="hj-ask">{q.ask}</p>
                    {!correct && (
                      <p className="hj-miss">
                        如果你算的是 {q.choices[a.choice].math}，{q.choices[a.choice].reason}
                      </p>
                    )}
                    <p>{result.reason}</p>
                    <p className="hj-rule">{q.takeaway}</p>
                    <details>
                      <summary>回看原题</summary>
                      <p>
                        {q.stem}
                        {q.ask}
                      </p>
                    </details>
                    {p > 0 && !correct && (
                      <Correction
                        t={t}
                        p={p}
                        done={a.correction !== undefined}
                        finish={value => setHistory(correctMiss(history, t, p, value))}
                      />
                    )}

                    {p === 1 && wait !== null && !available && (
                      <div className="hj-note">
                        <Clock3 />
                        隔日复测将于 {stamp(wait)} 开放。请先导出进度。
                      </div>
                    )}
                    <div className="hj-actions">
                      {p === 0 || (p === 1 && (available || row.length > 2)) ? (
                        <button
                          className="hj-primary"
                          onClick={() => {
                            if (p === 0) setReview([...review, t])
                            go(t, p + 1)
                          }}
                        >
                          {row[p + 1]
                            ? '查看' + phases[p + 1]
                            : p === 0
                              ? '换题验证'
                              : '开始隔日复测'}
                          <ArrowRight />
                        </button>
                      ) : (
                        <button className="hj-primary" onClick={() => go(t, p, true)}>
                          查看复习单
                          <ArrowRight />
                        </button>
                      )}
                      {next >= 0 && (
                        <button className="hj-link" onClick={() => home(next)}>
                          下一知识点
                        </button>
                      )}
                    </div>
                    <div className="hj-actions hj-secondary">
                      {ask && (
                        <button onClick={() => ask(prompt)}>
                          <MessageSquareText />
                          带到课程对话
                        </button>
                      )}
                      {p > 0 && (
                        <button onClick={() => go(t, p - 1)}>
                          <ArrowLeft />
                          上次判断
                        </button>
                      )}
                    </div>
                  </div>
                )}
              </section>
              <Diagram key={key + !!a} q={q} show={!!a} neutral={p !== 0 || t !== 0} />
            </div>
          )}
        </div>
        <footer>
          <span>仅本页保存 · 刷新前请导出进度</span>
          <div>
            <button onClick={() => upload.current?.click()}>
              <FileUp />
              导入
            </button>
            <input
              hidden
              type="file"
              accept=".json,application/json"
              ref={upload}
              onChange={e => {
                const file = e.target.files?.[0]
                e.target.value = ''
                if (file) void read(file)
              }}
            />
            <button onClick={download} disabled={!count}>
              <Download />
              导出进度
            </button>
            <button
              aria-label="重新自测"
              title="重新自测"
              onClick={() => {
                if (!window.confirm('清空本页全部判断并从头开始？建议先导出进度。')) return
                setHistory(empty())
                draft({})
                setReview([])
                go(0, 0)
              }}
            >
              <RotateCcw />
            </button>
          </div>
        </footer>
      </div>
    </div>
  )
}
