'use client'

import { PublishCourse } from './materialActions'
import { ClassroomEntry } from '../classroom/ClassroomBridge'
import { useContext, useCallback, useEffect, useId, useState, useRef } from 'react'
import { StudyFrame, Welcome, displayName, chip, type Panel } from './StudyChat'
import type { ReactNode } from 'react'
import Image from 'next/image'
import { useTranslation } from 'react-i18next'
import { ChevronDown, BookMarked } from 'lucide-react'
import {
  study,
  type Catalog,
  type Course,
  type CourseProgress,
  type Session,
  type Material,
  type Preview,
  type Citation,
} from '@/lib/course-library'
import type { Doubt } from '@/lib/cn-study-api'
import { CourseTraining, type TrainingActions } from './CourseTraining'
import { useCourseDraft } from './courseBridge'
import { StudyNext } from './StudyNext'
import { StudyTrends } from './StudyTrends'
import { CourseTeam } from './CourseTeam'
import { LiveLesson } from './LiveLesson'

const field = 'min-w-0 rounded-lg border border-border bg-background px-3 py-2 text-sm'
const btn =
  'rounded-lg border border-border bg-background px-3 py-2 hover:bg-muted disabled:opacity-50'
const primary = 'rounded-lg bg-primary px-3 py-2 text-primary-foreground disabled:opacity-50'
type CourseKey = Pick<Course, 'course' | 'term'>
type Props = {
  extras?: { review: ReactNode; notes: ReactNode }
  selection?: CourseKey | null
  select?: (course: CourseKey | null) => void
  workspace: string
  doubts: Doubt[]
  refresh: () => Promise<void>
}

export function CourseLibrary(props: Props) {
  const { t } = useTranslation()
  const desk = useCourseDraft(props.workspace)
  const [open, setOpen] = useState(!!desk)
  if (props.extras) return <CatalogPanel {...props} />
  return (
    <div className="mt-4 rounded-xl bg-muted/30">
      <button
        className="flex w-full items-center gap-2 p-3 text-left font-medium"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <BookMarked size={16} />
        {t('study.library')}
        <ChevronDown size={15} className={open ? 'ml-auto rotate-180' : 'ml-auto'} />
      </button>
      {open && <CatalogPanel {...props} />}
    </div>
  )
}

