'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  getPracticeQueue,
  getPracticeSummary,
  type PracticeRef,
  type PracticeSummary,
} from '@/lib/practice-api'

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

// One instance per workspace, shared by the home shortcut and the question bank.
export function useDailyReview() {
  const { t } = useTranslation()
  const [summary, setSummary] = useState<PracticeSummary>()
  const [summaryError, setSummaryError] = useState('')
  const [queueError, setQueueError] = useState('')
  const [caughtUp, setCaughtUp] = useState(false)
  const [starting, setStarting] = useState(false)
  const [session, setSession] = useState<PracticeRef[] | null>(null)
  const sequence = useRef(0)
  const ticket = useRef(0)
  const pending = useRef(false)

  const refresh = useCallback(async () => {
    const request = ++sequence.current
    try {
      const next = await getPracticeSummary()
      if (request !== sequence.current) return
      setSummary(next)
      setSummaryError('')
      if (next.due) setCaughtUp(false)
      else setQueueError('')
    } catch (error) {
      if (request === sequence.current) setSummaryError(describe(error))
    }
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(refresh, 60000)
    window.addEventListener('focus', refresh)
    return () => {
      sequence.current++
      ticket.current++
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [refresh])

  async function start() {
    if (pending.current || session || !summary?.due || summaryError || caughtUp) return
    const request = ++ticket.current
    pending.current = true
    setStarting(true)
    setQueueError('')
    try {
      const rows = await getPracticeQueue()
      if (request !== ticket.current) return
      if (rows.length) {
        setSession(
          rows.map(({ entry, content_workspace_id }) => ({ id: entry.id, content_workspace_id }))
        )
      } else {
        setCaughtUp(true)
        void refresh()
      }
    } catch (error) {
      if (request === ticket.current) setQueueError(describe(error))
    } finally {
      if (request === ticket.current) {
        pending.current = false
        setStarting(false)
      }
    }
  }

  function cancelStart() {
    if (!pending.current) return
    ticket.current++
    pending.current = false
    setStarting(false)
  }

  function finish() {
    setSession(null)
    void refresh()
  }

  return {
    summary: summaryError ? undefined : summary,
    summaryError,
    queueError,
    notice:
      caughtUp && !summaryError
        ? t('You are caught up. Come back when your next reviews are due.')
        : '',
    starting,
    session,
    start,
    refresh,
    finish,
    cancelStart,
    retry: summaryError ? refresh : start,
  }
}
