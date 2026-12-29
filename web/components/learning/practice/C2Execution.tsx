'use client'

import { type ReactNode, useEffect, useEffectEvent, useId, useState } from 'react'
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
        <strong className="block text-2xl tracking-tight" role="timer" aria-label={t('c2.remaining')} aria-live="off">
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
  children?: ReactNode
}

export function C2Execution(props: ExecutionProps) {
  const run = props.session.execution
  if (!run) return props.children ?? null
  const key = [
    run.revision,
    run.state,
    run.spent_ms,
    run.window_ms,
    run.remaining_ms,
    run.deadline_remaining_ms,
  ].join('-')
  return <TimedExecution key={key} {...props} run={run} />
}

function TimedExecution({
  session,
  send,
  busy,
  disabled,
  run,
  children,
}: ExecutionProps & { run: Execution }) {
  const { t } = useTranslation()
  const [elapsed, setElapsed] = useState(0)
  const tasksId = useId()
  const active = run.state === 'running' || run.state === 'paused'
  const ticking = active || run.state === 'ready'
  const deadline = run.deadline_remaining_ms ?? Infinity
  const limit = Math.min(
    run.window_ms ?? Infinity,
    deadline,
    run.state === 'running' ? run.remaining_ms : Infinity
  )
  const expired = ticking && elapsed >= limit
  const left = Math.min(
    run.remaining_ms - (run.state === 'running' ? elapsed : 0),
    deadline - elapsed
  )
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
  const canStart = (key: string) =>
    run.state === 'ready' &&
    !expired &&
    !run.source_invalid &&
    !run.blocked.includes(key) &&
    run.startable.includes(key) &&
    session.minutes[key] * 60000 <= left
  const first = disabled ? undefined : session.saved.find(canStart)
  return (
    <section
      className="min-w-0 space-y-3 rounded-xl border border-border bg-muted/30 p-3"
      aria-label={t('c2.title')}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {t('c2.title')} · {t('c2.' + (expired ? 'ended' : run.state))}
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
      {expired && active ? (
        <p role="status">
          {t('c2.ended')} · {t('study.resume')}
        </p>
      ) : active ? (
        <>
          <p className={subtle}>
            {t('study.' + run.condition)} · {t('c2.limit')}
          </p>
          {unavailable && <p role="alert">{t('c2.lost')}</p>}
          <div className="flex flex-wrap gap-2">
            {run.state === 'running' ? (
              <button className={btn} onClick={() => send('pause')}>
                {t('c2.pause')}
              </button>
            ) : (
              <button className={primary} disabled={unavailable} onClick={() => send('continue')}>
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
              <div
                key={key}
                className="flex flex-wrap items-center gap-2 border-t border-border pt-2"
              >
                <span className="min-w-0 flex-[1_1_9rem] text-sm [overflow-wrap:anywhere]">
                  {i + 1}. {t('study.' + key)}
                  <span id={tasksId + '-' + key} className={'block ' + subtle}>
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
                  className={first === key ? primary : btn}
                  aria-label={t('c2.begin') + ' · ' + t('study.' + key)}
                  aria-describedby={tasksId + '-' + key}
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
      {(!active || (run.state === 'running' && !expired && !unavailable)) && children}
    </section>
  )
}
