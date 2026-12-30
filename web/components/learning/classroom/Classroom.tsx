'use client'

import { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { study, type Course } from '@/lib/course-library'
import { CurrentCourse, type CourseActions } from '../practice/materialActions'
import Composer, { initialDraft, type Engine } from './Composer'
import Player from './Player'
import Generation from './Generation'
import { ClassroomDrafts, ClassroomSeed } from './ClassroomBridge'
import './classroom.css'

import type { Job } from './job'
import { LessonHistory, ContinueLesson } from './LessonHistory'
import { useClassroomVisit } from './useClassroomVisit'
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
  const seed = useContext(ClassroomSeed)
  const drafts = useContext(ClassroomDrafts)
  const [draft, change] = useState(() => {
    if (port.workspace) return initialDraft
    const previous = drafts?.get(course.id) ?? initialDraft
    if (seed?.course !== course.id || seed.resume) return previous
    if (seed.exercise) return { ...previous, practice: true, exercise: seed.exercise }
    return { ...initialDraft, exercise: previous.exercise, topic: seed.topic?.slice(0, 180) ?? '' }
  })
  useEffect(() => {
    if (!port.workspace) drafts?.remember(course.id, draft)
  }, [course.id, draft, drafts, port.workspace])
  const [current, show] = useState('')
  const [message, tell] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, notify] = useState(
    (seed?.topic?.length ?? 0) > 180 ? '仅带入问题前 180 字，请核对后生成。' : ''
  )
  const resume = useRef(seed?.course === course.id ? seed.resume : undefined)
  const gate = useRef(false)
  const [tracking, track] = useState({ start: '', practice: '' })
  const [sending, setSending] = useState('')
  const selected = jobs.find(j => j.request === current && j.stage)
  const opened = useClassroomVisit(port.workspace, course.id, selected, setJobs, show, tell)
  const pending = jobs.find(
    j =>
      ['running', 'queued', 'starting'].includes(j.status) && Date.now() / 1000 - j.created < 1800
  )
  const mode = draft.practice ? 'practice' : 'start'
  const trackedRequest = tracking[mode]
  const focus = trackedRequest
    ? jobs.find(job => job.request === trackedRequest)
    : !draft.practice
      ? pending
      : undefined
  function enter(request: string) {
    show(request)
    notify('')
    tell('')
  }
  const send = useCallback(
    async (
      action: string,
      params: { request?: string; topic?: string; book?: string; page?: number } = {}
    ) => {
      if (gate.current) return
      gate.current = true
      setBusy(true)
      tell('')
      if (action === 'mistakes') notify('')
      const creating = action === 'start' || action === 'practice'
      if (creating && params.request) {
        const request = params.request
        track(previous => ({ ...previous, [action]: request }))
        setSending(request)
        notify('')
      }
      if (action === 'refresh' && params.request) {
        const request = params.request
        track(previous => (previous.start ? previous : { ...previous, start: request }))
      }
      try {
        const data = await study<Reply>(port.workspace, 'courses/' + course.id + '/classroom', {
          action,
          ...params,
        })
        setJobs(data.jobs)
        if (action === 'list' && resume.current) {
          const last = resume.current
          resume.current = undefined
          const job = data.jobs.find(item => item.request === last.request &&
            item.stage === last.stage && item.status === 'succeeded' && item.opened_ms)
          if (job && data.engine !== 'offline') show(job.request)
          else notify('上次课堂已变化或暂不可用，请从记录中重新选择。')
        }
        if (data.engine) setEngine(data.engine)
        if (action === 'refresh') notify('')
        if (action === 'practice') notify('随堂练习已创建，题目取自所选教材页。')
        if (action === 'start') {
          change(old => (old.topic.trim() === params.topic ? { ...old, topic: '' } : old))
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
        if (code === '410' && creating) {
          change(old => ({
            ...old,
            [action === 'practice' ? 'exercise' : 'reference']: initialDraft.reference,
          }))
        }
        if (creating && ['403', '404', '409', '410', '422'].includes(code))
          track(previous => ({ ...previous, [action]: '' }))
        const reason =
          (
            {
              '403': '请用个人版课堂启动选项打开知翎，并使用通用工作区。',
              '404': '未找到课程或课堂记录，请刷新记录后重新选择。',
              '409': '当前有生成任务或独立作答，请稍后刷新。',
              '410': '教材已变更，请重新选择。',
              '422': '请检查主题和教材页。随堂练习需要至少两个可区分的知识点，请换一页重试。',
              '503': '课堂或模型服务暂不可用，请检查本机服务并刷新记录。',
              '502': '课堂服务没有返回有效结果。请检查 OpenMAIC 和模型状态，先刷新记录再重试。',
            } as Record<string, string>
          )[code] || '暂时无法读取课堂，请刷新记录。'
        tell(action === 'mistakes' ? '错题同步未完成。' + reason : reason)
      } finally {
        gate.current = false
        setBusy(false)
        setSending('')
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
  const feedback = <div role={message ? 'alert' : 'status'}>{message || notice}</div>
  if (selected)
    return (
      <Player
        key={selected.request}
        selected={selected}
        opened={opened}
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
      {!pending && (!seed || seed.resume) && !trackedRequest && engine !== 'offline' && (
        <ContinueLesson jobs={jobs} enter={enter} busy={busy} />
      )}
      <Composer
        course={course}
        draft={draft}
        change={change}
        engine={engine}
        busy={busy}
        pending={!!pending}
        result={
          (trackedRequest || focus) && (
            <Generation
              job={focus}
              busy={busy}
              sending={!!sending && sending === trackedRequest}
              offline={engine === 'offline'}
              automatic={!!pending && pending.request === focus?.request}
              paused={!!message}
              enter={enter}
              check={() => {
                if (focus && engine !== 'offline' && ['running', 'queued'].includes(focus.status))
                  void send('refresh', { request: focus.request })
                else void send('list')
              }}
              dismiss={() => {
                track(previous => ({ ...previous, [mode]: '' }))
                notify('')
                tell('')
              }}
            />
          )
        }
        submit={(action, data) => void send(action, { request: crypto.randomUUID(), ...data })}
      />
      {feedback}
      <LessonHistory
        jobs={jobs}
        pending={pending}
        busy={busy}
        offline={engine === 'offline'}
        message={message}
        enter={enter}
        send={send}
      />
    </>
  )
}
