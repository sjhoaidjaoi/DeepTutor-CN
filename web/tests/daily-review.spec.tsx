import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useDailyReview } from '@/components/learning/practice/useDailyReview'
import {
  getPracticeSummary,
  getPracticeQueue,
  type PracticeSummary,
  type PracticeQuestion,
} from '@/lib/practice-api'

vi.mock('@/lib/practice-api', () => ({ getPracticeSummary: vi.fn(), getPracticeQueue: vi.fn() }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
const summary = {
  total: 37,
  due: 26,
  mistakes: 1,
  overdue: 4,
  reviewed_today: 3,
  next_due_at: null,
  day_end: 1,
  timezone: 'UTC',
}
const rows = ['', 'class'].map(content_workspace_id => ({
  entry: { id: 7 },
  content_workspace_id,
})) as PracticeQuestion[]
const counts = vi.mocked(getPracticeSummary)
const queue = vi.mocked(getPracticeQueue)
afterEach(() => vi.resetAllMocks())
async function ready() {
  counts.mockResolvedValue(summary)
  const { result } = renderHook(useDailyReview)
  await waitFor(() => expect(result.current.summary).toEqual(summary))
  return result
}

it('loads only counts on mount and guards repeated starts from either surface', async () => {
  const result = await ready()
  expect(queue).not.toHaveBeenCalled()
  queue.mockResolvedValue(rows)
  await act(async () => {
    await Promise.all([result.current.start(), result.current.start()])
  })
  expect(queue).toHaveBeenCalledOnce()
  expect(result.current.session).toEqual([
    { id: 7, content_workspace_id: '' },
    { id: 7, content_workspace_id: 'class' },
  ])
  await act(async () => {
    await result.current.start()
  })
  expect(queue).toHaveBeenCalledOnce()
  counts.mockResolvedValue({ ...summary, due: 24 })
  await act(async () => {
    result.current.finish()
  })
  expect(result.current.summary?.due).toBe(24)
  expect(result.current.session).toBeNull()
})
it('refreshes an empty queue without opening a blank practice session', async () => {
  const result = await ready()
  counts.mockResolvedValue({ ...summary, due: 0 })
  queue.mockResolvedValue([])
  await act(async () => {
    await result.current.start()
  })
  expect(result.current.session).toBeNull()
  expect(result.current.notice).toContain('caught up')
  expect(result.current.summary?.due).toBe(0)
})
it('distinguishes queue errors from summary errors and retries the failed operation', async () => {
  const result = await ready()
  queue.mockRejectedValueOnce(new Error('queue offline')).mockResolvedValue(rows)
  await act(async () => {
    await result.current.start()
  })
  expect(result.current.queueError).toBe('queue offline')
  await act(async () => {
    await result.current.refresh()
  })
  expect(result.current.queueError).toBe('queue offline')
  await act(async () => {
    await result.current.retry()
  })
  expect(result.current.session).toHaveLength(2)
  expect(result.current.queueError).toBe('')
})
it('never substitutes zero or uses stale counts when the summary failed', async () => {
  const result = await ready()
  counts.mockRejectedValueOnce(new Error('offline'))
  await act(async () => {
    await result.current.refresh()
  })
  expect(result.current.summary).toBeUndefined()
  expect(result.current.summaryError).toBe('offline')
  await act(async () => {
    await result.current.start()
    await result.current.retry()
  })
  expect(queue).not.toHaveBeenCalled()
  expect(result.current.summary?.due).toBe(26)
})
it('ignores old summaries and late results after cancelling a launch', async () => {
  const result = await ready()
  let finish!: (value: PracticeSummary) => void
  counts.mockReturnValueOnce(
    new Promise(resolve => {
      finish = resolve
    })
  )
  await act(async () => {
    void result.current.refresh()
    await result.current.refresh()
    finish({ ...summary, due: 99 })
  })
  expect(result.current.summary?.due).toBe(26)
  let resolveQueue!: (value: PracticeQuestion[]) => void
  queue.mockReturnValueOnce(
    new Promise(resolve => {
      resolveQueue = resolve
    })
  )
  await act(async () => {
    void result.current.start()
    result.current.cancelStart()
    resolveQueue(rows)
  })
  expect(result.current.session).toBeNull()
  expect(result.current.starting).toBe(false)
})
