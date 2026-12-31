import { render, screen, waitFor } from '@testing-library/react'
import { it, expect, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import { CourseQuestions } from '@/components/learning/practice/CourseQuestions'
import { courseQuestions } from '@/lib/cn-study-api'
import { study } from '@/lib/course-library'
vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams('workspace=local'),
}))
vi.mock('@/lib/cn-study-api', () => ({ courseQuestions: vi.fn() }))
vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('zh')
const start = () => render(<CourseQuestions review={<div>原版练习页</div>} />)
it.each(['401', '403', '404'])('keeps original review when study returns %s', async status => {
  vi.mocked(courseQuestions).mockRejectedValueOnce(new Error(status))
  vi.mocked(study).mockClear()
  start()
  await waitFor(() => expect(courseQuestions).toHaveBeenCalled())
  expect(screen.getByText('原版练习页')).toBeVisible()
  expect(screen.queryByRole('main', { name: '课程学习对话' })).toBeNull()
  expect(study).not.toHaveBeenCalled()
})
it.each([false, true])(
  'keeps a management action when courses are empty or archived=%s',
  async archived => {
    vi.mocked(courseQuestions).mockResolvedValueOnce([])
    const catalog = {
      libraries: {},
      courses: archived
        ? [{ id: 'archived', course: '微积分', term: '春', archived: 1, links: [], revision: 1 }]
        : [],
    }
    // The independently loaded StudyNext can request its summary in either order.
    vi.mocked(study).mockImplementation(async (_workspace, path) => {
      if (path === 'courses') return catalog
      if (path === 'student/next') return { drafts: 0, revisions: 0, deadline: null }
      throw new Error('Unexpected study request: ' + path)
    })
    start()
    expect(await screen.findByText(archived ? '这门课已归档' : '从一门课程开始')).toBeVisible()
    expect(screen.getByText('课程管理')).toBeVisible()
    expect(screen.queryByLabelText('向课程提问')).toBeNull()
  }
)
