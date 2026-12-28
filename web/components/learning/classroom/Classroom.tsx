'use client'

import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { ArrowRight, Presentation, BookOpen, RotateCw } from 'lucide-react'
import { study, type Course } from '@/lib/course-library'
import { CurrentCourse, type CourseActions } from '../practice/materialActions'
import { courseBooks } from '../practice/TextbookMenu'
import Player from './Player'
import './classroom.css'

import { labels, type Job } from './job'
type Engine = 'ready' | 'offline' | 'practice'
type Reply = { jobs: Job[]; added: number; engine?: Engine }

export default function Classroom() {
  const port = useContext(CurrentCourse)
  if (!port) return <p className="maic-shell">正在载入课程…</p>
  if (location.origin !== 'http://127.0.0.1:19066' || port.workspace)
    return <p className="maic-shell">互动课堂仅在本机个人版的通用工作区开放。</p>
  if (port.locked) return <p className="maic-shell">请先结束当前独立作答，再进入互动课堂。</p>
  return (
    <section className="maic-shell">
      <div className="maic-row">
        <label>
          <BookOpen size={17} /> 所属课程
          <select
            aria-label="所属课程"
            value={port.current?.id || ''}
            disabled={port.busy}
            onChange={e => port.pick(e.target.value)}
          >
            <option value="" disabled>
              选择课程
            </option>
            {port.courses
              .filter(c => !c.archived)
              .map(c => (
                <option key={c.id} value={c.id}>
                  {c.course} · {c.term}
                </option>
              ))}
          </select>
        </label>
        <button disabled={port.busy} onClick={() => port.open('manage')}>
          管理课程
        </button>
      </div>
      {port.current && !port.current.archived ? (
        <Lessons key={port.current.id} course={port.current} port={port} />
      ) : (
        <p>先选择或创建一门课程，课堂记录会保存到这里。</p>
      )}
    </section>
  )
}

