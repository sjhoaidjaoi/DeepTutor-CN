import { render, fireEvent, screen, waitFor } from '@testing-library/react'
import { it, expect, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import { CourseQuestions } from '@/components/learning/practice/CourseQuestions'
import { courseQuestions } from '@/lib/cn-study-api'
import { study } from '@/lib/course-library'

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams('workspace=w') }))
vi.mock('@/lib/cn-study-api', () => ({ courseQuestions: vi.fn() }))
vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('en')

it('synchronizes term, question filter, draft defaults and a material shortcut', async () => {
  const rows = ['Spring', 'Fall'].map((term, i) => ({
    course: 'Math',
    term,
    id: String(i),
    source: '',
    question: term + ' question',
    resolved: 0 as const,
    revision: 1,
    created_ms: 1,
  }))
  vi.mocked(courseQuestions).mockResolvedValue(rows)
  vi.mocked(study).mockImplementation(async (_, path) => {
    if (path === 'courses')
      return {
        libraries: { k: 'Library' },
        courses: rows.map((r, i) => ({
          ...r,
          links: i ? [{ id: 'ref', kb: 'k', filename: 'sheet.pdf', page: 2, doubt_id: r.id }] : [],
        })),
      }
    if (path.endsWith('/progress'))
      return {
        open_questions: 1,
        references: 1,
        invalid: 0,
        answered: 4,
        verified: 0,
        pending: 1,
        needs_retest: 2,
        queue: null,
      }
    throw Error(path)
  })
  render(<CourseQuestions />)
  fireEvent.click(await screen.findByText('Course materials and review'))
  const choose = await screen.findByLabelText('Select course')
  fireEvent.change(choose, { target: { value: '1' } })
  await waitFor(() => expect(screen.queryByText('Spring question')).toBeNull())
  expect(await screen.findByText(/Answered · 4/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: /Use for training/ }))
  expect(screen.getByLabelText(/Course reference/)).toHaveValue('ref')
  fireEvent.click(screen.getByText('Add question'))
  expect(screen.getByLabelText('Term (optional)')).toHaveValue('Fall')
  fireEvent.change(screen.getByLabelText('All courses'), {
    target: { value: JSON.stringify(['Math', 'Spring']) },
  })
  await waitFor(() => expect(choose).toHaveValue('0'))
  expect(screen.getByLabelText(/Course reference/)).toHaveValue('')
  expect(screen.getByLabelText('Term (optional)')).toHaveValue('Fall')
})

it('recovers a timed attempt when the catalog is older than the selected course', async () => {
  const catalog = ['one', 'two'].map(id => ({
    id,
    course: id,
    term: '',
    links: [],
    revision: 1,
    archived: 0,
  }))
  vi.mocked(courseQuestions).mockResolvedValue([])
  vi.mocked(study).mockImplementation(async (_, path, body) => {
    if (path === 'courses') return { courses: catalog, libraries: {} }
    if (path.endsWith('/progress'))
      return {
        open_questions: 0,
        references: 0,
        answered: 0,
        verified: 0,
        queue: path.includes('one') ? { state: 'paused', remaining: 1 } : null,
      }
    if (path === 'courses/one/training' && (body as { action: string }).action === 'resume')
      return {
        prefs: { minutes: 3, focus: [], locked: [], exclude: [], deadline_ms: null },
        saved: ['pop'],
        plan: [],
        history: [],
        active: { condition: 'pop', id: 'p' },
        execution: {
          state: 'paused',
          revision: 'r',
          condition: 'pop',
          blocked: [],
          startable: [],
          spent_ms: 30000,
          remaining_ms: 150000,
          window_ms: 900000,
          total: 3,
          completed: [],
          skipped: [],
        },
      }
    throw Error(path)
  })
  render(<CourseQuestions />)
  fireEvent.click(await screen.findByText('Course materials and review'))
  expect(await screen.findByText('Continue timer')).toBeVisible()
  const archive = screen.getByRole('button', { name: 'Archive' })
  expect(archive).toBeDisabled()
  expect(archive).toHaveAccessibleDescription(/timed/i)
  expect(archive).not.toHaveAttribute('title')
  const choose = screen.getByLabelText('Select course')
  fireEvent.change(choose, { target: { value: 'two' } })
  expect(screen.queryByText('Continue timer')).toBeNull()
  expect(screen.getByRole('button', { name: 'Archive' })).toBeEnabled()
  fireEvent.change(choose, { target: { value: 'one' } })
  expect(await screen.findByText('Continue timer')).toBeVisible()
})
