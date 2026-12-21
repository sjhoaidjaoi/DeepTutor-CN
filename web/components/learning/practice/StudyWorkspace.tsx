'use client'

import dynamic from 'next/dynamic'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ChevronRight } from 'lucide-react'
import CapabilityGate from '@/components/access/CapabilityGate'
import { StudentShortcuts } from './StudentShortcuts'
import { homePath, HomeSurface, toolNames, useHomeTool } from './toolNavigation'
import './workspace.css'

function Loading() {
  return (
    <div className="tool-loading" role="status">
      正在打开…
    </div>
  )
}

const Student = dynamic(() => import('@/components/student/Student'), { ssr: false, loading: Loading })
const Knowledge = dynamic(() => import('@/components/knowledge/KnowledgePage'), {
  ssr: false,
  loading: Loading,
})

/** Keep the live lesson mounted while the student works alongside it.
 * Keep a single save queue alive once the first student tool has opened. */
export function StudyWorkspace({ children }: { children: ReactNode }) {
  const tool = useHomeTool(homePath)
  const studentArea = tool === 'knowledge' ? '' : tool
  const [visited, setVisited] = useState(false)
  const heading = useRef<HTMLHeadingElement>(null)
  const previous = useRef(tool)

  // Latch on the first visit so switching panels never discards pending saves.
  if (studentArea && !visited) setVisited(true)

  useEffect(() => {
    if (tool) heading.current?.focus({ preventScroll: true })
    else if (previous.current) {
      document.querySelector<HTMLElement>('[aria-label="向课程提问"]')?.focus({ preventScroll: true })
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
        {children}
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
            <CapabilityGate route="/learning/student">
              <Student inlineArea={studentArea} />
            </CapabilityGate>
          </div>
        )}
        {tool === 'knowledge' && (
          <div className="home-knowledge">
            <CapabilityGate route="/knowledge-bases">
              <Knowledge embedded />
            </CapabilityGate>
          </div>
        )}
      </div>
    </HomeSurface.Provider>
  )
}
