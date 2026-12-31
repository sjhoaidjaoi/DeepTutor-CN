'use client'

import { useId, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

const input = 'mt-1 block min-w-0 w-full rounded-lg border border-border bg-background px-3 py-2'
const button =
  'rounded-lg border border-border bg-background px-3 py-2 hover:bg-muted disabled:opacity-50'
const topics = ['binary', 'stack', 'calculus', 'linear', 'physics']

type Settings = {
  citation: string
  goal: string
  minutes: number
  deadline: string
  newRound: boolean
}

type Props = {
  values: Settings
  change: (patch: Partial<Settings>) => void
  sources: { id: string; label: string }[]
  sourceSelect: Ref<HTMLSelectElement>
  invalid: boolean
  saved: boolean
  expanded: boolean
  needsPlan: boolean
  toggle: () => void
  send: (action: 'plan' | 'resume') => void
}

export function TrainingSettings({
  values,
  change,
  sources,
  sourceSelect,
  invalid,
  saved,
  expanded,
  needsPlan,
  toggle,
  send,
}: Props) {
  const { t } = useTranslation()
  const panel = useId()
  const { citation, goal, minutes, deadline, newRound } = values
  const source = sources.find(s => s.id === citation)
  const needsGoal = !!citation && !goal
  const badTime = !Number.isInteger(minutes) || minutes < 1 || minutes > 180
  const reason = invalid
    ? t('study.unavailable')
    : needsGoal
      ? t('study.pickGoal')
      : badTime
        ? t('study.minutes') + ' · 1–180'
        : ''
  const label = (key: string) =>
    t(
      key === 'binary' ? 'study.topicBinary' : key === 'stack' ? 'study.topicStack' : 'study.' + key
    )
  const fallback = citation ? t('study.pickGoal') : label('binary') + ' · ' + label('stack')
  return (
    <section className="min-w-0 space-y-3 rounded-xl border border-border bg-card p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {t('study.independent')} · {t('c2.title')}
        </strong>
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={panel}
          onClick={toggle}
          className="flex items-center gap-2 rounded-md px-2 py-1 text-sm text-primary hover:bg-muted"
        >
          {t('Settings')} <span aria-hidden>{expanded ? '−' : '+'}</span>
        </button>
      </div>
      {!expanded && (
        <p className="text-sm leading-6 [overflow-wrap:anywhere]">
          {citation ? (source?.label ?? t('study.unavailable')) : t('study.noSource')} ·{' '}
          {goal ? label(goal) : fallback}
          {' · '}
          {minutes || '—'} {t('study.unit')}
          {deadline && ' · ' + t('study.deadline') + ' ' + deadline.replace('T', ' ')}
        </p>
      )}
      <div id={panel} hidden={!expanded} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="min-w-0">
            {t('study.trainingSource')}
            <select
              className={input}
              ref={sourceSelect}
              value={citation}
              onChange={event => change({ citation: event.target.value })}
            >
              <option value="">{t('study.noSource')}</option>
              {citation && !source && (
                <option value={citation} disabled>
                  {t('study.unavailable')}
                </option>
              )}
              {sources.map(s => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
          <label className="min-w-0">
            {t('study.goal')}
            <select
              className={input}
              value={goal}
              required={!!citation}
              aria-invalid={needsGoal}
              onChange={event => change({ goal: event.target.value })}
            >
              <option value="">{fallback}</option>
              {topics.map(key => (
                <option key={key} value={key}>
                  {label(key)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {citation && (
          <p className="text-xs leading-5 text-muted-foreground">{t('study.sourceNote')}</p>
        )}
        <div className="grid items-end gap-3 sm:grid-cols-2">
          <div className="flex min-w-0 flex-wrap items-end gap-1.5">
            <label className="min-w-0 max-w-24 flex-[1_1_4.5rem]">
              {t('study.minutes')}
              <input
                className={input}
                type="number"
                min={1}
                max={180}
                aria-invalid={badTime}
                value={minutes || ''}
                onChange={event => change({ minutes: Number(event.target.value) })}
              />
            </label>
            {[10, 20, 30, 45].map(value => (
              <button
                key={value}
                type="button"
                aria-pressed={minutes === value}
                aria-label={value + ' ' + t('study.unit')}
                onClick={() => change({ minutes: value })}
                className="min-h-10 min-w-10 rounded-lg border border-border px-2 tabular-nums hover:bg-muted aria-pressed:border-primary aria-pressed:bg-primary/10 aria-pressed:text-primary"
              >
                {value}
              </button>
            ))}
          </div>
          <label className="min-w-0">
            {t('study.deadline')}
            <input
              className={input}
              type="datetime-local"
              value={deadline}
              onChange={event => change({ deadline: event.target.value })}
            />
          </label>
        </div>
        {saved && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={newRound}
              onChange={event => change({ newRound: event.target.checked })}
            />
            {t('c2.newRound')}
          </label>
        )}
      </div>
      {reason && (
        <p
          id={panel + '-reason'}
          role={badTime ? 'alert' : undefined}
          className="text-sm text-muted-foreground"
        >
          {reason}
        </p>
      )}
      {(expanded || needsPlan) && (
        <div className="flex flex-wrap gap-2">
          <button
            className={
              needsPlan
                ? 'rounded-lg bg-primary px-4 py-2 text-primary-foreground hover:opacity-90 disabled:opacity-50'
                : button
            }
            disabled={invalid || needsGoal || badTime}
            aria-describedby={reason ? panel + '-reason' : undefined}
            onClick={() => send('plan')}
          >
            {t('study.plan')}
          </button>
          <button className={button} onClick={() => send('resume')}>
            {t('study.resume')}
          </button>
        </div>
      )}
      {expanded && (
        <p className="text-xs leading-5 text-muted-foreground">{t('study.pilotNote')}</p>
      )}
    </section>
  )
}
