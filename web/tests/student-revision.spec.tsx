import { useState } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { inspectEnglish, saveRevision } from '@/components/student/exams/revision'
import { RevisionBook } from '@/components/student/exams/RevisionBook'
import { Sheet } from '@/components/student/exams/Sheet'
import { initial, newRun, finish, type Question, type Revision } from '@/components/student/exams/domain'
import { suspend } from '@/components/student/exams/catalog'

vi.mock('@/components/student/shared', () => ({ Assistant: () => null }))

const question: Question = {
  kind: '写作', stem: 'Write at least 120 words but no more than 180 words.',
  subject: '英语六级', chapter: '作文', source: '原创', id: 'q1', answer: '', options: [],
  difficulty: '基础', explanation: '保持段落连贯',
}
const text = 'we learn learn together. practice is useful'
const completed = finish({
  ...initial,
  run: { ...newRun([question], '模拟六级', 99), answers: [text], folio: 'one' },
}, 100)

it('locates issues by sentence and respects numbers, decimals and apostrophes', () => {
  const result = inspectEnglish(question, text)
  expect(result.words).toBe(7)
  expect(result.lines).toHaveLength(2)
  expect(result.lines[0].notes.join()).toContain('重复')
  expect(result.lines[1].notes.join()).toContain('句末')
  expect(result.tips.join()).toContain('120')
  const translation = { ...question, kind: '翻译' as const, stem: '2019年占比3.5%，2020年为15%。' }
  const checked = inspectEnglish(translation, "It's 3.5% in 2019 and 115% in 2020.")
  expect(checked.tips.join()).toContain('15%')
  expect(checked.tips.join()).not.toContain('3.5')
  expect(checked.lines).toHaveLength(1)
  const timed = { ...translation, stem: 'You are allowed 30 minutes for translation. ' + translation.stem }
  expect(inspectEnglish(timed, 'From 3.5% in 2019 to 15% in 2020.').tips).toEqual([])
  expect(inspectEnglish(question, '').words).toBe(0)
})

it('persists revision work through leaving a paper without altering the original or grade', () => {
  function Class() {
    const [bank, setBank] = useState(completed)
    return (
      <>
        <span data-testid="unchanged">{JSON.stringify([bank.recent, bank.records])}</span>
        {bank.run ? (
          <Sheet revisions={bank.revisions} run={bank.run} setBank={setBank} favorites={[]} back={() => setBank(suspend)} star={() => {}} />
        ) : (
          <RevisionBook bank={bank} setBank={setBank} />
        )}
      </>
    )
  }
  render(<Class />)
  const before = screen.getByTestId('unchanged').textContent
  fireEvent.click(screen.getByText('开始订正'))
  const field = screen.getByLabelText('订正稿')
  fireEvent.change(field, { target: { value: 'We learn together. Practice is useful.' } })
  expect(screen.getByDisplayValue(text)).toBeTruthy()
  fireEvent.click(screen.getByText('完成回顾'))
  fireEvent.click(screen.getByText(/写作与翻译订正/))
  expect(screen.getByDisplayValue('We learn together. Practice is useful.')).toBeTruthy()
  fireEvent.click(screen.getByText('完成订正'))
  expect(screen.getByText('继续修改')).toBeTruthy()
  expect(screen.getByTestId('unchanged').textContent).toBe(before)
  fireEvent.click(screen.getByText('删除本次订正'))
  fireEvent.click(screen.getByText('确认删除'))
  expect(screen.queryByLabelText('订正稿')).toBeNull()
})

it('isolates different submissions, de-duplicates repeated saves and preserves history', () => {
  const revision: Revision = {
    id: 'one', title: '作文', kind: '写作', stem: 'Discuss this.', original: 'I read.',
    draft: 'I read.', done: false, at: 1,
  }
  const first = saveRevision(completed, revision)
  const second = saveRevision(first, { ...revision, id: 'two' })
  const next = saveRevision(second, { ...revision, draft: 'I write.' })
  expect(next.revisions).toHaveLength(2)
  expect(next.revisions?.find(r => r.id === 'two')?.draft).toBe('I read.')
  expect(next.run).toBe(completed.run)
  expect(next.recent).toBe(completed.recent)
})
