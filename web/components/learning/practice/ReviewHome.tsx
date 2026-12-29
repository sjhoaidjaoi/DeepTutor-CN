'use client'

import { useContext, useState } from 'react'
import { HomeSurface } from './toolNavigation'
import { DailyReviewContext } from './DailyReviewContext'
import { useSearchParams } from 'next/navigation'
import { activeWorkspaceId, workspaceIdOf } from '@/lib/workspace-scope'
import { useDailyReview } from './useDailyReview'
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
  return <WorkspaceReview key={workspace} />
}

function WorkspaceReview() {
  const { t } = useTranslation()
  const daily = useDailyReview()
  const inline = useContext(HomeSurface)
  const [saving, setSaving] = useState(false)
  const { summary, session, starting, start, refresh } = daily
  const error = daily.summaryError || daily.queueError
  const [revision, setRevision] = useState(0)
  const [importing, setImporting] = useState(false)
  const [importNotice, setNotice] = useState('')
  const notice = daily.notice || importNotice
  useCreateRequest(() => setImporting(true))
  const completed = () => {
    daily.finish()
    setRevision(value => value + 1)
  }
  const sessionView = session && (
    <PracticeSession questions={session} onClose={completed} onSaving={setSaving} />
  )
  const home = (
    <LearningShell
      title={t('Practice')}
      subtitle={t('A little recall today. Remember more tomorrow.')}
      action={
        !session && (
          <button
            type="button"
            onClick={() => setImporting(true)}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-border px-3 text-sm hover:bg-muted"
          >
            <FileUp size={15} />
            {t('Import questions')}
          </button>
        )
      }
    >
      {session ? (
        <div className="mt-8">{sessionView}</div>
      ) : (
        <div className="mt-7 space-y-6">
          {error && <LearningErrorState message={error} onRetry={() => void daily.retry()} />}
          {notice && (
            <p role="status" className="flex items-center gap-2 text-sm text-emerald-600">
              <Check size={16} />
              {notice}
            </p>
          )}
          {importing && (
            <PracticeImport
              initialTarget="bank"
              onClose={() => setImporting(false)}
              onImported={message => {
                setNotice(message)
                setImporting(false)
                setRevision(value => value + 1)
                void refresh()
              }}
            />
          )}
          <section
            className="overflow-hidden rounded-2xl border border-border bg-card"
            aria-labelledby="review-today"
          >
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border px-6 py-4">
              <h2 id="review-today" className="text-sm font-semibold">
                {t("Today's review")}
              </h2>
            </div>
            <div className="flex flex-col justify-between gap-6 px-6 py-8 sm:flex-row sm:items-center sm:px-8">
              <div>
                <div className="flex items-baseline gap-3">
                  <span className="text-5xl font-semibold tracking-tight tabular-nums">
                    {summary?.due ?? '—'}
                  </span>
                  <span className="text-sm text-muted-foreground">{t('Ready to review')}</span>
                </div>
                <p className="mt-4 max-w-md text-sm leading-6 text-muted-foreground">
                  {t(
                    'Mastered questions leave this round and return when your next review is due.'
                  )}
                </p>
              </div>
              <button
                type="button"
                onClick={() => void start()}
                disabled={starting || !summary?.due || !!daily.notice}
                className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-primary px-6 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-40"
              >
                {starting ? (
                  <Loader2 size={16} className="animate-spin" />
                ) : (
                  <ArrowRight size={16} />
                )}
                {t("Start today's review")}
              </button>
            </div>
            <div className="grid grid-cols-3 divide-x divide-border border-t border-border bg-muted/20 px-2 py-4">
              {[
                ['Reviewed today', summary?.reviewed_today],
                ['Scheduled for later', summary ? summary.total - summary.due : undefined],
                ['Question Bank', summary?.total],
              ].map(([label, count]) => (
                <div key={String(label)} className="px-4 text-center">
                  <span className="block text-lg font-medium tabular-nums">{count ?? '—'}</span>
                  <span className="text-xs text-muted-foreground">{t(String(label))}</span>
                </div>
              ))}
            </div>
          </section>
          <div className="flex flex-wrap items-center justify-between gap-3 px-1 text-xs text-muted-foreground">
            <p>{t('Recall first, then check. Forgotten questions come back in this round.')}</p>
            <Link
              href="/space/questions"
              className="inline-flex items-center gap-1.5 text-foreground hover:underline"
            >
              <Library size={14} />
              {t('Manage question bank')}
              <ArrowRight size={13} />
            </Link>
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
      )}
    </LearningShell>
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
