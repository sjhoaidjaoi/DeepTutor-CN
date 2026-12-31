'use client'

import { useContext, useEffect, useId, useState, type ReactNode } from 'react'
import { StudyActivity } from './StudyActivity'
import { HomeSurface } from './toolNavigation'
import { DailyReviewContext, ReviewSurface, type DailyReview } from './DailyReviewContext'
import { useSearchParams } from 'next/navigation'
import { activeWorkspaceId, workspaceIdOf } from '@/lib/workspace-scope'
import { useDailyReview } from './useDailyReview'
import { questionBankRoute } from '@/lib/learning-routes'
import Link from 'next/link'
import { useTranslation } from 'react-i18next'
import { ArrowRight, Check, ChevronDown, FileUp, Loader2, Library } from 'lucide-react'
import { LearningShell, LearningErrorState } from '../LearningShell'
import { useCreateRequest } from '../create-request'
import { PracticeSession } from './PracticeSession'
import { PracticeImport } from './PracticeImport'
import { PracticeInsights } from './PracticeInsights'
import { CourseQuestions } from './CourseQuestions'

export function ReviewHome() {
  const search = useSearchParams()
  const workspace = workspaceIdOf(new URLSearchParams(search.toString())) ?? activeWorkspaceId()
  return <WorkspaceReview key={workspace} workspace={workspace} />
}

function WorkspaceReview({ workspace }: { workspace: string }) {
  const daily = useDailyReview()
  const inline = useContext(HomeSurface)
  const [saving, setSaving] = useState(false)
  const { summary, session } = daily
  const publish = useContext(StudyActivity)?.publish
  useEffect(() => {
    publish?.(summary)
    return () => publish?.(undefined)
  }, [publish, summary])
  const [revision, setRevision] = useState(0)
  const [importing, setImporting] = useState(false)
  const [importNotice, setNotice] = useState('')
  useCreateRequest(() => setImporting(true))
  const completed = () => {
    daily.finish()
    setRevision(value => value + 1)
  }
  const sessionView = session && (
    <PracticeSession questions={session} onClose={completed} onSaving={setSaving} />
  )
  const home = (
    <ReviewContent
      workspace={workspace}
      daily={daily}
      sessionView={sessionView}
      revision={revision}
      importing={importing}
      setImporting={setImporting}
      importNotice={importNotice}
      onImported={message => {
        setNotice(message)
        setRevision(value => value + 1)
        void daily.refresh()
      }}
    />
  )
  if (inline && !importing) {
    return (
      <DailyReviewContext.Provider
        value={{ ...daily, sessionView, saving, closeSession: completed }}
      >
        <CourseQuestions review={home} />
      </DailyReviewContext.Provider>
    )
  }
  return summary && !session && !importing ? <CourseQuestions review={home} /> : home
}

