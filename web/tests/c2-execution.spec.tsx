import { act, fireEvent, render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { expect, it, vi } from 'vitest'
import { CourseTraining, type TrainingActions } from '@/components/learning/practice/CourseTraining'
import { C2Execution } from '@/components/learning/practice/C2Execution'
import { initI18n } from '@/i18n/init'
import { study } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')
const prefs = {
  minutes: 15,
  goal: 'stack',
  citation_id: '',
  deadline_ms: null,
  focus: [],
  locked: [],
  exclude: [],
}
const execution = {
  revision: 'a',
  state: 'ready',
  completed: [],
  skipped: [],
  blocked: [],
  startable: ['pop'],
  remaining_ms: 900000,
  spent_ms: 0,
  deadline_ms: null,
  total: 15,
}
const initial = {
  prefs,
  saved: ['pop'],
  plan: ['pop'],
  preview_id: 'x',
  budget: 15,
  status: { pop: 'unseen' },
  minutes: { pop: 3 },
  goals: { pop: 'stack' },
  blocked: [],
  feasible: true,
  history: [],
  execution,
}
const active = {
  id: 'id',
  role: 'lesson',
  reason: 'no_anchor',
  condition: 'pop',
  item: { ops: 'pop()' },
}
const running = {
  ...initial,
  active,
  execution: { ...execution, state: 'running', condition: 'pop', revision: 'b', window_ms: 900000 },
}
const paused = {
  ...initial,
  active: { id: 'id', condition: 'pop' },
  execution: {
    ...running.execution,
    state: 'paused',
    revision: 'c',
    remaining_ms: 870000,
    spent_ms: 30000,
  },
}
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
] as const)('switches from %s to all algorithms using only supported task preferences', async (goal, task, locked) => {
  const call = vi.mocked(study)
  call.mockClear().mockResolvedValueOnce({
    ...initial,
    goals: { [task]: goal }, status: { [task]: 'unseen' },
    prefs: { ...prefs, goal, locked: [task] },
  }).mockResolvedValueOnce(initial)
  load('Resume saved plan')
  await screen.findByRole('button', { name: /Start timed/ })
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  const select = await screen.findByRole('combobox', { name: 'Training goal' })
  expect(select).toHaveValue(goal)
  fireEvent.change(select, { target: { value: '' } })
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Plan review' })))
  expect(call).toHaveBeenLastCalledWith('w', 'courses/course/training', expect.objectContaining({
    action: 'plan', goal: '', locked,
  }))
})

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
  expect(call).toHaveBeenLastCalledWith('w', 'courses/course/training', expect.objectContaining({
    action: 'plan', goal: '', minutes: 10, focus: [],
  }))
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

it.each(['8,EMPTY', '9,EMPTY'])('handles a submission of %s after refreshing the same timed attempt', async answer => {
  const call = vi.mocked(study)
  call.mockClear()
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
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Resume saved plan' })))
  const input = screen.getByRole('textbox')
  expect(input).toHaveValue('8,EMPTY')
  fireEvent.change(input, { target: { value: answer } })
  await act(async () => fireEvent.click(submit))
  expect(call).toHaveBeenLastCalledWith('w', 'courses/course/training', expect.objectContaining({
    action: 'submit', answer, attempt_id: 'id',
  }))
  const finalReceipt = (call.mock.lastCall?.[2] as { request_id: string }).request_id
  expect(finalReceipt === receipt).toBe(answer === '8,EMPTY')
})

