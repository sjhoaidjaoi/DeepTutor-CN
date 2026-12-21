'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkMath from 'remark-math'
import remarkGfm from 'remark-gfm'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import {
  BookOpenCheck,
  ChevronDown,
  FileUp,
  History,
  MessageCirclePlus,
  Square,
  Trash2,
} from 'lucide-react'
import { study, streamLesson, type Course, type CourseProgress } from '@/lib/course-library'
import {
  ChatPane,
  Student,
  StudyComposer,
  Tutor,
  Welcome,
  chip,
  displayName,
  useStudyChat,
} from './StudyChat'
import { StudyNext } from './StudyNext'

type Turn = {
  question: string
  answer: string
  model: string
  roles: string[]
  trace?: { role: string; model: string; fallback_from?: string | null; elapsed_ms: number }[]
  guide?: { intuition: string; why: string; check: string }
  guide_status?: 'unavailable' | 'limited' | 'invalid' | 'long'
  shared?: boolean
  searched: boolean
  private: boolean
  refs: { filename: string; page: number; quote: string }[]
}
type Item = { id: string; title: string }
type Snapshot = { items: Item[]; revision: number; turns: Turn[] }
type Step = { current: string; roles: string[]; model?: string }
type Props = {
  workspace: string
  course: Course
  progress?: CourseProgress
  draft: string
  setDraft: (text: string) => void
  busy: boolean
  block: (value: boolean) => void
  upload: () => void
  read: (question: string) => void
  notice: string
}

export function chatError(e: unknown) {
  const code = e instanceof Error ? e.message : ''
  if (code === '409') return '练习进行中、资料已变更或对话已在别处更新。请结束练习或重新打开对话。'
  if (code === '429') return '模型额度已用完或暂停。你可以切到仅教材模式继续学习。'
  if (code === '403') return '此入口未启用在线对话，请使用答辩版首页。'
  if (code === '404') return '这段对话已不可用，请新建对话。'
  if (code === '413') return '内容太长，请分段发送。'
  return '模型未完成回复，请检查网络后重试。也可以使用仅教材模式。'
}

function modelName(id: string) {
  if (id.startsWith('doubao-')) return '豆包'
  if (id.startsWith('deepseek-')) return 'DeepSeek'
  if (id.startsWith('qwen')) return '通义千问'
  return id
}