function CatalogPanel({ extras, workspace, doubts, refresh, selection, select }: Props) {
  const { t } = useTranslation()
  const [panel, setPanel] = useState<Panel | null>(null)
  const [blocked, setBlocked] = useState(false)
  const [catalog, setCatalog] = useState<Catalog>()
  const [selected, setSelected] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [form, setForm] = useState<'new' | 'rename' | ''>('')
  const seq = useRef(0)
  const training = useRef<TrainingActions>(null)
  const [update, setUpdate] = useState<{ course: string; active: boolean; timed: boolean }>()
  const [summary, setSummary] = useState<{
    id: string
    catalog?: Catalog
    update?: typeof update
    data?: CourseProgress
  }>()
  const pendingSelection = useRef('')
  const planned = useRef<{
    id: string
    revision: number
    ref: string
    budget?: number
    lesson: Parameters<TrainingActions['chooseReference']>[1]
  } | null>(null)
  useEffect(() => {
    const n = ++seq.current
    study<Catalog>(workspace, 'courses')
      .then(data => {
        if (seq.current !== n) return
        setCatalog(data)
        const changed = data.courses.find(c => c.id === pendingSelection.current)
        if (changed) {
          pendingSelection.current = ''
          select?.({ course: changed.course, term: changed.term })
        }
      })
      .catch(() => {
        if (seq.current === n) {
          setCatalog(undefined)
          setError('cnStudy.error')
        }
      })
  }, [workspace, doubts, select])
  const courses = catalog?.courses ?? []
  const missingCourses =
    catalog && doubts.some(d => !courses.some(c => c.course === d.course && c.term === d.term))
  const current =
    courses.find(c => c.course === selection?.course && c.term === selection.term) ??
    courses.find(c => c.id === selected) ??
    courses.find(c => !c.archived && c.recent) ??
    courses.find(c => !c.archived) ??
    courses[0]
  const currentId = current?.archived ? undefined : current?.id
  useEffect(() => {
    const target = planned.current
    if (!target || !current || current.id !== target.id) return
    planned.current = null
    if (
      !current.archived &&
      current.revision === target.revision &&
      !current.timed_attempt
    ) {
      if (target.budget) training.current?.chooseBudget(target.budget)
      else if (current.links.some(s => s.id === target.ref && !s.unavailable))
        training.current?.chooseReference(target.ref, target.lesson)
    }
  }, [current])
  const fresh =
    summary && summary.id === currentId && summary.catalog === catalog && summary.update === update
  const progress = fresh ? summary.data : undefined
  const latest = update?.course === currentId ? update : undefined
  const archiveNote = useId()
  const timed = progress
    ? progress.queue?.state === 'running' || progress.queue?.state === 'paused'
    : (latest?.timed ?? current?.timed_attempt)
  useEffect(() => {
    if (!currentId) return
    let cancelled = false
    study<CourseProgress>(workspace, 'courses/' + currentId + '/progress')
      .then(data => {
        if (!cancelled) setSummary({ id: currentId, data, catalog, update })
      })
      .catch(() => {
        if (!cancelled) setSummary({ id: currentId, catalog, update })
      })
    return () => {
      cancelled = true
    }
  }, [currentId, workspace, catalog, update])
  const publish = useContext(PublishCourse)
  const locked = !!(latest?.active || timed)
  const home = !!extras
  useEffect(() => {
    if (!publish || !home) return
    publish({
      workspace, current, courses: catalog?.courses ?? [], locked, busy: busy || blocked,
      pick(id) {
        const next = catalog?.courses.find(c => c.id === id && !c.archived)
        if (!next || blocked || busy || locked) return
        select?.({ course: next.course, term: next.term })
        setSelected(id)
        setForm('')
        setError('')
      },
      async reload() {
        const request = ++seq.current
        const result = await study<Catalog>(workspace, 'courses')
        if (seq.current !== request) throw new Error('409')
        setCatalog(result)
        return result
      },
      open(target, source) {
        if (blocked || busy || (locked && target !== 'training')) return
        if (source) {
          if (locked || !current?.links.some(link => !link.unavailable && link.id === source.id)) return
          training.current?.chooseReference(source.id, { goal: source.goal, minutes: source.minutes })
        }
        location.hash = 'dialog'
        setPanel(target)
      },
    })
    return () => publish(null)
  }, [publish, home, catalog, current, locked, blocked, busy, select, workspace])
  function record(session: Session) {
    if (!currentId) return
    setUpdate({
      course: currentId,
      active: !!session.active,
      timed: !!session.execution?.condition,
    })
  }
  async function change(action: string, extra: object = {}) {
    setBusy(true)
    setError('')
    try {
      const { id } = await study<{ id: string }>(workspace, 'courses', {
        action,
        id: current?.id ?? '',
        base_revision: current?.revision ?? 0,
        ...extra,
      })
      setForm('')
      pendingSelection.current = id
      setSelected(id)
      await refresh()
    } catch (err) {
      setError(err instanceof Error && err.message === '409' ? 'study.conflict' : 'study.invalid')
      await refresh()
    } finally {
      setBusy(false)
    }
  }
  const picker = (
    <>
      {!!courses.length && (
        <select
          className={field + ' flex-1'}
          aria-label={t('study.select')}
          disabled={busy}
          value={current?.id}
          onChange={e => {
            setBlocked(false)
            const picked = courses.find(c => c.id === e.target.value)
            if (picked) select?.({ course: picked.course, term: picked.term })
            setSelected(e.target.value)
            setError('')
            setForm('')
          }}
        >
          {courses.map(c => (
            <option key={c.id} value={c.id}>
              {[c.course, c.term, c.archived ? t('study.archived') : '']
                .filter(Boolean)
                .join(' · ')}
            </option>
          ))}
        </select>
      )}
    </>
  )
  const manage = (
    <>
      <div className="flex flex-wrap gap-2">
        {!extras && picker}
        <button className={btn} disabled={busy} onClick={() => setForm('new')}>
          {t('study.new')}
        </button>
        {missingCourses && (
          <button className={btn} disabled={busy} onClick={() => void change('import_doubts')}>
            {t('study.importDoubts')}
          </button>
        )}
        {current && (
          <>
            <button className={btn} disabled={busy} onClick={() => setForm('rename')}>
              {t('study.rename')}
            </button>
            <button
              className={btn}
              disabled={busy || !!timed}
              aria-describedby={timed ? archiveNote : undefined}
              onClick={() => void change(current.archived ? 'restore' : 'archive')}
            >
              {t(current.archived ? 'study.restore' : 'study.archive')}
            </button>
          </>
        )}
      </div>
      {form && (
        <form
          key={form + current?.id}
          className="flex flex-wrap gap-2"
          onSubmit={e => {
            e.preventDefault()
            const fd = new FormData(e.currentTarget)
            void change(form === 'new' ? 'create' : 'rename', {
              course: fd.get('title'),
              term: fd.get('semester'),
            })
          }}
        >
          <input
            className={field + ' flex-1'}
            required
            maxLength={80}
            name="title"
            placeholder={t('cnStudy.course')}
            aria-label={t('cnStudy.course')}
            defaultValue={form === 'rename' ? current?.course : ''}
          />
          <input
            className={field + ' flex-1'}
            maxLength={40}
            name="semester"
            placeholder={t('cnStudy.term')}
            aria-label={t('cnStudy.term')}
            defaultValue={form === 'rename' ? current?.term : ''}
          />
          <button className={primary} disabled={busy}>
            {t('study.save')}
          </button>
          <button className={btn} type="button" onClick={() => setForm('')}>
            {t('study.cancel')}
          </button>
        </form>
      )}
      {error && <p role="alert">{t(error)}</p>}
    </>
  )
  const progressView = current && catalog && (
    <>
      {currentId &&
        fresh &&
        (progress ? (
          <div
            className="flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-muted-foreground"
            aria-label={t('study.progress')}
          >
            <span>
              {t('cnStudy.open')} · {progress.open_questions}
            </span>
            <span>
              {t('study.validRefs')} · {progress.references}
            </span>
            {!!progress.invalid && (
              <span>
                {t('study.unavailable')} · {progress.invalid}
              </span>
            )}
            <span>
              {t('c2.done')} · {progress.answered}
            </span>
            <span>
              {t('c1.proven')} · {progress.verified}
            </span>
            {!!progress.pending && (
              <span>
                {t('study.pendingCount')} · {progress.pending}
              </span>
            )}
            {!!progress.needs_retest && (
              <span>
                {t('study.needs_retest')} · {progress.needs_retest}
              </span>
            )}
            {!!progress.needs_review && (
              <span>
                {t('study.needs_review')} · {progress.needs_review}
              </span>
            )}
            {progress.queue && (
              <span>
                {t('c2.title')} · {t('c2.' + progress.queue.state)} · {t('study.left')}{' '}
                {progress.queue.remaining}
              </span>
            )}
          </div>
        ) : (
          <p role="alert">{t('cnStudy.error')}</p>
        ))}
      {timed && (
        <p id={archiveNote} className="text-xs text-muted-foreground">
          {t('study.activeFirst')}
        </p>
      )}
    </>
  )
  const lesson = current && catalog && (
    <>
      {!current.archived && (
        <LiveLesson
          key={'lesson/' + workspace + '/' + current.id}
          workspace={workspace}
          course={current}
          active={!!(latest?.active || timed)}
          refresh={refresh}
          onBlock={extras ? setBlocked : undefined}
          team={
            <CourseTeam
              key={courses.map(c => c.id + '-' + c.revision).join('/')}
              workspace={workspace}
              course={current}
              courses={courses}
              active={!!(latest?.active || timed)}
              transfer={(ref, lesson, id) => {
                if (extras) setPanel('training')
                if (!id || current.id === id) {
                  training.current?.chooseReference(ref, lesson)
                  return
                }
                const picked = courses.find(c => c.id === id && !c.archived && !c.timed_attempt)
                if (!picked) return
                planned.current = { id, ref, lesson, revision: picked.revision }
                select?.({ course: picked.course, term: picked.term })
                setSelected(id)
                setForm('')
              }}
            />
          }
          preview={link => <SourceLink link={link} workspace={workspace} course={current} />}
          transfer={(ref, lesson) => {
            training.current?.chooseReference(ref, lesson)
            if (extras) setPanel('training')
          }}
        />
      )}
    </>
  )
  // Keep the original library keys and names for lookups, only shorten labels.
  function libraryTitle(name: string) {
    const match = /^CN-Study-([a-f0-9]{32})$/i.exec(name)
    if (!match) return name
    const source = courses.find(c => c.id === match[1])
    return source ? [source.course, source.term].filter(Boolean).join(' · ') : '课程资料'
  }
  const materials = current && catalog && (
    <>
      <Materials
        close={() => setPanel(null)}
        key={JSON.stringify([current.id, current.revision, Object.keys(catalog.libraries)])}
        course={current}
        workspace={workspace}
        libraries={catalog.libraries}
        libraryTitle={libraryTitle}
        doubts={doubts.filter(r => r.course === current.course && r.term === current.term)}
        choose={
          latest?.active || timed
            ? undefined
            : id => {
                training.current?.chooseReference(id)
                if (extras) setPanel('training')
              }
        }
        change={change}
        busy={busy}
      />
    </>
  )
  const exercises = current && catalog && (
    <>
      {!current.archived && (
        <CourseTraining
          key={workspace + '/' + current.id}
          courseRevision={current.revision}
          restoreTimer={timed || current.timed_attempt}
          restorePlan={panel === 'training' && progress?.queue?.state === 'ready'}
          actions={training}
          onProgress={record}
          id={current.id}
          workspace={workspace}
          sources={current.links
            .filter(link => !link.unavailable)
            .map(link => ({
              id: link.id,
              label: [
                displayName(link.filename),
                libraryTitle(catalog.libraries[link.kb]),
                t(unitKey(link.filename)) + ' ' + link.page,
                doubts.find(d => d.id === link.doubt_id)?.question?.slice(0, 70),
              ]
                .filter(Boolean)
                .join(' · '),
              preview: <SourceLink key={link.id} link={link} workspace={workspace} />,
            }))}
        />
      )}
    </>
  )
  if (extras) {
    return (
      <StudyFrame
        next={(catalog || error) && (!currentId || fresh) && (
          <StudyNext
            workspace={workspace}
            progress={progress}
            training={blocked || !currentId ? undefined : () => setPanel('training')}
            openBank={() => setPanel('review')}
          />
        )}
        panel={panel}
        setPanel={setPanel}
        selector={picker}
        locked={locked}
        blocked={blocked}
        tools={{
          ...extras,
          manage,
          progress: (
            <>
              {progressView || '请选择一门课程'}
              {process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && !blocked && !locked && currentId && (
                <StudyTrends
                  key={JSON.stringify([workspace,currentId,courses.map(c => [c.id,c.revision])])}
                  workspace={workspace}
                  courses={courses.filter(c => !c.archived).sort((a,b) => Number(b.id === currentId)-Number(a.id === currentId))}
                  choose={(id, budget) => {
                    const picked = courses.find(c => c.id === id && !c.archived && !c.timed_attempt)
                    if (!picked || busy) return
                    planned.current = null
                    if (budget && id === currentId) training.current?.chooseBudget(budget)
                    else if (budget) planned.current = { id, budget, revision:picked.revision, ref:'', lesson:undefined }
                    select?.({course:picked.course, term:picked.term})
                    setSelected(id)
                    setError('')
                    setForm('')
                    setPanel('training')
                  }}
                />
              )}
              {process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && (
                <StudyNext
                  workspace={workspace}
                  progress={current && !current.archived ? progress : undefined}
                  training={blocked ? undefined : () => setPanel('training')}
                />
              )}
            </>
          ),
          materials: materials || '请先新建课程',
          training: exercises,
        }}
        empty={
          !current || current.archived ? (
            <div className="my-auto p-6">
              <Welcome
                title={
                  error
                    ? '课程暂时无法加载'
                    : !catalog
                      ? '正在读取课程…'
                      : current
                        ? '这门课已归档'
                        : '从一门课程开始'
                }
                subtitle={
                  error
                    ? t(error)
                    : !catalog
                      ? ''
                      : current
                        ? '恢复课程或切换到其他课程后再提问。'
                        : '创建课程后，可以上传讲义、提问和自测。'
                }
              >
                {error ? (
                  <button className={chip} onClick={() => void refresh()}>
                    重试
                  </button>
                ) : (
                  catalog && (
                    <button className={chip} onClick={() => setPanel('manage')}>
                      课程管理
                    </button>
                  )
                )}
              </Welcome>
            </div>
          ) : null
        }
      >
        {lesson}
      </StudyFrame>
    )
  }
  return (
    <div className="space-y-3 px-3 pb-4">
      {manage}
      {progressView}
      {lesson}
      {materials}
      {exercises}
    </div>
  )
}

