'use client'

import { useContext, useEffect, useRef, useState } from 'react'
import {
  ArrowRight,
  BookOpen,
  CalendarDays,
  FileText,
  Link2,
  ListChecks,
  MessagesSquare,
  Search,
  Upload,
} from 'lucide-react'
import {
  CurrentCourse,
  CurrentDialog,
  useLibraryTitle,
  type CourseActions,
} from '@/components/learning/practice/materialActions'
import { courseBooks } from '@/components/learning/practice/TextbookMenu'
import { lectureUrl } from '@/components/learning/closebook/lectureUrl'
import { study, uploadLesson, type Course, type Preview } from '@/lib/course-library'

const formats = '.pdf,.docx,.pptx,.md,.txt'
const supported = (name: string) => formats.split(',').some(ext => name.toLowerCase().endsWith(ext))
type Book = ReturnType<typeof courseBooks>[number]

function useAddMaterial(port: CourseActions | null) {
  const [pending, setPending] = useState(false)
  const [message, say] = useState('')
  const [uploaded, mark] = useState('')
  const waiting = useRef(false)
  const available =
    !!port?.current &&
    !port.current.archived &&
    !port.locked &&
    !port.busy &&
    !port.current.timed_attempt
  async function add(file: File) {
    if (!available || !port?.current || waiting.current) return
    if (!file.size || file.size > 12 * 1024 ** 2 || !supported(file.name))
      return say('请选择不超过 12 MB 的 PDF、Word、PPT、Markdown 或 TXT 文档。')
    const course = port.current
    waiting.current = true
    setPending(true)
    say('正在解析并关联到「' + course.course + '」…')
    mark('')
    try {
      const result = await uploadLesson(port.workspace, course, file)
      const catalog = await port.reload()
      const refreshed = catalog.courses.find(c => c.id === course.id)
      const source = refreshed?.links.find(
        l => !l.unavailable && l.kb === result.kb && l.filename === result.filename
      )
      if (!source) return say('已上传，暂未找到可用内容，请在关联管理中检查。')
      mark(source.id)
      say((result.added ? '已关联' : '已在课程中，无需重复添加') + ' · ' + file.name)
      return source.id
    } catch (err) {
      const code = err instanceof Error ? err.message : ''
      if (code === '409') {
        await port.reload().catch(() => {})
        say('课程内容已变动，请核对所选课程后再试。')
      } else if (code === '422' || code === '400') {
        say('无法解析，请使用包含可复制文字的文档，文件名避免特殊符号。')
      } else {
        say('暂时无法确认上传结果，请刷新资料后再试。')
      }
    } finally {
      waiting.current = false
      setPending(false)
    }
  }
  return { add, pending, message, uploaded, disabled: pending || !available }
}

export function AddSaved({ name, data }: { name: string; data: string }) {
  const port = useContext(CurrentCourse)
  const { add, disabled, message } = useAddMaterial(port)
  const [failed, fail] = useState(false)
  if (!supported(name)) return <span className="sv-muted">仅供下载</span>
  if (!port?.current) return null
  async function copy() {
    try {
      const bytes = Uint8Array.from(atob(data), ch => ch.charCodeAt(0))
      await add(new File([bytes], name))
    } catch {
      fail(true)
    }
  }
  return (
    <div>
      <button type="button" disabled={disabled} onClick={copy}>
        加入「{port.current.course}」
      </button>
      {(failed || message) && (
        <p role="status">
          {failed ? '文件读取失败，请重新选择原文件。' : message}{' '}
          <a className="material-action" href="#resources">
            查看课程教材
          </a>
        </p>
      )}
    </div>
  )
}

type Task = 'practice' | 'plan'
type SourceProps = { port: CourseActions; course: Course; book: Book }

