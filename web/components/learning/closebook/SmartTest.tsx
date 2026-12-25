'use client'

import { useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  ArrowRight,
  BookOpenCheck,
  Check,
  ChevronLeft,
  Clock3,
  FileText,
  FolderOpen,
  MessageCircle,
  RefreshCw,
} from 'lucide-react'
import type { Course } from '@/lib/course-library'
import { CurrentDialog, type CourseActions } from '../practice/materialActions'
import { courseBooks } from '../practice/TextbookMenu'
import CloseBook from './CloseBook'
import Reader from './Reader'
import { Analysis, matches, TakeAway } from './Recall'
import {
  certainty,
  modes,
  selfTestUrl,
  stamp,
  useTest,
  type Question,
  type Reply,
  type Report,
} from './materialTest'
import './smartTest.css'

function observe(change: () => void) {
  window.addEventListener('hashchange', change)
  return () => window.removeEventListener('hashchange', change)
}
function selectedBook() {
  return new URLSearchParams(location.hash.split('?')[1]).get('book') || ''
}
function readerRequested() {
  return new URLSearchParams(location.hash.split('?')[1]).get('reader') === '1'
}
function Quiz({
  questions,
  pending,
  submit,
  cancel,
}: {
  questions: Question[]
  pending: boolean
  submit: (rows: Reply[]) => void
  cancel: () => void
}) {
  const [index, move] = useState(0)
  const [answers, save] = useState<Reply[]>(() =>
    questions.map(() => ({ text: '', confidence: -1 }))
  )
  const heading = useRef<HTMLHeadingElement>(null)
  const q = questions[index]
  const a = answers[index]
  const ready = (v: Reply) => v.text.trim() !== '' && v.confidence >= 0
  const completed = answers.filter(ready).length
  function change(patch: Partial<Reply>) {
    save(prev => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  }
  function go(i: number) {
    move(i)
    heading.current?.focus()
  }
  return (
    <form
      onSubmit={e => {
        e.preventDefault()
        if (pending || !ready(a)) return
        const next = answers.findIndex((row, i) => i > index && !ready(row))
        if (completed === answers.length) submit(answers)
        else go(next === -1 ? answers.findIndex(row => !ready(row)) : next)
      }}
    >
      <div className="qt-row qt-spread">
        <span>
          第 {index + 1} / {questions.length} 题 · {q.choices.length ? '单选' : '原文填空'} · 第{' '}
          {q.page} {q.unit}
        </span>
        <span className="qt-muted">已完成 {completed} 题</span>
      </div>
      <progress aria-label="本轮进度" value={completed} max={questions.length} />
      <h2 tabIndex={-1} ref={heading} className="qt-question">
        {q.prompt}
      </h2>
      <fieldset disabled={pending}>
        <legend>
          {q.choices.length ? '选出与教材原文一致的一项' : '补全原文，保留大小写与单位'}
        </legend>
        {q.choices.length ? (
          <div className="qt-options">
            {q.choices.map((choice, i) => (
              <label key={choice}>
                <input
                  type="radio"
                  name="choice"
                  checked={a.text === choice}
                  onChange={() => change({ text: choice })}
                />
                <b>{'ABCD'[i]}</b>
                {choice}
              </label>
            ))}
          </div>
        ) : (
          <input
            className="qt-input"
            autoComplete="off"
            aria-label="填空答案"
            maxLength={100}
            value={a.text}
            onChange={e => change({ text: e.target.value })}
            placeholder="输入教材中的词语或数值"
          />
        )}
      </fieldset>
      <fieldset disabled={pending}>
        <legend>你有多确定？</legend>
        <div className="qt-row qt-confidence">
          {certainty.map((v, i) => (
            <label key={v}>
              <input
                type="radio"
                name="confidence"
                checked={a.confidence === i}
                onChange={() => change({ confidence: i })}
              />
              {v}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="qt-row qt-actions">
        <button type="button" disabled={pending} onClick={cancel} className="qt-link">
          结束本轮
        </button>
        <div className="qt-fill" />
        {index > 0 && (
          <button type="button" onClick={() => go(index - 1)} disabled={pending}>
            <ChevronLeft />
            上一题
          </button>
        )}
        <button className="qt-primary" type="submit" disabled={pending || !ready(a)}>
          {completed === answers.length ? '交卷并批改' : '下一题'}
          <ArrowRight />
        </button>
      </div>
    </form>
  )
}

const names: Record<string, string> = {
  binary: '二分查找',
  stack: '栈',
  calculus: '微积分',
  linear: '线性代数',
  physics: '大学物理',
}
function Feedback({
  data,
  ask,
  train,
}: {
  data: Report
  ask?: (question: string) => void
  train: (ref: string, goal: string) => void
}) {
  const [filter, select] = useState(-1)
  const last = data.history[0]
  if (data.blind)
    return (
      <section className="qt-feedback">
        <h2>到了隔日复测时间</h2>
        <p>先独立回忆，再查看原文。上次答案已暂时隐藏。</p>
      </section>
    )
  if (!data.feedback?.length || !last) return null
  return (
    <section className="qt-feedback">
      <div className="qt-row qt-spread">
        <h2>
          答对 {last.correct} / {last.count} 题
        </h2>
        <span className="qt-muted">
          {modes[last.mode]} · {stamp(last.at)}
        </span>
      </div>
      <p className="qt-muted">
        按教材原文核对，近义表述请对照原句。仅记录自测表现，不计入正式掌握。
      </p>
      {data.feedback.length === last.count && (
        <Analysis rows={data.feedback} filter={filter} select={select} />
      )}
      {data.feedback.map((item, i) => {
        if (!matches(item, filter)) return null
        const label = item.correct
          ? item.confidence === 2
            ? '答对了'
            : '答对但没把握'
          : item.confidence === 2
            ? '很确定却答错'
            : '需要订正'
        const question =
          '请结合第 ' +
          item.page +
          ' ' +
          item.unit +
          '教材原文「' +
          item.quote +
          '」讲解“' +
          item.answer +
          '”，指出容易混淆的地方，再给一道不同情境的练习，先不要告诉我答案。'
        return (
          <article key={i}>
            <div className="qt-row">
              <span className={item.correct ? 'qt-yes' : 'qt-no'}>{label}</span>
              <strong>{item.answer}</strong>
              {!item.correct && item.mistakes > 1 && <span>已错 {item.mistakes} 次</span>}
            </div>
            <p>{item.quote}</p>
            {item.comparison && (
              <p className="qt-contrast">
                你选了「{item.comparison.answer}」。对照第 {item.comparison.page} {item.unit}
                的另一处原文，看看两者有何区别。
                <br />
                {item.comparison.quote}
              </p>
            )}
            {item.goals
              ?.filter(g => names[g])
              .map(g => (
                <button className="qt-link" key={g} onClick={() => train(item.ref, g)}>
                  <BookOpenCheck />
                  {names[g]} · 题库复测与规划
                </button>
              ))}
            <div className="qt-row qt-spread">
              <span className="qt-muted">
                第 {item.page} {item.unit} {item.section && ' · ' + item.section}
              </span>
              {ask && (
                <button className="qt-link" onClick={() => ask(question)}>
                  <MessageCircle />
                  带入课程对话
                </button>
              )}
            </div>
          </article>
        )
      })}
    </section>
  )
}

function Schedule({
  plan,
  save,
  review,
  pending,
}: {
  plan: NonNullable<Report['plan']>
  save: (n: number) => void
  review: () => void
  pending: boolean
}) {
  return (
    <section className="qt-plan">
      <div className="qt-row qt-spread">
        <h2>
          <Clock3 />
          限时复习
        </h2>
        <select
          aria-label="复习时长"
          disabled={pending}
          value={plan.budget}
          onChange={e => save(Number(e.target.value))}
        >
          {[3, 5, 10, 15, 20, 30, 45, 60].map(n => (
            <option key={n} value={n}>
              {n} 分钟
            </option>
          ))}
        </select>
      </div>
      {plan.spent > 0 && (
        <p className="qt-muted">
          已用约 {plan.spent} 分钟 ·{' '}
          <button className="qt-link" disabled={pending} onClick={() => save(plan.budget)}>
            重设时间
          </button>
        </p>
      )}
      {plan.scheduled.length > 0 ? (
        <>
          <p className="qt-muted">
            安排 {plan.minutes} 分钟 · 剩余 {plan.budget - plan.minutes - plan.spent} 分钟
          </p>
          <ol>
            {plan.scheduled.map((task, i) => (
              <li key={i}>
                <div className="qt-row qt-spread">
                  <strong>
                    {i + 1}. {task.label}
                  </strong>
                  <span>{task.minutes} 分钟</span>
                </div>
                <p className="qt-muted">
                  {task.reason} · 第 {task.page} {task.unit}
                </p>
              </li>
            ))}
          </ol>
          <button className="qt-primary" onClick={review} disabled={pending}>
            {plan.scheduled[0].due ? '开始隔日复测' : '开始订正'}
            <ArrowRight />
          </button>
          <p className="qt-muted">每轮最多 5 题，交卷后更新计划。</p>
        </>
      ) : (
        <p className="qt-muted">
          {plan.deferred.length
            ? '剩余时间不足，请重设时间或稍后继续。'
            : '本轮暂无需要立即订正的题目。'}
        </p>
      )}
      {plan.deferred.length > 0 && (
        <details>
          <summary>本次未排入 {plan.deferred.length} 项</summary>
          <p>当前时间有限，可调长复习时间或完成前面的任务后继续。</p>
          {plan.deferred.map((t, i) => (
            <p key={i}>
              {t.label} · {t.minutes} 分钟
            </p>
          ))}
        </details>
      )}
      {plan.waiting.length > 0 && (
        <details open>
          <summary>等待隔日复测 · {plan.waiting.length}</summary>
          {plan.waiting.map((t, i) => (
            <p key={i}>
              {t.label} · {stamp(t.next_at)} 开放
            </p>
          ))}
        </details>
      )}
      {plan.scheduled.length + plan.waiting.length + plan.deferred.length > 0 && (
        <TakeAway plan={plan} />
      )}
      <div className="qt-row qt-actions">
        <a href="#planning">学习规划</a>
        <a href="#growth">成长档案</a>
      </div>
    </section>
  )
}

function BookTest({
  port,
  course,
  book,
  locked,
  active,
}: {
  port: CourseActions
  course: Course
  book: string
  locked: boolean
  active: boolean
}) {
  const dialog = useContext(CurrentDialog)
  const { data, error, pending, load, send } = useTest(
    port.workspace,
    course,
    book,
    active && !locked
  )
  const [count, change] = useState(3)
  const enabled = dialog && dialog.workspace === port.workspace && dialog.course.id === course.id
  const top = useRef<HTMLDivElement>(null)
  const busy = pending || locked
  useEffect(() => {
    if (active && data?.revision) top.current?.closest('.home-knowledge')?.scrollTo?.(0, 0)
  }, [data?.revision, active])
  if (locked)
    return <p role="status">当前课程正在处理任务，请先完成进行中的练习或对话，再回来继续。</p>
  const hasResults = !!data?.feedback?.length || !!data?.blind
  return (
    <div ref={top} aria-busy={pending}>
      {pending && (
        <p role="status" className="qt-muted">
          正在核对教材和进度…
        </p>
      )}
      {error && (
        <div className="qt-error" role="alert">
          {error} <button onClick={() => void load()}>刷新进度</button>
        </div>
      )}
      {data?.questions ? (
        <section className="qt-exam">
          <h2>{modes[data.mode!]}</h2>
          <Quiz
            key={data.revision}
            questions={data.questions}
            pending={busy}
            submit={answers => void send({ action: 'submit', answers })}
            cancel={() => {
              if (window.confirm('结束本轮并放弃尚未提交的答案？已完成记录会保留。'))
                void send({ action: 'cancel' })
            }}
          />
        </section>
      ) : (
        active &&
        !pending &&
        !error &&
        data && (
          <div className={'qt-grid' + (!hasResults ? ' qt-new' : '')}>
            <div>
              {hasResults && (
                <Feedback
                  key={data.revision}
                  data={data}
                  ask={enabled ? prompt => dialog.prepare(book, prompt) : undefined}
                  train={(id, goal) =>
                    port.open('training', { id, goal, minutes: data.plan?.budget ?? 10 })
                  }
                />
              )}
              <section className="qt-start">
                {!hasResults && (
                  <>
                    <div className="qt-icon">
                      <BookOpenCheck />
                    </div>
                    <h2>合上教材，试试能记住多少</h2>
                    <p className="qt-muted">
                      从所选教材中提取关键概念和事实。先独立作答，再对照原文找到薄弱点。
                    </p>
                  </>
                )}
                <div className="qt-row">
                  <label>
                    本轮题量{' '}
                    <select
                      aria-label="本轮题量"
                      disabled={busy}
                      value={Math.min(count, data.size)}
                      onChange={e => change(Number(e.target.value))}
                    >
                      {Array.from({ length: Math.min(5, data.size) }, (_, i) => (
                        <option value={i + 1} key={i}>
                          {i + 1} 题
                        </option>
                      ))}
                    </select>
                  </label>
                  <button
                    className="qt-primary"
                    disabled={busy}
                    onClick={() =>
                      void send({ action: 'start', count: Math.min(count, data.size) })
                    }
                  >
                    {hasResults ? '再测一组' : '生成并开始'}
                    <ArrowRight />
                  </button>
                  {hasResults && (
                    <button aria-label="刷新复测时间" disabled={busy} onClick={() => void load()}>
                      <RefreshCw />
                    </button>
                  )}
                </div>
                <p className="qt-muted">
                  可测 {data.size} 个要点 · 本机出题和批改，教材不会上传到模型。
                </p>
              </section>
            </div>
            {hasResults && data.plan ? (
              <Schedule
                plan={data.plan}
                pending={busy}
                save={minutes => void send({ action: 'plan', minutes })}
                review={() => void send({ action: 'review' })}
              />
            ) : (
              <aside className="qt-guide">
                <h3>完成后可以看到</h3>
                <p>
                  <Check />
                  逐题批改与原文出处
                </p>
                <p>
                  <Check />
                  自信答错的题与薄弱点
                </p>
                <p>
                  <Check />
                  限时复习与隔日复测
                </p>
              </aside>
            )}
          </div>
        )
      )}
    </div>
  )
}

export default function SmartTest({
  port,
  ask,
  active,
}: {
  port: CourseActions
  ask?: (text: string) => void
  active: boolean
}) {
  const [special, open] = useState(false)
  const reading = useSyncExternalStore(observe, readerRequested, () => false)
  const hashBook = useSyncExternalStore(observe, selectedBook, () => '')
  const [selection, choose] = useState('')
  const course = port.current
  const books = course ? courseBooks(course) : []
  const chosen = books.find(b => b.id === (active && hashBook ? hashBook : selection)) ?? books[0]
  // A direct link overrides the manual selection once, never on subsequent renders.
  const linked = active ? hashBook : ''
  const [previousLink, rememberLink] = useState('')
  if (linked !== previousLink) {
    rememberLink(linked)
    if (linked) {
      choose(linked)
      open(false)
    }
  }
  const locked = port.locked || port.busy || !!course?.timed_attempt
  return (
    <>
      <div className="qt-shell">
        <div className="qt-top">
          <h1>智能自测</h1>
          <nav aria-label="自测范围">
            <button
              type="button"
              disabled={locked || !chosen}
              onClick={() => {
                if (chosen) {
                  open(false)
                  location.assign(selfTestUrl(chosen.id) + '&reader=1')
                }
              }}
            >
              合卷研读
            </button>
            <button aria-pressed={!special} onClick={() => open(false)}>
              课程教材
            </button>
            <button aria-pressed={special} onClick={() => open(true)}>
              概率论专项
            </button>
          </nav>
        </div>
        <div hidden={special}>
          <div className="qt-controls">
            <label>
              课程
              <select
                value={course?.id || ''}
                disabled={locked}
                onChange={e => {
                  choose('')
                  location.hash = selfTestUrl()
                  port.pick(e.target.value)
                }}
              >
                {port.courses
                  .filter(c => !c.archived)
                  .map(c => (
                    <option key={c.id} value={c.id}>
                      {c.course} · {c.term}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              教材
              <select
                value={chosen?.id || ''}
                disabled={!chosen || locked}
                onChange={e => {
                  choose(e.target.value)
                  location.hash = selfTestUrl(e.target.value)
                }}
              >
                {!chosen && <option value="">暂无教材</option>}
                {books.map(b => (
                  <option key={b.id} value={b.id}>
                    {b.name} · {b.count} 处关联
                  </option>
                ))}
              </select>
            </label>
            <a href="#resources">
              <FolderOpen />
              我的资料
            </a>
          </div>
          {active && hashBook && !books.some(b => b.id === hashBook) ? (
            <p role="alert">
              这份资料未关联到当前课程。<a href="#closebook">查看当前课程</a>
            </p>
          ) : course && chosen && !course.archived ? (
            <>
              {active && !special && reading && !locked && (
                <Reader
                  key={JSON.stringify(['reader', port.workspace, course.id, chosen.id])}
                  port={port}
                  workspace={port.workspace}
                  course={course}
                  book={chosen.id}
                  name={chosen.name}
                  exit={() => {
                    location.assign(selfTestUrl(chosen.id))
                  }}
                />
              )}
              <BookTest
                key={JSON.stringify([port.workspace, course.id, chosen.id])}
                port={port}
                course={course}
                book={chosen.id}
                active={active && !special && !reading}
                locked={locked}
              />
            </>
          ) : (
            <section className="qt-blank">
              <FileText />
              <h2>先选择一本教材</h2>
              <p>在「我的资料」关联可复制文字的 PDF、Word、PPT、Markdown 或 TXT 文件。</p>
              <a href="#resources">
                去上传教材 <ArrowRight />
              </a>
            </section>
          )}
        </div>
      </div>
      {special && <CloseBook ask={ask} />}
    </>
  )
}
