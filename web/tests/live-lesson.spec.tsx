import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { LiveLesson } from '@/components/learning/practice/LiveLesson'
import { study, uploadLesson } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn(), uploadLesson: vi.fn() }))
const api = vi.mocked(study)
const course = {
  id: 'c',
  course: '算法',
  term: '春',
  revision: 1,
  archived: 0,
  links: [{ id: 'r', filename: '讲义.txt', kb: 'k', page: 1, digest: 'd', doubt_id: '' }],
}
const props = {
  course,
  workspace: 'w',
  active: false,
  refresh: vi.fn(),
  preview: () => null,
  transfer: vi.fn(),
}
const ready = {
  id: 't',
  state: 'ready',
  revision: 6,
  minutes: 15,
  question: '出栈',
  ref: 'r',
  quote: '栈遵循后进先出。',
  lesson: '后进先出是关键。',
  goal: 'stack',
  focus: 'pop',
  plan: [{ title: '错题复习', minutes: 15 }],
  log: [],
}
beforeEach(() => vi.resetAllMocks())

it('runs all checkpoints and hands off the referenced goal and time', async () => {
  api.mockResolvedValueOnce(null)
  for (let i = 0; i < 5; i++)
    api.mockResolvedValueOnce({ ...ready, state: 'running', revision: i + 1 })
  api.mockResolvedValueOnce(ready)
  render(<LiveLesson {...props} />)
  fireEvent.change(screen.getByLabelText('向课程提问'), { target: { value: '如何出栈？' } })
  const start = screen.getByText('开始学习')
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
  await screen.findByText(ready.lesson)
  expect(api).toHaveBeenCalledTimes(7)
  expect(api).toHaveBeenNthCalledWith(
    2,
    'w',
    'courses/c/lesson',
    expect.objectContaining({ question: '如何出栈？', minutes: 15 })
  )
  fireEvent.click(screen.getByText('带入独立复测与限时规划'))
  expect(props.transfer).toHaveBeenCalledWith('r', { goal: 'stack', focus: 'pop', minutes: 15 })
})
it('hides excerpts during independent practice and blocks stale source display', async () => {
  api.mockResolvedValue(ready)
  const view = render(<LiveLesson {...props} />)
  await screen.findByText(ready.lesson)
  view.rerender(<LiveLesson {...props} active />)
  expect(screen.queryByText(ready.quote)).toBeNull()
  view.rerender(<LiveLesson {...props} course={{ ...course, revision: 2, links: [] }} />)
  await screen.findByText(/原文已改变/)
  expect(screen.queryByText(ready.lesson)).toBeNull()
})
it('reports a rejected upload without retrying', async () => {
  api.mockResolvedValue(null)
  vi.mocked(uploadLesson).mockRejectedValue(new Error('422'))
  const { container } = render(<LiveLesson {...props} />)
  fireEvent.change(container.querySelector('input[type=file]')!, {
    target: { files: [new File(['bad'], 'bad.pdf')] },
  })
  await screen.findByText(/无法处理输入/)
  expect(uploadLesson).toHaveBeenCalledTimes(1)
  expect(props.refresh).not.toHaveBeenCalled()
})
it('only displays the cloze during recall and gives feedback on submission', async () => {
  api
    .mockResolvedValueOnce(ready)
    .mockResolvedValueOnce({
      id: 't',
      log: [],
      state: 'answer',
      revision: 7,
      blank: '栈遵循____。',
    })
    .mockResolvedValueOnce({ ...ready, state: 'done', correct: false, answer: '后进先出' })
  render(<LiveLesson {...props} />)
  fireEvent.click(await screen.findByText('合上讲义，自测一道'))
  await screen.findByText('栈遵循____。')
  expect(screen.queryByText(ready.lesson)).toBeNull()
  fireEvent.change(screen.getByLabelText('填写原文中的词'), { target: { value: '先进先出' } })
  fireEvent.click(screen.getByText('核对答案'))
  await screen.findByText(/建议再看一次原文/)
})

