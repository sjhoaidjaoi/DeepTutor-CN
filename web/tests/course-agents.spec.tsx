import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { CourseAgents } from '@/components/learning/practice/CourseAgents'
import { study } from '@/lib/course-library'
import { initI18n } from '@/i18n/init'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
initI18n('zh')
const call = vi.mocked(study)
const props = { workspace: 'main', id: 'one', sources: [], refresh: vi.fn() }
const task = {
  id: 'a',
  revision: 1,
  state: 'running',
  goal: 'stack',
  minutes: 12,
  log: [],
  steps: ['retrieve', 'verify'],
  usage: { steps: 0, calls: 0, tokens: 0, cost_fen: 0 },
  step_limit: 12,
}

beforeEach(() => {
  call.mockReset()
})

it('continues a saved checkpoint, confirms separately and uses the original timer', async () => {
  call
    .mockResolvedValueOnce(task)
    .mockResolvedValueOnce({
      ...task,
      state: 'ready',
      revision: 2,
      plan: ['pop'],
      estimate: 3,
      lesson: '先看栈顶',
    })
    .mockResolvedValueOnce({ ...task, state: 'answer', revision: 3, attempt: 'attempt' })
  render(<CourseAgents {...props} />)
  fireEvent.click(await screen.findByRole('button', { name: '继续执行' }))
  await screen.findByText('先看栈顶')
  expect(call).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('button', { name: '确认并开始练习' }))
  await waitFor(() => expect(props.refresh).toHaveBeenCalled())
  expect(call).toHaveBeenLastCalledWith(
    'main',
    'courses/one/agents',
    expect.objectContaining({ action: 'confirm', revision: 2, id: 'a' })
  )
  expect(screen.queryByText('先看栈顶')).toBeNull()
})

it('reuses the request id on network retry and displays only verified results', async () => {
  call
    .mockResolvedValueOnce(null)
    .mockRejectedValueOnce(new Error('503'))
    .mockResolvedValueOnce({ ...task, state: 'done', lesson: '二分查找' })
  render(<CourseAgents {...props} />)
  const form = await screen.findByLabelText('学习需求')
  fireEvent.change(form, { target: { value: '讲解二分' } })
  fireEvent.click(screen.getByRole('button', { name: '开始协作' }))
  fireEvent.click(await screen.findByRole('button', { name: '重试上次请求' }))
  await screen.findByText('二分查找')
  expect(call.mock.calls[1]).toEqual(call.mock.calls[2])
})

it('returns to a blocked task without leaking stale source data and supports cancellation', async () => {
  call
    .mockResolvedValueOnce({ ...task, state: 'blocked', issue: 'source' })
    .mockResolvedValueOnce({ ...task, state: 'cancelled', revision: 2 })
  render(<CourseAgents {...props} />)
  fireEvent.click(await screen.findByRole('button', { name: '取消任务' }))
  await screen.findByLabelText('学习需求')
  expect(call.mock.calls[1][2]).toMatchObject({ action: 'cancel', id: 'a', revision: 1 })
})

it('binds verified synthetic examples and hides them while answering', async () => {
  const q = '有序表里好几个值一样，怎么定位第一个？'
  const pilot = {
    origin: 'bailian',
    score: 0.8,
    quote: '重复时向左收缩',
    review: '复习区间',
    example: { prompt: '下界是多少？', answer: '1', trace: ['第一次收缩'] },
  }
  const ready = {
    ...task,
    state: 'ready',
    pilot,
    lesson: '试着画图区分边界',
    source: { id: 'ref', quote: pilot.quote },
  }
  call
    .mockResolvedValueOnce({ suggestions: [q] })
    .mockResolvedValueOnce(ready)
    .mockResolvedValueOnce({ ...task, state: 'answer', attempt: 'attempt' })
  render(<CourseAgents {...props} sources={[{ id: 'ref', label: '模拟讲义', preview: null }]} />)
  fireEvent.click(await screen.findByText(/模拟课程自测/))
  fireEvent.click(screen.getByText(q))
  fireEvent.click(screen.getByText('开始协作'))
  await screen.findByText('下界是多少？')
  expect(call).toHaveBeenCalledWith(
    'main',
    'courses/one/agents',
    expect.objectContaining({ text: '用15分钟讲解并练习：' + q })
  )
  expect(screen.getByText(/本地回放/)).toBeTruthy()
  expect(screen.getByText('复习区间').closest('details')?.open).toBe(false)
  fireEvent.click(screen.getByText('查看推演过程'))
  expect(screen.getByText('第一次收缩')).toBeTruthy()
  fireEvent.click(screen.getByText('确认并开始练习'))
  await waitFor(() => expect(screen.queryByText('第一次收缩')).toBeNull())
  expect(screen.queryByText(/试着画图/)).toBeNull()
})