function Reply({ turn }: { turn: Turn }) {
  const models = turn.trace?.map(t => modelName(t.model)) ?? []
  const switched = turn.trace?.some(t => t.fallback_from)
  return (
    <>
      <Student>{turn.question}</Student>
      <Tutor />
      <p className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="rounded-lg bg-primary/10 px-2 py-1 text-primary">
          {turn.roles.join(' → ')}
        </span>
        <span>{models.length ? models.join(' → ') : turn.model}</span>
        {new Set(models).size > 1 && (
          <span>{turn.roles.includes('核验') ? '跨模型复核' : '跨模型协作'}</span>
        )}
        {switched && <span>已切换备用模型</span>}
        {turn.refs.length ? ' · 课程资料增强' : turn.searched ? ' · 未匹配新资料' : ' · 通用知识'}
      </p>
      {!!turn.trace?.length && (
        <details className="mb-3 text-xs text-muted-foreground">
          <summary className="cursor-pointer">模型调用详情</summary>
          {turn.trace.map((t, i) => (
            <p key={i} className="mt-1 break-words">
              {t.role} · {t.fallback_from && modelName(t.fallback_from) + ' 暂时不可用，切换至 '}
              {t.model} · {(t.elapsed_ms / 1000).toFixed(2)} 秒
            </p>
          ))}
        </details>
      )}
      {turn.guide && (
        <section
          aria-label="通俗讲解"
          className="mb-4 space-y-1 border-l-2 border-primary/60 pl-4 leading-7"
        >
          <p className="text-xs font-medium text-primary">先这样理解 · 豆包</p>
          <p>{turn.guide.intuition}</p>
          <p>{turn.guide.why}</p>
        </section>
      )}
      <div className="space-y-3 leading-7 [&_ol]:list-decimal [&_ul]:list-disc [&_ol]:pl-5 [&_ul]:pl-5 [&_li]:mb-1 [&_pre]:overflow-x-auto [&_pre]:rounded-xl [&_pre]:bg-muted [&_pre]:p-4 [&_table]:block [&_table]:overflow-x-auto [&_td]:border [&_td]:p-2 [&_th]:border [&_th]:p-2 [&_.katex-display]:overflow-x-auto">
        <ReactMarkdown
          skipHtml
          remarkPlugins={[remarkMath, remarkGfm]}
          rehypePlugins={[[rehypeKatex, { trust: false, maxSize: 20, maxExpand: 300 }]]}
          components={{
            img: () => null,
            a: ({ children }) => <span>{children}</span>,
          }}
        >
          {turn.answer}
        </ReactMarkdown>
      </div>
      {turn.guide && (
        <div className="mt-4 rounded-xl bg-muted/60 px-4 py-3 text-sm leading-6">
          <span className="mr-2 font-medium text-primary">想一想</span>
          {turn.guide.check}
        </div>
      )}
      {turn.guide_status && (
        <p className="mt-2 text-xs text-muted-foreground">
          {
            {
              limited: '额度不足，已保留完整解答。',
              unavailable: '豆包讲解暂不可用，已保留完整解答。',
              invalid: '补充讲解未通过检查，已保留完整解答。',
              long: '内容较长，已直接展示完整解答。',
            }[turn.guide_status]
          }
        </p>
      )}
      {turn.refs.length > 0 && (
        <details className="mt-3 rounded-xl border border-border p-3 text-sm">
          <summary className="cursor-pointer">本次参考的课程片段 · {turn.refs.length} 处</summary>
          {turn.refs.map((r, i) => (
            <blockquote key={i} className="mt-3 border-l-2 border-primary pl-3">
              <p className="text-xs text-muted-foreground">
                [{i + 1}] {displayName(r.filename)} · 第 {r.page} 页
              </p>
              {r.quote}
            </blockquote>
          ))}
        </details>
      )}
    </>
  )
}

