'use client'

import { useEffect, useEffectEvent, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Execution, Session } from '@/lib/course-library'

const btn =
  'rounded-lg border border-border bg-background px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const primary =
  'rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50'
const subtle = 'text-xs leading-5 text-muted-foreground'
type Send = (action: string, condition?: string) => void

function duration(ms: number, roundUp = false) {
  const seconds = (roundUp ? Math.ceil : Math.floor)(Math.max(0, ms) / 1000)
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')
}

function Clock({ run, elapsed, left }: { run: Execution; elapsed: number; left: number }) {
  const { t } = useTranslation()
  const running = run.state === 'running'
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 tabular-nums">
      <div>
        <span className={subtle}>{t('c2.remaining')}</span>
        <strong className="block text-2xl tracking-tight" role="timer">
          {duration(left, true)}
        </strong>
      </div>
      <div>
        <span className={subtle}>{t('c2.spent')}</span>
        <span className="block">{duration(run.spent_ms + (running ? elapsed : 0))}</span>
      </div>
      <div>
        <span className={subtle}>{t('c2.total')}</span>
        <span className="block">
          {run.total} {t('study.unit')}
        </span>
      </div>
      {run.window_ms !== null && (run.state === 'paused' || run.window_ms < run.remaining_ms) && (
        <div>
          <span className={subtle}>{t('c2.window')}</span>
          <span className="block">{duration(run.window_ms - elapsed, true)}</span>
        </div>
      )}
    </div>
  )
}

type ExecutionProps = {
  session: Pick<Session, 'active' | 'execution' | 'minutes' | 'saved'>
  send: Send
  busy: boolean
  disabled: boolean
}

export function C2Execution(props: ExecutionProps) {
  const run = props.session.execution
  if (!run) return null
  const key = [run.revision, run.state, run.spent_ms, run.window_ms, run.remaining_ms, run.deadline_remaining_ms].join('-')
  return <TimedExecution key={key} {...props} run={run} />
}

