import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { RecallPanel } from '@/components/learning/practice/RecallPanel'
import { study } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
const props = {
  workspace: 'owner',
  receipt: 'ab',
  names: { a: '数学' },
  cards: [{ course_id: 'a', state: 'ready' as const, revision: 0, minutes: 8 }],
}
const opened = {
  prompt: '____用于复合函数求导。',
  filename: '资料.md',
  page: 2,
  revision: 0,
  state: 'ready',
}
it('shows feedback only after a response and resumes without leaking the old answer', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce(opened)
    .mockResolvedValueOnce({
      ...opened,
      state: 'review',
      answer: '链式法则',
      quote: '链式法则用于复合函数求导。',
      revision: 1,
    })
    .mockResolvedValueOnce({ ...opened, state: 'review', revision: 1 })
    .mockResolvedValueOnce({
      ...opened,
      state: 'corrected',
      revision: 2,
      answer: '链式法则',
      quote: '链式法则用于复合函数求导。',
    })
  render(<RecallPanel {...props} />)
  fireEvent.click(screen.getByRole('button', { name: /开始自测/ }))
  const input = await screen.findByLabelText('填入原文关键词')
  expect(screen.queryByText('链式法则')).toBeNull()
  fireEvent.change(input, { target: { value: '加法' } })
  fireEvent.click(screen.getByText('提交核对'))
  fireEvent.click(await screen.findByText('合上答案再试'))
  fireEvent.change(await screen.findByLabelText('填入原文关键词'), {
    target: { value: '链式法则' },
  })
  expect(screen.queryByText('链式法则')).toBeNull()
  fireEvent.click(screen.getByText('提交核对'))
  expect(await screen.findByText(/已完成 1\/1/)).toBeTruthy()
  expect(study).toHaveBeenLastCalledWith('owner', 'courses/a/team/recall', {
    receipt: 'ab',
    action: 'submit',
    revision: 1,
    answer: '链式法则',
  })
})
it('withdraws an unavailable exercise', async () => {
  vi.mocked(study).mockRejectedValueOnce(new Error('409'))
  render(<RecallPanel {...props} />)
  fireEvent.click(screen.getByRole('button', { name: /开始自测/ }))
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(screen.queryByLabelText('填入原文关键词')).toBeNull()
})