export function HomeDialog({
  workspace,
  course,
  progress,
  draft,
  setDraft,
  busy,
  block,
  upload,
  read,
  notice,
}: Props) {
  const path = 'courses/' + course.id + '/dialog'
  const key = 'cn.dialog.' + JSON.stringify([workspace, course.id])
  const [id, setId] = useState('')
  const currentId = useRef('')
  const [revision, setRevision] = useState(0)
  const [turns, setTurns] = useState<Turn[]>([])
  const [items, setItems] = useState<Item[]>([])
  const [panel, setPanel] = useState<'history' | 'settings' | null>(null)
  const [explain, setExplain] = useState(true)
  const [qwenOnly, setQwenOnly] = useState(false)
  const [smart, setSmart] = useState(true)
  const [materials, setMaterials] = useState(false)
  const [error, fail] = useState('')
  const [loading, setLoading] = useState(true)
  const [pending, setPending] = useState('')
  const [partial, setPartial] = useState('')
  const [stage, setStage] = useState<Step>()
  const [remove, setRemove] = useState('')
  const chat = useStudyChat()
  const abort = useRef<AbortController | null>(null)
  const sequence = useRef(0)
  const field = useRef<HTMLTextAreaElement>(null)
  const available = course.links.filter(s => !s.unavailable)
  const enhanced = smart && materials && !!available.length
  const multi = !!(course.dialog_models?.conversation || course.dialog_models?.reasoning)
  const restricted = turns
    .filter(t => !t.private)
    .slice(-4)
    .some(t => !t.shared)
  const auto = multi && !qwenOnly && !enhanced && !restricted
  const canExplain = auto && !!course.dialog_models?.conversation
  const tooLong = new TextEncoder().encode(draft.trim()).length > 2200
  const disabled = busy || loading
  const selected = enhanced ? '智能 · 资料已开' : smart ? '智能模式' : '通用模式'

  const remember = useCallback(
    (value: string) => {
      currentId.current = value
      setId(value)
      try {
        if (value) window.sessionStorage.setItem(key, value)
        else window.sessionStorage.removeItem(key)
      } catch {
        /* History remains available from the server. */
      }
    },
    [key]
  )

  const restore = useCallback(
    async (ident: string, action: 'load' | 'list' | 'delete' = 'load') => {
      const ticket = ++sequence.current
      setLoading(true)
      fail('')
      try {
        const result = await study<Snapshot>(workspace, path + '/history', {
          ...(ident && { ident }),
          delete: action === 'delete',
        })
        if (sequence.current !== ticket) return
        setItems(result.items)
        setRemove('')
        if (action === 'load' || (action === 'delete' && ident === currentId.current)) {
          remember(action === 'delete' ? '' : ident)
          setTurns(result.turns)
          setRevision(result.revision)
          if (action === 'load') setPanel(null)
        }
      } catch (e) {
        if (sequence.current === ticket) {
          if (action === 'load') {
            remember('')
            setTurns([])
            setRevision(0)
          }
          fail(chatError(e))
        }
      } finally {
        if (sequence.current === ticket) setLoading(false)
      }
    },
    [workspace, path, remember]
  )

  // Only a thread identifier lives in the tab. The server owns the scoped messages.
  useEffect(() => {
    let previous = ''
    try {
      previous = window.sessionStorage.getItem(key) ?? ''
    } catch {
      /* private tab */
    }
    const timer = window.setTimeout(() => {
      if (previous) void restore(previous)
      else setLoading(false)
    }, 0)
    return () => {
      window.clearTimeout(timer)
      sequence.current++
      abort.current?.abort()
    }
  }, [key, restore])

  function fresh() {
    if (busy || abort.current) return
    sequence.current++
    setLoading(false)
    remember('')
    setDraft('')
    setStage(undefined)
    setPanel(null)
    setTurns([])
    setRevision(0)
    setMaterials(false)
    setSmart(true)
    setRemove('')
    fail('')
    field.current?.focus()
  }
  useEffect(() => {
    function reset(event: Event) {
      event.preventDefault()
      fresh()
    }
    window.addEventListener('cn-new-dialog', reset)
    return () => window.removeEventListener('cn-new-dialog', reset)
  })

  async function send() {
    const text = draft.trim()
    if (!text || disabled || abort.current || tooLong) return
    const controller = new AbortController()
    const ticket = ++sequence.current
    const ident = id || crypto.randomUUID()
    abort.current = controller
    setPending(text)
    setPanel(null)
    setPartial('')
    setStage(undefined)
    fail('')
    block(true)
    setDraft('')
    try {
      const turn = await streamLesson<Turn & Step>(
        workspace,
        path,
        {
          ident,
          revision,
          question: text,
          materials: enhanced,
          strategy: auto ? 'auto' : 'qwen',
          explain: canExplain && explain,
        },
        controller.signal,
        value => {
          if (sequence.current === ticket) setStage(value)
        },
        piece => {
          if (sequence.current === ticket) setPartial(prev => prev + piece)
        }
      )
      if (sequence.current !== ticket) return
      setTurns(old => [...old, turn].slice(-30))
      remember(ident)
      setRevision(revision + 1)
    } catch (e) {
      if (sequence.current !== ticket) return
      setDraft(text)
      fail(controller.signal.aborted ? '已停止生成，问题已放回输入框。' : chatError(e))
    } finally {
      if (sequence.current === ticket) {
        setPending('')
        setStage(undefined)
        setPartial('')
        block(false)
        abort.current = null
        requestAnimationFrame(() => field.current?.focus())
      }
    }
  }

  const tools = (
    <>
      <button
        type="button"
        className={chip}
        disabled={disabled}
        onClick={() => setPanel(panel === 'settings' ? null : 'settings')}
        aria-expanded={panel === 'settings'}
        aria-label="对话模式"
      >
        {selected}
        <ChevronDown size={14} />
      </button>
      <button
        type="button"
        className={chip}
        disabled={disabled}
        onClick={upload}
        aria-label="上传讲义"
        title="上传讲义"
      >
        <FileUp size={16} />
      </button>
    </>
  )
  const bar = (
    <div className="flex flex-wrap items-center gap-1 pb-1 text-xs text-muted-foreground">
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 hover:bg-muted"
        disabled={disabled}
        onClick={fresh}
      >
        <MessageCirclePlus size={15} />
        新对话
      </button>
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 hover:bg-muted"
        disabled={disabled}
        onClick={() => {
          if (panel === 'history') setPanel(null)
          else {
            setPanel('history')
            void restore('', 'list')
          }
        }}
      >
        <History size={15} />
        对话历史
      </button>
      <button
        type="button"
        className="ml-auto inline-flex items-center gap-1 rounded-lg px-2 py-1.5 hover:bg-muted"
        disabled={disabled}
        onClick={() => read(draft)}
      >
        <BookOpenCheck size={15} />
        仅教材 · 自测
      </button>
      {pending && (
        <button type="button" className={chip} onClick={() => abort.current?.abort()}>
          <Square size={12} />
          停止生成
        </button>
      )}
    </div>
  )
  const extra = (
    <>
      {panel === 'history' && (
        <section
          aria-label="本课程对话历史"
          className="max-h-48 space-y-1 overflow-y-auto rounded-2xl border p-3 text-sm"
        >
          <p className="text-xs text-muted-foreground">本课程最近 30 段对话 · 每段保留最近 30 轮</p>
          {!loading && !items.length && <p>暂无对话记录</p>}
          {items.map(item => (
            <div key={item.id} className="flex items-center gap-2">
              <button
                type="button"
                className="flex-1 truncate rounded-lg px-2 py-1 text-left hover:bg-muted"
                disabled={disabled}
                onClick={() => {
                  setDraft('')
                  setMaterials(false)
                  void restore(item.id)
                }}
              >
                {item.title}
              </button>
              <button
                type="button"
                disabled={disabled}
                aria-label={remove === item.id ? '确认删除' : '删除对话'}
                className="p-1 text-muted-foreground"
                onClick={() => {
                  if (remove === item.id) void restore(item.id, 'delete')
                  else setRemove(item.id)
                }}
              >
                {remove === item.id ? '确认删除' : <Trash2 size={15} />}
              </button>
            </div>
          ))}
        </section>
      )}
      {panel === 'settings' && (
        <section className="space-y-2 rounded-2xl border border-border p-3 text-sm">
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={disabled}
              className={chip}
              aria-pressed={smart}
              onClick={() => setSmart(true)}
            >
              智能模式
            </button>
            <button
              type="button"
              disabled={disabled}
              className={chip}
              aria-pressed={!smart}
              onClick={() => {
                setSmart(false)
                setMaterials(false)
              }}
            >
              通用模式
            </button>
            <button type="button" disabled={disabled} className={chip} onClick={() => read(draft)}>
              仅教材模式
            </button>
          </div>
          {multi && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                className={chip}
                aria-pressed={auto}
                disabled={disabled || enhanced || restricted}
                onClick={() => setQwenOnly(false)}
              >
                自动调度
              </button>
              <button
                type="button"
                className={chip}
                aria-pressed={!auto}
                disabled={disabled}
                onClick={() => setQwenOnly(true)}
              >
                仅用通义千问
              </button>
              {canExplain && (
                <button
                  type="button"
                  className={chip}
                  aria-pressed={explain}
                  disabled={disabled}
                  onClick={() => setExplain(!explain)}
                >
                  通俗讲解 · {explain ? '开' : '关'}
                </button>
              )}
              <p className="text-xs text-muted-foreground">
                {enhanced
                  ? '课程资料只交给通义千问。'
                  : restricted
                    ? '此对话保留通义模式，新对话可开启自动调度。'
                    : auto
                      ? canExplain && explain
                        ? '解题或讲概念时，豆包会根据完整解答补充思路和自查问题。'
                        : '按任务分配模型，直接展示解答。'
                      : '本次仅使用北京百炼。'}
              </p>
            </div>
          )}
          {smart && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={enhanced}
                disabled={disabled || !available.length}
                onChange={e => setMaterials(e.target.checked)}
              />
              结合当前课程资料（已关联 {available.length} 处）
            </label>
          )}
          <p className="text-xs leading-5 text-muted-foreground">
            {smart
              ? '开启后，匹配时发送最多两段课程原文。未匹配时仍可用通用知识回答。'
              : '不检索课程资料，不带入资料增强产生的回答。'}
            仅教材模式保留原文依据、练习与批改。
          </p>
        </section>
      )}
      {notice && (
        <p role="status" className="text-xs">
          {notice}
          {available.length > 0 && !enhanced && notice.includes('关联') && (
            <button
              type="button"
              className={chip}
              disabled={disabled}
              onClick={() => {
                setSmart(true)
                setMaterials(true)
              }}
            >
              用课程资料增强
            </button>
          )}
        </p>
      )}
      {(error || tooLong) && (
        <p role="alert" className="text-sm text-destructive">
          {tooLong ? '本次问题超过 2200 字节，请分段发送。' : error}
        </p>
      )}
      {bar}
    </>
  )

  return (
    <ChatPane
      label="智能学习对话"
      step={id + revision + pending}
      center={!turns.length && !pending}
      footer={
        <StudyComposer
          label="向课程提问"
          value={draft}
          change={setDraft}
          send={() => void send()}
          fieldRef={field}
          action="发送消息"
          disabled={disabled}
          limit={2000}
          locked={tooLong}
          placeholder="直接提问，或继续刚才的话题…"
          tools={tools}
          extra={extra}
          caption={
            auto
              ? '多模型自动调度 · 方舟与百炼按需接收问题和最近 4 轮节选 · 最多 3 次调用'
              : '仅通义千问 · 北京百炼接收问题及最近 4 轮节选' +
                (enhanced ? '和匹配片段' : '，不发送教材') +
                ' · 每题 1–2 次调用'
          }
        />
      }
    >
      {!turns.length && !pending && (
        <Welcome
          title="今天想聊点什么？"
          subtitle="可以直接聊天、解题或写代码，也可以结合课程资料深入学习。"
        >
          <div className="flex flex-wrap justify-center gap-2">
            {['讲解一个知识点，再出一道练习题', '帮我安排 30 分钟的复习计划'].map((v, i) => (
              <button
                key={v}
                type="button"
                className={chip}
                disabled={disabled}
                onClick={() => {
                  setDraft(i ? v : '请讲解链式法则，再出一道练习题。')
                  field.current?.focus()
                }}
              >
                {i ? '制定复习计划' : '讲解并出题'}
              </button>
            ))}
            <button
              type="button"
              className={chip}
              disabled={disabled}
              onClick={() => chat?.show('training')}
            >
              独立复测
            </button>
          </div>
          {available.length > 0 && (
            <button
              type="button"
              className="max-w-full truncate text-xs text-muted-foreground hover:text-primary"
              disabled={disabled}
              onClick={() => {
                setSmart(true)
                setPanel('settings')
              }}
            >
              {displayName(available[0].filename)} · {enhanced ? '已开启资料增强' : '可选资料增强'}
            </button>
          )}
          <StudyNext
            workspace={workspace}
            progress={progress}
            training={disabled ? undefined : () => chat?.show('training')}
          />
        </Welcome>
      )}
      {turns.map((turn, i) => (
        <article
          className="pb-5"
          key={revision - turns.length + i}
          data-current-turn={!pending && i === turns.length - 1 ? '' : undefined}
        >
          <Reply turn={turn} />
          {i === turns.length - 1 && !pending && !!turn.refs.length && (
            <button
              type="button"
              disabled={disabled}
              className={chip + ' mt-2'}
              onClick={() => read(turn.question)}
            >
              带入教材精读与自测
            </button>
          )}
        </article>
      ))}
      {pending && (
        <article data-current-turn>
          <Student>{pending}</Student>
          <Tutor />
          <p role="status" className="text-xs text-primary">
            {stage
              ? stage.roles.join(' → ') +
                ' · ' +
                stage.current +
                '处理中' +
                (stage.model ? ' · ' + modelName(stage.model) : '')
              : '正在分析问题…'}
          </p>
          <div className="whitespace-pre-wrap leading-7" data-live-text="true">
            {partial}
          </div>
        </article>
      )}
    </ChatPane>
  )
}
