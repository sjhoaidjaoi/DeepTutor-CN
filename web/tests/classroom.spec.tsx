import { afterEach, it, expect, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { Lessons } from '@/components/learning/classroom/Classroom'
import { toolFromHash } from '@/components/learning/practice/toolNavigation'
import type { CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/components/student/shared', async () => {
  const { useState } = await import('react')
  return { useSection: (_key: string, initial: unknown) => useState(initial) }
})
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
  vi.mocked(study).mockResolvedValue({ jobs: [], engine: 'ready' })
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
  fireEvent.click(screen.getByText('课堂笔记与记忆卡'))
  fireEvent.change(screen.getByLabelText('课堂收获'), { target: { value: '选择的代价' } })
  fireEvent.click(screen.getByText('保存到笔记'))
  fireEvent.click(screen.getByText('生成记忆卡'))
  expect(screen.getByText('已加入笔记').hasAttribute('disabled')).toBe(true)
  expect(screen.getByText('已加入记忆卡').hasAttribute('disabled')).toBe(true)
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

it('keeps history readable and disables generation while the engine is offline', async () => {
  vi.mocked(study).mockResolvedValue({ jobs, engine: 'offline' })
  render(<Lessons course={course} port={port} />)
  await screen.findByText(/课堂服务离线/)
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: '成本' } })
  expect(screen.getByText('生成课堂').hasAttribute('disabled')).toBe(true)
  expect(screen.queryByText('进入课堂')).toBeNull()
  expect(screen.getByText('成本', { selector: 'strong' })).toBeTruthy()
})

const first = { ...course.links[0], id: 'first', page: 1 }
const third = { ...course.links[0], id: 'third' }
async function openLesson(links: Course['links'], book = 'first', page = 3) {
  vi.mocked(study).mockResolvedValue({ jobs: [{ ...jobs[0], book, page }], engine: 'ready' })
  render(<Lessons course={{ ...course, links }} port={port} />)
  fireEvent.click(await screen.findByText('进入课堂'))
}
it.each([
  [1, 'first'],
  [3, 'third'],
] as const)('hands off the exact citation for page %i', async (page, id) => {
  await openLesson([first, { ...third, id: 'other', kb: 'other' }, third], 'first', page)
  fireEvent.click(screen.getByText('独立复测与复习'))
  expect(port.open).toHaveBeenCalledWith('training', { id, minutes: 10, goal: '' })
})
it.each([
  [first],
  [first, { ...third, unavailable: true }],
  [first, { ...third, digest: 'another' }],
  [first, third, { ...third, id: 'duplicate' }],
  [third],
])('requires explicit reselection for stale or ambiguous references %j', async (...links) => {
  await openLesson(links)
  expect(screen.getByText(/原教材页不可用/)).toBeTruthy()
  fireEvent.click(screen.getByText('独立复测与复习'))
  expect(port.open).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('重新选择训练来源'), { target: { value: links[0].id } })
  fireEvent.click(screen.getByText('独立复测与复习'))
  expect(port.open).toHaveBeenCalledWith('training', { id: links[0].id, minutes: 10, goal: '' })
})
it('keeps topic-only review free of implicit references', async () => {
  await openLesson([first, third], '', 0)
  fireEvent.click(screen.getByText('独立复测与复习'))
  expect(port.open).toHaveBeenCalledWith('training', undefined)
})

