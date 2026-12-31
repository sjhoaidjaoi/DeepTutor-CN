'use client'

import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { study, type Course, type Material } from '@/lib/course-library'
import type { CourseActions } from '../practice/materialActions'
import { referencePages } from './references'
import type { initialDraft } from './Composer'

type Entry = { question: string } | { material: Material } | { book: string; page?: number }

type LastVisit = {request:string;stage:string;opened_ms:number;topic:string}
type Seed = {
  resume?: LastVisit
  course: string
  topic?: string
  exercise?: { book: string; page: number; digest: string }
}

const Bridge = createContext<{ port: CourseActions; open: (seed: Seed) => void } | null>(null)
export const ClassroomSeed = createContext<Seed | null>(null)
type Draft = typeof initialDraft
export const ClassroomDrafts = createContext<{
  get: (course: string) => Draft | undefined
  remember: (course: string, draft: Draft) => void
} | null>(null)

// Only the current workspace holds the draft. No raw question or file details in the URL.
export function ClassroomBridge({
  port,
  children,
}: {
  port: CourseActions | null
  children: ReactNode
}) {
  const [seed, setSeed] = useState<Seed | null>(null)
  // Only live for this mounted personal workspace. Do not put draft text in
  // visit records, URLs or browser storage.
  const [drafts] = useState(() => {
    const byCourse = new Map<string, Draft>()
    return {
      get: (course: string) => byCourse.get(course),
      remember: (course: string, draft: Draft) => {
        byCourse.set(course, draft)
      },
    }
  })
  if (seed && port && (port.workspace || port.locked || port.current?.id !== seed.course)) {
    setSeed(null)
  }
  useEffect(() => {
    function leave() {
      if (location.hash !== '#classroom') setSeed(null)
    }
    window.addEventListener('hashchange', leave)
    return () => window.removeEventListener('hashchange', leave)
  }, [])
  const local =
    port &&
    !port.workspace &&
    process.env.NEXT_PUBLIC_CN_COMMUNITY !== '1' &&
    process.env.NEXT_PUBLIC_AUTH_ENABLED !== 'true' &&
    typeof location !== 'undefined' &&
    location.origin === 'http://127.0.0.1:19066'
  return (
    <Bridge.Provider value={local ? { port, open: setSeed } : null}>
      <ClassroomSeed.Provider value={local && seed?.course === port.current?.id ? seed : null}>
        <ClassroomDrafts.Provider value={local ? drafts : null}>
          {children}
        </ClassroomDrafts.Provider>
      </ClassroomSeed.Provider>
    </Bridge.Provider>
  )
}

export function prepareEntry(course: Course, entry: Entry): Seed | null {
  if ('question' in entry) {
    const topic = entry.question.trim()
    return topic ? { course: course.id, topic } : null
  }
  const anchor = course.links.find(
    link =>
      !link.unavailable &&
      ('material' in entry
        ? link.kb === entry.material.kb &&
          link.filename === entry.material.filename &&
          link.digest === entry.material.digest &&
          link.page === entry.material.page
        : link.id === entry.book)
  )
  if (!anchor) return null
  const pages = referencePages(course, anchor.id)
  const page = 'material' in entry ? entry.material.page : (entry.page ?? 0)
  if (page && !pages.some(link => link.page === page)) return null
  const book = pages
    .filter(link => link.page === pages[0].page)
    .sort((a, b) => a.id.localeCompare(b.id))[0].id
  return { course: course.id, exercise: { book, page, digest: anchor.digest } }
}

export function ClassroomEntry({
  course,
  entry,
  label,
  close,
  disabled,
}: {
  course: Course
  entry: Entry
  label?: string
  close?: () => void
  disabled?: boolean
}) {
  const bridge = useContext(Bridge)
  if (!bridge || course.archived || bridge.port.current?.id !== course.id || bridge.port.locked)
    return null
  const seed = prepareEntry(course, entry)
  if (!seed) return null
  return (
    <button
      type="button"
      className="rounded-lg border border-border px-3 py-2 text-sm text-primary hover:bg-muted disabled:opacity-50"
      disabled={disabled || bridge.port.busy}
      onClick={() => {
        bridge.open(seed)
        close?.()
        location.hash = 'classroom'
      }}
    >
      {seed.topic ? label || '用此问题生成课堂' : seed.exercise?.page ? '用本页练习' : '选页做随堂练习'}
    </button>
  )
}


export function useLastClassroom(allowed: boolean) {
  const bridge = useContext(Bridge)
  const id = allowed && bridge && !bridge.port.locked ? bridge.port.current?.id : undefined
  const [visit, setVisit] = useState<{course:string;last:LastVisit|null}>()
  useEffect(() => {
    if (!id) return
    let ticket = 0
    function refresh() {
      const key = ++ticket
      if (location.hash && location.hash !== '#dialog') return
      study<{last:LastVisit|null}>('', 'courses/' + id + '/classroom', {action:'resume'}).then(
        data => { if (id && key===ticket) setVisit({course:id,last:data.last}) },
        () => { if (key===ticket) setVisit(undefined) }
      )
    }
    refresh()
    window.addEventListener('hashchange',refresh)
    return () => {
      ticket++
      window.removeEventListener('hashchange',refresh)
    }
  },[id])
  const last = id && visit?.course === id && visit.last
  if (!last || !id || !bridge) return
  return {
    title:last.topic,
    label:'继续课堂',
    run:()=>{
      if (bridge.port.busy || bridge.port.locked) return
      bridge.open({course:id,resume:last})
      location.hash='classroom'
    }
  }
}