function ReviewContent({
  workspace,
  daily,
  sessionView,
  revision,
  importing,
  setImporting,
  importNotice,
  onImported,
}: {
  workspace: string
  daily: DailyReview
  sessionView: ReactNode
  revision: number
  importing: boolean
  setImporting: (value: boolean) => void
  importNotice: string
  onImported: (message: string) => void
}) {
  const { t } = useTranslation()
  const surface = useContext(ReviewSurface)
  const embedded = surface !== 'page'
  const locked = surface === 'locked'
  const [panelImport, setPanelImport] = useState(false)
  const toggleImport = embedded ? setPanelImport : setImporting
  const { summary, starting, start } = daily
  const error = daily.summaryError || daily.queueError
  const notice = daily.notice || importNotice
  const reasonId = useId()
  const reason = locked
    ? '请先结束当前训练，再开始今日复习。'
    : panelImport || importing
      ? t('Close import')
      : starting || (!summary && !error)
        ? t('Loading…')
        : !summary?.due && !error && !notice
          ? t('You are caught up. Come back when your next reviews are due.')
          : ''
  const action = (
    <button
      type="button"
      data-review-import
      disabled={starting}
      onClick={() => toggleImport(true)}
      className="inline-flex h-9 items-center gap-2 rounded-lg border border-border px-3 text-sm hover:bg-muted"
    >
      <FileUp size={15} />
      {t('Import questions')}
    </button>
  )
  const content = (
    <div data-study-review="" className={embedded ? 'space-y-4' : 'mt-7 space-y-6'}>
      {error && (
        <LearningErrorState
          message={error}
          onRetry={locked && daily.queueError ? undefined : () => void daily.retry()}
        />
      )}
      {notice && (
        <p id={reasonId+'-notice'} role="status" className="flex items-center gap-2 text-sm text-emerald-600">
          <Check size={16} />
          {notice}
        </p>
      )}
      {(importing || panelImport) && (
        <PracticeImport
          initialTarget="bank"
          onClose={() => toggleImport(false)}
          onImported={message => {
            toggleImport(false)
            onImported(message)
          }}
        />
      )}
      <section
        className="overflow-hidden rounded-2xl border border-border bg-card"
        aria-labelledby="review-today"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3 sm:px-6">
          <h2 id="review-today" className="text-sm font-semibold">
            {t("Today's review")}
          </h2>
          {embedded && action}
        </div>
        <div
          className={
            'flex flex-col justify-between gap-4 sm:flex-row sm:items-center ' +
            (embedded ? 'p-4 sm:px-6' : 'px-6 py-8 sm:px-8')
          }
        >
          <div>
            <div id={reasonId+'-count'} className="flex items-baseline gap-3">
              <span
                className={
                  'font-semibold tracking-tight tabular-nums ' +
                  (embedded ? 'text-3xl' : 'text-5xl')
                }
              >
                {summary?.due ?? '—'}
              </span>
              <span className="text-sm text-muted-foreground">{t('Ready to review')}</span>
            </div>
            {!embedded && (
              <p className="mt-4 max-w-md text-sm leading-6 text-muted-foreground">
                {t('Mastered questions leave this round and return when your next review is due.')}
              </p>
            )}
            {reason && (
              <p id={reasonId} className="mt-2 text-sm text-muted-foreground">
                {reason}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={() => void start()}
            data-review-start
            aria-describedby={reason ? reasonId : notice ? reasonId+'-notice' : reasonId+'-count'}
            disabled={
              locked || starting || !summary?.due || !!daily.notice || panelImport || importing
            }
            className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-primary px-6 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-40"
          >
            {starting ? <Loader2 size={16} className="animate-spin" /> : <ArrowRight size={16} />}
            {t("Start today's review")}
          </button>
        </div>
        <div className="grid grid-cols-3 divide-x divide-border border-t border-border bg-muted/20 px-2 py-4">
          {[
            ['Reviewed today', summary?.reviewed_today],
            ['Scheduled for later', summary ? summary.total - summary.due : undefined],
          ].map(([label, count]) => (
            <div key={String(label)} className="px-1 text-center sm:px-4">
              <span className="block text-lg font-medium tabular-nums">{count ?? '—'}</span>
              <span className="text-xs text-muted-foreground">{t(String(label))}</span>
            </div>
          ))}
          <Link
            href={questionBankRoute(undefined, workspace)}
            className="group px-1 text-center text-primary hover:underline sm:px-4"
          >
            <span className="block text-lg font-medium tabular-nums">{summary?.total ?? '—'}</span>
            <span className="inline-flex items-center gap-1 text-xs">
              <Library size={13} />
              {t('Manage question bank')}
            </span>
          </Link>
        </div>
      </section>
      <div className="flex flex-wrap items-center justify-between gap-3 px-1 text-xs text-muted-foreground">
        <p>{t('Recall first, then check. Forgotten questions come back in this round.')}</p>
      </div>

      <details className="group rounded-xl border border-border">
        <summary className="flex cursor-pointer list-none items-center justify-between px-5 py-4 text-sm font-medium">
          {t('Practice analytics')}
          <ChevronDown size={16} className="transition group-open:rotate-180" />
        </summary>
        <div className="px-4 pb-4">
          <PracticeInsights revision={revision} />
        </div>
      </details>
    </div>
  )
  if (embedded) return content
  return (
    <LearningShell
      title={t('Practice')}
      subtitle={t('A little recall today. Remember more tomorrow.')}
      action={!sessionView && action}
    >
      {sessionView ? <div className="mt-8">{sessionView}</div> : content}
    </LearningShell>
  )
}