it('keeps drafts independent and creates practice without submitting a topic', async () => {
  vi.mocked(study).mockResolvedValue({ jobs: [], engine: 'ready' })
  render(<Lessons course={course} port={port} />)
  await screen.findByText(/还没有课堂/)
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: '未提交的草稿' } })
  fireEvent.click(screen.getByText('教材随堂练习'))
  expect(screen.queryByLabelText('课堂主题')).toBeNull()
  fireEvent.change(screen.getByLabelText('参考教材'), { target: { value: 'ref' } })
  expect(screen.getByText('生成随堂练习').hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('参考页'), { target: { value: '3' } })
  fireEvent.click(screen.getByText('按主题生成课堂'))
  expect((screen.getByLabelText('课堂主题') as HTMLTextAreaElement).value).toBe('未提交的草稿')
  expect((screen.getByLabelText('参考教材') as HTMLSelectElement).value).toBe('')
  fireEvent.click(screen.getByText('教材随堂练习'))
  fireEvent.click(screen.getByText('生成随堂练习'))
  await screen.findByText(/随堂练习已创建/)
  expect(study).toHaveBeenLastCalledWith('', 'courses/course/classroom', {
    action: 'practice',
    request: expect.any(String),
    book: 'ref',
    page: 3,
  })
})
it('allows textbook exercises without Ollama and rejects a changed edition', async () => {
  vi.mocked(study).mockResolvedValue({ jobs: [], engine: 'practice' })
  const view = render(<Lessons course={course} port={port} />)
  await screen.findByText(/本机模型未就绪/)
  fireEvent.click(screen.getByText('教材随堂练习'))
  fireEvent.change(screen.getByLabelText('参考教材'), { target: { value: 'ref' } })
  fireEvent.change(screen.getByLabelText('参考页'), { target: { value: '3' } })
  expect(screen.getByText('生成随堂练习').hasAttribute('disabled')).toBe(false)
  view.rerender(
    <Lessons course={{ ...course, links: [{ ...course.links[0], digest: 'v2' }] }} port={port} />
  )
  expect(screen.getByText(/原教材已变更/)).toBeTruthy()
  fireEvent.click(screen.getByText('生成随堂练习'))
  expect(study).toHaveBeenCalledTimes(1)
})
it('explains insufficient material and keeps the selection for another try', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs: [], engine: 'practice' })
    .mockRejectedValueOnce(new Error('422'))
  render(<Lessons course={course} port={port} />)
  await screen.findByText(/本机模型未就绪/)
  fireEvent.click(screen.getByText('教材随堂练习'))
  fireEvent.change(screen.getByLabelText('参考教材'), { target: { value: 'ref' } })
  fireEvent.change(screen.getByLabelText('参考页'), { target: { value: '3' } })
  fireEvent.click(screen.getByText('生成随堂练习'))
  await screen.findByText(/换一页重试/)
  expect((screen.getByLabelText('参考页') as HTMLSelectElement).value).toBe('3')
})

it('reports sync errors and empty retries without blocking direct review', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs, engine: 'ready' })
    .mockRejectedValueOnce(new Error('502'))
    .mockResolvedValueOnce({ jobs, added: 0 })
  render(<Lessons course={course} port={port} />)
  fireEvent.click(await screen.findByText('进入课堂'))
  fireEvent.click(screen.getByText('同步错题到课程疑问'))
  await screen.findByText(/错题同步未完成/)
  expect(screen.getByText('独立复测与复习').hasAttribute('disabled')).toBe(false)
  fireEvent.click(screen.getByText('同步错题到课程疑问'))
  await screen.findByText(/没有新的已批改错题/)
  expect(screen.queryByText(/错题同步未完成/)).toBeNull()
  expect(port.open).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('← 我的课堂'))
  expect(screen.queryByTitle('OpenMAIC 互动课堂')).toBeNull()
})
it('labels the most recently created playable lesson, skipping incomplete jobs', async () => {
  vi.mocked(study).mockResolvedValue({
    engine: 'ready',
    jobs: [
      {
        ...jobs[0],
        created: 200,
        stage: null,
        request: 'failed',
        status: 'failed',
        topic: '未完成',
      },
      jobs[0],
      { ...jobs[0], request: 'older', topic: '旧课堂', created: 10 },
    ],
  })
  render(<Lessons course={course} port={port} />)
  const badge = await screen.findByText('最近创建的可进入课堂')
  expect(badge.closest('article')?.textContent).toContain('成本')
  expect(screen.queryByText(/上次观看/)).toBeNull()
})
