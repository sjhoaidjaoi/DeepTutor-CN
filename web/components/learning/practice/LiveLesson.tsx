'use client'
import { ClassroomEntry } from '../classroom/ClassroomBridge'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { BookOpen, Check, FileUp, LoaderCircle } from 'lucide-react'
import {
  study,
  streamLesson,
  uploadLesson,
  type Course,
  type Citation,
  type CourseProgress,
} from '@/lib/course-library'

import {
  ChatPane,
  StudyComposer,
  Student,
  Tutor,
  Welcome,
  useStudyChat,
  chip,
  displayName,
} from './StudyChat'
import { Plus, SlidersHorizontal, BookOpenCheck, ArrowUpRight } from 'lucide-react'
import { useCourseDraft } from './courseBridge'
import { StudyNext } from './StudyNext'
import { HomeDialog } from './HomeDialog'
import { usePhotoQuestion } from './PhotoQuestion'

const copy = {
  recheck: (n: number) => `有 ${n} 个已订正的知识点，建议稍后无提示复练。`,
  overflow: '一次最多分析六个问题，请拆开提问。',
  gaps: (indices: number[]) => `请补充第 ${indices.join('、')} 问的教材依据，再继续讲解。`,
  recent: '本课程近 30 天',
  summary: (a: number, b: number, c: number) => `已评 ${a} 题 · 已订正 ${b} 题 · 用过提示 ${c} 题`,
  weak: '建议重练',
  pendingReview: '正在生成 · 尚未核验，请以最终讲解为准',
  parallel: '教材检索 → 讲解与练习并行 → 核验 → 规划',
  coached: '百炼实时讲解 · 本机检查',
  corrected: '讲解未通过检查，已撤回并改用本机推导或原文。',
  deficient: '需要补足',
  subjective: '主观题练习',
  gradeNote:
    '仅批改本次答卷。向北京百炼发送本题、评分要点、首段依据和本次作答，最多 1 次文本请求，预留 0.016 元。请勿填写个人信息。',
  showHint: '查看提示',
  hint: (s: string) => `提示 · 先想想「${s}」`,
  usedHint: '本次使用了提示，建议再做一次无提示练习。',
  score: (n: number) => `AI 辅导评分 · ${n} 分，按要点等权计分。可请老师复核。`,
  sourceSpan: (s: string) => ` · 原文「${s}」`,
  next: '接着问',
  earlier: '本轮对话回顾',
  left: '待订正',
  from: '已带入聊天草稿，请核对课程再提问。',
  title: '教材问答与自测',
  follow: '追问上一个问题（包含最近三轮提问及简短结论）',
  consent:
    '允许本次自测在线辅助。发送本题、勾选的追问上下文、最多 6 段候选原文及教学结果。最多 2 次文本、1 次向量，预留 0.03325 元。请勿发送敏感资料。',
  previous: '承接问题',
  pitfall: '易错点',
  upload: '上传课程资料',
  description:
    '支持 PDF、DOCX、PPTX、MD、TXT，单份最多 12 MB、360 页或文本段，PPTX 最多 60 页。需包含可提取的文字。',
  scope: '检索范围',
  all: '最近关联的 1080 个位置',
  ask: '开始学习',
  label: '向课程提问',
  placeholder: '例如，为什么需求量会随价格上涨而下降？',
  minutes: '可用分钟',
  local: '当前使用本地检索与原文提示，资料留在本机。',
  reload: '同步学习进度',
  cancel: '结束本次学习',
  resume: '继续处理',
  stop: '本步结束后停止',
  practice: '合上讲义，自测一道',
  answer: '填写原文中的词',
  write: '写下你的解题过程',
  openPractice: '开放式练习',
  grade: '提交批改',
  revise: '再订正一次',
  localGrade: '本机按要点评阅，未识别的表述请对照教材复核。作答内容不会发送到云端。',
  reference: '参考思路',
  issue: '两段资料的结论不一致。请先核对版本，在检索范围中选定一处再提问。',
  route: '本次教学方式',
  round: '第',
  times: '次作答',
  met: '已体现',
  missingPoint: '请核对',
  outcomes: {
    pass: '要点齐全',
    partial: '部分要点已体现',
    conflict: '发现矛盾或计算错误',
    review: '需要人工复核',
  },
  submit: '核对答案',
  missing: '没有找到支持这个问题的段落。请上传相关资料或补充教材中的关键词。',
  revoked: '原文已改变或解除关联，请结束本次学习后重新提问。',
  wait: '上一条请求正在处理，稍后同步进度。',
  hidden: '计时练习期间已隐藏教材问答和讲解。',
  plan: '复习建议',
  reveal: '依据与讲解',
  offline: '本地检索 · 原文摘录',
  assisted: '语义检索 · 本机讲解',
  verified: '百炼实时协作 · 已核对原文',
  fallback: '模型结果未通过核验或连接中断，已使用本地原文。',
  testNote: '随堂自测仅用于调整建议，不计入独立复测。',
  transfer: '带入独立复测与限时规划',
  transferHint: '已带入原文和学习目标，请检查时限并预览计划。',
  source: '教材依据',
  progress: '协作进度',
  correct: '与原文一致',
  incorrect: '建议再看一次原文',
  blank: '按教材原文补全空缺',
  short: '至少 3 分钟，最多 180 分钟。',
  loading: '正在处理',
  retry: '同步后可从已完成的步骤继续。',
}
const names = ['知识检索', '课程教学', '生成练习', '结果核验', '学习规划']
const btn =
  'rounded-lg border border-border bg-background px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const primary =
  'rounded-lg bg-primary px-3 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50'