it('requires a fresh opt-in and includes the previous task version in a follow-up', async () => {
  api
    .mockResolvedValueOnce({ ...ready, state: 'done', correct: true, answer: '后进先出' })
    .mockResolvedValueOnce({ ...ready, state: 'missing', quote: undefined, lesson: undefined })
  render(<LiveLesson {...props} course={{ ...course, cloud_available: true }} />)
  const option = screen.getByRole('checkbox', { name: /允许本次自测在线辅助/ })
  expect(option).not.toBeChecked()
  fireEvent.click(await screen.findByRole('checkbox', { name: /追问上一个/ }))
  fireEvent.click(option)
  fireEvent.change(screen.getByLabelText('向课程提问'), { target: { value: '换个例子呢？' } })
  fireEvent.click(screen.getByText('开始学习'))
  await screen.findByText(/没有找到支持/)
  expect(api).toHaveBeenLastCalledWith(
    'w',
    'courses/c/lesson',
    expect.objectContaining({
      cloud: true,
      follow_up: true,
      id: 't',
      revision: 6,
    })
  )
  expect(screen.getByRole('checkbox', { name: /允许本次自测在线辅助/ })).not.toBeChecked()
})
it('hides all teaching when even a secondary citation is missing', async () => {
  api.mockResolvedValue({ ...ready, sources: [{ ref: 'r' }, { ref: 'deleted' }] })
  render(<LiveLesson {...props} />)
  await screen.findByText(ready.question)
  expect(screen.queryByText(ready.lesson)).toBeNull()
  expect(screen.queryByText(/允许本次自测在线辅助/)).toBeNull()
})

it('keeps the reference closed during free response and displays actionable feedback after grading', async () => {
  const question = {
    id: 't',
    log: [],
    state: 'answer',
    minutes: 15,
    revision: 7,
    prompt: '说说出栈的规则',
  }
  api
    .mockResolvedValueOnce(ready)
    .mockResolvedValueOnce(question)
    .mockResolvedValueOnce({
      ...ready,
      revision: 8,
      state: 'done',
      correct: false,
      prompt: question.prompt,
      feedback: {
        level: 'partial',
        round: 1,
        items: [{ label: '顺序', met: false }],
        next: '补充移除的顺序',
        reference: '移出栈顶元素',
      },
    })
    .mockResolvedValueOnce({ ...question, revision: 9 })
  render(<LiveLesson {...props} />)
  fireEvent.click(await screen.findByRole('button', { name: '开放式练习' }))
  const field = await screen.findByLabelText('写下你的解题过程')
  expect(screen.queryByText(ready.quote)).toBeNull()
  fireEvent.change(field, { target: { value: '取出一个数' } })
  fireEvent.click(screen.getByRole('button', { name: '提交批改' }))
  await screen.findByText('补充移除的顺序')
  fireEvent.click(screen.getByRole('button', { name: '再订正一次' }))
  await screen.findByText(question.prompt)
  expect(screen.queryByText('移出栈顶元素')).toBeNull()
})

it('requires separate permission for one subjective submission', async () => {
  api
    .mockResolvedValueOnce(ready)
    .mockResolvedValueOnce({ ...ready, state: 'answer', subjective: true, prompt: '解释栈顶变化' })
    .mockResolvedValueOnce({
      ...ready,
      state: 'done',
      feedback: { method: 'ai', score: 67, level: 'partial', items: [], round: 1 },
    })
  render(<LiveLesson {...props} course={{ ...course, grading_available: true }} />)
  fireEvent.click(await screen.findByText('主观题练习'))
  const consent = await screen.findByRole('checkbox', { name: /仅批改本次答卷/ })
  expect(consent).not.toBeChecked()
  fireEvent.change(screen.getByLabelText('写下你的解题过程'), { target: { value: '从栈顶取出' } })
  fireEvent.click(consent)
  fireEvent.click(screen.getByText('提交批改'))
  await screen.findByText(/67 分/)
  expect(api).toHaveBeenLastCalledWith(
    'w',
    'courses/c/lesson',
    expect.objectContaining({ action: 'submit', cloud: true, answer: '从栈顶取出' })
  )
})