function SourceContent({ data, filename }: { data: Preview; filename: string }) {
  const { t } = useTranslation()
  return (
    <div className="max-h-72 overflow-auto">
      {data.image ? (
        <Image
          unoptimized
          width={800}
          height={800}
          src={data.image}
          alt={displayName(filename)}
          className="h-auto w-full"
        />
      ) : (
        <p className="whitespace-pre-wrap break-words">{data.text || t('study.noText')}</p>
      )}
    </div>
  )
}

const unitKey = (name: string) =>
  /\.pdf$/i.test(name) ? 'study.page' : /\.pptx$/i.test(name) ? 'study.slide' : 'study.section'

export function SourceLink({ link, workspace, course }: { link: Citation; workspace: string; course?: Course }) {
  const { t } = useTranslation()
  const [data, setData] = useState<Preview>()
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  if (link.unavailable) return <p className="text-xs">{t('study.unavailable')}</p>
  const { kb, filename, page, digest } = link
  async function toggle() {
    if (data) {
      setData(undefined)
      return
    }
    setLoading(true)
    setFailed(false)
    try {
      setData(await study<Preview>(workspace, 'page', { kb, filename, page, digest }))
    } catch {
      setFailed(true)
    } finally {
      setLoading(false)
    }
  }
  return (
    <div>
      <button
        className="text-left text-xs text-primary hover:underline"
        disabled={loading}
        aria-expanded={!!data}
        onClick={() => void toggle()}
      >
        {t(data ? 'study.close' : 'study.openSource')} · {displayName(filename)} ·{' '}
        {t(unitKey(filename))} {page}
      </button>
      {failed && <p role="alert">{t('study.invalid')}</p>}
      {data && <SourceContent data={data} filename={filename} />}
      {data && course && data.digest === link.digest && <ClassroomEntry course={course} entry={{material: link}} />}
    </div>
  )
}

