'use client'
import { createContext, useContext } from 'react'

export type Draft = { workspace: string; question?: string; library?: string }
export type Handoff = {
  receipt?: string
  workspace: string
  capability: string
  label: string
  text: string
}
export const TeamContext = createContext<((value: Handoff) => void) | null>(null)
export function useTeamHandoff() {
  return useContext(TeamContext)
}

type Open = (value: Omit<Draft, 'workspace'>) => void
export const Launcher = createContext<Open | null>(null)
export const DraftContext = createContext<Draft | null>(null)
export function useCourseLauncher() {
  return useContext(Launcher)
}

export function useCourseDraft(workspace: string) {
  const draft = useContext(DraftContext)
  return draft?.workspace === workspace ? draft : null
}
