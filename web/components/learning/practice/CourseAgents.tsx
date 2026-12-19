'use client'

import { useEffect, useEffectEvent, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { study, type Session } from '@/lib/course-library'

const copy = {
  region: '多智能体学习',
  heading: '课程协作学习',
  mode: '离线规则 · 不调用模型',
  request: '学习需求',
  example: '用 15 分钟讲解栈，练习空栈弹出，再安排复习',
  help: '支持二分查找和栈。可单独查资料、看讲解、做练习或规划复习。未填时间按 15 分钟安排。',
  scope: '协作资料范围',
  recent: '自动查找最近六处关联',
  start: '开始协作',
  source: '讲义原文',
  lesson: '知识讲解',
  confirmNote: '确认后立即开始计时，提交后自动核验并调整本轮剩余计划。',
  resume: '继续执行',
  confirm: '确认并开始练习',
  retry: '重新核验',
  syncAnswer: '同步答题记录',
  cancel: '取消任务',
  resend: '重试上次请求',
  sync: '同步任务',
  samples: '模拟课程自测 · 选择已核验问题',
  sampleHelp:
    '请先关联对应的模拟讲义。选择问题会填入 15 分钟的讲解和练习需求，可修改分钟数。本页不会发送资料或产生新费用。',
  warmup: '先试一题（不计入独立复测）',
  reveal: '查看推演过程',
  due: '复测时间条件最早于北京时间 ',
  dueNote: ' 满足，届时仍需核对题目和学习记录。',
}

const steps: Record<string, string> = {
  retrieve: '查找讲义',
  teach: '讲解知识',
  select: '选练习',
  plan: '规划时间',
  verify: '核验',
  begin: '开始练习',
  assess: '复核作答',
  adjust: '调整计划',
}
const agents: Record<string, string> = {
  knowledge: '知识管理',
  teacher: '课程教学',
  practice: '练习',
  planner: '学习规划',
  validator: '验证',
}
const issues: Record<string, string> = {
  source:
    '未找到可用的对应原文。请在课程资料中关联含有相关文字的页面，或检查原引用。自动查找范围是最近六处关联。',
  time: '当前时间不足或先修条件不满足。请取消后增加可用分钟，或先完成基础练习。',
  verification: '独立核验未通过，流程已暂停。请检查题目或作答记录。',
  stale: '学习记录或计划已改变。请重新核对，已有记录会保留。',
  changed: '课程已有更新，请以下方最新的练习记录和计划为准。',
  pending: '目标正在等待核验。请先查看练习记录，或改选其他条件。',
  active: '请先完成或跳过已打开的练习。',
  budget: '已达到步骤上限，请重新发起任务。',
}
const grades: Record<string, string> = {
  correct: '回答正确',
  incorrect: '答案有误',
  partial: '作答不完整',
  unknown: '需核对格式',
  expired: '已到时',
  skipped: '已跳过',
}
const button =
  'rounded-lg border border-border bg-background px-3 py-2 text-sm hover:bg-muted disabled:opacity-50'
const primary =
  'rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground hover:opacity-90 disabled:opacity-50'
type Task = {
  suggestions?: string[]
  pilot?: {
    origin: 'simulation' | 'bailian'
    score: number
    quote: string
    review: string
    clarification?: string
    example: { prompt: string; answer: string; trace: string[] }
  }
  coaching?: string
  next_ms?: number | null
  first_reason?: string
  id: string
  revision: number
  state: 'running' | 'ready' | 'answer' | 'done' | 'blocked' | 'cancelled' | 'budget'
  issue?: string
  attempt?: string
  goal: string
  minutes: number
  steps: string[]
  log: { id: number; step: string; agent: string; ok: boolean; summary: string; ms: number }[]
  usage: { steps: number; tokens: number; cost_fen: number; calls: number }
  step_limit: number
  source?: { id: string; filename: string; page: number; quote: string }
  lesson?: string
  replaces?: boolean
  estimate?: number
  plan?: string[]
  grade?: string
  status?: string
  remaining?: string[]
  budget?: number
  applied?: boolean
}
type Command = {
  action: string
  request_id: string
  id?: string
  revision?: number
  text?: string
  citation_id?: string
}
type Props = {
  workspace: string
  id: string
  sources: { id: string; label: string; preview: ReactNode }[]
  session?: Session
  refresh: () => void
}

export function CourseAgents({ workspace, id, sources, session, refresh }: Props) {
  const { t } = useTranslation()
  const path = 'courses/' + id + '/agents'
  const [task, setTask] = useState<Task | null>()
  const [text, setText] = useState('')
  const [suggestions, setSuggestions] = useState<string[]>([])
  const [source, setSource] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState<Command>()
  const [stop, setStop] = useState(false)
  const cancelling = useRef(false)
  const alive = useRef(false)
  const generation = useRef(0)
  const locked = useRef(false)
  const active = !!session?.active
  const terminal = !task || ['done', 'budget', 'cancelled'].includes(task.state)
  const link = sources.find(s => s.id === task?.source?.id)
  const labels = (keys: string[]) => keys.map(k => t('study.' + k)).join(' → ')
  const command = (action: string, previous: Task): Command => ({
    action,
    id: previous.id,
    revision: previous.revision,
    request_id: crypto.randomUUID(),
  })

  async function load() {
    const request = ++generation.current
    setError('')
    setRetry(undefined)
    try {
      const current = await study<Task | null>(workspace, path)
      if (!alive.current || request !== generation.current) return
      setTask(current?.state ? current : null)
      setSuggestions(current?.suggestions ?? [])
      if (current?.state === 'answer' && !session) refresh()
    } catch {
      if (alive.current && request === generation.current) {
        setTask(undefined)
        setError('未能读取任务，原训练入口仍可用。')
      }
    }
  }

  async function execute(initial: Command) {
    if (locked.current) return
    locked.current = true
    generation.current++
    cancelling.current = false
    setBusy(true)
    setStop(false)
    setError('')
    setRetry(undefined)
    let cmd = initial
    try {
      while (alive.current) {
        const next = await study<Task>(workspace, path, cmd)
        if (!alive.current) return
        setTask(next)
        if (cancelling.current && ['running', 'ready', 'blocked'].includes(next.state)) {
          cmd = command('cancel', next)
        } else if (next.state === 'running') {
          cmd = command('advance', next)
        } else {
          if (next.state === 'answer' || next.grade) refresh()
          break
        }
      }
    } catch (err) {
      if (!alive.current) return
      const code = err instanceof Error ? err.message : ''
      if (code === '422') setError('请指定一个主题（二分查找或栈）和 1 至 180 分钟内的整数时长。')
      else if (code === '409') setError('另一处已有操作，请同步任务和计时状态。')
      else {
        setRetry(cmd)
        setError('连接中断，可安全重试上次请求。')
      }
    } finally {
      locked.current = false
      if (alive.current) setBusy(false)
    }
  }

  const initialize = useEffectEvent(load)
  useEffect(() => {
    alive.current = true
    const timer = window.setTimeout(initialize, 0)
    return () => {
      alive.current = false
      window.clearTimeout(timer)
    }
  }, [path, workspace])

  const updateResult = useEffectEvent(() => {
    if (!locked.current && task?.state === 'done' && task.grade) void load()
  })
  useEffect(() => {
    const timer = window.setTimeout(updateResult, 0)
    return () => window.clearTimeout(timer)
  }, [session?.execution?.revision])

  const follow = useEffectEvent(() => {
    if (
      task?.state === 'answer' &&
      !session?.active &&
      session?.history?.some(r => r.id === task.attempt)
    )
      void execute(command('advance', task))
  })
  useEffect(() => {
    const timer = window.setTimeout(follow, 0)
    return () => window.clearTimeout(timer)
  }, [task?.revision, session])

  return (
    <section
      aria-label={copy.region}
      className="min-w-0 space-y-3 rounded-xl border border-border bg-card p-4 text-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>{copy.heading}</strong>
        <span className="text-xs text-muted-foreground">
          {task?.pilot && link && !active && !task.issue
            ? task.pilot.origin === 'bailian'
              ? '百炼验证结果 · 本地回放'
              : '模拟响应 · 本地回放'
            : copy.mode}
        </span>
      </div>
      {terminal && !active && task !== undefined && (
        <form
          className="space-y-2"
          onSubmit={e => {
            e.preventDefault()
            void execute({
              action: 'create',
              text,
              citation_id: source,
              request_id: crypto.randomUUID(),
            })
          }}
        >
          <label className="block">
            {copy.request}
            <textarea
              required
              maxLength={500}
              rows={2}
              value={text}
              disabled={busy}
              className="mt-1 block w-full resize-y rounded-lg border border-border bg-background px-3 py-2"
              placeholder={copy.example}
              onChange={e => setText(e.target.value)}
            />
          </label>
          <p className="text-xs text-muted-foreground">{copy.help}</p>
          {suggestions.length > 0 && (
            <details className="text-xs">
              <summary className="cursor-pointer">{copy.samples}</summary>
              <p className="my-2 text-muted-foreground">{copy.sampleHelp}</p>
              <ul>
                {suggestions.map(question => (
                  <li key={question}>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setText(`用15分钟讲解并练习：${question}`)}
                      className="py-1 text-left text-primary hover:underline"
                    >
                      {question}
                    </button>
                  </li>
                ))}
              </ul>
            </details>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label={copy.scope}
              value={source}
              disabled={busy}
              onChange={e => setSource(e.target.value)}
              className={button + ' w-full min-w-0 max-w-full sm:w-auto sm:flex-1'}
            >
              <option value="">{copy.recent}</option>
              {sources.map(s => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
            <button type="submit" disabled={!text.trim() || busy || !!retry} className={primary}>
              {copy.start}
            </button>
          </div>
        </form>
      )}
      {task && task.state !== 'cancelled' && (
        <div className="space-y-2 break-words">
          <p role="status" className="font-medium">
            {t(task.goal === 'stack' ? 'study.topicStack' : 'study.topicBinary')} ·{' '}
            {`${task.minutes} 分钟 · `}
            {
              {
                running: '正在处理',
                ready: '待确认',
                answer: '请在下方作答',
                done: '已完成',
                blocked: '需要处理',
                budget: '已停止',
              }[task.state]
            }
          </p>
          <details className="text-xs leading-6 text-muted-foreground">
            <summary className="cursor-pointer">
              {`协作记录 · 已执行 ${task.usage.steps} 步 · 本次新增费用 ¥${(task.usage.cost_fen / 100).toFixed(2)}`}
            </summary>
            <p>{task.steps.map(k => steps[k]).join(' → ')}</p>
            <ol>
              {task.log.map(s => (
                <li key={s.id}>
                  {s.id}. {agents[s.agent]} · {`${s.summary}（${s.ms} 毫秒）`}
                </li>
              ))}
            </ol>
          </details>
          {task.issue && <p role="status">{issues[task.issue]}</p>}
          {!active && !task.issue && (
            <>
              {task.source && link && (
                <div className="space-y-1 border-l-2 border-primary pl-3">
                  <span className="text-xs text-muted-foreground">
                    {copy.source} · {link.label}
                  </span>
                  <blockquote className="whitespace-pre-wrap">{task.source.quote}</blockquote>
                  {link.preview}
                </div>
              )}
              {task.lesson && (!task.source || link) && (
                <div>
                  <strong>{copy.lesson}</strong>
                  <p className="mt-1 leading-6">{task.lesson}</p>
                </div>
              )}
              {task.pilot && link && task.source && (
                <div className="space-y-2 rounded-lg bg-muted/50 p-3">
                  <p className="text-xs text-muted-foreground">
                    {task.pilot.origin === 'bailian'
                      ? 'qwen3.7-plus · text-embedding-v4'
                      : '模拟数据'}
                    {' · 语义相似度 ' + task.pilot.score.toFixed(3)}
                  </p>
                  {task.pilot.quote !== task.source.quote && <p>{`依据「${task.pilot.quote}」`}</p>}
                  {task.pilot.clarification && <p>{`本地核对 · ${task.pilot.clarification}`}</p>}
                  <p className="font-medium">{copy.warmup}</p>
                  <p>{task.pilot.example.prompt}</p>
                  <details key={task.id}>
                    <summary className="cursor-pointer text-primary">{copy.reveal}</summary>
                    <ol className="ml-5 list-decimal py-2 font-mono text-xs leading-6">
                      {task.pilot.example.trace.map((line, i) => (
                        <li key={i}>{line}</li>
                      ))}
                    </ol>
                    <p>{`参考结果 · ${task.pilot.example.answer}`}</p>
                    <p className="mt-1">{task.pilot.review}</p>
                  </details>
                </div>
              )}
              {task.grade && (
                <p>
                  <strong>{grades[task.grade]}</strong> · {t('study.' + task.status)}
                </p>
              )}
              {task.remaining ? (
                <p>
                  {`剩余 ${task.budget} 分钟 · `}
                  {task.remaining.length ? labels(task.remaining) : '暂无符合条件的练习'}
                  {task.applied ? '（已更新安排）' : ''}
                </p>
              ) : (
                task.plan && <p>{`建议顺序 · ${labels(task.plan)}（约 ${task.estimate} 分钟）`}</p>
              )}
              {task.state === 'ready' && (
                <p className="text-xs text-muted-foreground">
                  {task.first_reason}
                  {task.replaces ? '将替换当前安排并重新计时，保留历史记录。' : ''}
                  {copy.confirmNote}
                </p>
              )}
              {task.coaching && <p>{task.coaching}</p>}
              {task.next_ms != null && (
                <p className="text-xs text-muted-foreground">
                  {copy.due}
                  {new Date(task.next_ms).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })}
                  {copy.dueNote}
                </p>
              )}
            </>
          )}
          {!terminal && (
            <div className="flex flex-wrap gap-2">
              {!busy && !retry && (
                <>
                  {task.state === 'running' && (
                    <button
                      type="button"
                      className={primary}
                      onClick={() => void execute(command('advance', task))}
                    >
                      {copy.resume}
                    </button>
                  )}
                  {task.state === 'ready' && !task.issue && !active && (
                    <button
                      type="button"
                      className={primary}
                      onClick={() => void execute(command('confirm', task))}
                    >
                      {copy.confirm}
                    </button>
                  )}
                  {task.state === 'blocked' && (
                    <button
                      type="button"
                      className={button}
                      onClick={() => void execute(command('retry', task))}
                    >
                      {copy.retry}
                    </button>
                  )}
                  {task.state === 'answer' && !active && (
                    <button type="button" className={button} onClick={refresh}>
                      {copy.syncAnswer}
                    </button>
                  )}
                  {task.state !== 'answer' && (
                    <button
                      type="button"
                      className={button}
                      onClick={() => void execute(command('cancel', task))}
                    >
                      {copy.cancel}
                    </button>
                  )}
                </>
              )}
              {busy && task.state === 'running' && (
                <button
                  type="button"
                  disabled={stop}
                  className={button}
                  onClick={() => {
                    cancelling.current = true
                    setStop(true)
                  }}
                >
                  {stop ? '正在取消' : copy.cancel}
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {error && (
        <div className="flex flex-wrap items-center gap-2">
          <p role="alert">{error}</p>
          {retry && (
            <button type="button" className={button} onClick={() => void execute(retry)}>
              {copy.resend}
            </button>
          )}
          <button
            type="button"
            className={button}
            onClick={() => {
              void load()
              refresh()
            }}
          >
            {copy.sync}
          </button>
        </div>
      )}
    </section>
  )
}
