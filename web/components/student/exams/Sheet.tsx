'use client'

import { useState, type Dispatch, type SetStateAction } from 'react'
import { ArrowLeft, Bookmark, Download, Flag, LayoutGrid, Save, SquarePen } from 'lucide-react'
import { Assistant } from '../shared'
import {
  answerAt,
  finish,
  newRun,
  mark,
  objective,
  letter,
  type Bank,
  type Revision,
  type Question,
  type Run,
} from './domain'
import { Paper } from './paper'
import { PhotoAnswer } from './session'
import { ExamAudio } from './OpenExam'
import { Listening } from './Listening'
import { Cause } from './Prep'
import { ExamCardButton } from './CardButton'
import { RevisionStart } from './RevisionBook'
import { inspectEnglish } from './revision'

type Props = {
  run: Run
  revisions?: Revision[]
  causes?: Record<string, string>
  favorites: string[]
  setBank: Dispatch<SetStateAction<Bank>>
  star: (id: string) => void
  back: () => void
}
function result(r: Run, q: Question, i: number) {
  if (r.finished === undefined) return r.answers[i].trim() ? '已答' : '未答'
  if (objective(q) && !q.answer) return '不计分'
  const correct = objective(q) ? r.answers[i] === q.answer : r.self?.[i]
  return correct === undefined ? '待自评' : correct ? '正确' : '错误'
}
function section(q?: Question) {
  return q?.section || q?.chapter
}
const scrollTop = () => document.querySelector('.sv-body')?.scrollTo?.({ top: 0 })
export function Sheet({ run: r, setBank, star, back, favorites, revisions = [], causes }: Props) {
  const [tool, select] = useState<'map' | 'export' | 'scratch' | 'confirm' | ''>('')
  const done = r.finished !== undefined
  const answered = r.answers.filter(a => a.trim()).length
  const correct = r.questions.filter(
    (q, i) => objective(q) && q.answer && q.answer === r.answers[i]
  ).length
  const scored = r.questions.filter(q => objective(q) && q.answer).length
  const number = (i: number) =>
    r.originalNumbers?.[i] ?? (r.extracted ? (r.questions[i].position ?? i + 1) : i + 1)
  const mistakes = done
    ? r.questions.flatMap((q, i) =>
        objective(q) && q.answer && q.answer !== r.answers[i] ? [i] : []
      )
    : []
  const pending = r.questions.flatMap((q, i) => (objective(q) && !q.answer ? [number(i)] : []))
  const unanswered = r.questions.findIndex((_, i) => !r.answers[i].trim())
  function jump(index: number) {
    select('')
    requestAnimationFrame(() => {
      const target = document.getElementById('cet-q-' + index)
      target?.focus({ preventScroll: true })
      target?.scrollIntoView?.({ block: 'start' })
    })
  }
  function retry(now: number) {
    const questions = mistakes.map(i => r.questions[i])
    const title = r.originalNumbers ? r.title : r.title + ' · 错题重练'
    const next = newRun(questions, title, now)
    next.originalNumbers = mistakes.map(number)
    next.folio = 'cet-retry-' + now
    if (r.extracted) {
      next.audioMarks = r.audioMarks
      next.extracted = { ...r.extracted, graded: questions.length, missing: [] }
    }
    setBank(old => (old.run === r ? { ...old, run: next } : old))
    select('')
    scrollTop()
  }
  const firstAudio = r.questions.findIndex(q => q.kind === '听力')
  const flags = r.flags || []
  function edit(index: number, value: string, now: number) {
    setBank(old => (old.run ? answerAt({ ...old, run: { ...old.run, index } }, value, now) : old))
  }
  function update(changes: Partial<Run>) {
    setBank(old => (old.run ? { ...old, run: { ...old.run, ...changes } } : old))
  }
  function assess(index: number, passed: boolean) {
    setBank(old => (old.run ? mark({ ...old, run: { ...old.run, index } }, passed) : old))
  }
  return (
    <div className="ex-wrap cet-reader">
      <header className="cet-reader-head">
        <div>
          <button aria-label="返回试卷库" onClick={back}>
            <ArrowLeft size={19} /> <span>返回试卷库</span>
          </button>
          <h2>{done ? '试卷解析' : '刷试卷'}</h2>
          {r.extracted ? (
            <a
              href={r.extracted.url}
              className="justify-self-end text-sm"
              target="_blank"
              rel="noreferrer"
            >
              来源
            </a>
          ) : (
            <button
              aria-label="下载与打印"
              onClick={() => {
                select(tool === 'export' ? '' : 'export')
                scrollTop()
              }}
            >
              <Download size={19} />
              <span>下载与打印</span>
            </button>
          )}
        </div>
        <div className="cet-tools">
          {!done && (
            <>
              <button
                aria-label="草稿"
                aria-pressed={tool === 'scratch'}
                onClick={() => select(tool === 'scratch' ? '' : 'scratch')}
              >
                <SquarePen size={16} />
                <span>草稿</span>
              </button>
              <button aria-label="暂存" onClick={back}>
                <Save size={16} />
                <span>暂存</span>
              </button>
            </>
          )}
          <span>
            {done ? '已交卷' : '已答'} {answered}/{r.questions.length}
          </span>
          <button
            aria-label="答题卡"
            aria-pressed={tool === 'map'}
            onClick={() => select(tool === 'map' ? '' : 'map')}
          >
            <LayoutGrid size={16} />
            <span>答题卡</span>
          </button>
          {!done && (
            <button
              className="sv-primary"
              onClick={() => select(tool === 'confirm' ? '' : 'confirm')}
            >
              提交试卷
            </button>
          )}
        </div>
        {tool === 'confirm' && (
          <div className="sv-row cet-confirm" role="group" aria-label="核对作答">
            <span>
              还剩 {r.questions.length - answered} 题未答，标记了 {flags.length}{' '}
              题。交卷后不能更改，有参考答案的未答客观题将计入错题。
            </span>
            {unanswered >= 0 && <button onClick={() => jump(unanswered)}>定位首道未答题</button>}
            <button onClick={() => select('')}>继续答题</button>
            <button
              className="sv-primary"
              onClick={() => {
                const now = Date.now()
                setBank(old => finish(old, now))
                select('')
                scrollTop()
              }}
            >
              确认交卷
            </button>
          </div>
        )}
        {tool === 'scratch' && (
          <textarea
            rows={4}
            maxLength={5000}
            aria-label="草稿内容"
            placeholder="记下思路，草稿不参与评分。"
            value={r.scratch || ''}
            onChange={e => update({ scratch: e.target.value })}
          />
        )}
        {tool === 'map' && (
          <div className="ex-grid cet-map">
            {r.questions.map((q, i) => (
              <button
                key={q.id}
                data-result={result(r, q, i)}
                aria-label={'第 ' + number(i) + ' 题 ' + result(r, q, i)}
                onClick={() => jump(i)}
              >
                {number(i)}
                {flags.includes(i) && <Flag size={13} />}
              </button>
            ))}
          </div>
        )}
      </header>
      {tool === 'export' && <Paper questions={r.questions} title={r.title} />}
      <div className="cet-title">
        <h3>{r.title}</h3>
        {r.extracted && (
          <div className="sv-muted">
            {r.extracted.stale && '离线缓存 · '}
            可自动批改 {scored} 道客观题 · 民间参考答案，非官方成绩
            {r.extracted.alternate && <p>客观题采用同套公开整理版，题序以当前卷面为准。</p>}
            {!!r.extracted.missing.length && (
              <p>未收录或无法核对的题号　{ranges(r.extracted.missing)}，不计入本次练习。</p>
            )}
            {firstAudio >= 0 && !r.extracted.tracks.length && (
              <p>本套缺少可核对的听力录音，可在下方选择本机音频。</p>
            )}
          </div>
        )}
        {done ? (
          <div className="cet-review">
            <div role="status">
              {scored ? (
                <>
                  <strong>
                    客观题答对 {correct} / {scored}
                  </strong>
                  <span>正确率 {Math.round((correct / scored) * 100)}%</span>
                </>
              ) : (
                <strong>本卷暂无可计分客观题</strong>
              )}
              {pending.length > 0 && <p>待核题号 {pending.join('、')} · 不计入正确率和错题重练</p>}
              {r.questions.some(q => !objective(q)) && <p>主观题请对照参考答案逐题自评。</p>}
            </div>
            {mistakes.length > 0 && (
              <div className="cet-retry">
                <span>错题定位</span>
                {mistakes.map(i => (
                  <button key={i} aria-label={'查看错题 ' + number(i)} onClick={() => jump(i)}>
                    {number(i)}
                  </button>
                ))}
                <button className="sv-primary" onClick={() => retry(Date.now())}>
                  重练本卷客观错题（{mistakes.length}）
                </button>
                <small>
                  重练将离开本次解析。
                  {r.questions.some((q, i) => !objective(q) && r.self?.[i] === undefined) &&
                    '请先完成主观题自评。'}
                </small>
              </div>
            )}
            {r.scratch && (
              <details>
                <summary>我的草稿</summary>
                {r.scratch}
              </details>
            )}
          </div>
        ) : (
          <span className="sv-muted">
            {r.questions[0].source} · 共 {r.questions.length} 题
          </span>
        )}
      </div>
      <div>
        {r.questions.map((q, i) => {
          const prev = r.questions[i - 1]
          const start = section(q) !== section(prev)
          const answer = r.answers[i]
          const fav = favorites.includes(q.id)
          const flagged = flags.includes(i)
          const outcome = result(r, q, i)
          const revision: Revision | undefined =
            r.finished !== undefined && (q.kind === '写作' || q.kind === '翻译') && answer.trim()
              ? {
                  id: JSON.stringify([r.start, r.folio, q.id, i]),
                  title: r.title + ' · 第 ' + number(i) + ' 题 · ' + q.kind,
                  stem: [q.passage, q.stem].filter(Boolean).join('\n'),
                  kind: q.kind,
                  original: answer,
                  draft: answer,
                  done: false,
                  at: r.finished,
                } : undefined
          return (
            <article tabIndex={-1} className="cet-question" id={'cet-q-' + i} key={r.start + q.id}>
              {start && <h3>{section(q)}</h3>}
              <div className="sv-row ex-between cet-number">
                <b>第 {number(i)} 题</b>
                <div className="sv-row">
                  {!done && (
                    <button
                      aria-label={'标记第 ' + number(i) + ' 题'}
                      aria-pressed={flagged}
                      onClick={() =>
                        update({ flags: flagged ? flags.filter(f => f !== i) : [...flags, i] })
                      }
                    >
                      <Flag size={16} fill={flagged ? 'currentColor' : 'none'} />
                    </button>
                  )}
                  <button
                    aria-label={'收藏第 ' + number(i) + ' 题'}
                    aria-pressed={fav}
                    onClick={() => star(q.id)}
                  >
                    <Bookmark size={17} fill={fav ? 'currentColor' : 'none'} />
                  </button>
                </div>
              </div>
              {r.extracted && i === firstAudio && (
                <ExamAudio question={q} tracks={r.extracted.tracks} marks={{
                  numbers: r.questions.flatMap((item, n) => item.kind === '听力' ? [number(n)] : []),
                  byTrack: r.audioMarks ?? {},
                  save: (track, points) => setBank(old => {
                    if (!old.run || old.run.start !== r.start) return old
                    const audioMarks = { ...old.run.audioMarks, [track]: points }
                    return { ...old, run: { ...old.run, audioMarks } }
                  }),
                }} />
              )}
              {!r.extracted &&
                q.kind === '听力' &&
                (start ||
                  prev?.kind !== '听力' ||
                  (q.audio ? q.audio !== prev?.audio : q.transcript !== prev?.transcript)) && (
                  <Listening q={q} />
                )}
              {q.passage && (start || q.passage !== prev?.passage) && (
                <p className="cet-passage">{q.passage}</p>
              )}
              <p className="cet-stem">{q.stem}</p>
              {objective(q) ? (
                <div
                  className={q.options.length > 5 ? 'ex-answers cet-words' : 'ex-answers'}
                  role="group"
                  aria-label={'第 ' + number(i) + ' 题选项'}
                >
                  {q.options.map((option, k) => {
                    const choice = letter(k)
                    return (
                      <button
                        key={choice}
                        aria-label={choice + ' ' + option}
                        aria-pressed={answer === choice}
                        disabled={done}
                        data-result={
                          !done || !q.answer
                            ? undefined
                            : q.answer === choice
                              ? 'right'
                              : answer === choice
                                ? 'wrong'
                                : undefined
                        }
                        onClick={() => edit(i, choice, Date.now())}
                      >
                        <b>{choice}</b>
                        <span>{option}</span>
                      </button>
                    )
                  })}
                </div>
              ) : (
                <>
                  <textarea
                    rows={q.kind === '写作' ? 9 : 4}
                    maxLength={5000}
                    aria-label={'第 ' + number(i) + ' 题作答'}
                    value={answer}
                    readOnly={done}
                    onChange={e => edit(i, e.target.value, Date.now())}
                    placeholder="在这里输入你的答案"
                  />
                  <div className="sv-row ex-between sv-muted">
                    <span>
                      {answer.trim().split(/\s+/).filter(Boolean).length} 词 · {answer.length}/5000
                      字符
                    </span>
                    {!done && <PhotoAnswer onUse={text => edit(i, text, Date.now())} />}
                  </div>
                </>
              )}
              {done && (
                <section className="ex-analysis">
                  <strong>{outcome}</strong>
                  {objective(q) && <p>我的作答　{answer || '未作答'}</p>}
                  {q.transcript && <p>听力原文　{q.transcript}</p>}
                  <p>
                    <b>参考答案　</b>
                    {q.answer || (objective(q) ? '未核实' : '无配套范文，请对照题目要求自评')}
                  </p>
                  <p>
                    <b>
                      {!objective(q)
                        ? '自评提示'
                        : !q.answer
                          ? '待核原因'
                          : /^(原文检索提示|选词回填|听力复盘)/.test(q.explanation)
                            ? '自动定位提示'
                            : '参考解析'}
                      　
                    </b>
                    {q.explanation ||
                      (objective(q) && !q.answer ? '暂无可靠答案，暂不计分。' : '暂无补充说明。')}
                  </p>
                  {objective(q) && q.answer && answer !== q.answer && (
                    <div className="sv-row">
                      <Cause id={q.id} value={causes?.[q.id]} setBank={setBank} />
                      <ExamCardButton question={q} cause={causes?.[q.id]} />
                    </div>
                  )}
                  {!objective(q) && (
                    <div className="sv-row">
                      <ExamCardButton question={q} cause={causes?.[q.id]} />
                    </div>
                  )}
                  {revision && (
                    <RevisionStart
                      row={revision}
                      saved={revisions.find(item => item.id === revision.id)}
                      full={revisions.length >= 30}
                      setBank={setBank}
                    />
                  )}
                  {!objective(q) && !revision && r.extracted && (
                    <p>
                      <b>自动检查　</b>
                      {feedback(q, answer)}
                    </p>
                  )}
                  {!objective(q) && outcome === '待自评' && (
                    <div className="sv-row">
                      <button disabled={!answer.trim()} onClick={() => assess(i, true)}>
                        自评正确
                      </button>
                      <button onClick={() => assess(i, false)}>加入错题</button>
                    </div>
                  )}
                  <div className="sv-muted">
                    来源　{q.source}{' '}
                    {q.url?.startsWith('https://') && (
                      <a target="_blank" href={q.url} rel="noreferrer">
                        查看原文
                      </a>
                    )}
                  </div>
                  {!r.extracted && !revision && (
                    <Assistant
                      task="exams"
                      context={[q.passage, q.stem, ...q.options, answer, q.answer, q.explanation]
                        .filter(Boolean)
                        .join('\n')}
                    />
                  )}
                </section>
              )}
            </article>
          )
        })}
      </div>
      <div className="sv-row ex-between">
        <button onClick={scrollTop}>回到卷首</button>
        {done ? (
          <button className="sv-primary" onClick={back}>
            完成回顾
          </button>
        ) : (
          <button className="sv-primary" onClick={() => { select('confirm'); scrollTop() }}>
            检查并交卷
          </button>
        )}
      </div>
    </div>
  )
}

function ranges(list: number[]) {
  const groups: string[] = []
  for (let i = 0; i < list.length; i++) {
    const first = list[i]
    while (list[i + 1] === list[i] + 1) i++
    groups.push(first === list[i] ? String(first) : first + '–' + list[i])
  }
  return groups.join('、')
}

export function feedback(q: Question, text: string) {
  const result = inspectEnglish(q, text)
  if (!result.words) return '未检测到英文作答。'
  const notes = [...new Set(result.lines.flatMap(line => line.notes))]
  return [result.words + ' 个英文单词', ...result.tips, ...notes, '内容和表达请结合参考材料自评。']
    .join('。')
    .replace(/。+/g, '。')
}
