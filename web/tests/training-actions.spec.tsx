import { act, fireEvent, render, screen } from '@testing-library/react'
import { createRef } from 'react'
import { expect, it, vi } from 'vitest'
import { CourseTraining, type TrainingActions } from '@/components/learning/practice/CourseTraining'
import { initI18n } from '@/i18n/init'
import { study } from '@/lib/course-library'

import { active, initial, running } from './training-fixtures'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')
const load = (button = 'Plan review') => {
  render(<CourseTraining workspace="w" id="course" />)
  fireEvent.click(screen.getByText(button))
}

it('explains hint consequences before use and keeps the same answer draft after help', async () => {
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(running)
    .mockResolvedValueOnce({
      ...running,
      active: { ...active, helped: true, reason: 'assisted' },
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
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(running)
    .mockResolvedValueOnce(initial)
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
    action: 'plan',
    minutes: 180,
    deadline_ms: new Date('2030-02-03T18:04').getTime(),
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
  render(
    <CourseTraining
      workspace="w"
      id="course"
      actions={ref}
      sources={[{ id: 'ref', label: 'Chapter 2 · page 3', preview: null }]}
    />
  )
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  act(() => ref.current?.chooseReference('ref', { goal: '', minutes: 10 }))
  expect(screen.getByLabelText('Training goal')).toBeVisible()
  expect(screen.getByLabelText('Training goal')).toHaveAttribute('aria-invalid', 'true')
  expect(screen.getByText('Plan review')).toBeDisabled()
  expect(screen.getByText('Plan review')).toHaveAccessibleDescription('Choose one goal')
  fireEvent.change(screen.getByLabelText('Training goal'), { target: { value: 'stack' } })
  expect(screen.getByText('Plan review')).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
  expect(screen.getByText(/Chapter 2 · page 3.*Stack.*10/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Plan review' })).toBeEnabled()
  expect(call).not.toHaveBeenCalled()
})

const proposal = { ...initial, execution: null, saved: [] }

it('keeps a single practice attempt separate from saving and starting the timer', async () => {
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(proposal)
    .mockResolvedValueOnce({ ...proposal, active })
  load()
  const practice = await screen.findByRole('button', { name: /1. Stack/ })
  expect(screen.getByRole('button', { name: 'Save plan' })).toBeEnabled()
  fireEvent.click(practice)
  await screen.findByRole('textbox')
  expect(screen.queryByRole('timer')).toBeNull()
  expect(call.mock.calls.map(args => (args[2] as { action: string }).action)).toEqual([
    'plan',
    'start',
  ])
})

it('keeps a failed save retryable and only starts a saved plan on a separate click', async () => {
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(proposal)
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(initial)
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
  expect(call.mock.calls.map(args => (args[2] as { action: string }).action)).toEqual([
    'plan',
    'save',
    'save',
    'begin',
  ])
})

it('discards proposed adjustments without saving a new version or starting any tasks', async () => {
  const call = vi
    .mocked(study)
    .mockClear()
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(initial)
  load()
  fireEvent.click(await screen.findByRole('button', { name: 'Discard preview and keep plan' }))
  await screen.findByText(/Saved plan/)
  expect(screen.getByRole('button', { name: /Start timed/ })).toBeEnabled()
  expect(call.mock.calls.map(args => (args[2] as { action: string }).action)).toEqual([
    'plan',
    'resume',
  ])
})

it('reads a ready plan once when the panel opens without starting the timer', async () => {
  const call = vi.mocked(study).mockClear().mockResolvedValueOnce(initial)
  const view = (open: boolean) => <CourseTraining workspace="w" id="course" restorePlan={open} />
  const { rerender } = render(view(false))
  expect(call).not.toHaveBeenCalled()
  rerender(view(true))
  expect(await screen.findByRole('button', { name: /Start timed/ })).toBeEnabled()
  rerender(view(false))
  rerender(view(true))
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 5))
  })
  expect(call).toHaveBeenCalledTimes(1)
  expect(call.mock.lastCall?.[2]).toMatchObject({ action: 'resume' })
})

it('keeps a handoff draft instead of loading saved settings over it', async () => {
  const call = vi.mocked(study).mockClear()
  const actions = createRef<TrainingActions>()
  const view = (open: boolean) => (
    <CourseTraining workspace="w" id="course" actions={actions} restorePlan={open} />
  )
  const { rerender } = render(view(false))
  act(() => actions.current?.chooseBudget(30))
  rerender(view(true))
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 5))
  })
  expect(screen.getByLabelText('Minutes')).toHaveValue(30)
  expect(call).not.toHaveBeenCalled()
})
