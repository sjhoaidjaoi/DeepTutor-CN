'use client'

import './studyComposer.css'
import { ShelfContext } from './StudyNavigation'
import { StudyLanding, LandingMode } from './StudyLanding'
import { Tooltip } from '@/shared/ui/Tooltip'
import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
} from 'react'
import { HomeSurface } from './toolNavigation'
import { DailyReviewContext, ReviewSurface } from './DailyReviewContext'
import { StudentShortcuts } from './StudentShortcuts'
import { useCoursePanel } from './useCoursePanel'
import Image from 'next/image'
import {
  Paperclip,
  Ellipsis,
  Search,
  GraduationCap,
  ArrowUp,
  BookOpen,
  CalendarClock,
  ChevronDown,
  CircleHelp,
  History,
  Library,
  MessageCircle,
  Network,
  Settings2,
  X,
} from 'lucide-react'

export const displayName = (name: string) => name.replace(/^[a-f0-9]{12}-/i, '')
const panels = {
  materials: '课程资料',
  training: '复习规划',
  progress: '学习进度',
  manage: '课程管理',
  notes: '课程疑问',
  review: '题库与今日复习',
}
export type Panel = keyof typeof panels
type Context = { next?: ReactNode; team: boolean; switchMode: (team: boolean) => void; show: (panel: Panel) => void }
const ChatContext = createContext<Context | null>(null)
export const useStudyChat = () => useContext(ChatContext)
const tool =
  'inline-flex shrink-0 items-center justify-center gap-1.5 rounded-full px-3 py-2 text-[13px] font-medium transition-colors hover:bg-muted disabled:opacity-40'
const line = 'mx-auto w-full min-w-0 max-w-[780px] px-3 sm:px-6'

