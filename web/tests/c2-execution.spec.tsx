import { act, fireEvent, render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { expect, it, vi } from 'vitest'
import { CourseTraining, type TrainingActions } from '@/components/learning/practice/CourseTraining'
import { C2Execution } from '@/components/learning/practice/C2Execution'
import { initI18n } from '@/i18n/init'
import { study } from '@/lib/course-library'

import { execution, initial, paused, prefs, running } from './training-fixtures'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')
const load = (button = 'Plan review') => {
  render(<CourseTraining workspace="w" id="course" />)
  fireEvent.click(screen.getByText(button))
}

it('uses confirmed revisions, hides the paused item and restores the draft on continue', async () => {
  const call = vi.mocked(study)
  call
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(running)
    .mockResolvedValueOnce(paused)
    .mockResolvedValueOnce(running)
  load('Resume saved plan')
  fireEvent.click(await screen.findByRole('button', { name: /Start timed/ }))
  const input = await screen.findByRole('textbox')
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({ action: 'begin', plan_revision: 'a', condition: 'pop' })
  )
  fireEvent.change(input, { target: { value: 'EMPTY' } })
  fireEvent.click(screen.getByRole('button', { name: 'Pause timer' }))
  await screen.findByText('14:30')
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({ action: 'pause', plan_revision: 'b' })
  )
  fireEvent.click(screen.getByRole('button', { name: 'Continue timer' }))
  expect(await screen.findByRole('textbox')).toHaveValue('EMPTY')
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({ action: 'continue', plan_revision: 'c' })
  )
})

it('shows a preview diff and retains the existing version until explicit confirmation', async () => {
  const call = vi.mocked(study)
  call
    .mockResolvedValueOnce({
      ...initial,
      plan: ['full'],
      minutes: { pop: 3, full: 4 },
      diff: { added: ['full'], removed: ['pop'], reordered: false },
    })
    .mockRejectedValueOnce(new Error('409'))
  load()
  expect(await screen.findByText(/Added ·/)).toBeVisible()
  expect(screen.getByText(/Removed ·/)).toBeVisible()
  expect(call.mock.lastCall?.[2]).toEqual(expect.objectContaining({ action: 'plan' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm remaining tasks' }))
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Confirm remaining tasks' })).toBeNull()
  expect(screen.getByRole('button', { name: /Start timed/ })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Plan review' })).toBeVisible()
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({ action: 'save', preview_id: 'x' })
  )
})

it.each([
  ['calculus', 'chain', []],
  ['stack', 'pop', ['pop']],
] as const)(
  'switches from %s to all algorithms using only supported task preferences',
  async (goal, task, locked) => {
    const call = vi.mocked(study)
    call
      .mockClear()
      .mockResolvedValueOnce({
        ...initial,
        goals: { [task]: goal },
        status: { [task]: 'unseen' },
        prefs: { ...prefs, goal, locked: [task] },
      })
      .mockResolvedValueOnce(initial)
    load('Resume saved plan')
    await screen.findByRole('button', { name: /Start timed/ })
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
    const select = await screen.findByRole('combobox', { name: 'Training goal' })
    expect(select).toHaveValue(goal)
    fireEvent.change(select, { target: { value: '' } })
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Plan review' })))
    expect(call).toHaveBeenLastCalledWith(
      'w',
      'courses/course/training',
      expect.objectContaining({
        action: 'plan',
        goal: '',
        locked,
      })
    )
  }
)

it('clears a handoff focus if the goal changes before the first plan', async () => {
  const call = vi.mocked(study)
  call.mockClear().mockResolvedValueOnce(initial)
  const ref = createRef<TrainingActions>()
  render(<CourseTraining workspace="w" id="course" actions={ref} />)
  act(() => ref.current?.chooseReference('', { goal: 'calculus', minutes: 10, focus: 'chain' }))
  const select = screen.getByRole('combobox', { name: 'Training goal' })
  expect(select).toHaveValue('calculus')
  fireEvent.change(select, { target: { value: '' } })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Plan review' })))
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({
      action: 'plan',
      goal: '',
      minutes: 10,
      focus: [],
    })
  )
})

it('reloads an active timer without requiring a new preview or writing an attempt', async () => {
  const call = vi.mocked(study)
  call.mockResolvedValueOnce(paused)
  render(<CourseTraining workspace="w" id="course" restoreTimer />)
  expect(await screen.findByText('14:30')).toBeVisible()
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/course/training',
    expect.objectContaining({ action: 'resume' })
  )
})

it.each(['8,EMPTY', '9,EMPTY'])(
  'handles a submission of %s after refreshing the same timed attempt',
  async answer => {
    const call = vi.mocked(study)
    call
      .mockClear()
      .mockResolvedValueOnce(running)
      .mockRejectedValueOnce(new Error('connection lost'))
      .mockResolvedValueOnce(running)
      .mockResolvedValueOnce(initial)
    load('Resume saved plan')
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: '8,EMPTY' } })
    const submit = screen.getByRole('button', { name: 'Submit answer' })
    fireEvent.click(submit)
    await screen.findByRole('alert')
    const receipt = (call.mock.lastCall?.[2] as { request_id: string }).request_id
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Resume saved plan' }))
    )
    const input = screen.getByRole('textbox')
    expect(input).toHaveValue('8,EMPTY')
    fireEvent.change(input, { target: { value: answer } })
    await act(async () => fireEvent.click(submit))
    expect(call).toHaveBeenLastCalledWith(
      'w',
      'courses/course/training',
      expect.objectContaining({
        action: 'submit',
        answer,
        attempt_id: 'id',
      })
    )
    const finalReceipt = (call.mock.lastCall?.[2] as { request_id: string }).request_id
    expect(finalReceipt === receipt).toBe(answer === '8,EMPTY')
  }
)

