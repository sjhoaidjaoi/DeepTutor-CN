'use client'

import { useContext, useEffect, useRef, useState } from 'react'
import { Camera, ImagePlus, LoaderCircle, X } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkMath from 'remark-math'
import remarkGfm from 'remark-gfm'
import rehypeKatex from 'rehype-katex'
import { askPhoto, type Course, type PhotoResult } from '@/lib/course-library'
import { courseBooks } from './TextbookMenu'
import { displayName, Student, Tutor } from './StudyChat'
import { StudyActivity } from './StudyActivity'
import { AnswerReading } from './AnswerReading'
import { AnswerActions } from './AnswerActions'
import { VerificationCard } from './VerificationCard'
import { enqueueCardDraft } from '@/components/student/cards/bridge'

type Style = 'auto' | 'steps' | 'hint'
type PhotoTurn = PhotoResult & { style: Style; id: number; image: string; question: string; book: string; name: string }

async function preparePhoto(file: File) {
  if (!/^image\/(png|jpeg|webp)$/i.test(file.type))
    throw new Error('请使用 JPG、PNG 或 WebP 图片。')
  if (file.size > 15 * 1024 * 1024) throw new Error('原图请控制在 15 MB 以内。')
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    const scale = Math.min(1, 1920 / Math.max(image.naturalWidth, image.naturalHeight))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale))
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale))
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error()
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height)
    for (const quality of [0.91, 0.8, 0.68]) {
      const data = canvas.toDataURL('image/jpeg', quality)
      if (data.startsWith('data:image/jpeg;base64,') && data.length < 2_780_000) return data
    }
  } catch {
    throw new Error('无法读取图片，请换一张清晰的照片或截图。')
  } finally {
    URL.revokeObjectURL(url)
  }
  throw new Error('图片过大，请裁剪到题目区域再试。')
}

const problems: Record<string, string> = {
  '403': '当前平台未开启联合问答，请刷新重试。',
  '409': '教材或练习状态已变化，请检查教材绑定或先结束练习。',
  '413': '图片过大，请裁剪到题目区域再试。',
  '415': '无法识别图片，请换一张清晰的照片。',
  '429': '平台模型已暂停或今日额度已用完。',
  '503': '平台正在处理其他问题，请稍后重试。',
}

