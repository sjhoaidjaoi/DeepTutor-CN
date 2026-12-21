import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import {
  CurrentCourse,
  CurrentDialog,
  type CourseActions,
} from '@/components/learning/practice/materialActions'
import { CourseShelf, AddSaved } from '@/components/student/CourseShelf'
import { study, uploadLesson, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn(), uploadLesson: vi.fn() }))
vi.mock('@/components/learning/practice/StudyChat', () => ({ displayName: (name: string) => name }))

const page = {
  kb: '讲义',
  filename: '离散数学.md',
  digest: 'a',
  page: 1,
  id: 'begin',
  doubt_id: '',
}
const course: Course = {
  id: 'a',
  course: '离散数学',
  term: '秋',
  revision: 2,
  archived: 0,
  links: [
    { ...page, id: 'end', page: 2 },
    page,
    { ...page, unavailable: true, filename: '过期.pdf', id: 'old' },
  ],
}
const prepare = vi.fn()
const port: CourseActions = {
  workspace: 'math',
  courses: [course],
  current: course,
  locked: false,
  busy: false,
  pick: vi.fn(),
  open: vi.fn(),
  reload: vi.fn(),
}
function shelf(override: Partial<CourseActions> = {}, scope = 'math') {
  return render(
    <CurrentCourse.Provider value={{ ...port, ...override }}>
      <CurrentDialog.Provider value={{ workspace: scope, course, prepare }}>
        <CourseShelf />
      </CurrentDialog.Provider>
    </CurrentCourse.Provider>
  )
}
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(study).mockResolvedValue({ text: '# 图的遍历', digest: 'a' })
  vi.mocked(port.reload).mockResolvedValue({ courses: [course], libraries: {} })
  vi.mocked(uploadLesson).mockResolvedValue({
    pages: 2,
    added: 0,
    kb: page.kb,
    filename: page.filename,
  })
})

it('binds one document, groups its pages, skips unavailable sources and prepares a draft', async () => {
  shelf()
  expect(screen.queryByText('过期.pdf')).toBeNull()
  fireEvent.click(button('AI 问答'))
  expect(prepare).toHaveBeenCalledWith('begin', '')
  fireEvent.click(button('生成练习'))
  await screen.findByPlaceholderText('图的遍历')
  expect(study).toHaveBeenCalledWith('math', 'page', {
    kb: page.kb,
    filename: page.filename,
    digest: 'a',
    page: 1,
  })
  fireEvent.click(button('带入对话'))
  expect(prepare).toHaveBeenLastCalledWith('begin', expect.stringContaining('图的遍历'))
  expect(prepare).toHaveBeenLastCalledWith('begin', expect.stringContaining('练习题'))
})
it('sends the same material and budget into both review workflows', async () => {
  shelf()
  fireEvent.click(button('复习计划'))
  await screen.findByPlaceholderText('图的遍历')
  fireEvent.change(screen.getByLabelText('可用时间'), { target: { value: '45' } })
  fireEvent.change(screen.getByLabelText('复习重点'), { target: { value: '邻接矩阵' } })
  fireEvent.click(button('限时复习'))
  expect(port.open).toHaveBeenCalledWith('training', { id: 'begin', goal: '', minutes: 45 })
  fireEvent.click(button('带入对话'))
  expect(prepare).toHaveBeenCalledWith(
    'begin',
    expect.stringMatching(/邻接矩阵.*45 分钟的复习计划/)
  )
})
it('requires a topic if the preview cannot supply one', async () => {
  vi.mocked(study).mockRejectedValueOnce(new Error('422'))
  shelf()
  fireEvent.click(button('生成练习'))
  const input = await screen.findByPlaceholderText('请输入资料中的关键词')
  expect(button('带入对话').disabled).toBe(true)
  fireEvent.change(input, { target: { value: '图的着色' } })
  fireEvent.click(button('带入对话'))
  expect(prepare).toHaveBeenCalledWith('begin', expect.stringContaining('图的着色'))
})

it('blocks imports and material changes while a test is running', () => {
  shelf({ locked: true })
  for (const label of ['上传资料', 'AI 问答', '生成练习', '复习计划', '关联管理'])
    expect(button(label).disabled).toBe(true)
})
it('does not bind documents across workspaces or out-of-date course revisions', () => {
  const first = shelf({}, 'another')
  expect(button('AI 问答').disabled).toBe(true)
  first.unmount()
  shelf({ current: { ...course, revision: 3 } })
  expect(button('生成练习').disabled).toBe(true)
})
it('reloads after duplicates and revision conflicts and keeps the selected file input reusable', async () => {
  shelf()
  const input = screen.getByLabelText('上传学习资料')
  const file = new File(['图的遍历'], page.filename)
  fireEvent.change(input, { target: { files: [file] } })
  await screen.findByText(/无需重复添加/)
  expect(uploadLesson).toHaveBeenCalledWith('math', course, file)
  vi.mocked(uploadLesson).mockRejectedValueOnce(new Error('409'))
  fireEvent.change(input, { target: { files: [file] } })
  await screen.findByText(/课程内容已变动/)
  expect(port.reload).toHaveBeenCalledTimes(2)
  expect(prepare).not.toHaveBeenCalled()
})
it('sends a copy of a saved file to the active course and refuses unsupported formats', async () => {
  render(
    <CurrentCourse.Provider value={port}>
      <AddSaved name="笔记.md" data="YWJj" />
      <AddSaved name="图.jpg" data="YWJj" />
    </CurrentCourse.Provider>
  )
  fireEvent.click(button('加入「离散数学」'))
  await waitFor(() => expect(port.reload).toHaveBeenCalledOnce())
  expect(uploadLesson).toHaveBeenCalledWith(
    'math',
    course,
    expect.objectContaining({ name: '笔记.md', size: 3 })
  )
})