it('decreases an idle deadline budget, disables starts that no longer fit, and reloads at expiry', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  try {
    const send = vi.fn()
    const session: Parameters<typeof C2Execution>[0]['session'] = {
      ...initial,
      active: null,
      execution: {
        ...execution,
        state: 'ready',
        condition: '',
        source_invalid: false,
        window_ms: null,
        deadline_ms: Date.now() + 240000,
        deadline_remaining_ms: 240000,
        remaining_ms: 240000,
      },
    }
    render(<C2Execution session={session} send={send} busy={false} disabled={false} />)
    const begin = screen.getByRole('button', { name: /Start timed/ })
    expect(begin).toBeEnabled()
    expect(screen.getByRole('timer')).toHaveTextContent('04:00')
    act(() => vi.advanceTimersByTime(61000))
    expect(screen.getByRole('timer')).toHaveTextContent('02:59')
    expect(begin).toBeDisabled()
    expect(send).not.toHaveBeenCalled()
    act(() => vi.advanceTimersByTime(180000))
    expect(screen.getByRole('timer')).toHaveTextContent('00:00')
    expect(send).toHaveBeenCalledExactlyOnceWith('resume')
  } finally {
    vi.useRealTimers()
  }
})

it('keeps study time frozen during a pause while the deadline budget decreases', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  try {
    const session: Parameters<typeof C2Execution>[0]['session'] = {
      ...paused,
      active: null,
      execution: {
        ...paused.execution,
        state: 'paused',
        source_invalid: false,
        window_ms: 180000,
        deadline_ms: Date.now() + 180000,
        deadline_remaining_ms: 180000,
        remaining_ms: 180000,
      },
    }
    render(<C2Execution session={session} send={vi.fn()} busy={false} disabled={false} />)
    expect(screen.getByRole('timer')).toHaveTextContent('03:00')
    act(() => vi.advanceTimersByTime(2000))
    expect(screen.getByRole('timer')).toHaveTextContent('02:58')
    expect(screen.getByText('00:30')).toBeVisible()
  } finally {
    vi.useRealTimers()
  }
})

it('hides a timed question immediately on expiry even when synchronization has not returned', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  try {
    const send = vi.fn()
    const session: Parameters<typeof C2Execution>[0]['session'] = {
      ...initial,
      active: null,
      execution: { ...running.execution, state: 'running', source_invalid: false, window_ms: 1000 },
    }
    render(
      <C2Execution session={session} send={send} busy={false} disabled={false}>
        <input aria-label="Answer draft" />
      </C2Execution>
    )
    expect(screen.getByRole('textbox')).toBeVisible()
    act(() => vi.advanceTimersByTime(2500))
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Pause timer' })).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Time is up')
    expect(send).toHaveBeenCalledExactlyOnceWith('resume')
  } finally {
    vi.useRealTimers()
  }
})

it('keeps blocked, over-budget and expired tasks disabled even with an old startable list', () => {
  const send = vi.fn()
  const session: Parameters<typeof C2Execution>[0]['session'] = {
    ...initial,
    active: null,
    saved: ['mixed', 'full', 'pop'],
    minutes: { mixed: 6, full: 20, pop: 3 },
    execution: {
      ...execution,
      state: 'ready',
      condition: '',
      source_invalid: false,
      window_ms: null,
      blocked: ['mixed'],
      startable: ['mixed', 'full', 'pop'],
    },
  }
  const { rerender } = render(
    <C2Execution session={session} send={send} busy={false} disabled={false} />
  )
  const start = screen.getAllByRole('button', { name: /Start timed/ })
  expect(start.map(button => button.hasAttribute('disabled'))).toEqual([true, true, false])
  expect(screen.getByText(/Prerequisite unmet/)).toBeVisible()
  expect(start[0]).toHaveAccessibleDescription(/Prerequisite unmet/)
  expect(start[1]).toHaveAccessibleDescription(/Longer than the available time/)
  expect(screen.getByRole('timer')).toHaveAttribute('aria-live','off')
  expect(screen.getByText(/Longer than the available time/)).toBeVisible()
  rerender(
    <C2Execution
      session={{ ...session, execution: { ...session.execution!, state: 'ended' } }}
      send={send}
      busy={false}
      disabled={false}
    />
  )
  for (const button of screen.getAllByRole('button', { name: /Start timed/ }))
    expect(button).toBeDisabled()
  expect(send).not.toHaveBeenCalled()
})

it('uses only a read to resync a visible tab and retains its answer draft', async () => {
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(running)
    .mockResolvedValueOnce(running)
  load('Resume saved plan')
  fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'EMPTY' } })
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange'))
    document.dispatchEvent(new Event('visibilitychange'))
  })
  expect(screen.getByRole('textbox')).toHaveValue('EMPTY')
  expect(call.mock.calls.map(args => (args[2] as { action: string }).action)).toEqual([
    'resume',
    'resume',
  ])
})