it('decreases an idle deadline budget, disables starts that no longer fit, and reloads at expiry', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  try {
    const send = vi.fn()
    const session: Parameters<typeof C2Execution>[0]['session'] = {
      ...initial,
      active: null,
      execution: {
        ...execution,
        state: 'ready', condition: '', source_invalid: false, window_ms: null,
        deadline_ms: Date.now() + 240000, deadline_remaining_ms: 240000, remaining_ms: 240000,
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
        state: 'paused', source_invalid: false, window_ms: 180000,
        deadline_ms: Date.now() + 180000, deadline_remaining_ms: 180000, remaining_ms: 180000,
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

it('explains hint consequences before use and keeps the same answer draft after help', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(running).mockResolvedValueOnce({
    ...running, active: { ...active, helped: true, reason: 'assisted' },
  })
  load('Resume saved plan')
  const hint = await screen.findByRole('button', { name: /hint/i })
  expect(hint).toHaveAccessibleDescription(/practice only.*independent pass/i)
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'EMPTY' } })
  expect(call).toHaveBeenCalledTimes(1)
  await act(async () => fireEvent.click(hint))
  expect(call.mock.lastCall?.[2]).toMatchObject({ action: 'hint', attempt_id: 'id' })
  expect(hint).toBeDisabled()
  expect(screen.getByRole('textbox')).toHaveValue('EMPTY')
})

it('rejects blank answers and ignores Enter while choosing text with an input method', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(running).mockResolvedValueOnce(initial)
  load('Resume saved plan')
  const input = await screen.findByRole('textbox')
  const submit = screen.getByRole('button', { name: 'Submit answer' })
  fireEvent.change(input, { target: { value: '   ' } })
  expect(submit).toBeDisabled()
  fireEvent.compositionStart(input)
  fireEvent.change(input, { target: { value: 'EMPTY' } })
  expect(fireEvent.keyDown(input, { key: 'Enter' })).toBe(false)
  fireEvent.submit(input.closest('form')!)
  fireEvent.compositionEnd(input)
  expect(fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 })).toBe(false)
  expect(fireEvent.keyDown(input, { key: 'Enter', isComposing: true })).toBe(false)
  expect(call).toHaveBeenCalledTimes(1)
  expect(fireEvent.keyDown(input, { key: 'Enter' })).toBe(true)
  await act(async () => fireEvent.click(submit))
  expect(call.mock.lastCall?.[2]).toMatchObject({ action: 'submit', answer: 'EMPTY' })
})

it('keeps custom minute limits alongside preset choices and does not write on expansion', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(initial)
  render(<CourseTraining workspace="w" id="course" />)
  const minutes = screen.getByLabelText('Minutes')
  const plan = screen.getByText('Plan review')
  expect(minutes).toHaveValue(15)
  for (const value of [10, 20, 30, 45]) {
    const button = screen.getByRole('button', { name: new RegExp('^' + value + ' ') })
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-pressed', 'true')
    expect(minutes).toHaveValue(value)
  }
  for (const value of [0, 1.5, 181, 1, 180]) {
    fireEvent.change(minutes, { target: { value } })
    expect(plan).toHaveProperty('disabled', ![1, 180].includes(value))
  }
  fireEvent.change(screen.getByLabelText(/deadline/i), { target: { value: '2030-02-03T18:04' } })
  expect(call).not.toHaveBeenCalled()
  await act(async () => fireEvent.click(plan))
  expect(call.mock.lastCall?.[2]).toMatchObject({
    action: 'plan', minutes: 180, deadline_ms: new Date('2030-02-03T18:04').getTime(),
  })
  expect(screen.getByText(/No reference.*180.*2030-02-03 18:04/)).toBeVisible()
  const settings = screen.getByRole('button', { name: 'Settings' })
  expect(minutes).not.toBeVisible()
  fireEvent.click(settings)
  expect(minutes).toBeVisible()
  fireEvent.click(settings)
  expect(call).toHaveBeenCalledTimes(1)
})

it('opens the missing goal on a classroom handoff without starting an attempt', () => {
  const ref = createRef<TrainingActions>()
  const call = vi.mocked(study).mockClear()
  render(<CourseTraining workspace="w" id="course" actions={ref}
    sources={[{id:'ref', label:'Chapter 2 · page 3', preview:null}]} />)
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  act(() => ref.current?.chooseReference('ref', { goal: '', minutes: 10 }))
  expect(screen.getByLabelText('Training goal')).toBeVisible()
  expect(screen.getByLabelText('Training goal')).toHaveAttribute('aria-invalid', 'true')
  expect(screen.getByText('Plan review')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Training goal'), { target: { value: 'stack' } })
  expect(screen.getByText('Plan review')).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(screen.getByText(/Chapter 2 · page 3.*Stack.*10/)).toBeVisible()
  expect(call).not.toHaveBeenCalled()
})

const proposal = { ...initial, execution: null, saved: [] }

it('keeps a single practice attempt separate from saving and starting the timer', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(proposal)
    .mockResolvedValueOnce({ ...proposal, active })
  load()
  const practice = await screen.findByRole('button', { name: /1. Stack/ })
  expect(screen.getByRole('button', { name: 'Save plan' })).toBeEnabled()
  fireEvent.click(practice)
  await screen.findByRole('textbox')
  expect(screen.queryByRole('timer')).toBeNull()
  expect(call.mock.calls.map(args => (args[2] as {action: string}).action)).toEqual(['plan','start'])
})