export function usePhotoQuestion(
  workspace: string,
  course: Course,
  selected: string,
  active: boolean,
  busy: boolean,
  question: string,
  setQuestion: (value: string) => void,
  enter?: () => void
) {
  const [image, setImage] = useState('')
  const [style,setStyle] = useState<Style>('auto')
  const [checked, setChecked] = useState<string>()
  const [scanning, setScanning] = useState(false)
  const [problem, setProblem] = useState('')
  const [reading, setReading] = useState(false)
  const [outgoing, setOutgoing] = useState<{ image: string; question: string }>()
  const [partial, setPartial] = useState('')
  const [stage, setStage] = useState('')
  const pending = !!outgoing
  const [history, setHistory] = useState<PhotoTurn[]>([])
  const [savedCards, setSavedCards] = useState<Record<number, boolean>>({})
  const [thread, setThread] = useState<{ scope: string; token: string }>()
  const [binding, setBinding] = useState<{ selection: string; id: string }>()
  const [latest, setLatest] = useState(false)
  const cameraButton = useContext(StudyActivity)?.attach
  const picker = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
  const seq = useRef(0)
  const controller = useRef<AbortController | null>(null)
  const books = courseBooks(course)
  const page = course.links.find(link => link.id === selected)
  const first =
    page &&
    course.links.find(
      link =>
        link.kb === page.kb &&
        link.digest === page.digest &&
        link.filename === page.filename &&
        books.some(b => b.id === link.id)
    )
  const choice = binding?.selection === selected ? binding.id : first?.id || selected
  const local = choice === 'local' && !image && !pending
  const book = choice === 'local' ? '' : choice
  const bound = books.find(b => b.id === book)
  const invalid = !!book && !bound
  const enabled = !!course.photo_available && !active
  const scope = JSON.stringify([workspace, course.id, choice, page?.digest])
  const continuation = thread?.scope === scope ? thread.token : undefined

  useEffect(() => {
    setThread(undefined)
  }, [scope])

  useEffect(() => {
    function reset() {
      seq.current++
      controller.current?.abort()
      controller.current = null
      setOutgoing(undefined)
      setReading(false)
      setHistory([])
      setScanning(false)
      setChecked(undefined)
      setSavedCards({})
      setStyle('auto')
      setThread(undefined)
      setProblem('')
      setImage('')
      setBinding(undefined)
      setLatest(false)
    }
    reset()
    window.addEventListener('cn-new-dialog', reset)
    return () => {
      seq.current++
      controller.current?.abort()
      window.removeEventListener('cn-new-dialog', reset)
    }
  }, [workspace, course.id, enabled])

  async function pick(file: File) {
    if (busy || controller.current || !enabled) return
    enter?.()
    const id = ++seq.current
    setChecked(undefined)
    setReading(true)
    setImage('')
    setProblem('')
    try {
      const data = await preparePhoto(file)
      if (seq.current === id) setImage(data)
    } catch (e) {
      if (seq.current === id) setProblem((e as Error).message)
    } finally {
      if (seq.current === id) setReading(false)
    }
  }

  async function transcribe() {
    if (!image || !enabled || busy || invalid || controller.current) return
    const id = ++seq.current
    const abort = new AbortController()
    controller.current = abort
    setProblem('')
    setScanning(true)
    try {
      const reply = await askPhoto(workspace,course.id,image,book,'',abort.signal,
        () => {}, undefined, undefined, { transcribe:true })
      if (seq.current !== id) return
      if (reply.mode === 'transcript' && reply.recognized) setChecked(reply.recognized)
      else setProblem(reply.mode === 'unclear' ? reply.answer : '识别未完成，请重试或直接发送图片。')
    } catch (e) {
      if (seq.current === id && !abort.signal.aborted)
        setProblem(problems[(e as Error).message] || '识别失败，请重试或直接发送图片。')
    } finally {
      if (seq.current === id) {
        controller.current = null
        setScanning(false)
      }
    }
  }

  async function send() {
    if (checked !== undefined && !checked.trim()) return
    if ((!image && !question.trim()) || local || busy || invalid || controller.current || !enabled)
      return
    const id = ++seq.current
    const abort = new AbortController()
    controller.current = abort
    setProblem('')
    const text = question.trim()
    setOutgoing({ image, question: text })
    setStage('正在理解问题…')
    setPartial('')
    let draft = ''
    let frame = 0
    setLatest(true)
    setImage('')
    setQuestion('')
    try {
      const result = await askPhoto(
        workspace,
        course.id,
        image,
        book,
        text,
        abort.signal,
        value => {
          if (seq.current === id) setStage(value)
        },
        continuation,
        (chunk, reset) => {
          if (seq.current !== id || style === 'hint') return
          draft = reset ? '' : draft + chunk
          if (!frame) frame = requestAnimationFrame(() => {
            frame = 0
            if (seq.current === id) setPartial(draft)
          })
        },
        image && checked ? { checked: checked.trim() } : undefined,
        style === "auto" ? undefined : style
      )
      if (seq.current !== id) return
      setChecked(undefined)
      const { continuation: token, ...reply } = result
      if (token) setThread({ scope, token })
      else if (image) setThread(undefined)
      const turn = { ...reply, style, id, image, question: text, book, name: bound?.name || '' }
      setHistory(old => [...old.slice(-5), turn])
    } catch (e) {
      if (seq.current === id) {
        setImage(image)
        setQuestion(text)
        setLatest(history.length > 0)
        setProblem(abort.signal.aborted ? '已停止生成，问题已放回输入框。' : problems[(e as Error).message] || '模型暂时不可用，已恢复提问内容，请稍后重试。')
      }
    } finally {
      if (frame) cancelAnimationFrame(frame)
      if (seq.current === id) {
        setPartial("")
        controller.current = null
        setOutgoing(undefined)
      }
    }
  }

  const button = (
    <>
      <input
        hidden
        type="file"
        ref={picker}
        aria-label="选择题目图片"
        accept="image/jpeg,image/png,image/webp"
        onChange={e => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (file) void pick(file)
        }}
      />
      <input
        hidden
        type="file"
        ref={camera}
        aria-label="拍摄题目照片"
        accept="image/*"
        capture="environment"
        onChange={e => {
          const file = e.target.files?.[0]
          e.target.value = ''
          if (file) void pick(file)
        }}
      />
      <button
        type="button" className="zl-camera" ref={cameraButton}
        aria-label="拍照答题" disabled={busy || pending || reading || scanning}
        onClick={() => {
          const touch = window.matchMedia?.('(pointer: coarse)').matches
          ;(touch ? camera : picker).current?.click()
        }}>
        <Camera size={18} />拍照答题
      </button>
      <button type="button" className="zl-album rounded-full p-2 hover:bg-muted"
        disabled={busy || pending || reading || scanning} aria-label="从相册选择题目图片"
        onClick={() => picker.current?.click()}>
        <ImagePlus size={18} />
      </button>
    </>
  )
  const source = (
    <select
            aria-label={image ? '图片答题教材' : '问答素材'}
            className="zl-source min-w-0 max-w-full truncate rounded-xl border border-border bg-muted/50 px-2 py-1.5 text-sm font-medium text-primary"
            disabled={busy || reading || scanning}
            value={local ? 'local' : book}
            onChange={e => {
              setBinding({ selection: selected, id: e.target.value })
              setProblem('')
            }}
          >
            <option value="">通用回答（不绑定素材）</option>
            {invalid && (
              <option value={book} disabled>
                素材已失效，请重新选择
              </option>
            )}
            {books.map(b => (
              <option key={b.id} value={b.id}>
                按素材回答 · {b.name}
                {books.filter(o => o.name === b.name).length > 1
                  ? ' · ' + b.kb + ' / ' + b.id.slice(0, 6)
                  : ''}
              </option>
            ))}
            {!image && <option value="local">本机教材练习与自测</option>}
          </select>
  )
  const method = <select aria-label="解答方式" className="zl-source" disabled={busy || reading || scanning}
    value={style} onChange={e=>setStyle(e.target.value as Style)}>
    <option value="auto">智能问答</option>
    <option value="steps">分步讲解</option>
    <option value="hint">只给提示</option>
  </select>
  const preview = (
    <>
      {reading && (
        <p role="status" className="px-3 text-sm">
          正在读取图片…
        </p>
      )}
      {image && !pending && (
        <div className="mx-1 flex min-w-0 items-center gap-2 px-1 pb-1 text-sm">
          {image && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={image}
              alt="待发送的题目"
              className="size-14 shrink-0 rounded-lg bg-muted object-contain"
            />
          )}
          {source}
          {image && (
            <button
              type="button"
              disabled={scanning}
              aria-label="移除图片"
              className="ml-auto rounded-full p-1 hover:bg-muted"
              onClick={() => {
                setImage('')
                setChecked(undefined)
                setProblem('')
              }}
            >
              <X size={16} />
            </button>
          )}
        </div>
      )}
      {!!image && !pending && (
        <div className="px-2 py-1 text-sm">
          {scanning ? <p role="status">正在识别题目…
            <button type="button" className="ml-2 text-primary" onClick={() => controller.current?.abort()}>停止识别</button>
          </p> : checked !== undefined ? (
            <label>核对题目
              <textarea aria-label="核对题目" rows={3} value={checked} maxLength={3000} disabled={busy}
                className="block w-full rounded-xl border bg-muted/40 p-2" onChange={e=>setChecked(e.target.value)} />
              确认后将连同原图解答。
              <button type="button" className="text-primary" onClick={()=>setChecked(undefined)}>取消核对</button>
            </label>
          ) : <button type="button" className="text-primary" disabled={busy || invalid}
                onClick={()=>void transcribe()}>先识别并核对题目</button>}
        </div>
      )}
      {problem && (
        <p role="alert" className="px-3 text-sm text-red-600">
          {problem}
        </p>
      )}
    </>
  )

  return {
    pending: pending || scanning,
    confirmed: checked !== undefined,
    reading,
    attached: !!image,
    canFollow: !!continuation && enabled && !local,
    joint: enabled && !local,
    caption: pending
      ? '正在解答…'
      : '按问题自动选择模型' +
        (image ? checked ? ' · 使用核对后的题干' : ' · 双视图核对题目' : '') +
        (book ? ' · 引用所选素材' : '') +
        (continuation ? ' · 追问会带上最近 6 轮文字，新对话可清空' : ' · 请勿发送敏感信息'),
    invalid: invalid || (checked !== undefined && !checked.trim()),
    send,
    latest,
    leave: () => setLatest(false),
    composer: enabled ? {
      button, preview, pick, attached: !!image,
      options: !image && !pending && !choice && <label className="inline-flex max-w-full items-center">问答素材{source}</label>,
      source: !pending && <>
        {!image && choice && source}
        {!local && method}
      </>
    } : undefined,
    turns: enabled && (
      <>
        {history.map((turn, i) => (
          <article
            key={turn.id}
            className="space-y-3 pb-4"
            data-current-turn={latest && !pending && i === history.length - 1 ? '' : undefined}
          >
            <Student>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              {turn.image && (
                <img
                  src={turn.image}
                  alt="已发送的题目"
                  className="my-1 max-h-48 max-w-full rounded-xl object-contain"
                />
              )}
              {turn.question || '请解答图中的题目。'}
              {turn.recognized && <details><summary>查看题干</summary>{turn.recognized}</details>}
            </Student>
            <Tutor />
            <p className="text-sm font-medium text-primary">
              {turn.mode === 'unclear' ? '请核对题目' : turn.mode === 'general'
                ? '通用回答'
                : (turn.mode === 'miss'
                    ? '教材依据不足'
                  : '按教材回答') +
                  ' · ' +
                  turn.name}
            </p>
            <AnswerReading hidden={turn.style==='hint'} reply={turn}>
            {(!!turn.roles?.length || turn.verification) && (
              <VerificationCard
                roles={turn.roles}
                verification={turn.verification}
                refsCount={turn.refs.length}
                summaryLabel="查看解答分工"
              />
            )}
            {turn.summary && (
              <p className="rounded-xl bg-muted/60 px-4 py-2 text-sm">{turn.summary}</p>
            )}
            <div className="space-y-2 overflow-x-auto">
              <ReactMarkdown
                remarkPlugins={[remarkMath, remarkGfm]}
                rehypePlugins={[rehypeKatex]}
                disallowedElements={['img']}
              >
                {turn.answer}
              </ReactMarkdown>
            </div>
            {!!turn.refs.length && (
              <details className="text-sm text-muted-foreground">
                <summary className="cursor-pointer">查看教材依据（{turn.refs.length} 处）</summary>
                {turn.refs.map((ref, j) => (
                  <p key={j} className="mt-2">
                    [{j + 1}] {displayName(ref.filename)} · 第 {ref.page} 页<br />
                    {ref.quote}
                  </p>
                ))}
              </details>
            )}
            <div className="flex flex-wrap items-center gap-3 text-sm">
              {(turn.mode === 'textbook' || turn.mode === 'general') && (
                <AnswerActions workspace={workspace} course={course} question={turn.recognized || turn.question}
                  answer={turn.answer} disabled={pending || busy || reading || scanning} />
              )}
              {turn.image && (
                <button
                  type="button"
                  disabled={pending || busy || reading || !!image}
                  className="text-primary disabled:opacity-40"
                  onClick={() => {
                    setImage(turn.image)
                    setBinding({ selection: selected, id: turn.book })
                    setProblem('')
                  }}
                >
                  再问这张图
                </button>
              )}
              <button
                type="button"
                className="text-primary hover:underline"
                onClick={() => {
                  const firstRef = turn.refs[0]
                  enqueueCardDraft({
                    front: turn.recognized || turn.question || '请复述这道题目的核心思路与结论。',
                    back: turn.answer.slice(0, 800),
                    mode: 'feynman',
                    source: {
                      kind: 'photo',
                      label: firstRef ? displayName(firstRef.filename) : turn.name || '拍题问答',
                      page: firstRef?.page,
                    },
                    tags: ['拍题问答'],
                  })
                  setSavedCards(prev => ({ ...prev, [turn.id]: true }))
                }}
              >
                {savedCards[turn.id] ? '已存入记忆卡' : '存入记忆卡'}
              </button>
              {savedCards[turn.id] && (
                <a href="#cards" className="text-xs text-muted-foreground hover:text-foreground">
                  去合卷复测 →
                </a>
              )}
            </div>
            </AnswerReading>
          </article>
        ))}
        {outgoing && (
          <article data-current-turn="" className="space-y-3 pb-5">
            <Student>
              {outgoing.image && (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={outgoing.image}
                  alt="已发送的题目"
                  className="my-1 max-h-48 max-w-full rounded-xl object-contain"
                />
              )}
              {outgoing.question || '请解答图中的题目。'}
            </Student>
            <Tutor />
            {partial && <div className="whitespace-pre-wrap break-words leading-relaxed">{partial}</div>}
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              <LoaderCircle className="size-4 animate-spin text-primary" />
              {partial ? '正在生成…' : stage}
              <button type="button" className="rounded-lg border px-3 py-1 hover:bg-muted" onClick={() => controller.current?.abort()}>停止生成</button>
            </p>
          </article>
        )}
      </>
    ),
  }
}