function TimedExecution({ session, send, busy, disabled, run }: ExecutionProps & { run: Execution }) {
  const { t } = useTranslation()
  const [elapsed, setElapsed] = useState(0)
  const active = run.state === 'running' || run.state === 'paused'
  const ticking = active || run.state === 'ready'
  const deadline = run.deadline_remaining_ms ?? Infinity
  const limit = Math.min(run.window_ms ?? Infinity, deadline)
  const expired = ticking && elapsed >= limit
  const left = Math.min(run.remaining_ms - (run.state === 'running' ? elapsed : 0), deadline - elapsed)
  const sync = useEffectEvent(() => {
    if (busy || (!active && disabled)) return false
    send('resume')
    return true
  })
  useEffect(() => {
    if (!ticking || !Number.isFinite(limit)) return
    const origin = performance.now()
    const timer = window.setInterval(() => {
      const delta = performance.now() - origin
      setElapsed(Math.min(delta, limit))
      if (delta >= limit && sync()) window.clearInterval(timer)
    }, 500)
    const refresh = () => {
      if (!document.hidden) sync()
    }
    document.addEventListener('visibilitychange', refresh)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [limit, ticking])
  const labels = (ids: string[]) => ids.map(k => t('study.' + k)).join('、')
  const unavailable = run.source_invalid || run.blocked.includes(run.condition)
  const canStart = (key: string) => !expired && run.startable.includes(key) && session.minutes[key] * 60000 <= left
  return (
    <section
      className="min-w-0 space-y-3 rounded-xl border border-border bg-muted/30 p-3"
      aria-label={t('c2.title')}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {t('c2.title')} · {t('c2.' + (expired && !active ? 'ended' : run.state))}
        </strong>
        <span className={subtle}>
          {t('c2.done')} {run.completed.length} /{' '}
          {run.completed.length + run.skipped.length + session.saved.length}
        </span>
      </div>
      <Clock run={run} elapsed={elapsed} left={left} />
      {!!run.completed.length && (
        <p className={subtle}>
          {t('c2.done')} · {labels(run.completed)}
        </p>
      )}
      {!!run.skipped.length && (
        <p className={subtle}>
          {t('c2.skipped')} · {labels(run.skipped)}
        </p>
      )}
      {active ? (
        <>
          <p className={subtle}>
            {t('study.' + run.condition)} · {t('c2.limit')}
          </p>
          {unavailable && <p role="alert">{t('c2.lost')}</p>}
          <div className="flex flex-wrap gap-2">
            {run.state === 'running' ? (
              <button className={btn} disabled={expired} onClick={() => send('pause')}>
                {t('c2.pause')}
              </button>
            ) : (
              <button className={primary} disabled={unavailable || expired} onClick={() => send('continue')}>
                {t('c2.continue')}
              </button>
            )}
            {(run.state === 'paused' || unavailable) && (
              <button className={btn} onClick={() => send('skip')}>
                {t('study.skip')}
              </button>
            )}
          </div>
        </>
      ) : (
        !session.active && (
          <>
            {!!session.saved.length && (
              <p className={subtle} role="status">
                {t('study.saved')} · {session.saved.map(k => t('study.' + k)).join(' → ')}
              </p>
            )}
            {session.saved.map((key, i) => (
              <div key={key} className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 flex-1 text-sm">
                  {i + 1}. {t('study.' + key)}
                  <span className={'block ' + subtle}>
                    {session.minutes[key]} {t('study.unit')}
                    {!canStart(key) &&
                      ' · ' +
                        t(
                          run.source_invalid
                            ? 'study.unavailable'
                            : run.blocked.includes(key)
                              ? 'c2.blocked'
                              : 'study.tooLong'
                        )}
                  </span>
                </span>
                <button
                  className={primary}
                  aria-label={t('c2.begin') + ' · ' + t('study.' + key)}
                  disabled={disabled || !canStart(key)}
                  onClick={() => send('begin', key)}
                >
                  {t('c2.begin')}
                </button>
                <button
                  className={btn}
                  aria-label={t('study.skip') + ' · ' + t('study.' + key)}
                  disabled={disabled}
                  onClick={() => send('omit', key)}
                >
                  {t('study.skip')}
                </button>
              </div>
            ))}
            {run.state === 'finished' && <p className={subtle}>{t('c2.finishedNote')}</p>}
          </>
        )
      )}
    </section>
  )
}

const deferredReasons = new Set(['deferred', 'dependency', 'tooLong', 'conflicting', 'reduced'])

function disposition(before: number | null, after: number | null, reason: string) {
  if (after === null) return deferredReasons.has(reason) ? 'deferred' : 'removed'
  if (before === null) return 'added'
  return after > before ? 'later' : 'retained'
}

function Comparison({ comparison }: { comparison: NonNullable<Session['comparison']> }) {
  const { t } = useTranslation()
  const { trigger, condition, before_total, after_total, before_budget, remaining, budget, tasks, applied } = comparison
  return (
    <section className="space-y-2 rounded-lg border border-border p-3" aria-label={t('c2.comparison')}>
      <p><strong>{t('c2.comparison')}</strong> · {t(applied ? 'c2.applied' : 'c2.proposed')}</p>
      <p>{t('c2.trigger.' + trigger, { task: condition ? t('study.' + condition) : '' })}</p>
      <p className={subtle}>{t('c2.comparisonBudget', { before_total, after_total, remaining, budget })}</p>
      {before_budget !== undefined && before_budget !== budget && (
        <p className={subtle}>{t('c2.remainingChange', { before_budget, budget })}</p>
      )}
      <ul className="space-y-2">
        {tasks.map(({ condition: key, minutes, before, after, reason }) => (
          <li key={key}>
            <strong>{t('study.' + key)}</strong> · {minutes} {t('study.unit')} ·{' '}
            {t('c2.disposition.' + disposition(before, after, reason))}
            <p className={subtle}>
              {t('c2.positions', { before: before ?? '—', after: after ?? '—' })} ·{' '}
              {t(after === null ? 'study.' + reason : 'c2.selection.' + reason)}
            </p>
          </li>
        ))}
      </ul>
    </section>
  )
}

type PlanChanges = Pick<Session,
  'comparison' | 'plan' | 'diff' | 'execution' | 'minimum' | 'is_exact' | 'retained' |
  'candidates' | 'gains' | 'personal'
>

export function Changes({ session, newRound }: { session: PlanChanges; newRound: boolean }) {
  const { t } = useTranslation()
  const { diff, execution, minimum } = session
  const labels = (ids: string[]) => ids.map(k => t('study.' + k)).join(' → ')
  return (
    <div className="space-y-1 text-sm">
      {session.comparison && <Comparison comparison={session.comparison} />}
      {!session.comparison && !!session.plan.length && (
        <p>
          <strong>{t('c2.proposed')}</strong> · {labels(session.plan)}
        </p>
      )}
      {!session.comparison && execution && diff && (
        <div className={subtle}>
          {newRound && <p>{t('c2.resetNote')}</p>}
          {!!diff.added.length && (
            <p>
              {t('c2.added')} · {labels(diff.added)}
            </p>
          )}
          {!!diff.removed.length && (
            <p>
              {t('c2.removed')} · {labels(diff.removed)}
            </p>
          )}
          {diff.reordered && <p>{t('c2.reordered')}</p>}
          {!diff.added.length && !diff.removed.length && !diff.reordered && <p>{t('c2.same')}</p>}
        </div>
      )}
      {!!minimum && (
        <p>
          {t('c2.minimum')} {minimum} {t('study.unit')}
        </p>
      )}
      {session.is_exact === false && (
        <p>
          {t('c2.reduced')} {session.retained} / {session.candidates}
        </p>
      )}
      {!!session.gains && !!session.plan.length && (
        <details className={subtle}>
          <summary className="cursor-pointer">{t('c2.why')}</summary>
          <p>{t('c2.rule')}</p>
          {session.plan.map(k => (
            <p key={k}>
              {t('study.' + k)} · {t('c2.gain')} {session.gains?.[k]} ·{' '}
              {t(session.personal?.includes(k) ? 'c2.personal' : 'c2.template')}
            </p>
          ))}
        </details>
      )}
    </div>
  )
}
