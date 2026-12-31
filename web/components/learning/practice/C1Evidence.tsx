'use client'

import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Drill, Session } from '@/lib/course-library'

const btn = 'rounded-lg border border-border bg-background px-3 py-2 text-sm hover:bg-muted'
const subdued = 'text-xs leading-5 text-muted-foreground'
const date = (ms: number, locale: string) =>
  new Date(ms).toLocaleString(locale, { timeZone: 'Asia/Shanghai', hour12: false })

function nextStep(row: Drill) {
  if (row.reason === 'source_invalid') return 'source'
  if (row.reason === 'too_soon') return 'wait'
  if (row.reason === 'reviewed_later') return 'retry'
  if (row.pending_review) return 'review'
  if (row.eligible && row.grade === 'correct') return 'passed'
  if (row.grade === 'incorrect') return 'correct'
  return 'retry'
}

export function C1Progress({
  session,
  goal,
}: {
  session: Pick<Session, 'objectives'>
  goal: string
}) {
  const { t, i18n } = useTranslation()
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {Object.entries(session.objectives ?? {})
        .filter(([key]) => (goal ? goal === key : ['binary', 'stack'].includes(key)))
        .map(([key, info]) => (
          <section key={key} className="rounded-lg border border-border bg-card p-3">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <strong>
                {t(
                  key === 'binary'
                    ? 'study.topicBinary'
                    : key === 'stack'
                      ? 'study.topicStack'
                      : 'study.' + key
                )}
              </strong>
              <span className={subdued}>
                {t('c1.proven')} {info.conditions.length} / 3 · {info.days} {t('c1.days')}
              </span>
            </div>
            <p className={subdued}>
              {t(
                info.counterexample
                  ? 'c1.counter'
                  : info.multi_condition
                    ? 'c1.multi'
                    : 'c1.threshold'
              )}
            </p>
            {!!info.conditions.length && (
              <p>{info.conditions.map(k => t('study.' + k)).join(' · ')}</p>
            )}
            {!!info.unseen.length && (
              <p className={subdued}>
                {t('c1.unseenList')} · {info.unseen.map(k => t('study.' + k)).join(' / ')}
              </p>
            )}
            <p className={subdued}>
              {!info.unseen.length
                ? t('c1.exhausted')
                : info.next_ms === null
                  ? t('c1.begin')
                  : t('c1.earliest') +
                    ' ' +
                    date(Math.ceil(info.next_ms / 1000) * 1000, i18n.language)}
            </p>
          </section>
        ))}
    </div>
  )
}

export function Prompt({ row }: { row: Drill }) {
  const { t } = useTranslation()
  const item = row.item
  if (item.prompt)
    return (
      <p>
        {item.prompt} {t('study.integerOnly')}
      </p>
    )
  return item.array ? (
    <p>
      {t(item.rule ? 'c1.prompt.' + item.rule : 'study.binary')}{' '}
      <code>[{item.array.join(', ')}]</code> · {t('study.target')} = {item.target}
    </p>
  ) : (
    <p>
      {item.rule === 'pops'
        ? '从空栈开始，按顺序写出每一次 pop() 的返回值，用逗号分隔。空栈弹出写 EMPTY。'
        : t('study.stack')}{' '}
      {item.capacity && t('study.capacity')} <code>{item.ops}</code>
    </p>
  )
}

type Props = {
  session: Session
  preview: (row: Drill) => ReactNode
  update: (action: string, row: Drill, reason?: string) => void
}
export function C1Evidence({ session, preview, update }: Props) {
  const { t, i18n } = useTranslation()
  const [selected, setSelected] = useState('')
  const history = session.history ?? []
  const current = history.find(r => r.id === selected) ?? history[0] ?? session.last
  if (!current) return null
  return (
    <div className="min-w-0 space-y-2 rounded-xl border border-border bg-card p-3 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-center gap-2">
        <strong>{t('c1.record')}</strong>
        {history.length > 1 && (
          <select
            className={btn + ' min-w-0 max-w-full flex-1'}
            aria-label={t('c1.history')}
            value={current.id}
            onChange={e => setSelected(e.target.value)}
          >
            {history.map(r => (
              <option key={r.id} value={r.id}>
                {date(r.opened, i18n.language)} · {t('study.' + r.condition)} ·{' '}
                {t('c1.role.' + r.role)}
              </option>
            ))}
          </select>
        )}
      </div>
      <Attempt
        key={current.id + ':' + current.revision}
        row={current}
        session={session}
        preview={preview}
        update={update}
      />
      {session.evidence_counts && (
        <p className={subdued}>{t('c1.counts', session.evidence_counts)}</p>
      )}
    </div>
  )
}

