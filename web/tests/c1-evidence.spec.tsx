import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { C1Evidence, C1Progress } from '@/components/learning/practice/C1Evidence'
import { CourseTraining } from '@/components/learning/practice/CourseTraining'
import { initI18n } from '@/i18n/init'
import { study, type Drill, type Session } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')
const row = {
  id: 'x',
  role: 'lesson',
  slot: 'duplicates.lesson',
  condition: 'duplicates',
  item_version: 1,
  grade: 'partial',
  correct: null,
  closed: 30,
  reason: 'partial',
  revision: 2,
  status: 'closed',
  answer: '1',
  item: { array: [1, 2, 2], target: 2 },
}
const session = {
  status: { duplicates: 'pending_review' },
  goals: { duplicates: 'binary' },
  minutes: { duplicates: 5 },
  budget: 10,
  saved: [],
  plan: [],
  blocked: [],
  feasible: true,
  last: row,
  history: [row],
}

it('distinguishes withdrawn evidence from a never seen condition', async () => {
  vi.mocked(study).mockResolvedValueOnce({
    ...session,
    status: { duplicates: 'unseen' },
    objectives: { binary: { days: 0, conditions: [], next_ms: null, unseen: ['empty', 'beyond'] } },
    last: { ...row, withdrawn: true },
    history: [{ ...row, withdrawn: true }],
  })
  render(<CourseTraining workspace="w" id="math" />)
  fireEvent.click(screen.getByText('Plan review'))
  expect(await screen.findByText(/Seen · no active evidence/)).toBeVisible()
  expect(screen.getByText(/Unseen conditions/)).toHaveTextContent('empty array')
})

it('does not call incomplete steps wrong and explicitly requests the explanation', async () => {
  const call = vi.mocked(study)
  call.mockResolvedValueOnce(session).mockResolvedValueOnce({
    ...session,
    explanation: { id: 'x', solution: '1,hi=mid', steps: ['[0,3) → [0,1)'] },
  })
  render(<CourseTraining workspace="w" id="math" />)
  fireEvent.click(screen.getByText('Plan review'))
  await screen.findByText(/Missing step/)
  expect(screen.queryByText(/Answer did not match/)).toBeNull()
  expect(screen.queryByText('1,hi=mid')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'View solution' }))
  expect(await screen.findByText('1,hi=mid')).toBeVisible()
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/math/training',
    expect.objectContaining({ action: 'explain', attempt_id: 'x' })
  )
})

it('uses the last valid plan for a correction while preserving an incomplete draft', async () => {
  const call = vi.mocked(study)
  const prefs = {
    goal: '',
    citation_id: '',
    minutes: 10,
    deadline_ms: null,
    focus: [],
    locked: [],
    exclude: [],
  }
  call.mockResolvedValueOnce({ ...session, prefs }).mockResolvedValueOnce({
    ...session,
    prefs,
    explanation: { id: 'x', solution: '1,hi=mid', steps: [] },
  })
  render(
    <CourseTraining
      workspace="w"
      id="math"
      sources={[{ id: 'new', label: 'PDF', preview: null }]}
    />
  )
  fireEvent.click(screen.getByText('Plan review'))
  const view = await screen.findByRole('button', { name: 'View solution' })
  fireEvent.change(screen.getByLabelText(/Course reference/), { target: { value: 'new' } })
  fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '' } })
  fireEvent.click(view)
  await screen.findByText('1,hi=mid')
  expect(call).toHaveBeenLastCalledWith(
    'w',
    'courses/math/training',
    expect.objectContaining({ citation_id: '', minutes: 10 })
  )
  expect(screen.getByLabelText(/Course reference/)).toHaveValue('new')
})

it('submits a revision bound appeal and offers cancellation', async () => {
  const call = vi.mocked(study)
  const appealed = { ...row, appealed: true, revision: 3, reason: 'appealed' }
  call
    .mockResolvedValueOnce(session)
    .mockResolvedValueOnce({ ...session, last: appealed, history: [appealed] })
  render(<CourseTraining workspace="w" id="math" />)
  fireEvent.click(screen.getByText('Plan review'))
  fireEvent.click(await screen.findByRole('button', { name: 'Request review' }))
  fireEvent.change(screen.getByLabelText('Reason for review'), { target: { value: 'ambiguous' } })
  fireEvent.click(screen.getByRole('button', { name: 'Submit appeal' }))
  await waitFor(() =>
    expect(call).toHaveBeenLastCalledWith(
      'w',
      'courses/math/training',
      expect.objectContaining({
        action: 'appeal',
        attempt_id: 'x',
        base_revision: 2,
        reason: 'ambiguous',
      })
    )
  )
  expect(await screen.findByRole('button', { name: 'Cancel appeal' })).toBeVisible()
})

