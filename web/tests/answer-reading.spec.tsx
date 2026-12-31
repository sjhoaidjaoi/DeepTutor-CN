import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { AnswerReading } from '@/components/learning/practice/AnswerReading'
it('keeps full answers, extracted facts and actions out of the page until revealed', () => {
  render(
    <AnswerReading hidden reply={{ mode: 'general', hint: '先画切线', answer: '42', refs: [] }}>
      <p>完整答案42</p>
      <button>保存</button>
    </AnswerReading>
  )
  expect(screen.getByText('先画切线')).toBeVisible()
  expect(screen.queryByText('完整答案42')).toBeNull()
  expect(screen.queryByText('保存')).toBeNull()
  fireEvent.click(screen.getByText('查看完整解答'))
  expect(screen.getByText('完整答案42')).toBeVisible()
})
it('does not conceal unreadable image feedback as a hint', () => {
  render(
    <AnswerReading hidden reply={{ mode: 'unclear', answer: '重拍', refs: [] }}>
      重拍
    </AnswerReading>
  )
  expect(screen.getByText('重拍')).toBeVisible()
  expect(screen.queryByText('查看完整解答')).toBeNull()
})