it('keeps a failed save retryable and only starts a saved plan on a separate click', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(proposal)
    .mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(running)
  load()
  const save = await screen.findByRole('button', { name: 'Save plan' })
  await act(async () => fireEvent.click(save))
  expect(screen.getByRole('alert')).toBeVisible()
  expect(screen.queryByRole('button', { name: /Start timed/ })).toBeNull()
  await act(async () => fireEvent.click(save))
  expect(call.mock.calls[1][2]).toEqual(call.mock.calls[2][2])
  expect(screen.queryByRole('textbox')).toBeNull()
  expect(call).toHaveBeenCalledTimes(3)
  fireEvent.click(screen.getByRole('button', { name: /Start timed/ }))
  await screen.findByRole('textbox')
  expect(call.mock.calls.map(args => (args[2] as {action: string}).action)).toEqual(['plan','save','save','begin'])
})

it('discards proposed adjustments without saving a new version or starting any tasks', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(initial).mockResolvedValueOnce(initial)
  load()
  fireEvent.click(await screen.findByRole('button', { name: 'Discard preview and keep plan' }))
  await screen.findByText(/Saved plan/)
  expect(screen.getByRole('button', { name: /Start timed/ })).toBeEnabled()
  expect(call.mock.calls.map(args => (args[2] as {action: string}).action)).toEqual(['plan','resume'])
})

it('hides a timed question immediately on expiry even when synchronization has not returned', () => {
  vi.useFakeTimers({ toFake: ['performance', 'setInterval', 'clearInterval'] })
  try {
    const send = vi.fn()
    const session: Parameters<typeof C2Execution>[0]['session'] = {
      ...initial, active: null,
      execution: { ...running.execution, state:'running', source_invalid:false, window_ms:1000 },
    }
    render(<C2Execution session={session} send={send} busy={false} disabled={false}>
      <input aria-label="Answer draft" />
    </C2Execution>)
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
    ...initial, active: null, saved: ['mixed', 'full', 'pop'], minutes:{mixed:6,full:20,pop:3},
    execution: { ...execution, state:'ready', condition:'', source_invalid:false, window_ms:null,
      blocked:['mixed'], startable:['mixed','full','pop'] },
  }
  const {rerender} = render(<C2Execution session={session} send={send} busy={false} disabled={false} />)
  const start = screen.getAllByRole('button', {name:/Start timed/})
  expect(start.map(button => button.hasAttribute('disabled'))).toEqual([true,true,false])
  expect(screen.getByText(/Prerequisite unmet/)).toBeVisible()
  expect(screen.getByText(/Longer than the available time/)).toBeVisible()
  rerender(<C2Execution session={{...session,execution:{...session.execution!,state:'ended'}}}
    send={send} busy={false} disabled={false}/>)
  for (const button of screen.getAllByRole('button', {name:/Start timed/})) expect(button).toBeDisabled()
  expect(send).not.toHaveBeenCalled()
})

it('uses only a read to resync a visible tab and retains its answer draft', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(running).mockResolvedValueOnce(running)
  load('Resume saved plan')
  fireEvent.change(await screen.findByRole('textbox'), {target:{value:'EMPTY'}})
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange'))
    document.dispatchEvent(new Event('visibilitychange'))
  })
  expect(screen.getByRole('textbox')).toHaveValue('EMPTY')
  expect(call.mock.calls.map(args => (args[2] as {action:string}).action)).toEqual(['resume','resume'])
})
