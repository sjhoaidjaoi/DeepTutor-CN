'use client'

import {
  useImperativeHandle,
  type Ref,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useTranslation } from 'react-i18next'
import { CourseAgents } from './CourseAgents'
import { C2Execution, Changes } from './C2Execution'
import { TrainingSettings } from './TrainingSettings'
import { TrainingAnswer } from './TrainingAnswer'
import { C1Progress, C1Evidence } from './C1Evidence'
import { study, type Session, type Drill } from '@/lib/course-library'

const reviewLabel = '近期自测有误，优先复习'
const algorithmGoals = ['binary', 'stack']
const btn =
  'rounded-lg border border-border bg-background px-3 py-2 disabled:opacity-50 hover:bg-muted'
const input = 'min-w-0 rounded-lg border border-border bg-background px-3 py-2'
type Source = { id: string; label: string; preview: ReactNode }
export type TrainingActions = {
  chooseBudget: (value: number) => void
  chooseReference: (id: string, lesson?: { goal: string; minutes: number; focus?: string }) => void
}
export function CourseTraining({
  workspace,
  id,
  courseRevision,
  restoreTimer,
  actions,
  onProgress,
  sources = [],
}: {
  workspace: string
  id: string
  courseRevision?: number
  restoreTimer?: boolean
  actions?: Ref<TrainingActions>
  onProgress?: (value: Session) => void
  sources?: Source[]
}) {
  const { t } = useTranslation()
  const [session, setSession] = useState<Session>()
  const [editing, setEditing] = useState(true)
  const [minutes, setMinutes] = useState(15)
  const [deadline, setDeadline] = useState('')
  const [prefs, setPrefs] = useState<Record<string, string>>({})
  const [answer, setAnswer] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [newRound, setNewRound] = useState(false)
  const [preview, setPreview] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [goal, setGoal] = useState('')
  const [citation, setCitation] = useState('')
  const retry = useRef({ key: '', id: '' })
  const restore = useEffectEvent(() => {
    if (!busy && !session && !dirty) void send('resume')
  })
  useEffect(() => {
    if (!restoreTimer) return
    const timer = window.setTimeout(restore, 0)
    return () => window.clearTimeout(timer)
  }, [restoreTimer])
  const active = session?.active
  const run = session?.execution
  const masked =
    run?.state === 'paused' ||
    (!!run?.condition && (run.source_invalid || run.blocked.includes(run.condition)))
  const sourceSelect = useRef<HTMLSelectElement>(null)
  useImperativeHandle(actions, () => ({
    chooseBudget(value) {
      if (active || busy || restoreTimer || !Number.isInteger(value) || value < 3 || value > 180)
        return
      setEditing(true)
      setMinutes(value)
      setDirty(true)
    },
    chooseReference(value, lesson) {
      if (active || busy) return
      setCitation(value)
      if (lesson) {
        setGoal(lesson.goal)
        setMinutes(lesson.minutes)
        setPrefs(lesson.focus ? { [lesson.focus]: 'focus' } : {})
        setPreview(false)
        setNewRound(true)
      }
      setDirty(true)
      setError('')
      setEditing(true)
      window.requestAnimationFrame(() => sourceSelect.current?.focus())
    },
  }))
  const missing = !!citation && !sources.some(s => s.id === citation)
  const invalid =
    missing ||
    (!!citation && (error === 'study.invalidSource' || (!dirty && session?.source_invalid)))
  async function send(action: string, condition = '', row?: Drill, reason?: string) {
    setBusy(true)
    setError('')
    try {
      const keys = (kind: string) => Object.keys(prefs).filter(k => prefs[k] === kind)
      const payload = {
        action,
        goal,
        citation_id: citation,
        minutes:
          action === 'resume' && (!Number.isInteger(minutes) || minutes < 1 || minutes > 180)
            ? 15
            : minutes,
        focus: keys('focus'),
        exclude: keys('exclude'),
        locked: keys('locked'),
        deadline_ms: deadline ? new Date(deadline).getTime() : null,
        // A half-edited plan must not prevent corrections to earlier attempts.
        ...(row && session?.prefs ? session.prefs : {}),
        plan_revision: run?.revision,
        new_round: (action === 'plan' || action === 'save') && newRound,
        preview_id: action === 'save' ? session?.preview_id : undefined,
        condition,
        answer: action === 'submit' ? answer : '',
        attempt_id: row?.id ?? active?.id ?? '',
        base_revision: row?.revision,
        reason,
      }
      const readsPlan = action === 'resume' || action === 'plan'
      const key = JSON.stringify([workspace, id, payload])
      if (!readsPlan && key !== retry.current.key) retry.current = { key, id: crypto.randomUUID() }
      const requestId = readsPlan ? crypto.randomUUID() : retry.current.id
      const next = await study<Session>(workspace, 'courses/' + id + '/training', {
        ...payload,
        request_id: requestId,
      })
      if (next.active?.id !== active?.id) setAnswer('')
      if (action === 'resume' || action === 'save') setNewRound(false)
      if (readsPlan || action === 'save') {
        setEditing(!!next.source_invalid || (!next.plan.length && !next.saved.length))
      }
      if (row && preview) setDirty(true)
      setPreview(action === 'plan')
      if (
        action === 'resume' ||
        action === 'save' ||
        (next.execution && !row && action !== 'plan')
      ) {
        const restored = next.prefs
        setCitation(restored.citation_id || '')
        setGoal(restored.goal || '')
        setMinutes(restored.minutes)
        const date = restored.deadline_ms === null ? null : new Date(restored.deadline_ms)
        setDeadline(
          date
            ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
            : ''
        )
        setPrefs(
          Object.fromEntries(
            (['focus', 'exclude', 'locked'] as const).flatMap(kind =>
              restored[kind].map(k => [k, kind])
            )
          )
        )
      }
      if (!readsPlan && retry.current.id === requestId) retry.current = { key: '', id: '' }
      if (action === 'explain' && !next.explanation) setError('c1.retryExplain')
      setSession(next)
      onProgress?.(next)
      if (!row) setDirty(false)
    } catch (err) {
      if (!active) setEditing(true)
      setError(
        err instanceof Error && err.message === '410'
          ? 'study.invalidSource'
          : err instanceof Error && err.message === '409'
            ? 'study.stale'
            : 'cnStudy.error'
      )
    } finally {
      setBusy(false)
    }
  }
  return (
    <fieldset disabled={busy} className="min-w-0 space-y-3 border-t border-border pt-3">
      {!active && (
        <TrainingSettings
          values={{ citation, goal, minutes, deadline, newRound }}
          sources={sources}
          sourceSelect={sourceSelect}
          saved={!!run}
          invalid={!!invalid}
          expanded={editing}
          toggle={() => setEditing(!editing)}
          send={send}
          change={patch => {
            setDirty(true)
            if (patch.citation !== undefined) {
              setCitation(patch.citation)
              setError('')
            }
            if (patch.goal !== undefined) {
              const selected = patch.goal
              setGoal(selected)
              setPrefs(
                Object.fromEntries(
                  Object.entries(prefs).filter(([key]) => {
                    const topic = session?.goals?.[key]
                    return topic && (selected ? topic === selected : algorithmGoals.includes(topic))
                  })
                )
              )
            }
            if (patch.minutes !== undefined) setMinutes(patch.minutes)
            if (patch.deadline !== undefined) setDeadline(patch.deadline)
            if (patch.newRound !== undefined) setNewRound(patch.newRound)
          }}
        />
      )}
      {(error || invalid) && <p role="alert">{t(invalid ? 'study.invalidSource' : error)}</p>}
      {session && (
        <>
          {!active && (
            <C1Evidence
              session={session}
              update={(action, row, reason) => void send(action, '', row, reason)}
              preview={row => {
                const source = sources.find(s => s.id === row.citation_id)
                return row.source_invalid || (row.citation_id && !source) ? (
                  <p>{t('study.unavailable')}</p>
                ) : (
                  source?.preview
                )
              }}
            />
          )}
          {!active && <C1Progress session={session} goal={goal} />}
          <C2Execution
            session={session}
            busy={busy}
            disabled={dirty || newRound || !!(preview && run)}
            send={(action, key) => void send(action, key)}
          />
          {!run && (
            <p className="text-xs text-muted-foreground" role="status">
              {t('study.unsaved')}
            </p>
          )}
          {preview && run && !active && (
            <button className={btn} onClick={() => void send('resume')}>
              {t('c2.keep')}
            </button>
          )}
          {!active && (
            <>
              <div className="grid gap-2 md:grid-cols-2">
                {Object.entries(session.status)
                  .filter(([key]) =>
                    goal
                      ? session.goals[key] === goal
                      : !session.goals?.[key] || algorithmGoals.includes(session.goals[key])
                  )
                  .map(([key, status]) => (
                    <div
                      key={key}
                      className="flex items-center justify-between gap-2 rounded-lg bg-card p-2"
                    >
                      <span>
                        {t('study.' + key)}
                        {session.remediation?.includes(key) && (
                          <span className="ml-1 text-xs text-primary">
                            {session.reasons?.[key] ?? reviewLabel}
                          </span>
                        )}
                        {session.due?.includes(key) && (
                          <span className="ml-1 text-xs text-primary">{t('study.dueNow')}</span>
                        )}
                        <span className="block text-xs text-muted-foreground">
                          {t(
                            status === 'unseen' &&
                              session.history?.some(row => row.condition === key)
                              ? 'c1.seenNoSupport'
                              : 'study.' + status
                          )}{' '}
                          · {session.minutes[key]} {t('study.unit')}
                        </span>
                      </span>
                      <select
                        className={input}
                        aria-label={t('study.' + key)}
                        value={prefs[key] ?? 'normal'}
                        onChange={e => {
                          setEditing(true)
                          setPrefs({ ...prefs, [key]: e.target.value })
                          setDirty(true)
                        }}
                      >
                        {['normal', 'focus', 'locked', 'exclude'].map(v => (
                          <option value={v} key={v}>
                            {t('study.' + v)}
                          </option>
                        ))}
                      </select>
                    </div>
                  ))}
              </div>
              {invalid ? null : dirty ? (
                <p>{t('study.replan')}</p>
              ) : (
                <>
                  <p>
                    {t('study.total')}{' '}
                    {session.plan.reduce((sum, k) => sum + session.minutes[k], 0)} /{' '}
                    {session.budget} {t('study.unit')}
                  </p>
                  {run && !newRound && (
                    <p className="text-xs text-muted-foreground">{t('c2.rounding')}</p>
                  )}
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
                    {!!session.plan.length &&
                      (!run ||
                        preview ||
                        !!session.diff?.added.length ||
                        !!session.diff?.removed.length ||
                        session.diff?.reordered) && (
                        <button className={btn} onClick={() => void send('save')}>
                          {t(run ? (newRound ? 'c2.confirmNew' : 'c2.confirm') : 'study.savePlan')}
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
                          disabled={session.blocked.includes(key)}
                        >
                          {i + 1}. {t('study.' + key)}
                        </button>
                      ))}
                  </div>
                </>
              )}
            </>
          )}
          {active && !masked && (
            <TrainingAnswer
              active={active}
              answer={answer}
              setAnswer={setAnswer}
              sources={sources}
              send={send}
            />
          )}
        </>
      )}
      {active && (
        <button className={btn} onClick={() => void send('resume')}>
          {t('study.resume')}
        </button>
      )}
      {courseRevision !== undefined && (
        <CourseAgents
          key={courseRevision}
          id={id}
          workspace={workspace}
          sources={sources}
          session={session}
          refresh={() => void send('resume')}
        />
      )}
    </fieldset>
  )
}
