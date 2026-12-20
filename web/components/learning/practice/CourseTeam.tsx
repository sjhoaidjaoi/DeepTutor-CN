'use client'

import { useEffect, useRef, useState } from 'react'
import { RecallPanel, type RecallCard, type Transfer } from './RecallPanel'
import { useStudyChat, ChatPane, Student, Tutor, Welcome, StudyComposer, chip } from './StudyChat'
import { Network, SlidersHorizontal, History } from 'lucide-react'
import { streamLesson, study, type Course } from '@/lib/course-library'
import { useTeamHandoff } from './courseBridge'

const titles: Record<string, string> = {
  solve: '深度解题',
  research: '研究对照',
  code: '编程助教',
  teacher: '课程讲解',
  practice: '随堂自测',
  knowledge: '课程检索',
  validator: '核验',
  planner: '限时规划',
  ai_repair: '关联任务复查',
  ai_bundle: '联合规划',
  INTRO: '研究引言',
  SECTION: '对照分析',
  CONCLUSION: '研究结论',
  OUTLINE: '报告结构',
  FINISH: '证据整理',
  ai_plan: '模型规划',
  ai_review: '交叉核验',
}
type Branch = {
  answer?: string
  evidence?: number[]
  native?: { text: string; capability: string }
  verified?: boolean
  role: string
  capability: string
  status: 'done' | 'missing' | 'recovered'
  text: string
  steps: string[]
}
type RecordRow = {
  receipt?: string
  cards?: RecallCard[]
  at: number
  title: string
  minutes: number
  mode: string
  summary: Record<string, string>
  native: Record<string, string>
}
type Result = {
  cards?: RecallCard[]
  kind?: string
  role?: string
  stage?: string
  chars?: number
  receipt?: string
  coordination?: { mode: string; waves: string[][]; reviewed: boolean; retried?: string }
  parallel: boolean
  branches: Branch[]
  sources: {
    course: string
    course_id: string
    section?: string
    filename: string
    page: number
    quote: string
    ref: string
  }[]
  trace: { role: string; ms?: number; failed?: boolean }[]
  memory: {
    course_id: string
    course: string
    sessions?: number
    revisit?: string
    attempts: number
    recent: number
    transfer_from?: string[]
    recurring?: string[]
    retest_after?: number
    reason?: string
    weak: string[]
    pending: number
    goal: string
    focus?: string
  }[]
  plan: { course_id: string; title: string; course: string; minutes: number }[]
  deferred: string[]
}
type Props = {
  workspace: string
  active: boolean
  course: Course
  courses: Course[]
  transfer: Transfer
}

const input = 'min-w-0 rounded-lg border border-border bg-background px-3 py-2'
const btn = input + ' hover:bg-muted disabled:opacity-50'
const status = { done: '已完成', missing: '需要补充', recovered: '已恢复' }

export function CourseTeam({ active, ...props }: Props) {
  const [open, setOpen] = useState(false)
  const chat = useStudyChat()
  if (active) return null
  if (chat) return <TeamPanel {...props} />
  return (
    <div className="min-w-0 rounded-xl border border-border bg-background text-sm">
      <button
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-2 p-3 font-medium"
        onClick={() => setOpen(!open)}
      >
        <Network size={16} />
        协作学习
      </button>
      {open && <TeamPanel {...props} />}
    </div>
  )
}