export function StudyFrame({
  children,
  next,
  selector,
  tools,
  panel,
  setPanel,
  locked,
  empty,
  blocked,
}: {
  children: ReactNode
  next?: ReactNode
  selector: ReactNode
  tools: Record<Panel, ReactNode>
  panel: Panel | null
  setPanel: (panel: Panel | null) => void
  locked: boolean
  empty?: ReactNode
  blocked: boolean
}) {
  const inline = useContext(HomeSurface)
  const landing = !!useContext(ShelfContext) && inline
  const daily = useContext(DailyReviewContext)
  const reviewing = !!daily?.session
  const closePanel = useCoursePanel(inline,setPanel,locked,blocked || reviewing)
  const opened = !!panel || reviewing
  const [team, switchMode] = useState(false)
  const modal = useRef<HTMLDialogElement>(null)
  const previousSession = useRef(false)
  const bankButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const el = modal.current
    if (!el) return
    if (opened && !el.open) el.showModal()
    if (!opened && el.open) el.close()
    if (previousSession.current && !reviewing) {
      const target = panel === 'review'
        ? el.querySelector<HTMLElement>('[data-review-start]:enabled') ??
          el.querySelector<HTMLElement>('[data-review-import]')
        : el.parentElement?.querySelector<HTMLElement>('[data-next-action]')
      const restore = target ?? bankButton.current
      restore?.focus()
    }
    previousSession.current = reviewing
  }, [opened, reviewing, panel])
  function close() {
    if (reviewing) {
      if (!daily?.saving) daily?.closeSession()
      return
    }
    daily?.cancelStart()
    closePanel()
  }
  useEffect(() => {
    if (!daily?.starting) return
    const cancel = daily.cancelStart
    if (locked) cancel()
    window.addEventListener('hashchange', cancel)
    return () => window.removeEventListener('hashchange', cancel)
  }, [daily, locked])
  return (
    <main
      className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-background text-foreground"
      aria-label="课程学习对话"
      data-study=""
    >
      <header className="study-toolbar flex shrink-0 items-center gap-1 px-3 py-2 sm:gap-2 sm:px-6">
        <div className="relative mr-auto flex min-w-0 items-center gap-1 rounded-xl hover:bg-muted [&_select]:max-w-full [&_select]:cursor-pointer [&_select]:appearance-none [&_select]:border-none [&_select]:bg-transparent [&_select]:pr-7 [&_select]:font-medium">
          {selector}
          <ChevronDown size={15} className="pointer-events-none absolute right-2" />
        </div>
        {inline && (
          <button className="zl-search" type="button" aria-label="搜索学习工具和对话" onClick={() => window.dispatchEvent(new Event('cn-open-search'))}>
            <Search size={17} />搜索 <kbd>Ctrl K</kbd>
          </button>
        )}
        {process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' ? (
          <StudentShortcuts header />
        ) : (
          <a href="/learning/student" aria-label="学生中心" className={tool}>
            <GraduationCap size={17} />
            <span className="hidden sm:inline">学生中心</span>
          </a>
        )}
        <Tooltip inlineAnchor label="学习进度">
          <button
            type="button"
            className={tool}
            onClick={() => setPanel('progress')}

            aria-label="学习进度"
          >
            <History size={16} />
            <span className="hidden sm:inline">学习进度</span>
          </button>
        </Tooltip>
        <Tooltip inlineAnchor label="题库与今日复习">
          <button
            ref={bankButton}
            type="button"
            className={tool}
            onClick={() => setPanel('review')}

            aria-label="题库与今日复习"
          >
            <Library size={16} />
            <span className="hidden sm:inline">题库</span>
          </button>
        </Tooltip>
        <Tooltip inlineAnchor label="课程管理">
          <button
            type="button"
            className={tool}
            onClick={() => setPanel('manage')}

            aria-label="课程管理"
          >
            <Settings2 size={17} />
          </button>
        </Tooltip>
      </header>
      {!locked && daily && (!landing || !!empty) && next}
      <ChatContext.Provider value={{ team, switchMode, show: setPanel, next: landing && daily && next }}>
        {empty ||
          (locked ? (
            <div className={line + ' my-auto text-center'}>
              <Tutor />
              计时练习期间已隐藏讲解。
              <button
                type="button"
                className={tool + ' text-primary'}
                onClick={() => setPanel('training')}
              >
                返回当前训练
              </button>
            </div>
          ) : (
            children
          ))}
      </ChatContext.Provider>
      <dialog
        ref={modal}
        aria-label={reviewing ? '今日复习' : panel ? panels[panel] : undefined}
        onCancel={event => {
          event.preventDefault()
          close()
        }}
        onClick={e => {
          if (!reviewing && e.target === modal.current) close()
        }}
        className="m-auto max-h-[88dvh] w-[min(94vw,760px)] overflow-hidden rounded-3xl border border-border bg-card text-sm text-foreground shadow-2xl backdrop:bg-black/25"
      >
        {reviewing && <section className="max-h-[86dvh] overflow-y-auto overscroll-contain p-4 sm:p-6">{daily?.sessionView}</section>}
        <div hidden={reviewing} className="flex max-h-[86dvh] flex-col">
          <div className="flex items-center border-b border-border px-5 py-3">
            <h2 className="mr-auto text-base font-semibold">{panel && panels[panel]}</h2>
            {inline && (panel === 'materials' || panel === 'training') && (
              <a className="mr-2 text-sm text-primary hover:underline"
                href={panel === 'materials' ? '#resources' : '#planning'}
                onClick={() => setPanel(null)}>
                {panel === 'materials' ? '我的资料' : '学习规划'}
              </a>
            )}
            <button
              type="button"
              aria-label="关闭面板"
              className={tool}
              onClick={close}
            >
              <X size={18} />
            </button>
          </div>
          {Object.entries(tools).map(([name, content]) => (
            <div
              hidden={panel !== name}
              key={name}
              className="min-h-0 space-y-4 overflow-y-auto overscroll-contain p-4 [overflow-wrap:anywhere] sm:p-6"
            >
              {name === 'review' && panel === 'review' && !reviewing && (
                <ReviewSurface.Provider value={locked ? 'locked' : 'panel'}>
                  {content}
                </ReviewSurface.Provider>
              )}
              {name !== 'review' && ((!reviewing && panel === name) || name === 'training') && content}
              {name === 'progress' && (
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={tool + ' border border-border'}
                    onClick={() => setPanel('notes')}
                  >
                    <CircleHelp size={15} />
                    课程疑问
                  </button>
                  {!locked && !blocked && !empty && (
                    <button
                      type="button"
                      className={tool + ' border border-border'}
                      onClick={() => {
                        switchMode(true)
                        setPanel(null)
                      }}
                    >
                      <Network size={15} />
                      协作学习与记录
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      </dialog>
    </main>
  )
}

export function Tutor() {
  return (
    <div className="study-tutor mb-3 flex items-center gap-2 font-semibold">
      <Image
        src="/brand/zhiling-logo.svg"
        alt=""
        width={26}
        height={26}
        className="size-6 object-contain"
      />
      知翎
    </div>
  )
}
export function Student({ children }: { children: ReactNode }) {
  return (
    <div className="study-question mb-6 ml-auto w-fit max-w-[88%] whitespace-pre-wrap rounded-[22px] rounded-br-md bg-muted px-4 py-2.5 leading-6 [overflow-wrap:anywhere]">
      {children}
    </div>
  )
}
export function ChatPane({
  children,
  footer,
  label,
  step,
  center = false,
  suggestions,
}: {
  children: ReactNode
  footer: ReactNode
  label: string
  step: string
  center?: boolean
  suggestions?: ReactNode
}) {
  const chat = useStudyChat()
  const inline = useContext(ShelfContext)
  const scroll = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = scroll.current
    if (el) {
      const current = el.querySelector('[data-current-turn]')
      el.scrollTop = current
        ? Math.max(
            0,
            current.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 24
          )
        : 0
    }
  }, [step])
  if (inline && center && !chat?.team && footer)
    return <StudyLanding label={label} next={chat?.next} footer={footer} suggestions={suggestions}>{children}</StudyLanding>
  return (
    <>
    {chat?.next}
    <section
      aria-label={label}
      data-landing={suggestions ? '' : undefined}
      className="study-pane flex min-h-0 min-w-0 flex-1 flex-col text-[15px] leading-7"
    >
      <div ref={scroll} className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain">
        <div
          className={line + ' space-y-4 py-6 [overflow-wrap:anywhere] ' + (center ? 'my-auto' : '')}
        >
          {children}
        </div>
      </div>
      <div className={line + ' max-h-[48%] shrink-0 overflow-y-auto pb-3 pt-1 sm:pb-5'}>
        {footer}
      </div>
      {suggestions}
    </section>
    </>
  )
}
function MoreActions({ children }: { children: ReactNode }) {
  const [open,setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  return (
    <>
      <button ref={trigger} type="button" aria-label="更多操作" aria-expanded={open}
        className={tool + ' zl-more'} onClick={() => setOpen(!open)}>
        <Ellipsis size={18}/>
      </button>
      {open && <div role="group" aria-label="其他学习操作" className="zl-options"
        onKeyDown={e => {
          if (e.key === 'Escape') {
            setOpen(false)
            trigger.current?.focus()
          }
        }}
        onClick={e => { if ((e.target as Element).closest('button')) setOpen(false) }}>
        {children}
      </div>}
    </>
  )
}

export function StudyComposer({
  label,
  placeholder,
  value,
  change,
  send,
  action,
  disabled,
  limit,
  answer,
  tools,
  fieldRef,
  extra,
  locked,
  caption,
  photo,
  upload,
  mode,
  direct,
}: {
  upload?: () => void
  mode?: ReactNode
  direct?: ReactNode
  label: string
  placeholder: string
  value: string
  change: (value: string) => void
  send: () => void
  action: string
  disabled?: boolean
  limit: number
  answer?: boolean
  tools?: ReactNode
  fieldRef?: Ref<HTMLTextAreaElement>
  extra?: ReactNode
  locked?: boolean
  caption?: ReactNode
  photo?: {
    attached: boolean
    pick: (file: File) => void
    options?: ReactNode
    source?: ReactNode
    preview: ReactNode
    button: ReactNode
  }
}) {
  const chat = useStudyChat()
  const compact = useContext(HomeSurface) && !answer && !chat?.team
  const extras = (<>
            {photo?.options}
            {tools}
            {chat && !answer && (
              <>
                <button
                  type="button"
                  disabled={disabled}
                  className={tool}
                  aria-label="课程资料"
                  onClick={() => chat.show('materials')}
                >
                  <BookOpen size={16} />
                  <span className="hidden sm:inline">课程资料</span>
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  className={tool}
                  onClick={() => chat.switchMode(!chat.team)}
                >
                  {chat.team ? <MessageCircle size={16} /> : <Network size={16} />}
                  {chat.team
                    ? process.env.NEXT_PUBLIC_CN_DIALOG === '1'
                      ? '返回对话'
                      : '教材问答'
                    : '协作学习'}
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  aria-label="复习规划"
                  className={tool}
                  onClick={() => chat.show('training')}
                >
                  <CalendarClock size={16} />
                  <span className="hidden sm:inline">复习规划</span>
                </button>
              </>
            )}

  </>)
  const invalid = disabled || (!value.trim() && !photo?.attached) || locked
  return (
    <div className="study-draft space-y-1.5"
      onDragOver={e => {
        if (photo && e.dataTransfer.types.includes('Files')) e.preventDefault()
      }}
      onDrop={e => {
        if (!photo || !e.dataTransfer.files.length) return
        e.preventDefault()
        if (!disabled) photo.pick(e.dataTransfer.files[0])
      }}>
      {extra}
      {direct}
      <div className="dt-composer-surface rounded-[26px] border border-border bg-card p-2 shadow-[0_1px_2px_rgba(0,0,0,0.025),0_10px_28px_-10px_rgba(0,0,0,0.08)] transition-colors focus-within:border-primary/45">
        {photo?.preview}
        <textarea
          ref={fieldRef}
          onPaste={e => {
            const file = photo && Array.from(e.clipboardData.files).find(f => f.type.startsWith('image/'))
            if (file && photo) {
              e.preventDefault()
              photo.pick(file)
            }
          }}
          value={value}
          aria-label={label}
          placeholder={placeholder}
          rows={2}
          className="block max-h-36 min-h-14 w-full resize-none bg-transparent px-3 pt-2 text-[15px] [field-sizing:content] leading-6 outline-none placeholder:text-muted-foreground"
          maxLength={limit}
          disabled={disabled}
          onChange={e => change(e.target.value)}
          onKeyDown={e => {
            if (
              e.key !== 'Enter' ||
              e.nativeEvent.isComposing ||
              e.keyCode === 229 ||
              e.shiftKey ||
              e.repeat
            )
              return
            if (answer && !e.ctrlKey && !e.metaKey) return
            e.preventDefault()
            if (!invalid) send()
          }}
        />
        <div className="flex items-center gap-1">
          <div className={(compact ? 'zl-tools ' : '') + 'flex min-w-0 flex-1 flex-wrap items-center gap-0.5 max-sm:[&_button]:px-2'}>
            {photo?.button}
            {upload && (
              <button type="button" className={tool + ' zl-upload'} aria-label="上传课程资料" disabled={disabled} onClick={upload}>
                <Paperclip size={18} /><span>上传资料</span>
              </button>
            )}
            {compact ? <MoreActions>{extras}</MoreActions> : extras}
            {mode}
            {photo?.source}
          </div>
          <Tooltip inlineAnchor label={action}>
            <button
              type="button"
              data-confirm={action === "确认并解答" || undefined}
              className="study-send inline-flex h-9 shrink-0 items-center justify-center gap-1 rounded-full bg-primary px-2.5 text-sm font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-40"
              disabled={invalid}
              aria-label={action}

              onClick={() => send()}
            >
              {(answer || action === '确认并解答') && action}
              <ArrowUp size={18} />
            </button>
          </Tooltip>
        </div>
      </div>
      <div className="text-center text-xs leading-5 text-muted-foreground">
        {caption ||
          (answer
            ? '点击提交或按 Ctrl + Enter，回车换行'
            : '本机学习 · Enter 发送，Shift + Enter 换行')}
      </div>
    </div>
  )
}

export function Welcome({
  title,
  subtitle,
  campus,
  children,
}: {
  title: string
  subtitle: string
  campus?: boolean
  children?: ReactNode
}) {
  if (useContext(LandingMode))
    return children ? <details className="zl-extra"><summary>更多学习操作</summary>{children}</details> : null
  return (
    <div
      className={campus ? 'campus-welcome' : 'study-welcome mx-auto max-w-lg space-y-4 text-center'}
    >
      {campus ? (
        <div className="campus-signature">
          <Image src="/brand/zhiling-logo.svg" alt="" width={28} height={28} />
          知翎
        </div>
      ) : (
        <Image
          src="/brand/zhiling-logo.svg"
          alt="知翎"
          width={54}
          height={54}
          className="mx-auto size-14 object-contain"
        />
      )}
      <h1 className="text-2xl font-semibold tracking-tight sm:text-[30px]">{title}</h1>
      <p className="text-sm leading-6 text-muted-foreground">{subtitle}</p>
      {children}
    </div>
  )
}
export const chip = tool + ' border border-border bg-card'
