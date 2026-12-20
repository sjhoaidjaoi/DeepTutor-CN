import { it, expect, vi } from 'vitest'
import { useState } from 'react'
import { render, fireEvent, screen } from '@testing-library/react'
import { Sheet, feedback } from '@/components/student/exams/Sheet'
import {
  finish,
  newRun,
  initial,
  type Question,
  type Bank,
} from '@/components/student/exams/domain'
import { openEdition, suspend } from '@/components/student/exams/catalog'

vi.mock('@/components/student/shared', () => ({ Assistant: () => null }))

const q: Question = {
  subject: '英语四级',
  kind: '单选',
  chapter: '词汇',
  id: 'test-26',
  stem: '第 26 空',
  passage: 'An example goes here.',
  position: 26,
  options: ['one', 'two'],
  answer: 'B',
  explanation: 'test explanation',
  difficulty: '进阶',
  source: '合成材料',
}
const writing: Question = {
  ...q,
  kind: '写作',
  id: 'writing',
  explanation: 'sample rubric',
  position: 56,
  options: [],
  stem: 'Write at least 120 words but no more than 180 words.',
  answer: 'sample',
}
const questions = [
  q,
  { ...q, id: 'unknown', position: 27, answer: '', explanation: '待核对' },
  writing,
]
const item = {
  id: 'sample',
  title: 'test',
  subject: '英语四级',
  source: '公开目录' as const,
  questions,
}
const run = {
  ...newRun(questions, 'test', 0),
  folio: item.id,
  extracted: { graded: 1, missing: [1, 2, 3, 28], url: 'https://example.org', tracks: [] },
}

it('retains the extracted edition and controls across suspend and resume', () => {
  const state = suspend({ ...initial, run: { ...run, answers: ['B', '', 'draft'] } })
  const reopened = openEdition(state, { ...item, questions: [] }, 1000)
  expect(reopened.run?.questions).toEqual(questions)
  expect(reopened.run?.answers).toEqual(['B', '', 'draft'])
  expect(reopened.run?.extracted).toEqual(run.extracted)
})

it('does not count disputed items or subjective answers as misses', () => {
  const state = finish({ ...initial, run: { ...run, answers: ['A', 'B', 'writing'] } }, 1000)
  expect(state.recent[0]).toMatchObject({ objective: 1, correct: 0, total: 3 })
  expect(state.archived).toEqual([q])
  expect(Object.keys(state.records)).toEqual(['test-26'])
  expect(finish(state, 2000)).toBe(state)
})

it('keeps original numbers and reveals explanations only after submitting', () => {
  function Exercise() {
    const [state, setBank] = useState<Bank>({ ...initial, run })
    return (
      <Sheet run={state.run!} setBank={setBank} back={() => {}} star={() => {}} favorites={[]} />
    )
  }
  render(<Exercise />)
  expect(screen.getByText(/1–3、28/)).toBeTruthy()
  expect(screen.getByText('第 26 题')).toBeTruthy()
  expect(screen.queryByText(/test explanation/)).toBeNull()
  fireEvent.click(screen.getAllByRole('button', { name: 'B two' })[0])
  fireEvent.click(screen.getByRole('button', { name: '提交试卷' }))
  fireEvent.click(screen.getByRole('button', { name: '确认交卷' }))
  expect(screen.getByText(/test explanation/)).toBeTruthy()
  expect(screen.getByText(/待核题号 27/)).toBeTruthy()
  expect(screen.getByText('不计分')).toBeTruthy()
  expect(screen.getByText('客观题答对 1 / 1')).toBeTruthy()
})

it('limits local writing checks to observable details', () => {
  expect(feedback(writing, 'This this test')).toContain('120–180')
  expect(feedback(writing, 'This this test')).toContain('连续重复')
  expect(feedback({ ...writing, kind: '翻译', stem: '2020年' }, 'An example.')).toContain('2020')
})

it('retries a failed recording without fetching a real track', async () => {
  const { Listening } = await import('@/components/student/exams/Listening')
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play')
    .mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(undefined)
  render(<Listening q={{ ...q, kind: '听力', audio: 'https://example.invalid/mock.mp3' }} />)
  fireEvent.click(screen.getByRole('button', { name: '播放原音' }))
  fireEvent.click(await screen.findByText('重试播放'))
  expect(play).toHaveBeenCalledTimes(2)
  expect(screen.queryByText('重试播放')).toBeNull()
})
