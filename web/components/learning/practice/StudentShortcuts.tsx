'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useId } from 'react'
import { usePathname } from 'next/navigation'
import {
  FlaskConical,
  GitFork,
  Presentation,
  GraduationCap,
  Layers,
  ClipboardList,
  Trophy,
  CalendarDays,
  NotebookPen,
  Library,
  FileOutput,
  Shapes,
  ChartNoAxesCombined,
  CalendarClock,
  BookOpenText,
  Target,
  LibraryBig,
  PenLine,
  PanelsTopLeft,
  Users,
  MessagesSquare,
  Clapperboard,
  Settings2,
  NotebookTabs,
  FolderOpen,
  ChevronDown,
} from 'lucide-react'
import { homePath, useHomeTool } from './toolNavigation'
import { scopedUrl } from '@/lib/workspace-scope'

const primary = [
  [MessagesSquare, '课程对话', '/learning/practice'],
  ...(process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1'
    ? [[GitFork, '课件精讲', '/learning/practice#closebook'] as const]
    : []),
  ...(process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && process.env.NEXT_PUBLIC_CN_COMMUNITY !== '1'
    ? [[Presentation, 'AI 互动课堂', '/learning/practice#classroom'] as const]
    : []),
  [FlaskConical, '科研工作台', '/learning/student#research'],
  ...(process.env.NEXT_PUBLIC_CN_COMMUNITY === '1'
    ? [[Users, '学习社区', '/learning/student#community'] as const]
    : []),
  [ClipboardList, '四六级真题', '/learning/student#exams'],
  [Trophy, '竞赛发现', '/learning/student#contests'],
] as const

const daily = [
  [NotebookPen, '笔记', '/learning/student#notes'],
  [Layers, '记忆卡片', '/learning/student#cards'],
  [CalendarDays, '课表', '/learning/student#schedule'],
  [Library, '我的资料', '/learning/student#resources'],
  [CalendarClock, '学习规划', '/learning/student#planning'],
  [FileOutput, 'PDF 与文档', '/learning/student#documents'],
  [ChartNoAxesCombined, '成绩与复盘', '/learning/student#growth'],
  [Shapes, '学习工具', '/learning/student#tools'],
] as const

const more = [
  [
    MessagesSquare,
    '自由对话',
    process.env.NEXT_PUBLIC_CN_DIALOG === '1' ? '/learning/practice' : '/chat',
  ],
  [BookOpenText, '沉浸阅读', '/learning/reading'],
  [Clapperboard, '视频学习', '/learning/watching'],
  [Target, '掌握路径', '/learning/mastery'],
  [LibraryBig, '书架', '/learning/books'],
  [PenLine, '协作写作', '/co-writer'],
  [PanelsTopLeft, '任务看板', '/kanban'],
  [CalendarDays, '日历', '/calendar'],
  [Users, '伙伴', '/partners'],
  [FolderOpen, '资源总览', '/space'],
  [NotebookTabs, '原版笔记本', '/notebooks'],
  [Settings2, '个性化', '/personalization'],
] as const

export function StudentShortcuts({
  compact,
  header,
  close,
}: {
  compact?: boolean
  header?: boolean
  close?: () => void
}) {
  const pathname = usePathname()
  const active = useHomeTool(pathname)
  const onHome = pathname === homePath && process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1'
  const id = useId()
  function links(list: ReadonlyArray<readonly [typeof GraduationCap, string, string]>, small = false) {
    return list.map(([Icon, title, path]) => {
      const tool = path.split('#')[1]
      const inline = onHome && (tool || path === homePath)
      const selected = active === 'knowledge' || active === 'saved' ? 'resources' : active
      const current = inline ? (tool ?? '') === selected : path === pathname
      const link = (
        <a
          key={path}
          aria-label={title}
          aria-current={current ? 'page' : undefined}
          onClick={(event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            if (header) event.currentTarget.closest<HTMLElement>('[popover]')?.hidePopover?.()
            close?.()
          }}
          href={inline ? '#' + (tool ?? 'dialog') : scopedUrl(tool && process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' ? homePath + '#' + tool : path)}
          className={
            compact
              ? 'dt-nav-icon shrink-0'
              : 'flex min-w-0 items-center gap-2.5 rounded-lg px-2.5 py-2 hover:bg-muted aria-[current=page]:bg-blue-500/10 aria-[current=page]:text-blue-600 dark:aria-[current=page]:text-blue-300 ' +
                (small
                  ? 'text-[13px] text-muted-foreground hover:text-foreground'
                  : 'text-sm font-medium')
          }
        >
          <Icon size={small ? 15 : 17} strokeWidth={1.75} className="shrink-0" />
          {!compact && <span className="truncate">{title}</span>}
        </a>
      )
      return compact ? (
        <Tooltip inlineAnchor label={title} key={path}>
          {link}
        </Tooltip>
      ) : (
        link
      )
    })
  }
  if (header)
    return (
      <>
        <Tooltip inlineAnchor label="学习工具">
          <button
            type="button"
            popoverTarget={id}

            aria-label="学习工具"
            className="inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-2 text-[13px] font-medium hover:bg-muted"
          >
            <GraduationCap size={17} />
            <span className="hidden sm:inline">学习工具</span>
            <ChevronDown className="hidden sm:inline" size={13} />
          </button>
        </Tooltip>
        <nav
          id={id}
          popover="auto"
          aria-label="全部学习工具"
          data-study-tools=""
          className="fixed inset-auto top-[6rem] right-3 m-0 max-h-[70dvh] w-[min(94vw,360px)] overflow-y-auto rounded-2xl border bg-background p-3 text-foreground shadow-lg sm:right-10"
        >
          <div className="grid grid-cols-2">
            {links(primary)}
            {links(daily)}
          </div>
          <div className="mt-2 grid grid-cols-2 border-t pt-2">{links(more, true)}</div>
        </nav>
      </>
    )
  return (
    <nav
      aria-label="常用学习工具"
      className={
        compact
          ? 'study-rail flex min-h-0 flex-col items-center overflow-y-auto'
          : 'study-nav mx-2 mb-1 max-h-[40dvh] shrink-0 overflow-y-auto border-b pb-2'
      }
    >
      {!compact && <div className="study-nav-heading">学习空间</div>}
      {links(primary)}
      {compact ? (
        links(daily, true)
      ) : (
        <>
          <div className="study-nav-heading">常用工具</div>
          <div className="grid grid-cols-2">{links(daily, true)}</div>
        </>
      )}
    </nav>
  )
}
