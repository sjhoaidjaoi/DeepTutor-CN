'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  Suspense,
  type ReactNode,
} from 'react'
import { usePathname, useRouter } from 'next/navigation'
import dynamic from 'next/dynamic'
import { BookOpen, GraduationCap, X } from 'lucide-react'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import { apiFetch } from '@/lib/api'

import { useHomeTool } from './toolNavigation'
import { Launcher, DraftContext, TeamContext, type Draft, type Handoff } from './courseBridge'

const Panel = dynamic(() => import('./CourseQuestions').then(m => m.CourseQuestions), {
  ssr: false,
})
const Pending = createContext<{ value: Handoff; clear: () => void } | null>(null)
export function TeamImport({
  accept,
  available,
}: {
  accept: (capability: string, text: string, workspace: string, receipt?: string) => void
  available: string[]
}) {
  const pending = useContext(Pending)
  if (!pending || pending.value.workspace !== activeWorkspaceId()) return null
  const { value, clear } = pending
  const canSelect = available.includes(value.capability)
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted p-2 text-xs">
      <span>
        {value.label} · {canSelect ? '将追加到当前草稿' : '此模式不可用，可追加到当前对话'}
      </span>
      {canSelect && value.receipt && (
        <span>空白草稿带入后 10 分钟内原样发送，完成后回传核对摘要。更改内容后不回传。</span>
      )}
      <button
        type="button"
        className="rounded-md bg-primary px-2 py-1 text-primary-foreground"
        onClick={() => {
          if (value.workspace === activeWorkspaceId())
            accept(
              canSelect ? value.capability : 'current',
              value.text,
              value.workspace,
              canSelect ? value.receipt : undefined
            )
          clear()
        }}
      >
        带入课程任务
      </button>
      <button type="button" onClick={clear}>
        取消转交
      </button>
    </div>
  )
}

const labels = {
  title: '课程助教',
  chat: '把草稿带入课程提问',
  library: '从此知识库关联课程',
  close: '关闭课程助教',
  wait: '正在读取当前课程…',
  description: '在当前工作区学习，关闭面板后可回到原页面。',
}

export function StudentButton({ compact, onOpen }: { compact?: boolean; onOpen?: () => void }) {
  const open = useContext(Launcher)
  if (!open) return null
  return (
    <Tooltip inlineAnchor label="学生中心">
      <a
        href={scopedUrl('/learning/student')}
        aria-label="学生中心"

        onClick={onOpen}
        className={
          compact
            ? 'dt-nav-icon shrink-0'
            : 'mx-2 mb-1 inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground'
        }
      >
        <GraduationCap size={16} />
        {!compact && <span>学生中心</span>}
      </a>
    </Tooltip>
  )
}

export function CourseButton({
  compact,
  readDraft,
  library,
  onOpen,
}: {
  compact?: boolean
  readDraft?: () => string
  library?: string
  onOpen?: () => void
}) {
  const open = useContext(Launcher)
  if (!open) return null
  const label = readDraft ? labels.chat : library ? labels.library : labels.title
  return (
    <Tooltip inlineAnchor label={label}>
      <button
        type="button"

        aria-label={label}
        className={
          compact
            ? 'dt-nav-icon shrink-0'
            : 'mx-2 mb-1 inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground'
        }
        onClick={() => {
          onOpen?.()
          open({ question: readDraft?.().trim(), library })
        }}
      >
        <BookOpen size={16} />
        {!compact && <span>{label}</span>}
      </button>
    </Tooltip>
  )
}

function DeskDialog({ draft, close }: { draft: Draft; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current
    node?.showModal()
    return () => node?.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      aria-label={labels.title}
      onCancel={e => {
        e.preventDefault()
        close()
      }}
      className="fixed inset-0 m-auto w-[min(940px,96vw)] max-w-full max-h-[94dvh] overflow-y-auto rounded-2xl border border-border bg-background text-foreground shadow-xl backdrop:bg-black/30"
    >
      <div className="sticky top-0 z-10 flex items-center gap-3 border-b border-border bg-background px-4 py-3">
        <BookOpen size={17} />
        <strong className="text-sm">{labels.title}</strong>
        <span className="hidden text-xs text-muted-foreground sm:block">{labels.description}</span>
        <button
          type="button"
          className="ml-auto rounded-lg p-2 hover:bg-muted"
          aria-label={labels.close}
          onClick={close}
        >
          <X size={18} />
        </button>
      </div>
      <DraftContext.Provider value={draft}>
        <Suspense fallback={<p className="p-5">{labels.wait}</p>}>
          <Panel />
        </Suspense>
      </DraftContext.Provider>
    </dialog>
  )
}

export function CourseDesk({ children }: { children: ReactNode }) {
  const pathname = usePathname()
  const tool = useHomeTool(pathname)
  const router = useRouter()
  const [pending, setPending] = useState<Handoff | null>(null)
  useEffect(() => {
    if (!pending) return
    const clear = () => setPending(null)
    const timer = setTimeout(clear, 60000)
    window.addEventListener('deeptutor:before-workspace-switch', clear)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('deeptutor:before-workspace-switch', clear)
    }
  }, [pending])
  const [enabled, setEnabled] = useState(false)
  const [draft, setDraft] = useState<Draft | null>(null)
  useEffect(() => {
    let current = true
    void apiFetch('/api/question-notebook/practice/cn/v1/desk', { cache: 'no-store' })
      .then(async res => res.ok && (await res.json()).enabled === true)
      .then(value => {
        if (current) setEnabled(value)
      })
      .catch(() => {
        if (current) setEnabled(false)
      })
    return () => {
      current = false
    }
  }, [])
  const open =
    enabled && (pathname !== '/learning/practice' || tool === 'knowledge')
      ? (data: Omit<Draft, 'workspace'>) => setDraft({ ...data, workspace: activeWorkspaceId() })
      : null
  return (
    <TeamContext.Provider
      value={
        enabled
          ? value => {
              if (value.workspace !== activeWorkspaceId()) return
              setPending(value)
              setDraft(null)
              if (pathname != '/chat') router.push(scopedUrl('/chat', value.workspace))
            }
          : null
      }
    >
      <Pending.Provider
        value={
          pending && pathname === '/chat' ? { value: pending, clear: () => setPending(null) } : null
        }
      >
        <Launcher.Provider value={open}>
          {children}
          {draft && open && <DeskDialog draft={draft} close={() => setDraft(null)} />}
        </Launcher.Provider>
      </Pending.Provider>
    </TeamContext.Provider>
  )
}
