'use client'

import { useTranslation } from 'react-i18next'
import type { Session } from '@/lib/course-library'

const subtle = 'text-xs leading-5 text-muted-foreground'
const btn =
  'rounded-lg border border-border bg-background px-3 py-2 hover:bg-muted disabled:opacity-50'
const main = 'rounded-lg bg-primary px-4 py-2 font-medium text-primary-foreground hover:opacity-90'

const deferredReasons = new Set(['deferred', 'dependency', 'tooLong', 'conflicting', 'reduced'])

function disposition(before: number | null, after: number | null, reason: string) {
  if (after === null) return deferredReasons.has(reason) ? 'deferred' : 'removed'
  if (before === null) return 'added'
  return after > before ? 'later' : 'retained'
}

function Comparison({ comparison }: { comparison: NonNullable<Session['comparison']> }) {
  const { t } = useTranslation()
  const {
    trigger,
    condition,
    before_total,
    after_total,
    before_budget,
    remaining,
    budget,
    tasks,
    applied,
  } = comparison
  const changes = new Map<string, number>()
  for (const { before, after, reason } of tasks) {
    if (before === after) continue
    const kind =
      before !== null && after !== null
        ? 'c2.reordered'
        : 'c2.disposition.' + disposition(before, after, reason)
    changes.set(kind, (changes.get(kind) ?? 0) + 1)
  }
  return (
    <section
      className="space-y-2 rounded-lg border border-border p-3"
      aria-label={t('c2.comparison')}
    >
      <p>
        <strong>{t('c2.comparison')}</strong> · {t(applied ? 'c2.applied' : 'c2.proposed')}
      </p>
      <p>{t('c2.trigger.' + trigger, { task: condition ? t('study.' + condition) : '' })}</p>
      <p className={subtle}>
        {t('c2.comparisonBudget', { before_total, after_total, remaining, budget })}
      </p>
      {before_budget !== undefined && before_budget !== budget && (
        <p className={subtle}>{t('c2.remainingChange', { before_budget, budget })}</p>
      )}
      <p className="text-sm">
        {changes.size
          ? Array.from(changes, ([kind, count]) => t(kind) + ' ' + count).join(' · ')
          : t('c2.same')}
      </p>
      {!!tasks.length && (
        <details>
          <summary className="cursor-pointer text-sm font-medium">
            {t('Details')} · {tasks.length}
          </summary>
          <ul className="mt-2 space-y-2">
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
        </details>
      )}
    </section>
  )
}

type PlanChanges = Pick<
  Session,
  | 'comparison'
  | 'plan'
  | 'diff'
  | 'execution'
  | 'minimum'
  | 'is_exact'
  | 'retained'
  | 'candidates'
  | 'gains'
  | 'personal'
>

export function Changes({ session, newRound }: { session: PlanChanges; newRound: boolean }) {
  const { t } = useTranslation()
  const { diff, execution, minimum } = session
  const labels = (ids: string[]) => ids.map(k => t('study.' + k)).join(' → ')
  return (
    <div className="space-y-1 text-sm">
      {session.comparison && <Comparison comparison={session.comparison} />}
      {!!session.plan.length && (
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

export function TrainingPlan({
  session,
  newRound,
  preview,
  send,
}: {
  session: Session
  newRound: boolean
  preview: boolean
  send: (action: string, key?: string) => void
}) {
  const { t } = useTranslation()
  const { execution: run, diff } = session
  const primary = !run || preview || !run.startable.length
  const canSave =
    session.feasible &&
    !!session.plan.length &&
    (!run || preview || !!diff?.added.length || !!diff?.removed.length || diff?.reordered)
  return (
    <section className="space-y-2 rounded-xl border border-border bg-card p-3 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center justify-between gap-x-3">
        <strong>
          {t('study.total')} {session.plan.reduce((sum, k) => sum + session.minutes[k], 0)} /{' '}
          {session.budget} {t('study.unit')}
        </strong>
        {!run && <span className={subtle}>{t('study.unsaved')}</span>}
      </div>
      {run && !newRound && <p className="text-xs text-muted-foreground">{t('c2.rounding')}</p>}
      <Changes session={session} newRound={newRound} />
      {!session.plan.length && (
        <p>
          {t(
            session.conflict === 'EXAM_ENDED'
              ? 'c2.examEnded'
              : session.feasible
                ? 'study.none'
                : 'study.planConflict'
          )}
        </p>
      )}
      {!!session.blocked.length && <p>{t('study.prerequisite')}</p>}
      {!!Object.keys(session.omissions ?? {}).length && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">{t('study.omissions')}</summary>
          <ul className="mt-1 space-y-1">
            {Object.entries(session.omissions).map(([key, reason]) => (
              <li key={key}>
                {t('study.' + key)} · {t('study.' + reason)}
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="flex flex-wrap gap-2">
        {canSave && (
          <button className={primary ? main : btn} onClick={() => send('save')}>
            {t(run ? (newRound ? 'c2.confirmNew' : 'c2.confirm') : 'study.savePlan')}
          </button>
        )}
        {preview && run && (
          <button className={btn} onClick={() => send('resume')}>
            {t('c2.keep')}
          </button>
        )}
        {!run && !!session.plan.length && (
          <p className="w-full text-xs text-muted-foreground">{t('c2.free')}</p>
        )}
        {!run &&
          session.plan.map((key, i) => (
            <button
              className={btn}
              key={key}
              onClick={() => void send('start', key)}
              disabled={!session.feasible || session.blocked.includes(key)}
            >
              {i + 1}. {t('study.' + key)}
            </button>
          ))}
      </div>
    </section>
  )
}
