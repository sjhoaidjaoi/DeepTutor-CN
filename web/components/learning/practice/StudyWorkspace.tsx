'use client'

import dynamic from 'next/dynamic'
import { useEffect, useEffectEvent, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ChevronRight } from 'lucide-react'
import CapabilityGate from '@/components/access/CapabilityGate'
import { StudentShortcuts } from './StudentShortcuts'
import { homePath, HomeSurface, toolNames, useHomeTool } from './toolNavigation'
import {
  CurrentCourse,
  CurrentDialog,
  PublishCourse,
  PublishDialog,
  type DialogActions,
  type CourseActions,
} from './materialActions'
import { MaterialTabs } from './MaterialTabs'
import './workspace.css'

function Loading() {
  return (
    <div className="tool-loading" role="status">
      正在打开…
    </div>
  )
}

const Student = dynamic(() => import('@/components/student/Student'), {
  ssr: false,
  loading: Loading,
})
const CloseBookPanel = dynamic(() => import('../closebook/CloseBookPanel'), {
  ssr: false,
  loading: Loading,
})
const Classroom = dynamic(() => import('../classroom/Classroom'), {
  ssr: false,
  loading: Loading,
})
const Knowledge = dynamic(() => import('@/components/knowledge/KnowledgePage'), {
  ssr: false,
  loading: Loading,
})

/** Keep the live lesson mounted while the student works alongside it.
 * Keep a single save queue alive once the first student tool has opened. */
export function StudyWorkspace({ children }: { children: ReactNode }) {
  const tool = useHomeTool(homePath)
  const studentArea = tool === 'classroom' || tool === 'knowledge' || tool === 'closebook' ? '' : tool
  const [openedReview, setOpenedReview] = useState(false)
  const [course, publishCourse] = useState<CourseActions | null>(null)
  const [dialog, publishDialog] = useState<DialogActions | null>(null)
  const [visited, setVisited] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const previous = useRef(tool)

  // Latch on the first visit so switching panels never discards pending saves.
  if (studentArea && !visited) setVisited(true)
  if (tool === 'closebook' && !openedReview) setOpenedReview(true)

  // The original knowledge manager can link, replace or remove documents independently.
  const refreshMaterials = useEffectEvent(() => {
    if (course && !course.busy)
      void course.reload().catch(() => {
        // Keep the last working catalog. The normal window-focus refresh will retry.
      })
  })

  useEffect(() => {
    if (previous.current === 'knowledge' && tool !== 'knowledge') refreshMaterials()
    if (tool) heading.current?.focus({ preventScroll: true })
    else if (previous.current) {
      if (!document.querySelector('dialog[open]'))
        document
          .querySelector<HTMLElement>('[aria-label="向课程提问"]')
          ?.focus({ preventScroll: true })
    }
    previous.current = tool
  }, [tool])

  useEffect(() => {
    function startChat() {
      if (tool) window.location.hash = 'dialog'
    }
    window.addEventListener('cn-new-dialog', startChat)
    return () => window.removeEventListener('cn-new-dialog', startChat)
  }, [tool])

  return (
    <HomeSurface.Provider value>
      <div className="home-lesson" hidden={!!tool} inert={!!tool}>
        <PublishCourse.Provider value={publishCourse}>
          <PublishDialog.Provider value={publishDialog}>{children}</PublishDialog.Provider>
        </PublishCourse.Provider>
      </div>
      <div className="home-tool-frame" hidden={!tool} data-tool={tool}>
        {tool && (
          <header className="home-tool-bar">
            <a href="#dialog" aria-label="返回课程对话">
              <ArrowLeft size={16} />
              <span>课程对话</span>
            </a>
            <ChevronRight size={14} aria-hidden />
            <h1 tabIndex={-1} ref={heading}>
              {toolNames[tool]}
            </h1>
            <StudentShortcuts header />
          </header>
        )}
        {visited && (
          <div className="home-tool-content" hidden={!studentArea}>
            <CapabilityGate
              route="/learning/student"
              memberTool={
                studentArea === 'community' || studentArea === 'notes' ? studentArea : undefined
              }
            >
              <CurrentCourse.Provider value={course}>
                <CurrentDialog.Provider value={dialog}>
                  <Student inlineArea={studentArea} />
                </CurrentDialog.Provider>
              </CurrentCourse.Provider>
            </CapabilityGate>
          </div>
        )}
        {tool === 'classroom' && (
          <div className="home-knowledge">
            <CapabilityGate route="/learning/student">
              <Classroom port={course} />
            </CapabilityGate>
          </div>
        )}
        {openedReview && (
          <div className="home-knowledge" hidden={tool !== 'closebook'}>
            <CapabilityGate route="/learning/student" memberTool="closebook">
              <CloseBookPanel port={course} active={tool === 'closebook'} />
            </CapabilityGate>
          </div>
        )}
        {tool === 'knowledge' && (
          <div className="home-knowledge material-knowledge">
            <MaterialTabs active="knowledge" />
            <div className="material-kb-content">
              <CapabilityGate route="/knowledge-bases">
                <CurrentCourse.Provider value={course}>
                  <Knowledge embedded />
                </CurrentCourse.Provider>
              </CapabilityGate>
            </div>
          </div>
        )}
      </div>
    </HomeSurface.Provider>
  )
}