function TeamPanel({ workspace, course, courses, transfer }: Omit<Props, 'active'>) {
  const chat = useStudyChat()
  const [configure, setConfigure] = useState(true)
  const [dock, setDock] = useState<HTMLDivElement | null>(null)
  const [answering, setAnswering] = useState('')
  const [submittedCode, setSubmittedCode] = useState('')
  const [asked, setAsked] = useState('')
  const [question, setQuestion] = useState('')
  const [code, setCode] = useState('')
  const [allow, setAllow] = useState(false)
  const [others, setOthers] = useState<string[]>([])
  const [minutes, setMinutes] = useState(20)
  const [result, setResult] = useState<Result>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [records, setRecords] = useState<RecordRow[]>()
  const [loading, setLoading] = useState(false)
  async function history() {
    setLoading(true)
    setError('')
    try {
      setRecords(await study<RecordRow[]>(workspace, 'courses/' + course.id + '/team/history'))
    } catch {
      setRecords(undefined)
      setError('课程已变化或仍在作答，暂不能查看协作记录。')
    } finally {
      setLoading(false)
    }
  }
  const names = Object.fromEntries(courses.map(c => [c.id, c.course]))
  const handoff = useTeamHandoff()
  const options = courses.filter(c => !c.archived && c.id !== course.id)
  const current = result?.plan.find(p => p.course_id === course.id)
  const memory = result?.memory.find(m => m.course_id === course.id)
  const source = result?.sources.find(s => s.course_id === course.id)
  const running = useRef<AbortController | null>(null)
  const [preview, setPreview] = useState('')
  const [stages, setStages] = useState<Record<string, string>>({})
  const [checked, setChecked] = useState<string[]>([])
  const [stage, setStage] = useState('')
  const [chars, setChars] = useState(0)
  useEffect(() => () => running.current?.abort(), [])
  async function run(native = false) {
    if (busy || loading) return
    setSubmittedCode(code)
    setAsked(question)
    setConfigure(false)
    setPreview('')
    setStages({})
    setChecked([])
    setStage('检索课程依据')
    setChars(0)
    setBusy(true)
    setAllow(false)
    setRecords(undefined)
    setResult(undefined)
    setError('')
    try {
      const path = 'courses/' + course.id + '/team'
      const payload = {
        question,
        minutes,
        others,
        code,
        ...(allow && course.team_model_available ? { use_model: true } : {}),
      }
      if (course.team_stream_available) {
        running.current = new AbortController()
        setResult(
          await streamLesson<Result>(
            workspace,
            path,
            { ...payload, native },
            running.current.signal,
            item => {
              const key = item.stage ?? item.role ?? ''
              if (item.kind === 'checked' && item.role) {
                const label = titles[item.role]
                setChecked(prev => [...prev, label])
              } else if (item.kind === 'native_delta' || item.kind === 'phase') {
                setStages(prev => ({ ...prev, [key]: item.kind === 'phase' ? '已收齐' : '生成中' }))
                setStage('分工执行')
              } else {
                setStage(titles[key] ?? '协作中')
              }
              if (item.chars) setChars(n => n + (item.chars ?? 0))
            },
            text => setPreview(prev => (text ? prev + text : ''))
          )
        )
      } else {
        setResult(await study<Result>(workspace, path, payload))
      }
      if (chat) {
        setQuestion('')
        setCode('')
      }
    } catch (e) {
      if (running.current?.signal.aborted) return
      setError(
        e instanceof Error && e.message === '409'
          ? '课程已变化或仍在作答，请先结束当前练习，再重新生成。'
          : '暂时无法读取已选课程，请检查资料和访问权限。'
      )
    } finally {
      running.current = null
      setBusy(false)
    }
  }
  const intro = (
    <>
      <p className="text-xs text-muted-foreground">
        默认本机处理。生成方案会记录摘要并更新相关知识点的复测等待时间。
      </p>
    </>
  )
  const historyButton = (
    <>
      <button
        type="button"
        className={chat ? chip : btn}
        disabled={busy || loading || !!answering}
        onClick={() => (records ? setRecords(undefined) : void history())}
      >
        {chat && <History size={15} />}
        {records ? '收起协作记录' : loading ? '正在读取…' : '查看协作记录'}
      </button>
    </>
  )
  const historyList = (
    <>
      {records && (
        <div aria-label="近期协作记录" role="region" className="space-y-2">
          <p className="text-xs text-muted-foreground">
            近 90 天最近 6 次有效方案，核对结果不计为独立掌握。
          </p>
          {!records.length && <p>暂无有效记录</p>}
          {records.map((r, i) => (
            <article key={r.receipt || i} className="rounded-lg bg-muted/50 p-3 space-y-1">
              <p>
                {new Date(r.at).toLocaleString('zh-CN')} ·{' '}
                {r.mode === 'native'
                  ? '原版深度执行'
                  : r.mode === 'model'
                    ? '模型规划'
                    : '本机规划'}
              </p>
              <p>
                {r.title} · {r.minutes ? r.minutes + ' 分钟' : '暂缓'}
              </p>
              {Object.entries(r.summary).map(([role, text]) => (
                <p key={role}>
                  {titles[role]} · {text}
                  {r.native[role] && <span className="block">原版回传 · {r.native[role]}</span>}
                </p>
              ))}
              {r.receipt && r.cards && r.receipt !== result?.receipt && (
                <RecallPanel
                  dock={chat ? dock : null}
                  answering={answering}
                  onAnswering={setAnswering}
                  workspace={workspace}
                  receipt={r.receipt}
                  names={names}
                  cards={r.cards}
                  transfer={transfer}
                />
              )}
              {r.receipt && r.receipt === result?.receipt && !!r.cards?.length && (
                <p className="text-xs text-muted-foreground">本次自测在下方复习分配中继续。</p>
              )}
            </article>
          ))}
        </div>
      )}
    </>
  )
  const settings = (
    <>
      <fieldset
        disabled={busy || loading}
        className="min-w-0 space-y-3"
        onChange={() => {
          if (!chat) setResult(undefined)
          setAllow(false)
          setError('')
        }}
      >
        {!chat && (
          <label className="block">
            学习目标
            <textarea
              rows={2}
              value={question}
              maxLength={500}
              className={input + ' mt-1 block w-full resize-y'}
              placeholder="例如，比较两门课的求导方法，检查我的 Python 实现"
              onChange={e => setQuestion(e.target.value)}
            />
          </label>
        )}
        {options.length > 0 && (
          <div className="flex flex-wrap gap-3 text-xs">
            <span>同时参考其他课程（最多 3 门）</span>
            {options.map(c => (
              <label key={c.id} className="flex min-w-0 items-center gap-1">
                <input
                  type="checkbox"
                  checked={others.includes(c.id)}
                  disabled={!others.includes(c.id) && others.length >= 3}
                  onChange={e =>
                    setOthers(
                      e.target.checked ? [...others, c.id] : others.filter(id => id !== c.id)
                    )
                  }
                />
                {c.course} · {c.term}
              </label>
            ))}
          </div>
        )}
        <details>
          <summary className="cursor-pointer">检查 Python 代码（可选，仅静态分析）</summary>
          <textarea
            className={input + ' mt-2 w-full font-mono'}
            rows={4}
            maxLength={4000}
            value={code}
            onChange={e => setCode(e.target.value)}
            aria-label="Python 代码"
            spellCheck={false}
          />
        </details>
        {course.team_model_available && (
          <label className="block rounded-lg bg-muted/50 p-3 text-xs">
            <input
              type="checkbox"
              checked={allow}
              onChange={e => {
                e.stopPropagation()
                setAllow(e.target.checked)
              }}
            />{' '}
            仅本次同意向北京百炼发送问题、所填代码、已选课程的相关原文及协作中间结果。
            {course.team_stream_available
              ? '最多 12 次文本请求，预留 0.192 元。'
              : '最多 6 次文本请求，按原价预留 0.096 元。'}
            请先移除密钥和个人信息。
          </label>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <label>
            总时长（分钟）{' '}
            <input
              type="number"
              min={3}
              max={180}
              className={input + ' w-20'}
              value={minutes || ''}
              onChange={e => setMinutes(Number(e.target.value))}
            />
          </label>
          {!chat && (
            <button
              type="button"
              disabled={
                !question.trim() || !Number.isInteger(minutes) || minutes < 3 || minutes > 180
              }
              className="rounded-lg bg-primary px-3 py-2 text-primary-foreground disabled:opacity-50"
              onClick={() => void run()}
            >
              {busy ? '正在分配任务…' : '生成学习方案'}
            </button>
          )}
          {course.team_stream_available && (
            <button
              type="button"
              className={btn}
              onClick={() => void run(true)}
              disabled={
                !question.trim() ||
                !Number.isInteger(minutes) ||
                minutes < 3 ||
                minutes > 180 ||
                (course.team_model_available && !allow)
              }
            >
              原版深度执行
            </button>
          )}
        </div>
        {course.team_stream_available && (
          <p className="text-xs text-muted-foreground">
            深度执行按需调用解题、课程研究和编程助教。研究仅引用所选课程，代码只做静态检查。长报告需要更多时间。
          </p>
        )}
      </fieldset>
    </>
  )
  const logs = result && (
    <>
      <p className="text-xs text-muted-foreground">
        {result.coordination?.mode === 'native'
          ? '原版深度执行 · '
          : result.coordination?.mode === 'model'
            ? '模型规划 · '
            : result.coordination?.mode === 'fallback'
              ? '模型方案不可用，已改用本机规划 · '
              : '本机规划 · '}
        {result.parallel ? '并行协作' : '专项处理'} ·{' '}
        {[
          '课程检索',
          ...(result.coordination?.waves.map(group =>
            group.map(role => titles[role]).join(' + ')
          ) ?? [result.branches.map(b => titles[b.role]).join(' + ')]),
          '核验',
          '限时规划',
        ].join(' → ')}
        {result.coordination?.mode === 'model' && (
          <span className="block mt-1">
            {!result.coordination.reviewed
              ? '交叉核验未通过，采用本机结果'
              : result.branches.some(b => b.verified === false)
                ? '部分任务未通过核验，已改用本机分析'
                : '已完成交叉核验'}
            {result.coordination.retried && ' · 已重新检查' + titles[result.coordination.retried]}
          </span>
        )}
        <span className="block mt-1">
          {result.trace
            .map(
              row =>
                (titles[row.role] ?? '模型' + titles[row.role.slice(3)]) +
                (row.failed ? '（已降级）' : ' ' + row.ms + ' ms')
            )
            .join(' · ')}
        </span>
      </p>
    </>
  )
  const output = (
    <>
      {busy && course.team_stream_available && (
        <div
          className={
            chat
              ? 'space-y-2 border-l-2 border-primary/40 pl-4'
              : 'space-y-2 rounded-lg bg-muted/50 p-3'
          }
        >
          <p role="status">
            {stage}
            {chars > 0 && ' · 已接收 ' + chars + ' 字，分项核验后显示'}
          </p>
          {Object.keys(stages).length > 0 && (
            <ul aria-label="各项执行进度" className="flex flex-wrap gap-2 text-xs">
              {Object.entries(stages).map(([k, v]) => (
                <li key={k} className="rounded-md border border-border bg-background px-2 py-1">
                  {titles[k] ?? '任务'} · {v}
                </li>
              ))}
            </ul>
          )}
          {checked.length > 0 && (
            <p data-testid="team-checked" className="text-xs font-medium">
              已核验 · {checked.join('、')}
            </p>
          )}
          {preview && (
            <p data-testid="team-preview" className="whitespace-pre-wrap">
              {preview.replace(/\[\[CIT-1-0*(\d+)\]\]/g, '依据 $1')}
            </p>
          )}
          <button className={btn} type="button" onClick={() => running.current?.abort()}>
            停止等待
          </button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          {chat ? (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">协作过程与核验</summary>
              {logs}
            </details>
          ) : (
            logs
          )}
          {result.coordination?.mode === 'native' &&
            result.branches.some(b => b.verified === false) && (
              <p role="status">部分原版任务未通过核验，下方已注明本机处理的项目。</p>
            )}
          {result.branches.map(b => (
            <article
              key={b.role}
              className={
                chat
                  ? 'space-y-2 border-l-2 border-primary/40 pl-4'
                  : 'space-y-2 rounded-lg bg-muted/50 p-3'
              }
            >
              <h4 className="font-medium">
                {titles[b.role]} · {status[b.status]}
                {b.verified === true
                  ? b.role === 'research'
                    ? ' · 已核对材料编号'
                    : b.evidence || result.coordination?.mode === 'local'
                      ? ' · 本机已核对推理依据'
                      : ' · 模型与本机核对通过'
                  : b.verified === false
                    ? ' · 本机处理'
                    : ''}
              </h4>
              <p className="whitespace-pre-wrap">
                {b.text.replace(/\[\[CIT-1-0*(\d+)\]\]/g, '依据 $1')}
              </p>
              {b.answer && (
                <details className="rounded-lg border border-border px-3 py-2">
                  <summary className="cursor-pointer text-xs">作答后核对参考答案</summary>
                  <p className="mt-2">{b.answer}</p>
                  <p className="text-xs text-muted-foreground">
                    本题只供随堂自查，独立复测另行作答。
                  </p>
                </details>
              )}
              {b.native && (
                <div className="border-l-2 border-primary pl-3">
                  <p className="text-xs font-medium">
                    原版回传 · {titles[b.role]}
                    {b.role === 'research' && '（已核对引用编号，请对照原文阅读）'}
                  </p>
                  {b.native.text
                    .replace(/\[\[CIT-1-0*(\d+)\]\]/g, '依据 $1')
                    .split(/\n{2,}/)
                    .map((paragraph, i) =>
                      /^#{1,3} /.test(paragraph) ? (
                        <h5 key={i} className="mb-1 mt-3 font-medium">
                          {paragraph.replace(/^#{1,3} /, '')}
                        </h5>
                      ) : (
                        <p key={i} className="whitespace-pre-wrap">
                          {paragraph}
                        </p>
                      )
                    )}
                </div>
              )}
              {b.steps.map((s, i) => (
                <p key={i}>
                  {i + 1}. {s}
                </p>
              ))}
              {handoff && (
                <button
                  type="button"
                  className={btn}
                  onClick={() =>
                    handoff({
                      workspace,
                      receipt: result.receipt && result.receipt + '.' + b.role,
                      capability: b.capability,
                      label: titles[b.role],
                      text:
                        (chat ? asked : question) +
                        '\n' +
                        ({
                          solve: '请分步推导，并独立检查结论。',
                          research: '请区分已有证据与尚待查证的观点，给出检索方案。',
                          code: '请检查边界条件并给出测试建议，不运行代码。',
                          teacher: '请按先修知识逐步讲解。',
                          practice: '请出一道同类练习，先不要展示答案。',
                        }[b.role] || '') +
                        (b.role === 'code' && submittedCode ? '\n' + submittedCode : ''),
                    })
                  }
                >
                  转到对话编辑 · {titles[b.role]}
                </button>
              )}
            </article>
          ))}
          {handoff && (
            <p className="text-xs text-muted-foreground">
              仅带入问题和任务要求，编程任务另含所填代码。不会自动发送或带入教材。
            </p>
          )}
          {result.sources.length > 0 && (
            <details>
              <summary className="cursor-pointer">查看教材依据（{result.sources.length}）</summary>
              {result.sources.map((s, i) => (
                <blockquote className="my-2 border-l-2 border-primary pl-3" key={i}>
                  <p className="text-xs text-muted-foreground">
                    {i + 1}. {s.course} · {s.filename.replace(/^[a-f0-9]{12}-/, '')} · 第 {s.page}{' '}
                    页{s.section && ' · ' + s.section}
                  </p>
                  {s.quote}
                </blockquote>
              ))}
            </details>
          )}
          <h4 className="pt-2 font-semibold">
            复习分配 · 共 {result.plan.reduce((sum, row) => sum + row.minutes, 0)} 分钟
          </h4>
          {result.plan.map(p => (
            <p key={p.course_id}>
              {p.course} · {p.minutes} 分钟 · {p.title}
            </p>
          ))}
          {result.receipt && result.cards && (
            <RecallPanel
              dock={chat ? dock : null}
              answering={answering}
              onAnswering={setAnswering}
              key={result.receipt}
              workspace={workspace}
              receipt={result.receipt}
              names={names}
              cards={result.cards}
              transfer={transfer}
            />
          )}
          {!!result.deferred.length && <p>时间不足，暂缓 {result.deferred.join('、')}</p>}
          {result.memory.some(m => m.transfer_from?.length || m.recurring?.length) && (
            <section
              aria-label="跨课复习建议"
              className="space-y-2 rounded-lg border border-border bg-muted/30 p-3"
            >
              <h5 className="font-medium">跨课复习建议</h5>
              {result.memory.map(m =>
                m.transfer_from?.length ? (
                  <p key={m.course_id}>
                    把「{m.transfer_from.join('、')}」的薄弱点带到「{m.course}
                    」练习。先说清相同条件，再换一个例子验证。
                  </p>
                ) : m.recurring?.length ? (
                  <p key={m.course_id}>
                    {m.course} · 反复需要帮助的内容有{m.recurring.join('、')}。建议先合上资料复述。
                  </p>
                ) : null
              )}
              <p className="text-xs text-muted-foreground">
                建议只参考本次选中的课程。各课程独立判定掌握。
              </p>
            </section>
          )}
          <details>
            <summary className="cursor-pointer">分配依据 · 近 90 天有效作答</summary>
            {result.memory.map(m => (
              <p key={m.course_id} className="mt-2">
                {m.course} · 协作 {m.sessions ?? 0} 次{m.revisit ? '，待核对' + m.revisit : ''} ·
                有效作答 {m.attempts} 次，近 7 天 {m.recent} 次 ·{' '}
                {m.weak.length ? '本课历史薄弱项 ' + m.weak.join('、') : '暂无明确薄弱项'} ·
                独立复测待审 {m.pending} 项
                {m.reason && (
                  <span className="block text-xs text-muted-foreground">{m.reason}</span>
                )}
                {!!m.retest_after && (
                  <span className="block text-xs text-muted-foreground">
                    本次查看后，相关知识点最早可在{' '}
                    {new Date(m.retest_after).toLocaleString('zh-CN', { hour12: false })}{' '}
                    再申请独立复测。仍需满足审题和作答条件。
                  </span>
                )}
              </p>
            ))}
            <p className="mt-2 text-xs text-muted-foreground">
              每课最多回看 180 条课堂记录。每门至少分配 3
              分钟，优先安排反复出错和有相关材料的课程，剩余时间按优先级分配。
            </p>
          </details>
          {current && memory?.goal && (
            <button
              type="button"
              className={btn}
              onClick={() =>
                transfer(source?.ref || '', {
                  minutes: current.minutes,
                  goal: memory.goal,
                  focus: memory.focus || undefined,
                })
              }
            >
              带入本课限时规划
            </button>
          )}
        </>
      )}
    </>
  )
  if (chat) {
    const first = !busy && !records && !result && !error
    const invalid = !Number.isInteger(minutes) || minutes < 3 || minutes > 180
    return (
      <ChatPane
        label="协作学习方案"
        step={records ? 'history' : busy ? 'busy' : result?.receipt || 'start'}
        center={first}
        footer={
          <>
            <div ref={setDock} />
            {!answering && (
              <StudyComposer
                label="学习目标"
                placeholder="描述你想一起复习的知识点…"
                value={question}
                change={value => {
                  setQuestion(value)
                  setAllow(false)
                }}
                limit={500}
                disabled={busy || loading}
                locked={invalid}
                send={() => void run()}
                action="生成学习方案"
                tools={
                  <button
                    type="button"
                    className={chip}
                    disabled={busy}
                    aria-expanded={configure}
                    onClick={() => {
                      setConfigure(!configure)
                      setAllow(false)
                    }}
                    aria-label="协作设置"
                  >
                    <SlidersHorizontal size={15} />
                    {minutes} 分钟
                  </button>
                }
                caption={
                  allow ? (
                    '本次已选择北京百炼，发送前请核对范围'
                  ) : (
                    <span>
                      协作学习 · {others.length + 1} 门课 · 生成学习方案会更新复测等待时间
                    </span>
                  )
                }
              />
            )}
          </>
        }
      >
        {first && (
          <Welcome
            title="这次想一起学什么？"
            subtitle={'以「' + course.course + '」为主课，可以再选三门课一起复习。'}
          />
        )}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 font-semibold">
            <Network size={17} className="text-primary" />
            协作学习
          </h2>
          {historyButton}
        </div>
        {historyList}
        {!answering && (configure || invalid) && (
          <div className="space-y-3 rounded-2xl border border-border bg-card p-4 text-sm">
            {settings}
            {invalid && <p role="alert">总时长应为 3 至 180 分钟的整数。</p>}
          </div>
        )}
        {(result || busy) && (
          <>
            <Student>{asked}</Student>
            <Tutor />
          </>
        )}
        {output}
      </ChatPane>
    )
  }
  return (
    <section
      aria-label="协作学习方案"
      className="min-w-0 space-y-3 px-3 pb-3 [overflow-wrap:anywhere]"
    >
      {intro}
      {historyButton}
      {historyList}
      {settings}
      {output}
    </section>
  )
}
