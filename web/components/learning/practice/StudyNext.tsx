'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { HomeSurface } from './toolNavigation'
import { DailyReviewContext } from './DailyReviewContext'
import { NextAction } from './NextAction'
import { useContext, useEffect, useState } from 'react'
import { CalendarClock, FilePenLine, NotebookPen, PlayCircle } from 'lucide-react'
import { study, type CourseProgress } from '@/lib/course-library'
import { scopedUrl } from '@/lib/workspace-scope'
import { agendaTime } from '@/components/student/agenda'

type Summary = {
  drafts: number
  revisions: number
  deadline: { at: string; name: string } | null
}

const action =
  'inline-flex max-w-full items-center gap-1.5 rounded-md px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-2'

function planLabel(progress?: CourseProgress) {
  const queue = progress?.queue
  if (queue && ['ready', 'running', 'paused'].includes(queue.state) && queue.remaining > 0)
    return '复习计划 · 剩余 ' + queue.remaining + ' 项'
  if (progress?.needs_retest) return '查看复测安排 · ' + progress.needs_retest + ' 项'
  if (progress?.needs_review) return '查看待复习内容 · ' + progress.needs_review + ' 项'
}

export function StudyNext({
  workspace,
  progress,
  training,
  openBank,
}: {
  workspace: string
  progress?: CourseProgress
  training?: () => void
  openBank?: () => void
}) {
  const inline = useContext(HomeSurface)
  const daily = useContext(DailyReviewContext)
  const [loaded, setLoaded] = useState<{ workspace: string; summary: Summary }>()
  useEffect(() => {
    let sequence = 0
    function refresh() {
      const id = ++sequence
      study<Summary>(workspace, 'student/next').then(
        summary => {
          if (id === sequence) setLoaded({ workspace, summary })
        },
        () => {
          if (id === sequence) setLoaded(undefined)
        }
      )
    }
    refresh()
    window.addEventListener('focus', refresh)
    function resume() {
      if (!location.hash || location.hash === '#dialog') refresh()
    }
    if (inline) window.addEventListener('hashchange', resume)
    return () => {
      sequence++
      window.removeEventListener('focus', refresh)
      window.removeEventListener('hashchange', resume)
    }
  }, [workspace, inline])
  const label = training && planLabel(progress)
  const summary = loaded?.workspace === workspace ? loaded.summary : undefined
  const { drafts = 0, revisions = 0, deadline } = summary ?? {}
  const link = (hash: string) =>
    inline ? '#' + hash : scopedUrl('/learning/student#' + hash, workspace)
  const due = deadline && Number.isFinite(Date.parse(deadline.at)) ? deadline : null
  if (daily && openBank) {
    return (
      <NextAction
        daily={daily}
        plan={label}
        training={training}
        openBank={openBank}
        drafts={drafts}
        revisions={revisions}
        deadline={due}
        link={link}
      />
    )
  }
  if (!label && !drafts && !revisions && !due) return null
  return (
    <nav
      aria-label="继续学习"
      className="flex flex-wrap items-center justify-center gap-1 border-t border-border/60 pt-3 text-xs"
    >
      {label && (
        <button type="button" className={action} onClick={training}>
          <PlayCircle size={14} />
          {label}
        </button>
      )}
      {!!drafts && (
        <a className={action} href={link('exams')}>
          <FilePenLine size={14} />
          继续作答 · {drafts} 套
        </a>
      )}
      {!!revisions && (
        <a className={action} href={link('exams?tab=revise')}>
          <NotebookPen size={14} />
          写作与翻译 · {revisions} 篇待订正
        </a>
      )}
      {due && (
        <Tooltip inlineAnchor label={due.name}>
          <a className={action} href={link('schedule?day=' + encodeURIComponent(due.at))}>
            <CalendarClock size={14} className="shrink-0 text-amber-600" />
            <span className="truncate">{due.name}</span>
            <span className="shrink-0">{agendaTime(due.at)} 截止</span>
          </a>
        </Tooltip>
      )}
    </nav>
  )
}
