'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { BookOpen, Check, ChevronDown, FilePlus2, Sparkles } from 'lucide-react'
import type { Course } from '@/lib/course-library'
import { displayName } from './StudyChat'

export function courseBooks(course: Course) {
  const groups = new Map<string, Course['links']>()
  for (const page of course.links) {
    if (page.unavailable) continue
    const key = JSON.stringify([page.kb, page.filename, page.digest])
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(page)
  }
  return Array.from(groups.values(), pages => {
    pages.sort((a, b) => a.page - b.page || a.id.localeCompare(b.id))
    return {
      id: pages[0].id,
      name: displayName(pages[0].filename),
      kb: pages[0].kb,
      count: pages.length,
    }
  })
}

type Props = {
  books: ReturnType<typeof courseBooks>
  selected: string[]
  change: (ids: string[]) => void
  upload: () => void
  disabled: boolean
  open: boolean
  toggle: (open: boolean) => void
}

export function TextbookMenu({ books, selected, change, upload, disabled, open, toggle }: Props) {
  const anchor = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const id = useId()
  const [position, setPosition] = useState<React.CSSProperties>({})
  useLayoutEffect(() => {
    if (!open) return
    const button = anchor.current
    const popup = panel.current
    if (!button || !popup) return
    const place = () => {
      const box = button.getBoundingClientRect()
      const width = Math.min(320, window.innerWidth - 24)
      // Leave the entire typing area free, especially on a narrow display.
      const composer = button.closest('.dt-composer-surface')
      const top = composer?.getBoundingClientRect().top ?? box.top
      const above = top > window.innerHeight - box.bottom
      setPosition({
        width,
        left: Math.max(12, Math.min(box.left, window.innerWidth - width - 12)),
        maxHeight: Math.max(
          100,
          Math.min(390, (above ? top : window.innerHeight - box.bottom) - 20)
        ),
        ...(above ? { bottom: window.innerHeight - top + 8 } : { top: box.bottom + 8 }),
      })
    }
    const outside = (event: Event) => {
      if (
        event.target instanceof Node &&
        !button.contains(event.target) &&
        !popup.contains(event.target)
      )
        toggle(false)
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      toggle(false)
      button.focus()
    }
    place()
    document.addEventListener('pointerdown', outside, true)
    document.addEventListener('focusin', outside)
    document.addEventListener('keydown', escape)
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      document.removeEventListener('focusin', outside)
      document.removeEventListener('keydown', escape)
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, toggle, selected.length])
  return (
    <>
      <button
        ref={anchor}
        type="button"
        disabled={disabled}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls={open ? id : undefined}
        aria-label="智能模式"
        className={
          'inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-sm font-medium transition-colors ' +
          (open || selected.length ? 'bg-primary/10 text-primary' : 'bg-muted/70 hover:bg-muted')
        }
        onClick={e => {
          toggle(!open)
          if (!open && e.detail === 0) requestAnimationFrame(() => panel.current?.focus())
        }}
      >
        <Sparkles size={15} className="text-primary" />
        智能模式
        <ChevronDown size={14} className={open ? 'rotate-180' : ''} />
      </button>
      {open &&
        createPortal(
          <div
            id={id}
            ref={panel}
            role="dialog"
            aria-label="绑定教材"
            tabIndex={-1}
            style={position}
            className="fixed z-[200] flex flex-col overflow-y-auto overscroll-contain rounded-2xl border border-border bg-popover p-1.5 text-sm text-popover-foreground shadow-[0_8px_32px_rgba(0,0,0,0.12)] outline-none"
          >
            <div className="px-3 pb-2 pt-2.5">
              <div className="flex items-center justify-between">
                <strong className="font-semibold">绑定教材</strong>
                {selected.length > 0 && (
                  <button
                    type="button"
                    className="text-xs text-muted-foreground hover:text-foreground"
                    onClick={() => change([])}
                  >
                    全部解绑
                  </button>
                )}
              </div>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                优先查找已选教材，找不到时用通用知识回答。
              </p>
            </div>
            <div className="min-h-12 overflow-y-auto overscroll-contain">
              {books.length === 0 && (
                <p className="px-3 py-3 text-muted-foreground">本课程暂无教材，可以直接提问。</p>
              )}
              {books.map(book => {
                const bound = selected.includes(book.id)
                return (
                  <Tooltip inlineAnchor label={book.name} key={book.id}>
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={bound}
                      aria-label={book.name}

                      className={
                        'flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-left transition-colors ' +
                        (bound ? 'bg-primary/10 text-primary' : 'hover:bg-muted')
                      }
                      onClick={() =>
                        change(bound ? selected.filter(i => i !== book.id) : [...selected, book.id])
                      }
                    >
                      <BookOpen size={16} className="shrink-0" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{book.name}</span>
                        {(book.count > 1 ||
                          books.some(b => b.name === book.name && b.id !== book.id)) && (
                          <span className="block truncate text-xs text-muted-foreground">
                            {books.some(b => b.name === book.name && b.id !== book.id)
                              ? book.kb + ' · '
                              : ''}
                            已关联 {book.count} 处
                          </span>
                        )}
                      </span>
                      <span
                        className={
                          'grid size-4 shrink-0 place-items-center rounded-[5px] border ' +
                          (bound
                            ? 'border-primary bg-primary text-primary-foreground'
                            : 'border-muted-foreground/40')
                        }
                      >
                        {bound && <Check size={12} strokeWidth={3} />}
                      </span>
                    </button>
                  </Tooltip>
                )
              })}
            </div>
            <div className="mt-1 border-t border-border pt-1">
              <button
                type="button"
                className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 hover:bg-muted"
                onClick={() => {
                  toggle(false)
                  upload()
                }}
              >
                <FilePlus2 size={16} />
                上传教材
              </button>
            </div>
          </div>,
          document.body
        )}
    </>
  )
}
