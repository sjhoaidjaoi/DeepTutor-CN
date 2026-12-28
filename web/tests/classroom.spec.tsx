import { afterEach, it, expect, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Lessons } from '@/components/learning/classroom/Classroom'
import { toolFromHash } from '@/components/learning/practice/toolNavigation'
import type { CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/learning/practice/TextbookMenu', () => ({
  courseBooks: () => [{ id: 'ref', name: '教材' }],
}))
const course: Course = {
  course: '微观经济学',
  term: '秋',
  id: 'course',
  archived: 0,
  revision: 1,
  links: [{ id: 'ref', page: 3, filename: '成本.pdf', kb: 'k', digest: 'd', doubt_id: '' }],
}
const port = { workspace: '', open: vi.fn() } as unknown as CourseActions
const jobs = [
  {
    topic: '成本',
    request: 'r',
    book: 'ref',
    page: 3,
    status: 'succeeded',
    created: 100,
    stage: 'lesson',
  },
]
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
})
it('routes into the native classroom and submits only the selected reference', async () => {
  expect(toolFromHash('#classroom')).toBe('classroom')
  vi.mocked(study).mockResolvedValue({ jobs: [] })
  render(<Lessons course={course} port={port} />)
  await screen.findByText(/还没有课堂/)
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: ' 成本 ' } })
  fireEvent.change(screen.getByLabelText('参考教材'), { target: { value: 'ref' } })
  fireEvent.click(screen.getByText('生成课堂'))
  await screen.findByText(/已提交/)
  expect(study).toHaveBeenLastCalledWith('', 'courses/course/classroom', {
    action: 'start',
    request: expect.any(String),
    book: 'ref',
    page: 3,
    topic: '成本',
  })
})
it('loads only a selected classroom and passes its source to review', async () => {
  vi.mocked(study).mockResolvedValue({ jobs, added: 1 })
  render(<Lessons course={course} port={port} />)
  const enter = await screen.findByText('进入课堂')
  expect(screen.queryByTitle('OpenMAIC 互动课堂')).toBeNull()
  fireEvent.click(enter)
  expect(screen.getByTitle('OpenMAIC 互动课堂').getAttribute('src')).toBe(
    'http://127.0.0.1:19069/classroom/lesson'
  )
  fireEvent.click(screen.getByText('同步错题到课程疑问'))
  await screen.findByText(/不计入独立复测/)
  expect(study).toHaveBeenLastCalledWith('', 'courses/course/classroom', {
    action: 'mistakes',
    request: 'r',
  })
  fireEvent.click(screen.getByText('独立复测与复习'))
  expect(port.open).toHaveBeenCalledWith('training', { id: 'ref', minutes: 10, goal: '' })
})
it('stops polling after an outage and lets the student refresh', async () => {
  vi.mocked(study).mockRejectedValueOnce(new Error('502')).mockResolvedValueOnce({ jobs })
  render(<Lessons course={course} port={port} />)
  await screen.findByText(/没有返回有效结果/)
  fireEvent.click(screen.getByText('刷新记录'))
  await waitFor(() => expect(screen.getByText('进入课堂')).toBeTruthy())
})
