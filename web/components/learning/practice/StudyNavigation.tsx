'use client'

import {
  createContext,
  useContext,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'
import { usePathname } from 'next/navigation'
import {
  BookOpen,
  ChartNoAxesCombined,
  House,
  LayoutGrid,
  NotebookPen,
  Pin,
  PinOff,
  ArrowUpRight,
} from 'lucide-react'
import { useAuthStatus } from '@/hooks/useAuthStatus'
import { questionBankRoute } from '@/lib/learning-routes'
import { activeWorkspaceId, scopedUrl } from '@/lib/workspace-scope'
import { browserStorage, defineStorageKey } from '@/shared/storage'
import { Tooltip } from '@/shared/ui/Tooltip'
import { CurrentCourse } from './materialActions'
import { homePath, matchStudyTools, studyHref, type StudyTool } from './studyTools'
import { useStudyTools } from './useStudyTools'
import { toolFromHash } from './toolNavigation'

const sections = [
  ['dialog', '首页', House],
  ['courses', '课程', BookOpen],
  ['practice', '练习', NotebookPen],
  ['growth', '成长', ChartNoAxesCombined],
  ['more', '更多', LayoutGrid],
] as const
const courseIds = [
  'classroom',
  'materials',
  'closebook',
  'resources',
  '/learning/reading',
  '/learning/books',
  '/learning/watching',
  'documents',
]
const practiceIds = ['review', 'training', 'cards', 'exams']
const growthIds = ['growth', 'progress', 'planning', '/learning/mastery']
const groups: [string, string[]][] = [
  ['课堂与资料', courseIds],
  ['练习与成长', [...practiceIds, ...growthIds]],
  ['常用工具', ['notes', 'schedule', 'tools', '/co-writer', '/kanban', '/calendar', '/notebooks']],
]

function observe(fn: () => void) {
  window.addEventListener('hashchange', fn)
  window.addEventListener('popstate', fn)
  return () => {
    window.removeEventListener('hashchange', fn)
    window.removeEventListener('popstate', fn)
  }
}
const read = () => location.hash.split('?')[0].slice(1)
const none = () => ''
export function useHub() {
  const id = useSyncExternalStore(observe, read, none)
  return id === 'courses' || id === 'practice' || id === 'more' ? id : ''
}
export function StudyNavigation({
  compact,
  close,
  mobile,
}: {
  compact?: boolean
  close?: () => void
  mobile?: boolean
}) {
  const path = usePathname()
  const tools = useStudyTools()
  const hub = useHub()
  const hash = useSyncExternalStore(observe, read, none)
  const tool = toolFromHash('#' + hash)
  const active =
    hub ||
    (courseIds.includes(tool) || tool === 'knowledge' || tool === 'saved'
      ? 'courses'
      : practiceIds.includes(tool)
        ? 'practice'
        : growthIds.includes(tool)
          ? 'growth'
          : tool
            ? 'more'
            : 'dialog')
  if (!tools.some(t => t.id === 'dialog')) return null
  return (
    <nav
      className={mobile ? 'zl-dock' : compact ? 'zl-nav zl-mini' : 'zl-nav'}
      aria-label={mobile ? '底部导航' : '学习导航'}
    >
      {sections.map(([id, label, Icon]) => {
        if (id === 'growth' && !tools.some(t => t.id === 'growth')) return null
        const link = (
          <a
            key={id}
            aria-label={label}
            href={scopedUrl((path === homePath ? '' : homePath) + '#' + id)}
            aria-current={path === homePath && active === id ? 'page' : undefined}
            onClick={e => {
              if (!e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) close?.()
            }}
          >
            <Icon size={20} />
            {!compact && <span>{label}</span>}
          </a>
        )
        return compact ? (
          <Tooltip inlineAnchor label={label} key={id}>
            {link}
          </Tooltip>
        ) : (
          link
        )
      })}
    </nav>
  )
}

type Shelf = { tools: StudyTool[]; pins: string[]; toggle: (id: string) => void; message: string }
export const ShelfContext = createContext<Shelf | null>(null)
export function StudyShelf({ children }: { children: ReactNode }) {
  const { userId } = useAuthStatus()
  const scope = JSON.stringify([userId, activeWorkspaceId()])
  return (
    <ScopedShelf key={scope} scope={userId ? scope : ''}>
      {children}
    </ScopedShelf>
  )
}
function ScopedShelf({ scope, children }: { scope: string; children: ReactNode }) {
  const tools = useStudyTools()
  const key = useMemo(
    () =>
      defineStorageKey<string[]>({
        name: 'study.pins.' + scope,
        scope: 'local',
        version: 1,
        fallback: [],
        validate: (value): value is string[] =>
          Array.isArray(value) && value.length <= 3 && value.every(id => typeof id === 'string'),
      }),
    [scope]
  )
  const [ids, setIds] = useState(() => (scope ? browserStorage.read(key) : []))
  const pins = ids.filter(id => tools.some(t => t.id === id))
  const [message, tell] = useState('')
  function toggle(id: string) {
    const remove = pins.includes(id)
    if (!remove && pins.length >= 3) {
      tell('可固定 3 个工具，请先取消一个。')
      return
    }
    const next = remove ? pins.filter(v => v !== id) : [...pins, id]
    setIds(next)
    const saved = scope && browserStorage.write(key, next)
    tell((remove ? '已取消固定' : '已固定到首页') + (saved ? '' : '，仅本次有效'))
  }
  return (
    <ShelfContext.Provider value={{ tools, pins, toggle, message }}>
      {children}
    </ShelfContext.Provider>
  )
}

export function ToolGrid({ items, editable = false }: { items: string[]; editable?: boolean }) {
  const shelf = useContext(ShelfContext)
  if (!shelf) return null
  const tools = items.flatMap(id => shelf.tools.filter(t => t.id === id))
  if (!tools.length) return null
  return (
    <div className="zl-links">
      {tools.map(t => {
        const pinned = shelf.pins.includes(t.id)
        const action = (pinned ? '取消固定' : '固定到首页') + t.label
        const href = studyHref(t, homePath)
        return (
          <div key={t.id}>
            <a href={scopedUrl(href)}>
              <t.icon size={18} />
              <span>
                {t.label}
                {t.detail && <small>{t.detail}</small>}
              </span>
              {!href.startsWith('#') && <ArrowUpRight size={14} />}
            </a>
            {editable && (
              <button
                type="button"
                aria-label={action}
                aria-pressed={pinned}
                onClick={() => shelf.toggle(t.id)}
              >
                {pinned ? <PinOff size={16} /> : <Pin size={16} />}
              </button>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function StudyHub({ section }: { section: 'courses' | 'practice' | 'more' }) {
  const port = useContext(CurrentCourse)
  const shelf = useContext(ShelfContext)
  const [query, setQuery] = useState('')
  if (!shelf) return null
  if (section === 'courses')
    return (
      <div className="zl-hub">
        <div className="zl-row">
          <h2>我的课程</h2>
          <button disabled={!port || port.busy || port.locked} onClick={() => port?.open('manage')}>
            课程管理
          </button>
        </div>
        {port?.locked && <a href="#dialog">请先返回当前训练</a>}
        {!port?.courses.some(c => !c.archived) && <p>请在课程管理中创建或恢复课程。</p>}
        {port?.courses
          .filter(c => !c.archived)
          .map(c => (
            <button
              key={c.id}
              className="zl-subject"
              disabled={port.locked || port.busy}
              onClick={() => {
                port.pick(c.id)
                location.hash = 'dialog'
              }}
            >
              <BookOpen />
              <span>
                <strong>{c.course}</strong>
                <small>
                  {c.term} · {c.links.filter(l => !l.unavailable).length} 处教材
                </small>
              </span>
              {c.id === port.current?.id ? '当前课程' : '进入课程'}
            </button>
          ))}
        <h2>课程工具</h2>
        <ToolGrid items={courseIds} />
      </div>
    )
  if (section === 'practice')
    return (
      <div className="zl-hub">
        <h2>练习与复习</h2>
        <ToolGrid items={practiceIds} />
        {shelf.tools.some(t => t.id === '/space/questions' || t.id === 'review') && (
          <a className="zl-subject" href={questionBankRoute(new URLSearchParams({view:'mistakes'}))}>
            <NotebookPen size={19} />我的错题<ArrowUpRight size={15}/>
          </a>
        )}
        <h2>进度与规划</h2>
        <ToolGrid items={growthIds} />
      </div>
    )
  const others = shelf.tools
    .filter(t => !groups.some(([, ids]) => ids.includes(t.id)))
    .map(t => t.id)
  return (
    <div className="zl-hub">
      <input
        aria-label="搜索学习工具"
        placeholder="搜索工具或别名"
        value={query}
        onChange={e => setQuery(e.target.value)}
      />
      <p role="status">{shelf.message || '点图钉把常用工具固定到首页，最多 3 个。'}</p>
      {query.trim() ? (
        <Results query={query} tools={shelf.tools} />
      ) : (
        [...groups, ['其他工具', others] as [string, string[]]].map(
          ([name, ids]) =>
            shelf.tools.some(t => ids.includes(t.id)) && (
              <section key={name}>
                <h2>{name}</h2>
                <ToolGrid editable items={ids} />
              </section>
            )
        )
      )}
    </div>
  )
}
function Results({ query, tools }: { query: string; tools: StudyTool[] }) {
  const matches = matchStudyTools(tools, query)
  return matches.length ? (
    <ToolGrid editable items={matches.map(t => t.id)} />
  ) : (
    <p>没有匹配的工具</p>
  )
}
