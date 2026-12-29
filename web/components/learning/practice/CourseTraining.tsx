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
import { C1Progress, C1Evidence, Prompt } from './C1Evidence'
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
      if (active || busy || restoreTimer || !Number.isInteger(value) || value < 3 || value > 180) return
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
      sourceSelect.current?.focus()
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
      <strong>{t('study.pilot')}</strong>
      {!active && (
        <div className="grid gap-2 md:grid-cols-2">
          <label className="min-w-0">
            {t('study.trainingSource')}
            <select
              className={input + ' mt-1 w-full'}
              ref={sourceSelect}
              value={citation}
              onChange={e => {
                setCitation(e.target.value)
                setDirty(true)
                setError('')
              }}
            >
              <option value="">{t('study.noSource')}</option>
              {missing && (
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
              className={input + ' mt-1 w-full'}
              value={goal}
              onChange={e => {
                const selected = e.target.value
                setGoal(selected)
                setDirty(true)
                setPrefs(
                  Object.fromEntries(
                    Object.entries(prefs).filter(([key]) => {
                      const topic = session?.goals?.[key]
                      return topic && (selected ? topic === selected : algorithmGoals.includes(topic))
                    })
                  )
                )
              }}
            >
              <option value="">{citation ? t('study.pickGoal') : '数据结构与算法（全部）'}</option>
              <option value="binary">{t('study.topicBinary')}</option>
              <option value="stack">{t('study.topicStack')}</option>
              <option value="calculus">{t('study.calculus')}</option>
              <option value="linear">{t('study.linear')}</option>
              <option value="physics">{t('study.physics')}</option>
            </select>
          </label>
          {!!citation && (
            <p className="text-xs text-muted-foreground md:col-span-2">{t('study.sourceNote')}</p>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <label>
          {t('study.minutes')}{' '}
          <input
            className={input + ' w-20'}
            type="number"
            min={1}
            max={180}
            disabled={!!active}
            value={minutes || ''}
            onChange={e => {
              setMinutes(Number(e.target.value))
              setDirty(true)
            }}
          />
        </label>
        <label>
          {t('study.deadline')}{' '}
          <input
            className={input + ' max-w-full'}
            type="datetime-local"
            disabled={!!active}
            value={deadline}
            onChange={e => {
              setDeadline(e.target.value)
              setDirty(true)
            }}
          />
        </label>
        <button
          className={btn}
          disabled={
            !!active ||
            missing ||
            (!!citation && !goal) ||
            !Number.isInteger(minutes) ||
            minutes < 1 ||
            minutes > 180
          }
          onClick={() => void send('plan')}
        >
          {t('study.plan')}
        </button>
        <button className={btn} onClick={() => void send('resume')}>
          {t('study.resume')}
        </button>
      </div>
      {!active && run && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={newRound}
            onChange={event => {
              setNewRound(event.target.checked)
              setDirty(true)
            }}
          />
          {t('c2.newRound')}
        </label>
      )}
      {(error || invalid) && <p role="alert">{t(invalid ? 'study.invalidSource' : error)}</p>}
      {session && (
        <>
          <p className="text-xs text-muted-foreground">{t('study.pilotNote')}</p>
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
          {active && (
            masked ? null : (
              <form
                className="space-y-3 rounded-xl border border-border bg-card p-4"
                onSubmit={e => {
                  e.preventDefault()
                  void send('submit')
                }}
              >
                <strong>
                  {t('study.' + active.condition)} · {t('c1.role.' + active.role)} ·{' '}
                  {t(
                    active.pending_review
                      ? 'study.pending_review'
                      : active.eligible
                        ? 'study.independent'
                        : 'study.practice'
                  )}
                </strong>
                {active.source_invalid ? (
                  <p>{t('study.unavailable')}</p>
                ) : (
                  active.citation_id && (
                    <p className="break-words text-xs">
                      {sources.find(s => s.id === active.citation_id)?.label ??
                        t('study.unavailable')}
                    </p>
                  )
                )}
                <Prompt row={active} />
                <p className="text-xs text-muted-foreground">{t('c1.reason.' + active.reason)}</p>
                {active.helped && (
                  <p>
                    {active.item.prompt
                      ? '先写出公式，再代入数据，检查方向和正负号。'
                      : t(
                          active.item.array
                            ? active.item.rule === 'exit' || active.item.rule === 'reads'
                              ? 'c1.edgeHint'
                              : 'study.binaryHint'
                            : 'study.stackHint'
                        )}
                  </p>
                )}
                <label className="block">
                  {t('study.answer')}{' '}
                  <input
                    value={answer}
                    required
                    maxLength={80}
                    className={input + ' w-full'}
                    onChange={e => setAnswer(e.target.value)}
                  />
                </label>
                <div className="flex flex-wrap gap-2">
                  <button type="submit" className={btn}>
                    {t('study.submit')}
                  </button>
                  <button
                    type="button"
                    className={btn}
                    disabled={active.helped}
                    onClick={() => void send('hint')}
                  >
                    {t('study.hint')}
                  </button>
                  <button type="button" className={btn} onClick={() => void send('skip')}>
                    {t('study.skip')}
                  </button>
                </div>
              </form>
            )
          )}
        </>
      )}
    </fieldset>
  )
}