function Attempt({ row, session, preview, update }: Props & { row: Drill }) {
  const { t, i18n } = useTranslation()
  const [mode, setMode] = useState('')
  const [reason, setReason] = useState('grading')
  const closed = row.status === 'closed'
  const solution = session.explanation?.id === row.id ? session.explanation : null
  const objective = row.goal ? session.objectives?.[row.goal] : undefined
  const next = nextStep(row)
  const exhausted = objective?.unseen.length === 0 && next !== 'review' && next !== 'source'
  const grade = !closed
    ? row.status === 'expired'
      ? 'c2.ended'
      : 'c2.skipped'
    : row.grade === 'correct'
      ? 'study.correct'
      : row.grade === 'incorrect'
        ? 'study.incorrect'
        : 'c1.grade.' + (row.grade ?? 'unknown')
  return (
    <>
      <div className="space-y-1 rounded-lg bg-muted/50 p-3" role="status">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <strong className="text-base">{t(grade)}</strong>
          <span className={subdued}>
            {t('study.' + row.condition)} · {t('c1.role.' + row.role)}
          </span>
        </div>
        <p>{t(row.reason === 'assisted' ? 'study.assisted' : 'c1.reason.' + row.reason)}</p>
        <p className="text-sm font-medium text-primary">
          {t(exhausted ? 'c1.exhausted' : 'c1.next.' + next)}
        </p>
        {!exhausted && next === 'wait' && objective?.next_ms != null && (
          <p className={subdued}>
            {t('c1.earliest')} {date(Math.ceil(objective.next_ms / 1000) * 1000, i18n.language)}
          </p>
        )}
      </div>
      {row.appealed && row.appeal_reason && (
        <p className={subdued}>
          {t('c1.appealReason')} · {t('c1.category.' + row.appeal_reason)}
        </p>
      )}
      <details className="space-y-2">
        <summary className="cursor-pointer text-sm font-medium">
          {t('Details')} · {t('study.' + row.condition)}
        </summary>
        <Prompt row={row} />
        {closed && (
          <p>
            {t('study.answer')} <code>{row.answer}</code>
          </p>
        )}
        {preview(row)}
      </details>
      {solution && (
        <div className="space-y-2 rounded-lg bg-muted/60 p-3">
          <strong>
            {t('study.solution')} <code>{solution.solution}</code>
          </strong>
          {row.role !== 'legacy' && i18n.exists('c1.why.' + row.condition) && (
            <p>{t('c1.why.' + row.condition)}</p>
          )}
          <ol className="list-inside list-decimal space-y-1 text-xs">
            {solution.steps.map((step, i) => (
              <li key={i}>
                <code>{step}</code>
              </li>
            ))}
          </ol>
        </div>
      )}
      {closed && (
        <div className="flex flex-wrap gap-2">
          {!solution && (
            <button className={btn} onClick={() => update('explain', row)}>
              {t('c1.explain')}
            </button>
          )}
          {!row.withdrawn && (
            <>
              {!row.helped && (
                <button className={btn} onClick={() => setMode('report')}>
                  {t('study.report')}
                </button>
              )}
              {row.appealed ? (
                <button className={btn} onClick={() => update('cancel_appeal', row)}>
                  {t('c1.cancelAppeal')}
                </button>
              ) : (
                <button className={btn} onClick={() => setMode('appeal')}>
                  {t('c1.appeal')}
                </button>
              )}
              <button className={btn} onClick={() => setMode('withdraw')}>
                {t('c1.withdraw')}
              </button>
            </>
          )}
        </div>
      )}
      {closed && !solution && <p className={subdued}>{t('c1.resetNote')}</p>}
      {mode && (
        <div className="space-y-2 rounded-lg bg-muted p-3">
          <p>{t('c1.confirm.' + mode)}</p>
          {mode === 'appeal' && (
            <label className="block">
              {t('c1.appealReason')}{' '}
              <select className={btn} value={reason} onChange={e => setReason(e.target.value)}>
                {['grading', 'ambiguous', 'other'].map(k => (
                  <option key={k} value={k}>
                    {t('c1.category.' + k)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="flex gap-2">
            <button
              className={btn}
              onClick={() => update(mode, row, mode === 'appeal' ? reason : undefined)}
            >
              {t('c1.send.' + mode)}
            </button>
            <button className={btn} onClick={() => setMode('')}>
              {t('study.cancel')}
            </button>
          </div>
        </div>
      )}
      <details className={subdued}>
        <summary className="cursor-pointer">
          {t('c1.timeline')} · {t(row.reviewed ? 'c1.approved' : 'c1.unapproved')}
        </summary>
        <p className="break-all">
          {row.slot} · {t('c1.version')} {row.item_version ?? 1} · {row.rule_version} ·{' '}
          {t('c1.revision')} {row.revision}
        </p>
        <ol>
          {row.timeline?.map((ev, i) => (
            <li key={i}>
              {date(ev.at, i18n.language)} · {t('c1.event.' + ev.kind)}
            </li>
          ))}
        </ol>
      </details>
    </>
  )
}