function TaskForm({
  port,
  course,
  book,
  task,
  blocked,
  prepare,
}: SourceProps & {
  task: Task
  blocked: boolean
  prepare?: (book: string, prompt: string) => void
}) {
  const planning = task === 'plan'
  const [minutes, time] = useState(30)
  const [topic, change] = useState('')
  const [hint, suggest] = useState<string | null>(null)
  const link = course.links.find(source => source.id === book.id)
  useEffect(() => {
    if (!link) return
    const { kb, filename, digest, page } = link
    let cancelled = false
    study<Preview>(port.workspace, 'page', { kb, filename, digest, page })
      .then(data => {
        if (cancelled) return
        if (data.digest !== digest) return suggest('')
        suggest(
          data.text
            .replace(/[#*>_\s]+/g, ' ')
            .trim()
            .slice(0, 42)
        )
      })
      .catch(() => {
        if (!cancelled) suggest('')
      })
    return () => {
      cancelled = true
    }
  }, [port.workspace, link])
  const goal = (topic.trim() || hint || '').slice(0, 80)
  const prompt =
    '请结合绑定的资料，围绕「' +
    goal +
    '」' +
    (planning
      ? '制定 ' + minutes + ' 分钟的复习计划，按时间段列出重点、练习和自测标准。'
      : '出 3 道练习题，由浅入深，并把答案和解析统一放在最后。')
  return (
    <form
      className="material-task"
      onSubmit={event => {
        event.preventDefault()
        if (!blocked && goal) prepare?.(book.id, prompt)
      }}
    >
      <label>
        {planning ? '复习重点' : '练习重点'}
        <input
          value={topic}
          maxLength={80}
          onChange={e => change(e.target.value)}
          placeholder={hint === null ? '正在读取资料…' : hint || '请输入资料中的关键词'}
        />
      </label>
      {planning && (
        <label>
          可用时间
          <select value={minutes} onChange={e => time(Number(e.target.value))}>
            {[10, 15, 20, 30, 45, 60, 90, 120, 180].map(n => (
              <option value={n} key={n}>
                {n} 分钟
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="sv-row">
        {planning && (
          <button
            type="button"
            disabled={blocked}
            onClick={() => port.open('training', { id: book.id, goal: '', minutes })}
          >
            限时复习
          </button>
        )}
        <button className="sv-primary" type="submit" disabled={blocked || !prepare || !goal}>
          带入对话 <ArrowRight size={15} />
        </button>
      </div>
      <p>
        {hint === '' && '未能提取重点，请输入资料中的关键词。'}
        带入后可编辑提问，点击发送才会交给 AI。
        {planning && '限时复习沿用内置题库，带入资料和时长后，需另选题库目标。'}
      </p>
    </form>
  )
}

export function CourseShelf() {
  const port = useContext(CurrentCourse)
  if (!port) return <p role="status">正在读取课程…</p>
  return <Shelf key={JSON.stringify([port.workspace, port.current?.id])} port={port} />
}

function Shelf({ port }: { port: CourseActions }) {
  const { current, courses, busy, locked } = port
  const dialog = useContext(CurrentDialog)
  const titleFor = useLibraryTitle()
  const upload = useRef<HTMLInputElement>(null)
  const [search, filter] = useState('')
  const [action, show] = useState<{ id: string; task: Task } | null>(null)
  const { pending, disabled, message, uploaded, add } = useAddMaterial(port)
  const books = current ? courseBooks(current) : []
  const visible = books
    .filter(book => book.name.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => Number(b.id === uploaded) - Number(a.id === uploaded))
  const prepare =
    current &&
    current.id === dialog?.course.id &&
    current.revision === dialog.course.revision &&
    port.workspace === dialog.workspace
      ? dialog.prepare
      : undefined
  const options = courses.filter(c => !c.archived || c.id === current?.id)
  return (
    <section className="course-shelf" aria-label="课程教材">
      <div className="shelf-top">
        <div className="sv-row">
          {current && (
            <select
              aria-label="当前资料课程"
              disabled={pending || locked || busy}
              value={current.id}
              onChange={e => {
                if (
                  dialog?.hasDraft &&
                  !window.confirm('当前课程还有未发送的内容，切换课程会清空草稿。继续切换？')
                )
                  return
                port.pick(e.target.value)
              }}
            >
              {options.map(c => (
                <option key={c.id} value={c.id}>
                  {c.course} · {c.term}
                  {c.archived ? '（已归档）' : ''}
                </option>
              ))}
            </select>
          )}
          <button disabled={pending || busy || locked} onClick={() => port.open('manage')}>
            课程管理
          </button>
        </div>
        <div className="sv-row">
          <button disabled={disabled} onClick={() => port.open('materials')}>
            <Link2 size={16} /> 关联管理
          </button>
          <button
            className="sv-primary"
            disabled={disabled}
            onClick={() => upload.current?.click()}
          >
            <Upload size={16} />
            {pending ? '解析中…' : '上传资料'}
          </button>
          <input
            ref={upload}
            aria-label="上传学习资料"
            type="file"
            hidden
            disabled={disabled}
            accept={formats}
            onChange={e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              if (file) {
                filter('')
                show(null)
                void add(file)
              }
            }}
          />
        </div>
      </div>
      <p className="shelf-hint">
        {!current || current.archived
          ? '请选择在学课程，或在课程管理中新建、恢复课程。'
          : locked
            ? '正在进行练习，完成后可更换教材。'
            : busy
              ? '课程正在处理任务，请稍候。'
              : '上传后自动关联当前课程。支持 PDF、DOCX、PPTX、Markdown 和 TXT，单份不超过 12 MB。'}
      </p>
      {message && (
        <p className="shelf-status" role="status">
          {message}
        </p>
      )}
      {current && !current.archived && (
        <>
          <div className="shelf-index">
            <h2>
              已关联资料 <span>{books.length}</span>
            </h2>
            {!!books.length && (
              <label>
                <Search size={16} />
                <input
                  type="search"
                  value={search}
                  aria-label="搜索课程教材"
                  placeholder="搜索资料名称"
                  onChange={e => filter(e.target.value)}
                />
              </label>
            )}
          </div>
          {current.links.some(l => l.unavailable) && (
            <p className="shelf-status">部分关联已失效，请在关联管理中检查原文件。</p>
          )}
          {!books.length ? (
            <div className="shelf-empty">
              <BookOpen size={28} />
              <h3>为这门课添加第一份教材</h3>
              <p>上传讲义或从知识库关联已有资料，随后就能提问、出题和规划复习。</p>
            </div>
          ) : !visible.length ? (
            <p className="shelf-empty">未找到匹配的资料，请换个关键词。</p>
          ) : (
            <ul className="shelf-list">
              {visible.map(book => {
                const expanded = action?.id === book.id ? action.task : null
                function toggle(task: Task) {
                  show(expanded === task ? null : { id: book.id, task })
                }
                return (
                  <li key={book.id}>
                    <div className="shelf-file">
                      <FileText size={21} />
                      <div>
                        <h3>{book.name}</h3>
                        <p>
                          {book.count} 处关联 · {titleFor(book.kb)}
                        </p>
                      </div>
                    </div>
                    <div className="shelf-actions">
                      <button
                        disabled={disabled || !prepare}
                        onClick={() => prepare?.(book.id, '')}
                      >
                        <MessagesSquare size={16} />
                        AI 问答
                      </button>
                      <button disabled={disabled} onClick={()=>{location.hash=lectureUrl(book.id)}}>
                        <ListChecks size={16}/> 课件精讲
                      </button>
                      <button
                        disabled={disabled || !prepare}
                        aria-expanded={expanded === 'practice'}
                        onClick={() => toggle('practice')}
                      >
                        <ListChecks size={16} />
                        生成练习
                      </button>
                      <button
                        disabled={disabled}
                        aria-expanded={expanded === 'plan'}
                        onClick={() => toggle('plan')}
                      >
                        <CalendarDays size={16} />
                        复习计划
                      </button>
                    </div>
                    {expanded && (
                      <TaskForm
                        key={expanded}
                        book={book}
                        task={expanded}
                        port={port}
                        course={current}
                        blocked={disabled}
                        prepare={prepare}
                      />
                    )}
                  </li>
                )
              })}
            </ul>
          )}
          {!!books.length && !disabled && !prepare && (
            <p className="shelf-hint">当前课程对话暂不可用，请返回课程对话检查任务状态。</p>
          )}
        </>
      )}
    </section>
  )
}
