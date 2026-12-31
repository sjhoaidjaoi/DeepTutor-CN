'use client'

import { useCallback, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { DailyReviewContext } from './DailyReviewContext'
import { useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { BookOpen, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { courseQuestions, type Doubt, type DoubtAction } from '@/lib/cn-study-api'
import { activeWorkspaceId, workspaceIdOf } from '@/lib/workspace-scope'
import { CourseLibrary, SourceLink } from './CourseLibrary'

const field = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm'
type CourseKey = Pick<Doubt, 'course' | 'term'>
const group = (row: CourseKey) => JSON.stringify([row.course, row.term])

export function CourseQuestions({ review }: { review?: ReactNode } = {}) {
  const search = useSearchParams()
  const workspace = workspaceIdOf(new URLSearchParams(search.toString())) ?? activeWorkspaceId()
  return <WorkspaceQuestions key={workspace} workspace={workspace} review={review} />
}

function WorkspaceQuestions({ workspace, review }: { workspace: string; review?: ReactNode }) {
  const { t } = useTranslation()
  const [rows, setRows] = useState<Doubt[] | null>(null)
  const daily = useContext(DailyReviewContext)
  const [loaded, setLoaded] = useState(false)
  const [selection, select] = useState<CourseKey | null>(null)
  const filter = selection ? group(selection) : ''
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const sequence = useRef(0)
  const pending = useRef({ key: '', id: '' })
  const refresh = useCallback(async () => {
    const n = ++sequence.current
    try {
      const list = await courseQuestions(workspace)
      if (n !== sequence.current) return
      setRows(list)

      setError('')
    } catch (err) {
      if (n !== sequence.current) return
      if (err instanceof Error && ['401', '403', '404'].includes(err.message)) {
        setRows(null)
        setEditing(false)
        setError('')
      } else setError('cnStudy.error')
    } finally {
      if (n === sequence.current) setLoaded(true)
    }
  }, [workspace])

  useEffect(() => {
    void refresh()
    const onFocus = () => void refresh()
    window.addEventListener('focus', onFocus)
    return () => {
      window.removeEventListener('focus', onFocus)
    }
  }, [refresh])

  async function mutate(
    data:
      | { course: string; term: string; source: string; question: string }
      | { action: DoubtAction; base_revision: number },
    id?: string
  ) {
    if (busy) return
    setBusy(true)
    try {
      const key = JSON.stringify([id, data])
      if (key !== pending.current.key) pending.current = { key, id: crypto.randomUUID() }
      await courseQuestions(workspace, { ...data, request_id: pending.current.id }, id)
      pending.current = { key: '', id: '' }
      if (!id) {
        setEditing(false)
        if ('course' in data) select({ course: data.course, term: data.term })
      }
      await refresh()
    } catch (err) {
      if (err instanceof Error && ['404', '409'].includes(err.message)) {
        await refresh()
        setError('cnStudy.changed')
      } else setError('cnStudy.error')
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const get = (key: string) => String(data.get(key) ?? '').trim()
    void mutate({
      course: get('course'),
      term: get('term'),
      source: get('source'),
      question: get('question'),
    })
  }

  if (daily && !loaded) return <p role="status" className="p-5 text-sm text-muted-foreground">{t('Loading…')}</p>
  if (!rows && !error) return review ?? null
  const groups = new Map<string, CourseKey>(rows?.map(row => [group(row), row]))
  if (selection) groups.set(filter, selection)
  const current = groups.get(filter)
  const visible = (rows ?? []).filter(row => !filter || group(row) === filter)
  const notes = (
    <section
      className="rounded-xl border border-border bg-card p-5 text-sm"
      aria-labelledby="cn-study"
    >
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="cn-study" className="mr-auto flex items-center gap-2 font-semibold">
          <BookOpen size={16} />
          {t('cnStudy.title')}
        </h2>
        <button
          type="button"
          disabled={busy}
          aria-label={t('cnStudy.reload')}
          onClick={() => void refresh()}
        >
          <RefreshCw size={15} />
        </button>
        {rows && (
          <button
            type="button"
            disabled={busy}
            aria-expanded={editing}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-2 hover:bg-muted"
            onClick={() => setEditing(value => !value)}
          >
            <Plus size={15} />
            {t('cnStudy.add')}
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-3 text-destructive">
          {t(error)}
        </p>
      )}
      {rows && !review && (
        <CourseLibrary
          workspace={workspace}
          doubts={rows}
          refresh={refresh}
          selection={selection}
          select={select}
        />
      )}
      {editing && (
        <form className="mt-4 space-y-3" onSubmit={submit}>
          <div className="grid gap-3 sm:grid-cols-2">
            <input
              name="course"
              className={field}
              aria-label={t('cnStudy.course')}
              placeholder={t('cnStudy.course')}
              defaultValue={current?.course}
              maxLength={80}
              required
              pattern=".*\S.*"
            />
            <input
              name="term"
              className={field}
              aria-label={t('cnStudy.term')}
              placeholder={t('cnStudy.term')}
              defaultValue={current?.term}
              maxLength={40}
            />
          </div>
          <input
            name="source"
            className={field}
            aria-label={t('cnStudy.source')}
            placeholder={t('cnStudy.source')}
            maxLength={160}
          />
          <textarea
            name="question"
            className={field}
            required
            rows={3}
            maxLength={1200}
            onChange={e =>
              e.target.setCustomValidity(e.target.value.trim() ? '' : t('cnStudy.prompt'))
            }
            aria-label={t('cnStudy.prompt')}
            placeholder={t('cnStudy.prompt')}
          />
          <button
            className="rounded-lg bg-primary px-4 py-2 text-primary-foreground disabled:opacity-50"
            disabled={busy}
          >
            {t('cnStudy.save')}
          </button>
        </form>
      )}
      {rows && !rows.length && !editing && (
        <p className="mt-3 text-muted-foreground">{t('cnStudy.empty')}</p>
      )}
      {!!rows?.length && (
        <>
          <div className="my-4 flex items-center justify-between gap-3">
            <select
              className="max-w-[70%] rounded-lg border border-border bg-background p-2"
              aria-label={t('cnStudy.all')}
              value={filter}
              onChange={e => select(groups.get(e.target.value) ?? null)}
            >
              <option value="">{t('cnStudy.all')}</option>
              {Array.from(groups, ([key, row]) => (
                <option key={key} value={key}>
                  {[row.course, row.term].filter(Boolean).join(' · ')}
                </option>
              ))}
            </select>
            <span className="text-xs text-muted-foreground">
              {t('cnStudy.open')} {visible.filter(row => !row.resolved).length} / {visible.length}
            </span>
          </div>
          <ul className="divide-y divide-border">
            {visible.map(row => (
              <li key={row.id} className="space-y-2 break-words py-3">
                <p className="text-xs text-muted-foreground">
                  {[row.course, row.term].filter(Boolean).join(' · ')}
                  {row.source && (
                    <span>
                      {' '}
                      · {t('cnStudy.manual')} {row.source}
                    </span>
                  )}
                </p>
                <p className="whitespace-pre-wrap">{row.question}</p>
                {row.links?.map(link => (
                  <SourceLink key={link.id} link={link} workspace={workspace} />
                ))}
                <div className="flex items-center gap-3 text-xs">
                  <span className={row.resolved ? 'text-emerald-600' : 'text-muted-foreground'}>
                    {t(row.resolved ? 'cnStudy.done' : 'cnStudy.open')}
                  </span>
                  <button
                    disabled={busy}
                    className="rounded-lg border border-border px-3 py-2 hover:bg-muted"
                    onClick={() =>
                      void mutate(
                        {
                          action: row.resolved ? 'reopen' : 'resolve',
                          base_revision: row.revision,
                        },
                        row.id
                      )
                    }
                  >
                    {t(row.resolved ? 'cnStudy.reopen' : 'cnStudy.resolve')}
                  </button>
                  <button
                    disabled={busy}
                    className="ml-auto p-2 text-muted-foreground hover:text-destructive"
                    aria-label={t('cnStudy.remove')}
                    onClick={() => {
                      if (window.confirm(t('cnStudy.confirm')))
                        void mutate({ action: 'delete', base_revision: row.revision }, row.id)
                    }}
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted-foreground">{t('cnStudy.note')}</p>
        </>
      )}
    </section>
  )
  if (!review) return notes
  if (!rows)
    return (
      <div className="min-h-0 flex-1 overflow-auto">
        {notes}
        {review}
      </div>
    )
  return (
    <CourseLibrary
      workspace={workspace}
      doubts={rows}
      refresh={refresh}
      selection={selection}
      select={select}
      extras={{ review, notes }}
    />
  )
}