const attempt: Drill = {
  id: 'synthetic', condition: 'full', role: 'transfer', status: 'closed',
  opened: 1, revision: 1, reason: 'independent', reviewed: true,
  grade: 'correct', appealed: false, withdrawn: false, eligible: true,
  pending_review: false, helped: false, timeline: [], item: { ops: 'push(7)' },
}

it('uses the selected language for the calculus goal and its conditions', () => {
  const progress = {
    objectives: {
      calculus: { conditions: ['chain'], days: 1, multi_condition: false, counterexample: false,
        next_ms: null, unseen: [] },
    },
  }
  render(<C1Progress session={progress} goal="calculus" />)
  expect(screen.getByText('Calculus')).toBeVisible()
  expect(screen.getByText('Chain rule')).toBeVisible()
})

it.each([
  ['independent', /first unassisted response counts/i, /try another unseen condition/i],
  ['assisted', /assisted practice/i, /practice first/i],
  ['too_soon', /24-hour interval/i, /next retest time/i],
  ['source_invalid', /reference unavailable/i, /link a valid reference/i],
  ['review_revoked', /approval was revoked/i, /under review/i],
  ['reviewed_later', /does not award retroactive credit/i, /practice first/i],
])('explains %s and shows only totals in the course summary', (reason, explanation, next) => {
  const pending = reason === 'review_revoked'
  const row = { ...attempt, reason, eligible: reason === 'independent', pending_review: pending }
  const session = {
    history: [row],
    evidence_counts: {
      passed: Number(row.eligible), pending: Number(pending), practice: Number(reason === 'reviewed_later'), unavailable: 0,
    },
  } as Session
  render(<C1Evidence session={session} preview={() => null} update={vi.fn()} />)
  expect(screen.getByText(explanation)).toBeVisible()
  expect(screen.getByText(next)).toBeVisible()
  expect(screen.getByText(/course attempts/i)).not.toHaveTextContent('push(7)')
  if (reason === 'reviewed_later') {
    expect(screen.getByText(/course attempts/i)).toHaveTextContent('0 passed independently · 0 awaiting review · 1 other responses')
  }
})

it('keeps an incorrect first result visible while inspecting evidence without writing', () => {
  const row = { ...attempt, reason: 'incorrect', grade: 'incorrect', answer: '9',
    item_version: 2, timeline: [{ kind: 'submit', at: 15 }] }
  const update = vi.fn()
  render(<C1Evidence session={{ history: [row] } as Session} preview={() => null} update={update} />)
  const verdict = screen.getByRole('status')
  expect(verdict).toHaveTextContent(/answer did not match/i)
  expect(verdict).toHaveTextContent(/correct the error/i)
  expect(screen.getByText('9')).not.toBeVisible()
  fireEvent.click(screen.getByText(/Details ·/))
  expect(screen.getByText('9')).toBeVisible()
  fireEvent.click(screen.getAllByText(/./, { selector: 'summary' })[1])
  expect(screen.getByRole('list')).toBeVisible()
  expect(screen.queryByRole('button', { name: /pass|mark correct/i })).toBeNull()
  expect(update).not.toHaveBeenCalled()
})

it('shows the next window or exhausted bank without suggesting an impossible retest', () => {
  const row = { ...attempt, goal: 'stack', reason: 'too_soon', eligible: false }
  const view = (unseen: string[]) => <C1Evidence
    session={{ history: [row], objectives: { stack: {
      conditions: [], days: 0, multi_condition: false, counterexample: false, next_ms: 60000, unseen,
    } } as Session['objectives'] } as Session}
    preview={() => null} update={vi.fn()} />
  const { rerender } = render(view(['pop']))
  expect(screen.getByRole('status')).toHaveTextContent(/Next window opens/)
  rerender(view([]))
  expect(screen.getByRole('status')).toHaveTextContent(/no unseen conditions remain/i)
  expect(screen.queryByText(/choose an unseen variant/i)).toBeNull()
})
