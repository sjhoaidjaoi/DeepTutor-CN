import { expect, it, vi, afterEach, beforeEach } from 'vitest'
import { render, fireEvent, screen } from '@testing-library/react'
import { AnswerActions } from '@/components/learning/practice/AnswerActions'
import { saveStudyAnswer } from '@/lib/practice-api'
import type { Course } from '@/lib/course-library'

vi.mock('@/lib/practice-api', () => ({ saveStudyAnswer: vi.fn() }))
vi.mock('@/components/learning/practice/PracticeSession', () => ({
  PracticeSession: ({ questions }: { questions: { id: number }[] }) => (
    <input aria-label="原题作答" data-id={questions[0].id} />
  ),
}))
const button = (name: string) => screen.getByRole('button', { name })
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  render(
    <AnswerActions
      workspace="w"
      course={{ course: '代数', id: 'c' } as Course}
      question="识别题干"
      answer="参考"
      disabled={false}
    />
  )
})
afterEach(() => vi.resetAllMocks())
it('only saves confirmed text, reuses the entry and preserves an unfinished attempt across pause', async () => {
  vi.mocked(saveStudyAnswer).mockResolvedValue({ entry_id: 32 })
  fireEvent.click(button('自己试试'))
  expect(saveStudyAnswer).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('题干'), { target: { value: '校正' } })
  fireEvent.click(button('存入题库并作答'))
  const box = await screen.findByRole('textbox', { name: '原题作答' })
  expect(box).toHaveAttribute('data-id', '32')
  expect(saveStudyAnswer).toHaveBeenCalledWith(
    { course: '代数', target: 'bank', question: '校正', answer: '参考' },
    'w'
  )
  fireEvent.change(box, { target: { value: '暂存' } })
  fireEvent.click(button('暂时离开'))
  fireEvent.click(button('继续作答'))
  expect(screen.getByRole('textbox', { name: '原题作答' })).toHaveValue('暂存')
  expect(saveStudyAnswer).toHaveBeenCalledOnce()
  expect(screen.queryByText('参考答案')).toBeNull()
})
it('does not mark a mistake on cancel or failure, retries without dropping edits', async () => {
  vi.mocked(saveStudyAnswer)
    .mockRejectedValueOnce(new Error())
    .mockResolvedValueOnce({ entry_id: 22 })
  fireEvent.click(button('加入错题本'))
  fireEvent.click(button('取消'))
  expect(saveStudyAnswer).not.toHaveBeenCalled()
  fireEvent.click(button('加入错题本'))
  fireEvent.change(screen.getByLabelText('参考答案'), { target: { value: '修订' } })
  fireEvent.click(button('确认加入错题本'))
  expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')
  fireEvent.click(button('确认加入错题本'))
  expect(await screen.findByRole('link', { name: /已加入/ })).toHaveAttribute(
    'href',
    expect.stringContaining('view=mistakes')
  )
  expect(saveStudyAnswer).toHaveBeenLastCalledWith(
    { course: '代数', target: 'mistakes', question: '识别题干', answer: '修订' },
    'w'
  )
})
