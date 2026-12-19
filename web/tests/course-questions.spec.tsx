import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { CourseQuestions } from '@/components/learning/practice/CourseQuestions'
import { initI18n } from '@/i18n/init'
import { courseQuestions } from '@/lib/cn-study-api'

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams('workspace=class1'),
}))
vi.mock('@/lib/cn-study-api', () => ({ courseQuestions: vi.fn() }))
initI18n('en')

it('preserves the draft and idempotency key after a failed save', async () => {
  const send = vi.mocked(courseQuestions)
  const row = {
    course: 'Algorithms',
    term: '',
    source: '',
    question: 'Why?',
    id: 'one',
    resolved: 0 as const,
    revision: 1,
    created_ms: 10,
  }
  send
    .mockResolvedValueOnce([])
    .mockRejectedValueOnce(new Error('503'))
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([row])
  render(<CourseQuestions />)
  fireEvent.click(await screen.findByText('Add question'))
  fireEvent.change(screen.getByLabelText('Course'), { target: { value: row.course } })
  fireEvent.change(screen.getByLabelText('What is still unclear?'), {
    target: { value: row.question },
  })
  fireEvent.click(screen.getByText('Save question'))
  await screen.findByRole('alert')
  expect(screen.getByDisplayValue(row.question)).toBeVisible()
  fireEvent.click(screen.getByText('Save question'))
  await screen.findByText('Mark resolved')
  expect(send.mock.calls[1][0]).toBe('class1')
  expect(send.mock.calls[1][1]?.request_id).toBeTruthy()
  expect(send.mock.calls[1]).toEqual(send.mock.calls[2])
  expect(screen.getByText(row.question)).toBeVisible()
})

it('keeps the original surface intact if the extension is unavailable', async () => {
  vi.mocked(courseQuestions).mockRejectedValueOnce(new Error('404'))
  const { container } = render(<CourseQuestions />)
  await waitFor(() => expect(courseQuestions).toHaveBeenCalled())
  expect(container).toBeEmptyDOMElement()
})
