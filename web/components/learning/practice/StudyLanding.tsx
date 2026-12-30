'use client'

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { BookOpen, ChevronRight, Moon, Play, Sun } from 'lucide-react'
import { useLastClassroom } from '../classroom/ClassroomBridge'
import { CurrentCourse } from './materialActions'
import { ShelfContext, ToolGrid } from './StudyNavigation'
import './studyLanding.css'

export const LandingMode = createContext(false)
type Action = { title: string; label: string; run?: () => void; href?: string }
type Props = {
  actions: Action[]
  review: Action
  training?: () => void
  deadline: Pick<Action, 'title' | 'href'> | null
  busy: boolean
  error: boolean
}

function Greeting() {
  const [hour, setHour] = useState<number>()
  useEffect(() => {
    const update = () => setHour(new Date().getHours())
    update()
    const timer = window.setInterval(update, 60_000)
    return () => window.clearInterval(timer)
  }, [])
  const dark = hour != null && (hour < 6 || hour >= 18)
  const greeting =
    hour == null
      ? '你好'
      : hour < 6
        ? '夜深了'
        : hour < 12
          ? '上午好'
          : hour < 14
            ? '中午好'
            : hour < 18
              ? '下午好'
              : '晚上好'
  return (
    <header className="zl-hero">
      <div>
        {dark ? <Moon size={18} /> : <Sun size={18} />}
        {greeting}，同学
      </div>
      <h1>
        今天想学点<span>什么</span>？
      </h1>
    </header>
  )
}

export function StudyLanding({
  label,
  children,
  footer,
  next,
  suggestions,
}: {
  label: string
  children: ReactNode
  footer: ReactNode
  next: ReactNode
  suggestions?: ReactNode
}) {
  const shelf = useContext(ShelfContext)
  return (
    <LandingMode.Provider value>
      <section aria-label={label} className="zl-landing">
        <div className="zl-canvas">
          <Greeting />
          {footer}
          {next}
          {!!shelf?.pins.length && (
            <section className="zl-pinned">
              <h2>常用工具</h2>
              <ToolGrid items={shelf.pins} />
            </section>
          )}
          {children}
          {suggestions && (
            <details className="zl-extra">
              <summary>更多学习操作</summary>
              {suggestions}
            </details>
          )}
        </div>
      </section>
    </LandingMode.Provider>
  )
}

function Tile({
  title,
  subtitle,
  error = false,
}: {
  title: string
  subtitle: string
  error?: boolean
}) {
  return (
    <>
      <i aria-hidden />
      <span>
        <strong>{title}</strong>
        <small role={error ? 'alert' : undefined}>{subtitle}</small>
      </span>
      <ChevronRight size={16} />
    </>
  )
}

export function LaunchCards({ actions, review, training, deadline, busy, error }: Props) {
  const shelf = useContext(ShelfContext)
  const classroom = shelf?.tools.some(tool => tool.id === 'classroom')
  const port = useContext(CurrentCourse)
  const course = port?.current
  const resume = useLastClassroom(!!classroom)
  const choices: Action[] = resume ? [resume, ...actions] : actions
  const primary = choices[0]
  const reviewTitle = busy ? '加载中…' : error ? '重试' : review.label
  const materials = course?.links.filter(item => !item.unavailable) || []
  const fallback = materials.length ? '课程资料' : '添加课程资料'
  const content = (
    <>
      <i>
        <BookOpen size={32} />
      </i>
      <span>
        <small>
          {course?.course} {course?.term}
        </small>
        <strong>
          {primary?.title ||
            (materials.length
              ? materials[0].filename.replace(/^[a-f0-9]{12}-/i, '')
              : '上传讲义，开始课程学习')}
        </strong>
      </span>
      <b>
        <Play size={15} />
        {primary?.label || fallback}
      </b>
    </>
  )
  return (
    <nav aria-label="接下来做什么" className="zl-next">
      <div className="zl-tiles">
        {classroom && (
          <a href="#classroom" className="zl-classroom" aria-label="AI 互动课堂">
            <Tile title="AI 互动课堂" subtitle="把难点讲明白" />
          </a>
        )}
        <button type="button" className="zl-practice" disabled={!training} onClick={training}>
          <Tile title="刷题练习" subtitle={training ? '巩固所学知识' : '当前暂不可用'} />
        </button>
        <button
          type="button"
          data-next-action
          className="zl-review"
          disabled={busy}
          onClick={review.run}
          aria-label={reviewTitle}
        >
          <Tile
            title={error || busy ? reviewTitle : '今日复习'}
            subtitle={review.title}
            error={error}
          />
        </button>
      </div>
      <div className="zl-row">
        <h2>继续学习</h2>
        <a href="#courses">
          全部课程 <ChevronRight size={14} />
        </a>
      </div>
      {primary?.href ? (
        <a className="zl-continue" href={primary.href}>
          {content}
        </a>
      ) : (
        (primary || course) && (
          <button
            className="zl-continue"
            type="button"
            disabled={(!primary || !!resume) && (port?.busy || port?.locked)}
            onClick={primary?.run ?? (() => port?.open('materials'))}
          >
            {content}
          </button>
        )
      )}
      {choices.slice(1).map(action =>
        action.href ? (
          <a className="zl-task" key={action.label} href={action.href}>
            {action.title} · {action.label}
          </a>
        ) : (
          <button type="button" className="zl-task" key={action.label} onClick={action.run}>
            {action.title} · {action.label}
          </button>
        )
      )}
      {deadline && (
        <a href={deadline.href} className="zl-task">
          {deadline.title}
        </a>
      )}
    </nav>
  )
}