const input = 'min-w-0 rounded-lg border border-border bg-background px-3 py-2 text-sm'
type Task = {
  id: string
  revision: number
  state:
    | 'running'
    | 'ready'
    | 'answer'
    | 'done'
    | 'missing'
    | 'cancelled'
    | 'masked'
    | 'revoked'
    | 'clarify'
  log: { role: string; message: string; elapsed_ms?: number }[]
  minutes: number
  question?: string
  busy?: boolean
  fallback?: boolean
  reason?: string
  route?: string
  prompt?: string
  mission?: {
    roles: string[]
    parallel?: boolean
    progressive?: boolean
    first: boolean
    pace: string
    overflow?: boolean
    missing?: number[]
    parts: { text: string; ref?: number; mode?: string }[]
  }
  profile?: {
    attempts: number
    fixed: number
    assisted: number
    recheck?: number
    weak: { label: string; missing?: string[] }[]
  }
  subjective?: boolean
  hint?: string
  helped?: boolean
  conflicts?: { filename: string; page: number; quote: string; ref: string }[]
  feedback?: {
    level: keyof typeof copy.outcomes
    round: number
    method?: string
    score?: number
    items: { label: string; met: boolean; source?: string; state?: string }[]
    next: string
    reference: string
  }
  ref?: string
  quote?: string
  sources?: { section?: string; ref: string; filename: string; page: number; quote: string }[]
  steps?: { text: string; ref: number }[]
  pitfall?: string
  previous_question?: string
  turns?: { question: string; lesson: string; page: number; filename: string; correct?: boolean }[]
  mode?: string
  lesson?: string
  model?: boolean
  vector?: boolean
  intent?: string
  goal?: string
  focus?: string
  plan?: { title: string; minutes: number }[]
  blank?: string
  answer?: string
  correct?: boolean
}
type Props = {
  team?: ReactNode
  progress?: CourseProgress
  onBlock?: (value: boolean) => void
  workspace: string
  course: Course
  active: boolean
  refresh: () => Promise<void>
  preview: (item: Citation) => ReactNode
  transfer: (ref: string, lesson: { goal: string; minutes: number; focus?: string }) => void
}
function message(e: unknown) {
  const status = e instanceof Error ? e.message : ''
  if (status === '413') return '文件超过 12 MB，请分成较小的文件。'
  if (status === '422') return '无法处理输入。请检查问题、文件类型、页数及文字层。'
  if (status === '409') return '课程已变化或有其他任务正在执行，请同步进度。'
  if (status === '404') return '当前课程或个人知识库不可用，请检查访问范围。'
  return '连接中断。' + copy.retry
}
export function LiveLesson({
  onBlock,
  team,
  progress,
  workspace,
  course,
  active,
  refresh,
  transfer,
  preview,
}: Props) {
  const path = 'courses/' + course.id + '/lesson'
  const [task, setTask] = useState<Task | null>()
  const desk = useCourseDraft(workspace)
  const [question, setQuestion] = useState(desk?.question?.slice(0, 500) ?? '')
  const [reply, setReply] = useState(false)
  const fieldRef = useRef<HTMLTextAreaElement>(null)
  const [minutes, setMinutes] = useState(15)
  const [selected, setSelected] = useState('')
  const [cloud, setCloud] = useState(false)
  const [textbook, setTextbook] = useState(!!desk?.question)
  const [talking, setTalking] = useState(false)
  const [draft, setDraft] = useState('')
  const [follow, setFollow] = useState(false)
  const chat = useStudyChat()
  const [settings, setSettings] = useState(false)
  const [quizMenu, setQuizMenu] = useState(false)
  const [sent, setSent] = useState<{ id: string; revision: number; text: string }>()
  const [answer, setAnswer] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const stop = useRef(false)
  const controller = useRef<AbortController | null>(null)
  const [pieces, setPieces] = useState<string[]>([])
  const [consent, setConsent] = useState('')
  const ticket = task?.id + '-' + task?.revision
  const roleNames: Record<string, string> = {
    knowledge: names[0],
    teacher: names[1],
    practice: names[2],
    validator: names[3],
    planner: names[4],
  }
  const lock = useRef(false)
  const generation = useRef<symbol | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const links = course.links.filter(s => !s.unavailable)
  const link = links.find(s => s.id === task?.ref)
  const current = selected && links.some(s => s.id === selected) ? selected : ''
  const photo = usePhotoQuestion(workspace, course, selected, active, busy, question, setQuestion)
  const load = useCallback(async () => {
    const seq = Symbol()
    generation.current = seq
    setError('')
    try {
      const next = await study<Task | null>(workspace, path)
      if (seq === generation.current) setTask(next)
    } catch (e) {
      if (seq === generation.current) {
        setTask(undefined)
        setError(message(e))
      }
    }
  }, [workspace, path])
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (!active) void load()
    }, 0)
    return () => {
      window.clearTimeout(timer)
      generation.current = null
      controller.current?.abort()
      stop.current = true
    }
    // Course revision includes changes to linked materials.
  }, [load, course.revision, active])
  async function upload(f: File) {
    if (lock.current) return
    setError('')
    setNotice('')
    if (f.size > 12 * 1024 * 1024) {
      setError(message(new Error('413')))
      return
    }
    lock.current = true
    setBusy(true)
    try {
      const info = await uploadLesson(workspace, course, f)
      setNotice(
        info.added
          ? `已解析 ${info.pages} 处文字，新增 ${info.added} 处关联。`
          : '资料已关联，无需重复添加。'
      )
      setSelected('')
      await refresh()
    } catch (e) {
      setError(message(e))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  async function run(action: string) {
    if (lock.current) return
    const seq = Symbol()
    generation.current = seq
    lock.current = true
    stop.current = false
    setBusy(true)
    setError('')
    setNotice('')
    setQuizMenu(false)
    if (action !== 'ask') {
      setCloud(false)
      setSettings(false)
      if (action !== 'hint') setFollow(false)
    }
    let row = task
    setConsent('')
    setPieces([])
    try {
      for (let i = 0; i < 8; i++) {
        const data =
          action === 'ask'
            ? {
                question,
                minutes,
                ...(current ? { citation_id: current } : {}),
                ...(cloud && course.cloud_available ? { cloud: true } : {}),
                ...(row && (row.state === 'ready' || (row.state === 'done' && follow))
                  ? { follow_up: follow, id: row.id, revision: row.revision }
                  : {}),
              }
            : {
                id: row?.id,
                revision: row?.revision,
                ...(action === 'submit'
                  ? {
                      answer,
                      ...(row?.subjective && consent === ticket && course.grading_available
                        ? { cloud: true }
                        : {}),
                    }
                  : {}),
              }
        const body = { action, request_id: crypto.randomUUID(), ...data }
        let next: Task
        if (action === 'ask' && course.streaming) {
          controller.current = new AbortController()
          next = await streamLesson<Task>(
            workspace,
            path,
            body,
            controller.current.signal,
            t => {
              if (seq === generation.current) setTask(t)
            },
            text => {
              if (seq === generation.current) setPieces(prev => (text ? [...prev, text] : []))
            }
          )
        } else next = await study<Task>(workspace, path, body)
        if (seq !== generation.current) return
        if (action === 'submit' && next.state === 'done')
          setSent({ id: next.id, revision: next.revision, text: answer })
        if (action === 'ask' || action === 'cancel' || action === 'revise') setSent(undefined)
        if (action === 'ask') setSettings(false)
        row = next
        setTask(next)
        if (action === 'ask') {
          setCloud(false)
          setFollow(false)
          setReply(false)
          setQuestion('')
        }
        if (['practice', 'open_practice', 'subjective', 'revise', 'submit'].includes(action))
          setAnswer('')
        if (next.state !== 'running' && !(stop.current && next.state === 'ready')) break
        action = stop.current ? 'cancel' : 'advance'
      }
    } catch (e) {
      if (seq === generation.current) {
        if (controller.current?.signal.aborted) await load()
        else setError(message(e))
      }
    } finally {
      controller.current = null
      setPieces([])
      lock.current = false
      setBusy(false)
    }
  }
  const readyId = chat && task?.state === 'ready' ? task.id : undefined
  useEffect(() => {
    if (readyId) setFollow(true)
  }, [readyId])
  const composing = reply && task?.state === 'ready'
  const open =
    composing || !task || ['cancelled', 'done', 'missing', 'clarify'].includes(task.state)
  const visible =
    task &&
    !task.sources?.some(s => !links.some(l => l.id === s.ref)) &&
    ['ready', 'done'].includes(task.state) &&
    link
  const canTeam =
    !busy &&
    task !== undefined &&
    (!task || ['ready', 'done', 'missing', 'clarify', 'cancelled'].includes(task.state))
  useEffect(() => {
    onBlock?.(!canTeam || talking || photo.pending)
  }, [canTeam, talking, onBlock, photo.pending])
  const preferences = (
    <>
      <select
        aria-label={copy.scope}
        className={input + ' w-full sm:w-auto sm:flex-1'}
        disabled={busy}
        value={current}
        onChange={e => setSelected(e.target.value)}
      >
        <option value="">{copy.all}</option>
        {links.map(s => (
          <option key={s.id} value={s.id}>
            {displayName(s.filename)} · {s.page}
          </option>
        ))}
      </select>
      <label>
        {copy.minutes}{' '}
        <input
          className={input + ' w-20'}
          type="number"
          title={copy.short}
          required
          min={3}
          max={180}
          value={minutes || ''}
          onChange={e => setMinutes(Number(e.target.value))}
          disabled={busy}
        />
      </label>
    </>
  )
  const uploadField = (
    <>
      <input
        type="file"
        ref={file}
        hidden
        accept=".md,.txt,.pptx,.docx,.pdf"
        onChange={e => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) void upload(f)
        }}
      />
    </>
  )
  const consentBox = (
    <>
      {course.cloud_available && (
        <label className="flex items-start gap-2 text-xs leading-5">
          <input
            type="checkbox"
            className="mt-1"
            checked={cloud}
            disabled={busy}
            onChange={e => setCloud(e.target.checked)}
          />
          {copy.consent}
        </label>
      )}
    </>
  )
  const analysis = task && (
    <>
      {task.profile && task.profile.attempts > 0 && (
        <div className="space-y-1 rounded-lg bg-muted/50 p-3 text-xs">
          <strong>{copy.recent}</strong> ·{' '}
          {copy.summary(task.profile.attempts, task.profile.fixed, task.profile.assisted)}
          {!!task.profile.recheck && task.state !== 'answer' && (
            <p>{copy.recheck(task.profile.recheck)}</p>
          )}
          {task.profile.weak.length > 0 && task.state !== 'answer' && !task.mission?.first && (
            <p>
              {copy.weak} ·{' '}
              {task.profile.weak
                .map(
                  w =>
                    w.label +
                    (w.missing?.length
                      ? '（' + copy.deficient + ' ' + w.missing.join('、') + '）'
                      : '')
                )
                .join('、')}
            </p>
          )}
        </div>
      )}
      {task.mission && (
        <div className="space-y-1 text-xs text-muted-foreground">
          {task.mission.pace} ·{' '}
          {task.mission.parallel
            ? copy.parallel
            : task.mission.roles.map(r => roleNames[r]).join(' → ')}
          {task.mission.overflow && <p>{copy.overflow}</p>}
          {!!task.mission.missing?.length && task.state === 'missing' && (
            <p>{copy.gaps(task.mission.missing)}</p>
          )}
          {task.mission.parts.map((p, i) => (
            <p key={i}>
              {i + 1}. {p.mode ? p.mode + ' · ' : ''}
              {p.text} ·{' '}
              {p.ref ? '依据 ' + p.ref : task.state === 'missing' ? '缺少依据' : '正在查找'}
            </p>
          ))}
        </div>
      )}
    </>
  )
  const submission =
    sent && task?.state === 'done' && sent.id === task.id && sent.revision === task.revision
      ? sent.text
      : null
  const feedback = task && (
    <>
      {task.state === 'done' && task.feedback && (
        <div role="status" className="space-y-2 rounded-2xl border border-border bg-card p-4">
          <p className="font-medium">
            {copy.outcomes[task.feedback.level]} · {copy.round} {task.feedback.round} {copy.times}
          </p>
          {(!chat || !submission) && <p>{task.prompt}</p>}
          {task.feedback.method === 'ai' && <p>{copy.score(task.feedback.score ?? 0)}</p>}
          {task.helped && <p>{copy.usedHint}</p>}
          {task.feedback.items.map((point, i) => (
            <p key={i} className={point.met ? 'text-primary' : 'text-muted-foreground'}>
              {point.met ? copy.met : point.state === 'wrong' ? '存在矛盾' : copy.missingPoint} ·{' '}
              {point.label}
              {point.source && <span>{copy.sourceSpan(point.source)}</span>}
            </p>
          ))}
          <p className="font-medium">{task.feedback.next}</p>
          <details>
            <summary className="cursor-pointer">{copy.reference}</summary>
            <p>{task.feedback.reference}</p>
          </details>
          {task.feedback.level !== 'pass' && task.feedback.round < 2 && (
            <button
              className={btn}
              type="button"
              disabled={busy}
              onClick={() => void run('revise')}
            >
              {copy.revise}
            </button>
          )}
        </div>
      )}
      {task.state === 'done' && !task.feedback && (
        <p className="font-medium">
          {task.correct ? copy.correct : copy.incorrect} · {task.answer}
        </p>
      )}
    </>
  )
  const plan = task && (
    <>
      <div className="rounded-lg bg-muted/50 p-3">
        <strong>
          {copy.plan} · {task.minutes}
          {' 分钟'}
        </strong>
        <ol>
          {task.plan?.map(x => (
            <li key={x.title} className="mt-1 flex justify-between gap-2">
              <span>{x.title}</span>
              <span className="shrink-0">
                {x.minutes}
                {' 分钟'}
              </span>
            </li>
          ))}
        </ol>
      </div>
    </>
  )
  const hints = task && (
    <>
      {task.subjective &&
        (task.hint ? (
          <p>{copy.hint(task.hint)}</p>
        ) : (
          <button
            type="button"
            className={btn}
            disabled={busy || task.busy}
            onClick={() => void run('hint')}
          >
            {copy.showHint}
          </button>
        ))}
      {task.subjective && course.grading_available && (
        <label className="flex items-start gap-2 text-xs leading-5">
          <input
            type="checkbox"
            checked={consent === ticket}
            disabled={busy || task.busy}
            onChange={e => setConsent(e.target.checked ? ticket : '')}
          />
          {copy.gradeNote}
        </label>
      )}
      {consent !== ticket && <p className="text-xs text-muted-foreground">{copy.localGrade}</p>}
    </>
  )
  const sources = visible && link && (
    <div className="space-y-3 py-2">
      {' '}
      <div className="space-y-1 border-l-2 border-primary pl-3">
        <p className="text-xs text-muted-foreground">
          {copy.source} 1 · {displayName(link.filename)} · {link.page} {task.sources?.[0]?.section}
        </p>
        <blockquote>{task.quote}</blockquote>
        {preview(link)}
      </div>
      {task.sources?.slice(1).map((s, i) => {
        const source = links.find(l => l.id === s.ref)
        return (
          source && (
            <div key={i} className="space-y-1 border-l-2 border-primary pl-3">
              <p className="text-xs text-muted-foreground">
                {copy.source} {i + 2} · {displayName(source.filename)} · {source.page} {s.section}
              </p>
              <blockquote>{s.quote}</blockquote>
              {preview(source)}
            </div>
          )
        )
      })}
    </div>
  )
  const log = task && (
    <details className="text-xs text-muted-foreground" open={task.state === 'running'}>
      <summary className="cursor-pointer">
        {copy.progress} · {task.log.length}/5
      </summary>
      {task.log.map((item, i) => (
        <p key={item.role} className="mt-1 flex gap-1">
          <Check className="size-4 shrink-0 text-primary" />
          {roleNames[item.role] ?? names[i]} · {item.message}
          {item.elapsed_ms != null && (
            <span className="ml-auto tabular-nums">{(item.elapsed_ms / 1000).toFixed(2)} s</span>
          )}
        </p>
      ))}
    </details>
  )
  const content = (
    <>
      {busy && (
        <p role="status" className="flex items-center gap-2 text-primary">
          <LoaderCircle className="size-4 animate-spin" />
          {task?.state === 'running'
            ? (roleNames[task.mission?.roles[task.log.length] ?? ''] ?? names[task.log.length])
            : copy.loading}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {task && task.state !== 'cancelled' && (
        <div className="min-w-0 space-y-3 break-words">
          {!chat && analysis}
          {busy && task.state === 'running' && pieces.length > 0 && (
            <div className="rounded-lg border border-border p-3" aria-busy="true">
              {task.mission?.progressive && (
                <p className="mb-1 text-xs text-muted-foreground">{copy.pendingReview}</p>
              )}
              <p className="whitespace-pre-wrap" data-live-text="true">
                {pieces.join('')}
                <span
                  aria-hidden="true"
                  className="ml-0.5 inline-block h-4 w-0.5 animate-pulse bg-primary align-middle"
                />
              </p>
            </div>
          )}
          {!chat && task.question && <p className="font-medium">{task.question}</p>}
          {chat && task.state !== 'running'
            ? task.state !== 'answer' && (
                <details className="text-xs text-muted-foreground">
                  <summary className="cursor-pointer">协作过程 · {task.log.length} 步</summary>
                  {analysis}
                  {log}
                  {task.route && (
                    <p>
                      {copy.route} · {task.route}
                    </p>
                  )}
                </details>
              )
            : log}
          {task.state === 'clarify' && (
            <div className="space-y-2 rounded-2xl border border-border bg-card p-4" role="status">
              <p className="font-medium">{copy.issue}</p>
              {task.conflicts?.map((s, i) => (
                <blockquote key={i} className="border-l-2 border-primary pl-3">
                  <p>{s.quote}</p>
                  <span className="text-xs text-muted-foreground">
                    {displayName(s.filename)} · {s.page}
                  </span>
                </blockquote>
              ))}
            </div>
          )}
          {task.state === 'missing' && <p role="status">{copy.missing}</p>}
          {task.state === 'masked' && <p>{copy.hidden}</p>}
          {(task.state === 'revoked' || (task.ref && !link)) && <p>{copy.revoked}</p>}
          {task.fallback && (
            <p role="status">
              {task.mission?.progressive ? copy.corrected : copy.fallback} {task.reason}
            </p>
          )}
          {visible && link && (
            <>
              <p className="text-xs text-muted-foreground">
                {task.model
                  ? task.mission?.progressive
                    ? copy.coached
                    : copy.verified
                  : task.vector
                    ? copy.assisted
                    : copy.offline}{' '}
                · {task.intent}
              </p>
              {!chat && task.turns?.length ? (
                <details className="rounded-lg bg-muted/50 p-3">
                  <summary className="cursor-pointer font-medium">
                    {copy.earlier} · {task.turns.length}
                  </summary>
                  {task.turns.map((turn, i) => (
                    <div key={i} className="mt-2 space-y-1 border-t border-border pt-2">
                      <p className="font-medium">{turn.question}</p>
                      <p>{turn.lesson}</p>
                      <p className="text-xs text-muted-foreground">
                        {displayName(turn.filename)} · {turn.page}{' '}
                        {turn.correct === false ? copy.left : ''}
                      </p>
                    </div>
                  ))}
                </details>
              ) : null}
              {!chat && task.route && (
                <p className="text-xs text-muted-foreground">
                  {copy.route} · {task.route}
                </p>
              )}
              {!chat && task.mode && (
                <p className="text-xs font-medium text-primary">{task.mode}</p>
              )}
              {!chat && task.previous_question && (
                <p className="text-xs text-muted-foreground">
                  {copy.previous} · {task.previous_question}
                </p>
              )}
              {task.lesson && (!chat || !task.steps?.some(s => s.text === task.lesson)) && (
                <p className="leading-7">{task.lesson}</p>
              )}
              {!!task.steps?.length && (
                <ol className="list-decimal space-y-1 pl-5 leading-6">
                  {task.steps.map((step, i) => (
                    <li key={i}>
                      {step.text}{' '}
                      <span className="text-xs text-primary">{`[依据 ${step.ref}]`}</span>
                    </li>
                  ))}
                </ol>
              )}
              {task.pitfall && (
                <p className="rounded-lg bg-muted/50 p-3">
                  {copy.pitfall} · {task.pitfall}
                </p>
              )}
              {chat ? (
                <details className="rounded-xl border border-border px-4 py-2 text-sm">
                  <summary className="cursor-pointer font-medium">
                    {copy.source} · {displayName(link.filename)}
                    {(task.sources?.length ?? 0) > 1 ? ' 等 ' + task.sources!.length + ' 处' : ''}
                  </summary>
                  {sources}
                </details>
              ) : (
                sources
              )}
              {!chat && feedback}
              {chat ? (
                <details>
                  <summary className="cursor-pointer text-sm text-muted-foreground">
                    复习建议 · {task.minutes} 分钟
                  </summary>
                  {plan}
                </details>
              ) : (
                plan
              )}
              {task.goal && (
                <button
                  className={btn}
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    transfer(link.id, {
                      goal: task.goal!,
                      minutes: task.minutes,
                      focus: task.focus,
                    })
                    setNotice(copy.transferHint)
                  }}
                >
                  {copy.transfer}
                </button>
              )}
            </>
          )}
          {!chat && task.state === 'answer' && (
            <form
              className="space-y-2"
              onSubmit={e => {
                e.preventDefault()
                void run('submit')
              }}
            >
              {task.prompt ? (
                <>
                  <strong>{copy.openPractice}</strong>
                  <p>{task.prompt}</p>
                  <textarea
                    className={input + ' block w-full resize-y'}
                    rows={4}
                    aria-label={copy.write}
                    placeholder={copy.write}
                    value={answer}
                    onChange={e => setAnswer(e.target.value)}
                    disabled={busy}
                    maxLength={1200}
                    required
                  />
                  {hints}
                  <button
                    className={primary}
                    type="submit"
                    disabled={busy || task.busy || !answer.trim()}
                  >
                    {copy.grade}
                  </button>
                </>
              ) : (
                <>
                  <strong>{copy.blank}</strong>
                  <p>{task.blank}</p>
                  <div className="flex flex-wrap gap-2">
                    <input
                      className={input + ' flex-1'}
                      placeholder={copy.answer}
                      aria-label={copy.answer}
                      disabled={busy}
                      required
                      maxLength={120}
                      value={answer}
                      onChange={e => setAnswer(e.target.value)}
                    />
                    <button
                      type="submit"
                      className={primary}
                      disabled={busy || task.busy || !answer.trim()}
                    >
                      {copy.submit}
                    </button>
                  </div>
                </>
              )}
              <p className="text-xs text-muted-foreground">{copy.testNote}</p>
            </form>
          )}
          <div className="flex flex-wrap gap-2">
            {visible && task.state === 'ready' && !quizMenu && (!composing || chat) && (
              <button
                type="button"
                className={btn}
                disabled={busy}
                onClick={() => void run('open_practice')}
              >
                {copy.openPractice}
              </button>
            )}
            {visible && task.state === 'ready' && !quizMenu && (!composing || chat) && (
              <button
                type="button"
                className={btn}
                disabled={busy}
                onClick={() => void run('subjective')}
              >
                {copy.subjective}
              </button>
            )}
            {visible && task.state === 'ready' && !composing && !chat && (
              <button
                type="button"
                className={btn}
                disabled={busy}
                onClick={() => {
                  setReply(true)
                  setFollow(true)
                  setCloud(false)
                  window.requestAnimationFrame(() => fieldRef.current?.focus())
                }}
              >
                {copy.next}
              </button>
            )}
            {visible && task.state === 'ready' && !quizMenu && (
              <button
                type="button"
                className={primary}
                disabled={busy}
                onClick={() => {
                  setReply(false)
                  setFollow(false)
                  setCloud(false)
                  void run('practice')
                }}
              >
                {copy.practice}
              </button>
            )}
            {!busy &&
              task.state === 'running' &&
              (task.busy ? (
                <p>{copy.wait}</p>
              ) : (
                <button type="button" className={primary} onClick={() => void run('advance')}>
                  {copy.resume}
                </button>
              ))}
            {busy && task.state === 'running' && (
              <button
                type="button"
                className={btn}
                onClick={() => {
                  stop.current = true
                  controller.current?.abort()
                }}
              >
                {copy.stop}
              </button>
            )}
            {!open && !busy && (
              <button type="button" className={btn} onClick={() => void run('cancel')}>
                {copy.cancel}
              </button>
            )}
          </div>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {(error || task?.busy || task?.state === 'masked') && !busy && (
        <button type="button" className={btn} onClick={() => void load()}>
          {copy.reload}
        </button>
      )}
    </>
  )
  if (chat && !active) {
    if (chat.team && canTeam && team) return <>{team}</>
    const blank = !task || task.state === 'cancelled'
    const answering = task?.state === 'answer'
    const ready = task?.state === 'ready'
    const label = task?.prompt ? copy.write : copy.answer
    const invalidTime = !Number.isInteger(minutes) || minutes < 3 || minutes > 180
    const upload = () => file.current?.click()
    if (
      course.dialog_model &&
      !textbook &&
      task !== undefined &&
      (!task ||
        ['ready', 'done', 'cancelled', 'clarify', 'missing', 'revoked'].includes(task.state))
    ) {
      return (
        <>
          {uploadField}
          <HomeDialog
            workspace={workspace}
            course={course}
            progress={progress}
            draft={draft}
            setDraft={setDraft}
            busy={busy || talking}
            block={setTalking}
            notice={error || notice}
            upload={upload}
            read={value => {
              setQuestion(value.slice(0, 500))
              setNotice(value.length > 500 ? '教材问题只带入前 500 字，请核对后发送。' : '')
              setTextbook(true)
              setFollow(false)
              setCloud(false)
              setSettings(false)
            }}
          />
        </>
      )
    }
    const askBox = (
      <StudyComposer
        label={copy.label}
        fieldRef={fieldRef}
        value={question}
        change={setQuestion}
        photo={photo.composer}
        placeholder={photo.attached ? '可补充问题，或直接发送图片…' : photo.canFollow ? '继续追问，例如“第二步怎么算的？”或“换种方法讲”…' : ready || follow ? '继续追问，或选择一道练习…' : '输入想弄懂的问题…'}
        disabled={busy || task === undefined || photo.pending}
        locked={photo.reading || (photo.joint ? photo.invalid : invalidTime)}
        limit={500}
        action={photo.attached ? '发送图片答题' : photo.joint ? '发送问题' : copy.ask}
        send={() => {
          if (photo.joint) return void photo.send()
          photo.leave()
          void run('ask')
        }}
        tools={
          <>
            {question.trim() && !answering && !photo.attached && (
              <ClassroomEntry course={course} entry={{ question }} disabled={busy || photo.pending} />
            )}
            {course.dialog_model && (
              <button
                type="button"
                className={chip}
                disabled={busy}
                onClick={() => {
                  setTextbook(false)
                  setNotice('')
                  setCloud(false)
                }}
              >
                返回智能对话
              </button>
            )}
            {!ready && !composing && !photo.attached && (
              <Tooltip inlineAnchor label={copy.upload}>
                <button
                  type="button"
                  disabled={busy}
                  aria-label={copy.upload}

                  className="rounded-full p-2 hover:bg-muted"
                  onClick={upload}
                >
                  <Plus size={18} />
                </button>
              </Tooltip>
            )}
            {ready && visible && !photo.attached && (
              <button
                type="button"
                disabled={busy}
                className={chip}
                aria-expanded={quizMenu}
                onClick={() => {
                  setQuizMenu(!quizMenu)
                  setSettings(false)
                }}
              >
                自测
              </button>
            )}
            {!photo.attached && <Tooltip inlineAnchor label="自测设置与检索范围">
              <button
                type="button"
                aria-expanded={settings}
                aria-label="检索范围与时间"

                className={course.cloud_available ? chip : 'rounded-full p-2 hover:bg-muted'}
                onClick={() => {
                  setSettings(!settings)
                  setQuizMenu(false)
                }}
              >
                <SlidersHorizontal size={16} />
                {course.cloud_available && '自测设置'}
              </button>
            </Tooltip>}
          </>
        }
        caption={
          photo.joint ? photo.caption : cloud
            ? '本次已选择北京百炼，发送前请核对范围'
            : current
              ? '仅检索 ' +
                displayName(links.find(s => s.id === current)!.filename) +
                ' · ' +
                links.find(s => s.id === current)!.page
              : course.cloud_available
                ? '自测默认在本机处理，可在「自测设置」调整检索范围'
                : undefined
        }
        extra={
          <>
            {!photo.attached && quizMenu && ready && visible && (
              <div className="flex flex-wrap gap-2 p-1">
                <button className={chip} disabled={busy} onClick={() => void run('practice')}>
                  原文填空
                </button>
                <button className={chip} disabled={busy} onClick={() => void run('open_practice')}>
                  开放式练习
                </button>
                <button className={chip} disabled={busy} onClick={() => void run('subjective')}>
                  主观题练习
                </button>
              </div>
            )}
            {!photo.attached && settings && (
              <div className="space-y-2 rounded-2xl border border-border bg-card p-3 text-sm">
                <div className="flex flex-wrap gap-2">{preferences}</div>
                <p className="text-xs text-muted-foreground">{copy.description}</p>
                {consentBox}
              </div>
            )}
            {!photo.joint && invalidTime && <p role="alert">{copy.short}</p>}
            {!photo.joint && (ready || task?.state === 'done') && (
              <label className="flex items-center gap-2 px-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={follow}
                  onChange={e => setFollow(e.target.checked)}
                  disabled={busy}
                />
                {copy.follow}
              </label>
            )}
          </>
        }
      />
    )
    const answerBox = (
      <StudyComposer
        key={task?.id}
        label={label}
        placeholder={label}
        value={answer}
        change={setAnswer}
        send={() => void run('submit')}
        disabled={busy || task?.busy}
        action={task?.prompt ? copy.grade : copy.submit}
        answer
        limit={task?.prompt ? 1200 : 120}
      />
    )
    return (
      <ChatPane
        label={copy.title}
        step={String(task?.id) + task?.state + task?.revision + (photo.latest ? 'photo:' + photo.pending : '')}
        center={blank && !error && !photo.latest}
        footer={answering ? answerBox : open || ready ? askBox : null}
      >
        {uploadField}
        {blank && !error && !photo.latest && (
          <Welcome
            title="今天想学点什么？"
            subtitle={
              photo.joint ? '拍下难题，或直接提问。选中课程素材后，回答会优先查找教材依据。' : links.length
                ? '结合「' + course.course + '」的教材提问，讲解后可以直接自测。'
                : '上传课堂讲义，再围绕教材提问、练习和复习。'
            }
          >
            <div className="lesson-start flex flex-wrap justify-center gap-2">
              <button className={chip} disabled={busy} onClick={upload}>
                <FileUp size={15} />
                上传讲义
                <small aria-hidden="true">用课堂资料提问</small>
              </button>
              <button className={chip} disabled={busy} onClick={() => chat.show('training')}>
                <BookOpenCheck size={15} />
                独立复测
                <small aria-hidden="true">检查掌握程度</small>
              </button>
              <button className={chip} disabled={busy} onClick={() => chat.show('notes')}>
                记录疑问
                <ArrowUpRight size={14} />
                <small aria-hidden="true">留到课后再看</small>
              </button>
            </div>
            {links.length > 0 && (
              <button
                className="max-w-full truncate text-xs text-muted-foreground hover:text-foreground"
                onClick={() => chat.show('materials')}
              >
                {displayName(links[0].filename)} · 已关联 {links.length} 处教材
              </button>
            )}
            {process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && (
              <StudyNext
                workspace={workspace}
                progress={progress}
                training={busy ? undefined : () => chat.show('training')}
              />
            )}
          </Welcome>
        )}
        {!photo.latest && !blank && photo.turns}
        {visible &&
          task.turns?.map((turn, i) => (
            <article key={i} className="space-y-3 pb-5">
              <Student>{turn.question}</Student>
              <Tutor />
              <p>{turn.lesson}</p>
              <p className="text-xs text-muted-foreground">
                {displayName(turn.filename)} · 第 {turn.page} 页{' '}
                {turn.correct === false && copy.left}
              </p>
            </article>
          ))}
        {task?.question && (
          <div data-current-turn={photo.latest ? undefined : ''}>
            <Student>{task.question}</Student>
            {!question.trim() && !answering && !photo.latest && (
              <ClassroomEntry course={course} entry={{ question: task.question }} disabled={busy} />
            )}
          </div>
        )}
        {!blank && <Tutor />}
        {answering && (
          <article className="space-y-3 rounded-2xl border border-border bg-card p-5">
            <h2 className="text-sm font-semibold text-primary">
              {task.subjective ? copy.subjective : task.prompt ? copy.openPractice : copy.blank}
            </h2>
            <p className="whitespace-pre-wrap text-base">{task.prompt || task.blank}</p>
            {task.prompt && hints}
            <p className="text-xs text-muted-foreground">{copy.testNote}</p>
          </article>
        )}
        {task?.state === 'done' && (
          <div className="space-y-3">
            {submission && (
              <>
                <p>{task.prompt || task.blank}</p>
                <Student>{submission}</Student>
                <Tutor />
              </>
            )}
            {feedback}
          </div>
        )}
        {desk?.question === question && question && <p>{copy.from}</p>}
        {content}
        {photo.latest && photo.turns}
      </ChatPane>
    )
  }
  if (active) return <p className="text-xs text-muted-foreground">{copy.hidden}</p>
  return (
    <>
      {!active &&
        !busy &&
        task !== undefined &&
        (!task || ['ready', 'done', 'missing', 'clarify', 'cancelled'].includes(task.state)) &&
        team}
      <section
        aria-label={copy.title}
        className="min-w-0 space-y-3 rounded-xl border border-border bg-card p-4 text-sm"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="flex items-center gap-2">
            <BookOpen className="size-4 text-primary" />
            {copy.title}
          </strong>
          {open && !composing && (
            <>
              {uploadField}
              <button
                type="button"
                className={btn + ' inline-flex items-center gap-2'}
                disabled={busy}
                onClick={() => file.current?.click()}
              >
                <FileUp className="size-4" />
                {copy.upload}
              </button>
            </>
          )}
        </div>
        {open && (
          <form
            className="space-y-2"
            onSubmit={e => {
              e.preventDefault()
              void run('ask')
            }}
          >
            <p className="text-xs leading-5 text-muted-foreground">{copy.description}</p>
            {desk?.question === question && question && (
              <p className="text-xs text-primary">{copy.from}</p>
            )}
            <textarea
              ref={fieldRef}
              aria-label={copy.label}
              placeholder={copy.placeholder}
              value={question}
              onChange={e => setQuestion(e.target.value)}
              className={input + ' block w-full resize-y'}
              rows={2}
              maxLength={500}
              required
              disabled={busy}
            />
            <div className="flex flex-wrap items-center gap-2">
              {preferences}
              <button
                type="submit"
                className={primary}
                disabled={busy || !question.trim() || task === undefined}
              >
                {copy.ask}
              </button>
            </div>
            {(task?.state === 'done' || composing) && (
              <label className="flex items-start gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={follow}
                  disabled={busy}
                  onChange={e => setFollow(e.target.checked)}
                />
                {copy.follow}
              </label>
            )}
            {consentBox}
            {!cloud && <p className="text-xs text-muted-foreground">{copy.local}</p>}
          </form>
        )}
        {content}
      </section>
    </>
  )
}
