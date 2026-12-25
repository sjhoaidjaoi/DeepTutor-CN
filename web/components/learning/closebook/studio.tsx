import { useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ArrowRight, BookOpen, Check, Printer, RotateCcw } from 'lucide-react'
import CloseBook from './CloseBook'
import { bank, confidence, topics, empty, add, schedule, passed, type History } from './engine'
import './studio.css'

function Cover({ i }: { i: number }) {
  return (
    <aside className="art" aria-hidden="true">
      <small>HEJUAN　 /　 0{i + 1}</small>
      <svg
        viewBox="0 0 360 315"
        fill="none"
        stroke="#25344e"
        strokeWidth="2.6"
        strokeLinejoin="round"
      >
        <defs>
          <pattern id="grain" width="7" height="7" patternUnits="userSpaceOnUse">
            <circle cx="3" cy="3" r="1.2" fill="#25344e" stroke="none" />
          </pattern>
        </defs>
        <circle cx="180" cy="158" r="137" fill="#e2edff" stroke="none" />
        <ellipse cx="178" cy="269" rx="128" ry="17" fill="url(#grain)" stroke="none" />
        {i === 0 ? (
          <g transform="rotate(-12 180 154)">
            {[18, 9, 0].map(n => (
              <path
                key={n}
                transform={'translate(' + -n + ' ' + n + ')'}
                fill="#ffffff"
                d="M102 36H232L264 68V248H102Z"
              />
            ))}
            <path d="M232 36V68H264" fill="#a4c6ff" />
            <path strokeWidth="6" d="M128 80H197M128 98H230M128 119H207M128 141H237M128 162H190" />
            <path d="M135 211L154 224L185 189" stroke="#2563eb" strokeWidth="10" />
            <path d="M243 183L293 248" strokeWidth="22" strokeLinecap="round" />
            <circle cx="217" cy="148" r="56" fill="#7aabff" strokeWidth="6" />
            <circle cx="217" cy="148" r="44" fill="#f8fbff" />
            <path
              d="M200 137C200 112 236 116 234 136Q233 145 220 152V160M220 167V175"
              strokeWidth="8"
            />
          </g>
        ) : i === 1 ? (
          <g transform="rotate(-9 180 160)">
            {[0, 1, 2].map(k => (
              <g key={k} transform={'rotate(' + (-25 + 26 * k) + ' 178 260)'}>
                <rect
                  x="115"
                  y="55"
                  width="128"
                  height="204"
                  rx="12"
                  fill={['#b9d5ff', '#ffffff', '#4f86ed'][k]}
                />
                <path d="M116 208H242" strokeDasharray="6 6" />
                <path
                  fill="#ffffff"
                  d="M178 90L189 119L220 119L194 139L204 170L178 150L152 170L162 139L136 119H167Z"
                />
              </g>
            ))}
          </g>
        ) : (
          <g>
            <path fill="#ffffff" d="M58 59H238V164H58Z" />
            <path d="M117 164V106H179V164M95 165H201" strokeWidth="7" />
            <path d="M95 165L122 238H177L201 165M111 165L165 238M186 165L133 238M124 165L183 220M166 165L116 220" />
            <g transform="rotate(28 234 104)" fill="#7aabff" strokeWidth="4">
              <circle cx="234" cy="104" r="63" />
              <path d="M171 104H297M234 41V167M192 57Q244 104 192 151M276 57Q224 104 276 151" />
            </g>
          </g>
        )}
        <path d="M58 67V103M40 85H76M282 164V188M270 176H294" strokeWidth="5" />
      </svg>
      <b>{['实验报告', '抽奖箱', '篮球场'][i]}</b>
      <small>大学概率论　 /　 三题盲测</small>
    </aside>
  )
}
function Studio() {
  const [rows, setRows] = useState<History>(empty)
  const [choice, pick] = useState(-1),
    [c, rate] = useState(-1),
    [skip, mark] = useState(-1)
  const [minutes, budget] = useState(6),
    [test, simulate] = useState(-1),
    [open, enter] = useState(false)
  const i = rows.filter(r => r.length).length
  const q = bank[i]?.[0]
  const total = rows.filter((r, t) => r.length && passed(t, 0, r[0])).length
  // All attempts here are first attempts. The practice panel owns the live retest clock.
  const now = rows[i - 1]?.[0]?.at ?? 0
  const plan = schedule(rows, minutes, now)
  const alt = schedule(
    rows.map((r, t) => (t === test ? [{ ...r[0], confidence: r[0].confidence === 2 ? 0 : 2 }] : r)),
    minutes,
    now
  )
  const first = (p: typeof plan) => (p.ready.length ? topics[p.ready[0].t] : '暂无可完成项')
  const reset = () => {
    window.scrollTo(0, 0)
    document.getElementById('title')?.focus()
  }
  if (open) return <CloseBook initialPlan={i === 3 ? { rows, minutes } : undefined} />
  return (
    <div className="studio">
      <header>
        <b>
          <BookOpen size={26} />
          合卷
        </b>
        <small>知翎　 /　 学习生活</small>
        <button
          onClick={() => {
            if ((i === 0 && choice < 0 && c < 0) || confirm('重新开始会清空本页的判断，继续吗？')) {
              if (i === 0 && choice < 0 && c < 0) enter(true)
              else {
                setRows(empty())
                pick(-1)
                rate(-1)
                mark(-1)
                simulate(-1)
                budget(6)
                reset()
              }
            }
          }}
        >
          {i === 0 && choice < 0 && c < 0 ? (
            '导入进度 / 完整练习'
          ) : (
            <>
              <RotateCcw size={16} />
              重新开始
            </>
          )}
        </button>
      </header>
      <main>
        <div className="intro">
          <h1 id="title" tabIndex={-1}>
            {q ? '考前只剩六分钟，' : skip < 0 ? '先别看分数。' : '你的复习单'}
            <em>
              {q
                ? '哪道题可以跳过？'
                : skip < 0
                  ? '你会跳过哪一题？'
                  : '　' + total + ' / 3 题答对'}
            </em>
          </h1>
          <p>
            {q
              ? '选答案，再说说有多确定。三题做完，一起揭晓。'
              : skip < 0
                ? '假设来不及全看，选出你最放心的一题。也可以一题都不跳。'
                : skip === 3
                  ? '你没有跳题。现在按把握度和对错分配时间。'
                  : '你原想跳过「' +
                    topics[skip] +
                    '」。' +
                    (passed(skip, 0, rows[skip][0])
                      ? '这题答对了，试试换个场景还能不能做对。'
                      : '这题答错了。看看你选的数字可能是怎么算出来的。')}
          </p>
        </div>
        {q ? (
          <section className="sheet">
            <Cover i={i} />
            <article>
              <div className="step">
                第 {i + 1} 题　/　共 3 题{' '}
                <span>
                  {[0, 1, 2].map(n => (
                    <i key={n} className={n <= i ? 'lit' : ''} />
                  ))}
                </span>
              </div>
              <p>{q.stem}</p>
              <h2>{q.ask}</h2>
              <div className="four">
                {q.choices.map((x, k) => (
                  <button key={k} onClick={() => pick(k)} aria-pressed={choice === k}>
                    <small>{'ABCD'[k]}</small>
                    {x.value}
                  </button>
                ))}
              </div>
              <div className="certainty">这次有多确定？</div>
              <div className="three">
                {confidence.map((x, k) => (
                  <button key={k} aria-pressed={c === k} onClick={() => rate(k)}>
                    {x}
                  </button>
                ))}
              </div>
              <button
                className="primary"
                disabled={c < 0 || choice < 0}
                onClick={() => {
                  setRows(add(rows, i, 0, { choice, confidence: c, at: Date.now() }))
                  pick(-1)
                  rate(-1)
                  reset()
                }}
              >
                {i === 2 ? '锁定答案，做取舍' : '锁定答案，下一题'} <ArrowRight size={20} />
              </button>
            </article>
          </section>
        ) : skip < 0 ? (
          <section className="entries">
            {topics.map((name, t) => (
              <button
                key={t}
                onClick={() => {
                  mark(t)
                  reset()
                }}
              >
                <span>
                  0{t + 1}　{name}
                </span>
                <b>
                  {bank[t][0].choices[rows[t][0].choice].value} ·{' '}
                  {confidence[rows[t][0].confidence]}
                </b>
                <span>跳过此题 →</span>
              </button>
            ))}
            <button
              onClick={() => {
                mark(3)
                reset()
              }}
            >
              都不跳，查看结果 →
            </button>
          </section>
        ) : (
          <>
            <section className="sheet report">
              <article>
                <div className="step">首次判断　 /　 点击展开算式</div>
                {rows.map(([a], t) => {
                  const problem = bank[t][0],
                    picked = problem.choices[a.choice],
                    ok = passed(t, 0, a)
                  return (
                    <details key={t} open={skip === t && !ok}>
                      <summary>
                        <b>{topics[t]}</b>　{picked.value} · {confidence[a.confidence]}{' '}
                        <strong className={ok ? 'ok' : ''}>
                          {ok ? '答对' : a.confidence === 2 ? '高把握误判' : '答错'}
                        </strong>
                      </summary>
                      <p>
                        {problem.stem}
                        {problem.ask}
                      </p>
                      <p>
                        你的选择对应 {picked.math}。{picked.reason}
                      </p>
                      <b>
                        原题答案　{problem.choices[problem.correct].math} {t === 1 ? '≈' : '='}{' '}
                        {problem.choices[problem.correct].value}
                      </b>
                    </details>
                  )
                })}
                <div className="experiment">
                  <h3>同样的分数，先复习哪题？</h3>
                  <p>
                    任选一题，把「很确定」与「没把握」互换，有点把握则改为很确定。模拟不写入记录。
                  </p>
                  <div className="three">
                    {topics.map((name, t) => (
                      <button
                        key={name}
                        aria-pressed={test === t}
                        onClick={() => simulate(test === t ? -1 : t)}
                      >
                        {name}
                      </button>
                    ))}
                  </div>
                  <p aria-live="polite">
                    {test < 0
                      ? '先看实际安排，再试着改变一次把握度。'
                      : '假如第 ' +
                        (test + 1) +
                        ' 题改为「' +
                        (rows[test][0].confidence === 2 ? '没把握' : '很确定') +
                        '」'}{' '}
                  </p>
                  {test >= 0 && (
                    <div className="compare">
                      实际首项　{first(plan)}
                      <br />
                      模拟首项　{first(alt)}
                      <br />
                      <small>
                        {first(plan) === first(alt) ? '首项未变。' : '首项改变了。'}模拟可排下{' '}
                        {alt.ready.length} 项，预计 {minutes - alt.left} 分钟。
                      </small>
                    </div>
                  )}
                </div>
              </article>
              <aside className="receipt">
                <div className="step">实际安排　 /　 还剩几分钟？</div>
                <div className="four">
                  {[3, 6, 10, 15].map(n => (
                    <button key={n} onClick={() => budget(n)} aria-pressed={minutes === n}>
                      {n}
                    </button>
                  ))}
                </div>
                <h2>{minutes} 分钟内 · 优先做</h2>
                {plan.ready.map(x => (
                  <div className="task" key={x.t}>
                    <b>
                      {topics[x.t]} · {x.minutes} 分钟
                    </b>
                    <p>
                      {x.action}。{x.why}
                    </p>
                  </div>
                ))}
                {!plan.ready.length && <p>三分钟排不下完整订正，增加时间后再试。</p>}
                <p>
                  暂缓　
                  {plan.later.map(x => topics[x.t] + ' (' + x.minutes + ' 分)').join('、') || '无'}
                  <br />
                  预计剩余　{plan.left} 分钟
                </p>
                <button
                  className="primary"
                  onClick={() => {
                    enter(true)
                    window.scrollTo(0, 0)
                  }}
                >
                  带着记录去订正和换题 <ArrowRight size={18} />
                </button>
                <button className="print" onClick={() => window.print()}>
                  <Printer size={16} />
                  打印复习单 / 存为 PDF
                </button>
                <small>
                  用时为规则估算。先排很确定的错题，再排其他错题和换题。放不下的整项暂缓，同级按题序。
                </small>
              </aside>
            </section>
            <div className="paper">
              {topics.map((t, j) => (
                <p key={t}>
                  □ {t}　{bank[j][0].takeaway}
                </p>
              ))}
              <p>换题结果 ______________　隔日独立复测 ______________</p>
            </div>
          </>
        )}
        <footer>
          <span>
            <Check size={15} /> 离线可用 · 无需账号 · 仅本页保存
          </span>
          <span>离开前请在完整练习中导出进度</span>
          <span>团队作品　 /　 Codex 辅助开发</span>
        </footer>
      </main>
    </div>
  )
}
createRoot(document.getElementById('app')!).render(<Studio />)