function Materials({
  close,
  workspace,
  course,
  libraries,
  libraryTitle,
  doubts,
  change,
  choose,
  busy,
}: {
  workspace: string
  course: Course
  libraries: Catalog['libraries']
  libraryTitle: (name: string) => string
  doubts: Doubt[]
  change: (a: string, v: object) => Promise<void>
  choose?: (id: string) => void
  close: () => void
  busy: boolean
}) {
  const { t } = useTranslation()
  const preferred = useCourseDraft(workspace)?.library
  const [kb, setKb] = useState('')
  const [files, setFiles] = useState<string[]>([])
  const [file, setFile] = useState('')
  const [page, setPage] = useState(1)
  const [doubt, setDoubt] = useState('')
  const [view, setView] = useState<{ selection: Material; data: Preview; existing: boolean }>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const unit = (name: string) => t(unitKey(name))
  const initialKey = Object.keys(libraries).find(k => libraries[k] === preferred)
  const selectLibrary = useCallback(
    async (key: string) => {
      setKb(key)
      setView(undefined)
      setFiles([])
      setFile('')
      setPage(1)
      setError('')
      if (!key) return
      setLoading(true)
      try {
        const list = await study<string[]>(workspace, 'documents?kb=' + encodeURIComponent(key))
        setFiles(list)
        setFile(list[0] ?? '')
        if (!list.length) setError('study.noFiles')
      } catch {
        setError('study.noFiles')
      } finally {
        setLoading(false)
      }
    },
    [workspace]
  )
  useEffect(() => {
    if (!initialKey) return
    const timer = window.setTimeout(() => {
      void selectLibrary(initialKey)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [initialKey, selectLibrary])
  async function preview(selection: Material, existing: boolean) {
    setLoading(true)
    setView(undefined)
    setError('')
    try {
      const { kb, filename, page, digest } = selection
      const data = await study<Preview>(workspace, 'page', {
        kb,
        filename,
        page,
        ...(digest && { digest }),
      })
      setView({ data, selection: { kb, filename, page, digest: data.digest }, existing })
    } catch {
      setError('study.invalid')
    } finally {
      setLoading(false)
    }
  }
  return (
    <div className="space-y-3 border-t border-border pt-3">
      <div className="flex flex-wrap justify-between gap-2">
        <strong>
          {t('study.materials')} · {course.links.length}
        </strong>
        <span className="text-xs text-muted-foreground">
          {t('study.questions')} {doubts.length}
        </span>
      </div>
      {course.links.map(link => (
        <div key={link.id} className="flex flex-wrap items-center gap-2">
          <button
            disabled={loading || link.unavailable}
            className="min-w-0 flex-1 break-words text-left text-primary hover:underline"
            onClick={() => void preview(link, true)}
          >
            {link.unavailable
              ? t('study.unavailable')
              : [
                  displayName(link.filename),
                  libraryTitle(libraries[link.kb]),
                  unit(link.filename) + ' ' + link.page,
                ].join(' · ')}
            {link.doubt_id && (
              <span className="block text-xs text-muted-foreground">
                {doubts.find(d => d.id === link.doubt_id)?.question}
              </span>
            )}
          </button>
          {choose && !course.archived && !link.unavailable && (
            <button className={btn} disabled={busy || loading} onClick={() => choose(link.id)}>
              {t('study.chooseRef')}
            </button>
          )}
          <button
            disabled={busy || loading}
            className={btn}
            onClick={() => void change('unlink', { link_id: link.id })}
          >
            {t('study.unlink')}
          </button>
        </div>
      ))}
      {!course.archived && (
        <fieldset disabled={busy || loading} className="flex min-w-0 flex-wrap gap-2">
          <select
            className={field + ' max-w-full flex-1'}
            aria-label={t('study.kb')}
            value={kb}
            onChange={e => void selectLibrary(e.target.value)}
          >
            <option value="">{t('study.kb')}</option>
            {Object.entries(libraries).map(([id, title]) => (
              <option value={id} key={id}>
                {libraryTitle(title)}
              </option>
            ))}
          </select>
          {file && (
            <>
              <select
                className={field + ' max-w-full flex-1'}
                aria-label={t('study.file')}
                value={file}
                onChange={e => {
                  setFile(e.target.value)
                  setPage(1)
                  setView(undefined)
                }}
              >
                {files.map(f => (
                  <option key={f} value={f}>
                    {displayName(f)}
                  </option>
                ))}
              </select>
              <label className="flex items-center gap-1">
                {unit(file)}
                <input
                  className={field + ' w-20'}
                  type="number"
                  min={1}
                  max={100000}
                  value={page || ''}
                  onChange={e => {
                    setPage(Number(e.target.value))
                    setView(undefined)
                  }}
                />
              </label>
              <button
                className={btn}
                disabled={!Number.isInteger(page) || page < 1}
                onClick={() => void preview({ kb, filename: file, page, digest: '' }, false)}
              >
                {t('study.preview')}
              </button>
            </>
          )}
        </fieldset>
      )}
      {!Object.keys(libraries).length && (
        <p className="text-xs text-muted-foreground">{t('study.noKb')}</p>
      )}
      {loading && <p role="status">{t('study.loading')}</p>}
      {error && <p role="alert">{t(error)}</p>}
      {view && (
        <div className="space-y-3 rounded-xl border border-border bg-card p-3">
          <p className="break-words font-medium">
            {displayName(view.selection.filename)} · {unit(view.selection.filename)}{' '}
            {view.selection.page}
            {view.data.count ? ' / ' + view.data.count : ''}
          </p>
          <SourceContent data={view.data} filename={view.selection.filename} />
          {view.existing && <ClassroomEntry course={course} entry={{material: view.selection}} close={close} disabled={busy || loading} />}
          {!course.archived && (
            <details>
              <summary className="cursor-pointer text-primary">{t('study.annotate')}</summary>
              <form
                className="mt-2 space-y-2"
                onSubmit={e => {
                  e.preventDefault()
                  const question = String(
                    new FormData(e.currentTarget).get('annotation') ?? ''
                  ).trim()
                  if (question) void change('annotate', { selection: view.selection, question })
                }}
              >
                <textarea
                  required
                  name="annotation"
                  maxLength={1200}
                  className={field + ' w-full'}
                  aria-label={t('study.annotate')}
                  placeholder={t('cnStudy.prompt')}
                  onChange={e =>
                    e.target.setCustomValidity(e.target.value.trim() ? '' : t('cnStudy.prompt'))
                  }
                />
                <button className={primary} disabled={busy}>
                  {t('study.saveAnnotation')}
                </button>
              </form>
            </details>
          )}
          <div className="flex flex-wrap gap-2">
            {!view.existing && (
              <>
                <select
                  className={field + ' max-w-full flex-1'}
                  aria-label={t('study.bindQuestion')}
                  value={doubt}
                  onChange={e => setDoubt(e.target.value)}
                >
                  <option value="">{t('study.courseOnly')}</option>
                  {doubts.map(r => (
                    <option value={r.id} key={r.id}>
                      {r.question}
                    </option>
                  ))}
                </select>
                <button
                  className={primary}
                  disabled={busy}
                  onClick={() =>
                    void change('link', { selection: view.selection, doubt_id: doubt })
                  }
                >
                  {t('study.link')}
                </button>
              </>
            )}
            <button className={btn} onClick={() => setView(undefined)}>
              {t('study.close')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
