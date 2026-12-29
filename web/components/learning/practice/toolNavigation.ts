'use client'

import { createContext, useSyncExternalStore } from 'react'

import { coursePanels, embeddedTools, homePath } from './studyTools'

export { homePath }
export const HomeSurface = createContext(false)
export type HomeTool = keyof typeof embeddedTools | 'knowledge' | 'saved'
export function toolName(key: HomeTool) {
  return embeddedTools[key === 'knowledge' || key === 'saved' ? 'resources' : key].label
}
export function panelFromHash(hash: string) {
  if (!hash.startsWith('#dialog?')) return null
  const panel = new URLSearchParams(hash.slice(8)).get('panel')
  return panel && Object.hasOwn(coursePanels, panel) ? (panel as keyof typeof coursePanels) : null
}

export function toolFromHash(hash: string): HomeTool | '' {
  const key = hash.split('?', 1)[0].slice(1)
  if (key === 'community' && process.env.NEXT_PUBLIC_CN_COMMUNITY !== '1') return ''
  if (
    key === 'classroom' &&
    (process.env.NEXT_PUBLIC_CN_COMMUNITY === '1' ||
      process.env.NEXT_PUBLIC_AUTH_ENABLED === 'true')
  )
    return ''
  if (key === 'knowledge' || key === 'saved') return key
  return Object.hasOwn(embeddedTools, key) ? (key as HomeTool) : ''
}

function observe(change: () => void) {
  window.addEventListener('hashchange', change)
  window.addEventListener('popstate', change)
  return () => {
    window.removeEventListener('hashchange', change)
    window.removeEventListener('popstate', change)
  }
}
const current = () => toolFromHash(window.location.hash)
const none = () => '' as const

export function useHomeTool(pathname: string | null) {
  const enabled = process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1' && pathname === homePath
  return useSyncExternalStore(observe, enabled ? current : none, none)
}
