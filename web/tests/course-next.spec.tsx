import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { study, type CourseProgress } from '@/lib/course-library'
import { StudyNext } from '@/components/learning/practice/StudyNext'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))

const progress: CourseProgress = {
  open_questions: 0, references: 1, invalid: 0, answered: 1, verified: 0, pending: 1,
  needs_review: 1, needs_retest: 1,
  queue: { state: 'paused', remaining: 2, completed: 1, skipped: 0 },
}

it('links the current course and scoped student tasks without inventing a cutoff time', async () => {
  vi.mocked(study).mockResolvedValueOnce({
    revisions: 1, drafts: 2, deadline: { name: '报名校赛', at: '2027-04-06' },
  })
  const open = vi.fn()
  render(<StudyNext workspace="class 5" progress={progress} training={open} />)
  fireEvent.click(screen.getByRole('button', { name: /剩余 2 项/ }))
  expect(open).toHaveBeenCalledOnce()
  const link = await screen.findByRole('link', { name: /待订正/ })
  expect(link.getAttribute('href')).toBe('/learning/student?dt_workspace=class+5#exams?tab=revise')
  expect(screen.getByRole('link', { name: /2 套/ }).getAttribute('href')).toContain('#exams')
  const deadline = screen.getByRole('link', { name: /报名校赛/ })
  expect(deadline.textContent).toContain('2027-04-06（仅日期）')
  expect(deadline.getAttribute('href')).toContain('#schedule?day=2027-04-06')
  expect(study).toHaveBeenCalledWith('class 5', 'student/next')
})

it('ignores previous workspace responses and refreshes after another tab saves work', async () => {
  let finish!: (data: unknown) => void
  vi.mocked(study).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce({ revisions: 2, drafts: 0, deadline: null })
    .mockResolvedValueOnce({ revisions: 0, drafts: 0, deadline: null })
  const view = render(<StudyNext workspace="a" />)
  view.rerender(<StudyNext workspace="b" />)
  await screen.findByText(/2 篇待订正/)
  await act(async () => finish({ revisions: 8, drafts: 3, deadline: null }))
  expect(screen.queryByText(/8 篇/)).toBeNull()
  await act(async () => { window.dispatchEvent(new Event('focus')) })
  expect(screen.queryByRole('link')).toBeNull()
})

it('still opens training if the optional student summary fails', async () => {
  vi.mocked(study).mockRejectedValueOnce(new Error('offline'))
  await act(async () => {
    render(<StudyNext workspace="" progress={{ ...progress, queue: null }} training={() => {}} />)
  })
  expect(screen.getByRole('button', { name: /复测/ })).toBeTruthy()
  expect(screen.queryByRole('link')).toBeNull()
})
