import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StudentShortcuts } from '@/components/learning/practice/StudentShortcuts'
import { HomeSurface, toolFromHash } from '@/components/learning/practice/toolNavigation'
import { StudyNext } from '@/components/learning/practice/StudyNext'
import { study } from '@/lib/course-library'

vi.mock('next/navigation', () => ({ usePathname: () => '/learning/practice' }))
vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))

beforeEach(() => vi.stubEnv('NEXT_PUBLIC_CN_CHAT_HOME', '1'))
afterEach(() => {
  vi.unstubAllEnvs()
  history.replaceState(null, '', '/')
})

it('uses same-document destinations and follows back/forward for the scoped tools', async () => {
  history.replaceState(null, '', '/learning/practice?dt_workspace=one#notes')
  const close = vi.fn()
  render(<StudentShortcuts close={close} />)
  const notes = screen.getByRole('link', { name: '笔记' })
  expect(notes.getAttribute('href')).toBe('#notes')
  expect(notes.getAttribute('aria-current')).toBe('page')
  const exams = screen.getByRole('link', { name: '四六级真题' })
  expect(exams.getAttribute('href')).toBe('#exams')
  fireEvent.click(exams)
  expect(close).toHaveBeenCalledOnce()
  await waitFor(() => expect(exams.getAttribute('aria-current')).toBe('page'))
  expect(notes.hasAttribute('aria-current')).toBe(false)
  expect(location.search).toBe('?dt_workspace=one')
  expect(screen.getByRole('link', { name: '我的资料' }).getAttribute('href')).toBe('#resources')
  expect(screen.getByRole('link', { name: '学习规划' }).getAttribute('href')).toBe('#planning')
  expect(toolFromHash('#knowledge')).toBe('knowledge')
  expect(toolFromHash('#saved')).toBe('saved')
})

it('keeps the exam and schedule subviews in the same workspace', async () => {
  vi.mocked(study).mockResolvedValueOnce({
    revisions: 1,
    drafts: 2,
    deadline: { at: '2027-04-06', name: '期末' },
  })
  render(
    <HomeSurface.Provider value>
      <StudyNext workspace="course" />
    </HomeSurface.Provider>
  )
  expect((await screen.findByRole('link', { name: /待订正/ })).getAttribute('href')).toBe(
    '#exams?tab=revise'
  )
  expect(screen.getByRole('link', { name: /期末/ }).getAttribute('href')).toBe(
    '#schedule?day=2027-04-06'
  )
})

it('does not treat arbitrary fragments as tool names', () => {
  expect(toolFromHash('#exams?paper=A')).toBe('exams')
  expect(toolFromHash('#contests?item=B')).toBe('contests')
  for (const hash of ['#dialog', '#constructor', '#__proto__', '#notes-other', '']) {
    expect(toolFromHash(hash)).toBe('')
  }
})
