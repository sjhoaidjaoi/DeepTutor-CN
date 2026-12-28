'use client'

import { createContext, useSyncExternalStore } from 'react'

export const homePath = '/learning/practice'
export const HomeSurface = createContext(false)
export const toolNames = {
  classroom: 'AI 互动课堂',
  closebook: '课件精讲',
  research: '科研工作台',
  community: '学习社区',
  notes: '笔记',
  cards: '记忆卡片',
  exams: '四六级真题',
  contests: '竞赛发现',
  schedule: '课表',
  resources: '我的资料',
  saved: '我的资料',
  planning: '学习规划',
  documents:'PDF 与文档',
  tools: '学习工具',
  growth: '成绩与复盘',
  knowledge: '我的资料',
} as const
export type HomeTool = keyof typeof toolNames

export function toolFromHash(hash: string): HomeTool | '' {
  const key = hash.split('?', 1)[0].slice(1)
  if (key === 'community' && process.env.NEXT_PUBLIC_CN_COMMUNITY !== '1') return ''
  return Object.hasOwn(toolNames, key) ? (key as HomeTool) : ''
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
