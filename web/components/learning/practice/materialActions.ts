'use client'

import { createContext, useContext, useCallback } from 'react'
import type { Catalog, Course } from '@/lib/course-library'

export type CourseActions = {
  workspace: string
  courses: Course[]
  current?: Course
  locked: boolean
  busy: boolean
  pick: (id: string) => void
  reload: () => Promise<Catalog>
  open: (
    panel: 'manage' | 'materials' | 'training',
    source?: { id: string; goal: string; minutes: number }
  ) => void
}
export type DialogActions = {
  workspace: string
  course: Course
  hasDraft?: boolean
  prepareQuestion?: (prompt: string) => void
  prepare: (book: string, prompt: string) => void
}

// Both sides live inside the same workspace boundary. No global events or copied file store.
export const PublishCourse = createContext<((port: CourseActions | null) => void) | null>(null)
export const PublishDialog = createContext<((port: DialogActions | null) => void) | null>(null)
export const CurrentCourse = createContext<CourseActions | null>(null)
export const CurrentDialog = createContext<DialogActions | null>(null)

// Keep the original library identifiers for API calls, URLs and permission checks.
export function useLibraryTitle() {
  const port = useContext(CurrentCourse)
  return useCallback(
    (id: string) => {
      if (!port) return id
      const label = id.split(':kb:').at(-1) || id
      const match = /^CN-Study-([a-f0-9]{32})$/i.exec(label)
      if (!match) return label
      const source = port.courses.find(course => course.id === match[1])
      return source ? [source.course, source.term].filter(Boolean).join(' · ') : '课程资料'
    },
    [port]
  )
}
