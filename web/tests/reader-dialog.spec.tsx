import { expect, it, vi, afterEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import SmartTest from '@/components/learning/closebook/SmartTest'
import { study, streamLesson, type Course } from '@/lib/course-library'
import type { CourseActions } from '@/components/learning/practice/materialActions'
vi.mock('@/lib/course-library', () => ({
  study: vi.fn(),
  streamLesson: vi.fn(),
  uploadLesson: vi.fn(),
}))
vi.mock('@/components/learning/practice/StudyChat', () => ({ displayName: (s: string) => s }))
const course: Course = {
  course: '大学',
  term: '春',
  id: 'cid',
  dialog_model: 'mock',
  archived: 0,
  revision: 1,
  links: ['a', 'b'].map(id => ({
    id,
    kb: 'k',
    filename: id + '.md',
    page: 1,
    digest: id,
    doubt_id: '',
  })),
}
const port: CourseActions = {
  workspace: 'x',
  current: course,
  courses: [course],
  pick: vi.fn(),
  reload: vi.fn(),
  open: vi.fn(),
  locked: false,
  busy: false,
}
afterEach(() => {
  history.replaceState(null, '', '#closebook')
  vi.restoreAllMocks()
})
it('mounts only the current reader and only asks about its book after confirmation', async () => {
  HTMLDialogElement.prototype.showModal = vi.fn()
  HTMLDialogElement.prototype.close = vi.fn()
  HTMLElement.prototype.scrollTo = vi.fn()
  vi.mocked(study).mockResolvedValue({
    page: 1,
    outline: [{ page: 1, title: '第一章' }],
    points: [],
    wrong: [],
    exercises: [],
    words: [],
    image: null,
    text: '讲义',
    unit: '段',
  })
  const consent = vi.spyOn(window, 'confirm').mockReturnValue(false)
  vi.mocked(streamLesson).mockResolvedValue({ answer: '仅测试模拟回答' })
  history.replaceState(null, '', '#closebook?book=a&reader=1')
  render(<SmartTest port={port} active />)
  await screen.findByText('第一章', { selector: 'h2' })
  fireEvent.change(screen.getByLabelText('切换研读课件'), { target: { value: 'b' } })
  await screen.findByText(/大学.*b\.md/, { selector: '.hj-title' })
  await screen.findByText('第一章', { selector: 'h2' })
  expect(document.querySelectorAll('.hj-reader')).toHaveLength(1)
  fireEvent.click(screen.getByText('AI 精讲'))
  expect(streamLesson).not.toHaveBeenCalled()
  consent.mockReturnValue(true)
  fireEvent.click(screen.getByText('AI 精讲'))
  await screen.findByText('仅测试模拟回答')
  expect(vi.mocked(streamLesson).mock.calls[0][2]).toMatchObject({
    revision: 0,
    textbook_ids: ['b'],
    materials: true,
  })
})
