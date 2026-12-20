import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Seminar } from '@/components/learning/practice/Seminar'
import { StudyTrends } from '@/components/learning/practice/StudyTrends'
import { study } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))

it('hides the answer until requested and isolates drafts by question', () => {
  const drills = [1, 2].map(number => ({ number, refs: [1], prompt: '题' + number, answer: '要点' + number }))
  render(<Seminar drills={drills} sources={[]} />)
  expect(screen.queryByText('要点1')).toBeNull()
  fireEvent.change(screen.getByLabelText('第 1 问的思路'), {target: {value: '草稿'}})
  fireEvent.click(screen.getAllByText('对照答案')[0])
  expect(screen.getByText('要点1')).toBeTruthy()
  expect(screen.queryByText('要点2')).toBeNull()
  expect(screen.getByDisplayValue('草稿')).toBeTruthy()
})

it('requires a deliberate plan request, clears stale recommendations and navigates safely', async () => {
  const go = vi.fn()
  vi.mocked(study).mockResolvedValueOnce({ budget: 20, courses: [
    { id:'c1', weak:['链式法则'], sessions:2, recent:3, prior:1, helped:2, recurring:1, corrections:0, due:0, minutes:20, reason:'先回忆' },
  ] })
  render(<StudyTrends workspace="space" courses={[{id:'c1',course:'高数',term:'春'}]} choose={go} />)
  expect(study).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('生成跨课建议'))
  await screen.findByText(/链式法则/)
  expect(study).toHaveBeenCalledWith('space','study-trends',{ids:['c1'],minutes:20})
  expect(go).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button',{name:'去复习高数'}))
  expect(go).toHaveBeenCalledWith('c1',20)
  fireEvent.change(screen.getByLabelText('可用复习时间'),{target:{value:'5'}})
  expect(screen.queryByText(/链式法则/)).toBeNull()
})