export function Lessons({ course, port }: { course: Course; port: CourseActions }) {
  const [engine, setEngine] = useState<Engine>()
  const [jobs, setJobs] = useState<Job[]>([])
  const [topic, setTopic] = useState('')
  const [book, setBook] = useState('')
  const [page, setPage] = useState(0)
  const [current, show] = useState('')
  const [message, tell] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, notify] = useState('')
  const gate = useRef(false)
  const books = courseBooks(course)
  const anchor = course.links.find(l => l.id === book && !l.unavailable)
  const pages = course.links
    .filter(
      l =>
        anchor &&
        !l.unavailable &&
        l.kb === anchor.kb &&
        l.filename === anchor.filename &&
        l.digest === anchor.digest
    )
    .sort((a, b) => a.page - b.page)
  const source = pages.find(p => p.page === page)
  const selected = jobs.find(j => j.request === current && j.stage)
  const pending = jobs.find(
    j =>
      ['running', 'queued', 'starting'].includes(j.status) && Date.now() / 1000 - j.created < 1800
  )
  const send = useCallback(
    async (action: string, params: object = {}) => {
      if (gate.current) return
      gate.current = true
      setBusy(true)
      tell('')
      try {
        const data = await study<Reply>(port.workspace, 'courses/' + course.id + '/classroom', {
          action,
          ...params,
        })
        setJobs(data.jobs)
        if (data.engine) setEngine(data.engine)
        if (action === 'practice') notify('随堂练习已创建，题目取自所选教材页。')
        if (action === 'start') {
          setTopic('')
          notify('已提交，离开页面后仍会继续生成。')
        }
        if (action === 'mistakes')
          notify(
            data.added
              ? '已将 ' + data.added + ' 道错题加入课程疑问，不计入独立复测成绩。'
              : '没有新的已批改错题。'
          )
      } catch (err) {
        const code = err instanceof Error ? err.message : ''
        tell(
          (
            {
              '403': '请用个人版课堂启动选项打开知翎。',
              '409': '当前有生成任务或独立作答，请稍后刷新。',
              '410': '教材已变更，请重新选择。',
              '422': '请检查主题和教材页。随堂练习需要至少两个可区分的知识点。',
              '502': '课堂服务没有返回有效结果。请检查 OpenMAIC 和模型状态，先刷新记录再重试。',
            } as Record<string, string>
          )[code] || '暂时无法读取课堂，请刷新记录。'
        )
      } finally {
        gate.current = false
        setBusy(false)
      }
    },
    [course.id, port.workspace]
  )
  useEffect(() => {
    void send('list')
  }, [send])
  useEffect(() => {
    if (!pending || busy || message || engine === 'offline' || selected) return
    const timer = setTimeout(() => void send('refresh', { request: pending.request }), 4500)
    return () => clearTimeout(timer)
  }, [pending, busy, message, send, engine, selected])
  const feedback = <div role="status">{message || notice}</div>
  if (selected)
    return (
      <Player
        selected={selected}
        course={course}
        port={port}
        busy={busy}
        back={() => {
          show('')
          notify('')
          tell('')
        }}
        feedback={feedback}
        sync={() => void send('mistakes', { request: selected.request })}
      />
    )
  return (
    <>
      <form
        onSubmit={e => {
          e.preventDefault()
          if (!busy && engine === 'ready' && !pending && topic.trim() && (!book || source))
            void send('start', { request: crypto.randomUUID(), topic: topic.trim(), book, page })
        }}
      >
        <h2>
          <Presentation size={23} />
          今天想学什么？
        </h2>
        <textarea
          aria-label="课堂主题"
          value={topic}
          maxLength={180}
          required
          placeholder="例如：用生活中的例子讲解机会成本，最后出一道选择题。"
          onChange={e => setTopic(e.target.value)}
        />
        <div className="maic-row">
          <select
            aria-label="参考教材"
            value={book}
            onChange={e => {
              const id = e.target.value
              setBook(id)
              setPage(course.links.find(l => l.id === id)?.page || 0)
            }}
          >
            <option value="">仅使用主题</option>
            {books.map(b => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          {book && (
            <select
              aria-label="参考页"
              value={page}
              onChange={e => setPage(Number(e.target.value))}
            >
              {Array.from(new Set(pages.map(l => l.page))).map(n => (
                <option key={n} value={n}>
                  第 {n} 页
                </option>
              ))}
            </select>
          )}
          {source && engine && engine !== 'offline' && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void send('practice', {
                  request: crypto.randomUUID(),
                  book,
                  page,
                })
              }
            >
              教材随堂练习
            </button>
          )}
          <button
            className="maic-create"
            disabled={
              engine !== 'ready' || busy || !topic.trim() || (!!book && !source) || !!pending
            }
          >
            生成课堂 <ArrowRight size={16} />
          </button>
        </div>
        <small>
          {engine === 'ready'
            ? '本机 OpenMAIC · Qwen2.5 1.5B。'
            : engine === 'practice'
              ? '本机模型未就绪，可选择教材创建随堂练习。'
              : engine === 'offline'
                ? '课堂服务离线，请启动 OpenMAIC 后刷新记录。'
                : '正在检查课堂服务。'}
          {book ? '仅引用所选页前 3000 字。' : ''}生成内容请与教材核对。
        </small>
      </form>
      {feedback}
      <div className="maic-row">
        <h2>我的课堂</h2>
        <button disabled={busy} onClick={() => void send('list')}>
          <RotateCw size={14} /> 刷新记录
        </button>
      </div>
      {!jobs.length && !busy && !message && <p>这门课还没有课堂。输入主题，开始第一节课。</p>}
      {jobs.map(j => (
        <article key={j.request}>
          <div>
            <strong>{j.topic}</strong>
            <small>
              {new Date(j.created * 1000).toLocaleString('zh-CN')} · {labels[j.status]}
              {j.book && ' · 教材第 ' + j.page + ' 页'}
            </small>
            {j.status === 'running' && (
              <span>
                {' '}
                {j.progress}% <progress value={j.progress} max={100} />
              </span>
            )}
          </div>
          {['running', 'queued'].includes(j.status) && !pending && (
            <button disabled={busy} onClick={() => void send('refresh', { request: j.request })}>
              查询进度
            </button>
          )}
          {j.stage && engine !== 'offline' && (
            <button
              onClick={() => {
                show(j.request)
                notify('')
              }}
            >
              {j.status === 'succeeded' ? '进入课堂' : '预览已生成内容'} <ArrowRight size={16} />
            </button>
          )}
        </article>
      ))}
    </>
  )
}
