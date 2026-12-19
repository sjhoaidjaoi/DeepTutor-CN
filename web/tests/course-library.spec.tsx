import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { SourceLink } from '@/components/learning/practice/CourseLibrary'
import { CourseTraining } from '@/components/learning/practice/CourseTraining'
import { initI18n } from '@/i18n/init'
import { study } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')

it('requires a goal for a reference and blocks revoked references', async () => {
  const call = vi.mocked(study)
  call.mockRejectedValueOnce(new Error('410'))
  const { rerender } = render(
    <CourseTraining
      workspace="w"
      id="math"
      sources={[{ id: 'ref', label: 'Lecture page 1', preview: null }]}
    />
  )
  const plan = screen.getByText('Plan review')
  fireEvent.change(screen.getByLabelText(/Course reference/), { target: { value: 'ref' } })
  expect(plan).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Training goal'), { target: { value: 'stack' } })
  fireEvent.click(plan)
  await screen.findByText(/Reference changed/)
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/math/training',
    expect.objectContaining({ goal: 'stack', citation_id: 'ref' })
  )
  rerender(<CourseTraining workspace="w" id="math" />)
  expect(screen.queryByText('Lecture page 1')).toBeNull()
  expect(plan).toBeDisabled()
  fireEvent.change(screen.getByLabelText(/Course reference/), { target: { value: '' } })
  expect(plan).toBeEnabled()
})

it('restores the saved goal and hides unrelated drills while explaining omissions', async () => {
  vi.mocked(study).mockResolvedValueOnce({
    prefs: {
      goal: 'stack',
      citation_id: 'ref',
      minutes: 3,
      deadline_ms: null,
      locked: [],
      focus: [],
      exclude: [],
    },
    status: { pop: 'unseen', empty: 'unseen' },
    goals: { pop: 'stack', empty: 'binary' },
    plan: ['pop'],
    saved: ['pop'],
    blocked: [],
    minutes: { pop: 3, empty: 3 },
    budget: 3,
    omissions: { empty: 'outside' },
    feasible: true,
  })
  render(
    <CourseTraining
      workspace="w"
      id="math"
      sources={[{ id: 'ref', label: 'Lecture page 1', preview: null }]}
    />
  )
  fireEvent.click(screen.getByText('Resume saved plan'))
  await screen.findByRole('button', { name: /1. Stack/ })
  expect(screen.getByLabelText('Training goal')).toHaveValue('stack')
  expect(screen.getByLabelText(/Course reference/)).toHaveValue('ref')
  expect(screen.queryByLabelText('Search · empty array')).toBeNull()
  fireEvent.click(screen.getByText(/Why some tasks/))
  expect(screen.getByText(/Outside this goal/)).toBeVisible()
})

it('revalidates the pinned version every time a question source is opened', async () => {
  const link = {
    id: 'l',
    doubt_id: 'q',
    kb: 'lecture',
    filename: 'notes.txt',
    page: 2,
    digest: 'abc',
  }
  const call = vi.mocked(study)
  call.mockResolvedValueOnce({ text: 'verified text' }).mockRejectedValueOnce(new Error('422'))
  const { rerender } = render(<SourceLink link={link} workspace="ws" />)
  fireEvent.click(screen.getByRole('button', { name: /View source/ }))
  await screen.findByText('verified text')
  expect(call).toHaveBeenCalledWith('ws', 'page', {
    kb: 'lecture',
    filename: 'notes.txt',
    page: 2,
    digest: 'abc',
  })
  fireEvent.click(screen.getByRole('button', { name: /Close preview/ }))
  fireEvent.click(screen.getByRole('button', { name: /View source/ }))
  await screen.findByRole('alert')
  expect(screen.queryByText('verified text')).toBeNull()
  rerender(<SourceLink link={{ ...link, unavailable: true }} workspace="ws" />)
  expect(screen.queryByText(/notes.txt/)).toBeNull()
})

it('requires replanning after a preference change and respects server locks', async () => {
  const call = vi.mocked(study)
  const preview = {
    status: { pop: 'unseen', mixed: 'unseen' },
    minutes: { pop: 3, mixed: 6 },
    plan: ['pop', 'mixed'],
    preview_id: 'p1',
    budget: 9,
    blocked: ['mixed'],
    saved: [],
    feasible: true,
  }
  call
    .mockResolvedValueOnce(preview)
    .mockResolvedValueOnce({ ...preview, plan: [], feasible: false })
  render(<CourseTraining workspace="ws" id="c" />)
  fireEvent.click(screen.getByText('Plan review'))
  expect(await screen.findByRole('button', { name: /2. Stack/ })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Stack · mixed operations'), {
    target: { value: 'locked' },
  })
  expect(screen.queryByText('Save plan')).toBeNull()
  fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '5' } })
  fireEvent.click(screen.getByText('Plan review'))
  await screen.findByText(/Allow more time/)
  expect(call).toHaveBeenLastCalledWith(
    'ws',
    'courses/c/training',
    expect.objectContaining({ locked: ['mixed'], minutes: 5 })
  )
  expect(screen.queryByText('Save plan')).toBeNull()
})
