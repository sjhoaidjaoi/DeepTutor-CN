'use client'

import { useEffect, useEffectEvent, useRef } from 'react'
import type { Panel } from './StudyChat'
import { panelFromHash } from './toolNavigation'

export function useCoursePanel(
  inline: boolean,
  setPanel: (panel: Panel | null) => void,
  locked: boolean,
  blocked: boolean
) {
  const linked = useRef(false)
  const follow = useEffectEvent(() => {
    const target = panelFromHash(location.hash)
    if (target && !blocked && (!locked || target === 'training')) {
      setPanel(target)
      linked.current = true
    } else if (linked.current) {
      setPanel(null)
      linked.current = false
    }
  })
  useEffect(() => {
    if (!inline) return
    const changed = () => follow()
    changed()
    window.addEventListener('hashchange', changed)
    return () => window.removeEventListener('hashchange', changed)
  }, [inline])
  return () => {
    if (linked.current && panelFromHash(location.hash)) {
      history.replaceState(history.state, '', '#dialog')
      linked.current = false
    }
    setPanel(null)
  }
}
