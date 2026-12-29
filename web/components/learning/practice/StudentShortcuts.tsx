'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useId } from 'react'
import { usePathname } from 'next/navigation'
import { ChevronDown, GraduationCap } from 'lucide-react'
import { useHomeTool } from './toolNavigation'
import { homePath, studyHref, type StudyTool, type ToolGroup } from './studyTools'
import { useStudyTools } from './useStudyTools'
import { scopedUrl } from '@/lib/workspace-scope'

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
  const tools = useStudyTools()
  const primary = tools.filter(t => t.group === '学习空间')
  const daily = tools.filter(t => t.group === '常用工具')
  function section(group: ToolGroup) {
    const list = tools.filter(t => t.group === group)
    if (!list.length) return null
    return (
      <details key={group} open={group !== '更多工具'} className="study-tool-group">
        <summary className="cursor-pointer rounded-lg px-2 py-2 text-xs font-medium text-muted-foreground">
          {group}
        </summary>
        <div className="grid grid-cols-2 gap-1">{links(list, group === '更多工具')}</div>
      </details>
    )
  }
  function links(list: StudyTool[], small = false) {
    return list.map(item => {
      const { icon: Icon, label: title, path } = item
      const selected = active === 'knowledge' || active === 'saved' ? 'resources' : active
      const current = onHome ? item.id === (selected || 'dialog') : path === pathname
      const href = studyHref(item, pathname)
      const link = (
        <a
          key={item.id}
          aria-label={title}
          aria-current={current ? 'page' : undefined}
          onClick={event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            if (header) event.currentTarget.closest<HTMLElement>('[popover]')?.hidePopover?.()
            close?.()
          }}
          href={scopedUrl(href)}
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
          {!compact && (
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {title}
              {item.detail && (
                <small className="block text-xs text-muted-foreground">{item.detail}</small>
              )}
            </span>
          )}
        </a>
      )
      return compact ? (
        <Tooltip inlineAnchor label={title} key={item.id}>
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
          {section('学习空间')}
          {section('课程与复习')}
          {section('常用工具')}
          {section('更多工具')}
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
      {compact ? links(daily, true) : section('常用工具')}
    </nav>
  )
}
