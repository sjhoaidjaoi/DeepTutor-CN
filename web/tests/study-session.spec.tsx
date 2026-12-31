import { useContext, useEffect } from 'react'
import { render, screen, fireEvent, act } from '@testing-library/react'
import { it, expect, vi } from 'vitest'
import type { PracticeSummary } from '@/lib/practice-api'
import {
  StudySession,
  StudyActivity,
  PracticeMetrics,
  QuickPractice,
  useQuestionDraft,
} from '@/components/learning/practice/StudyActivity'

function Editor({ id, open }: { id: string; open: () => void }) {
  const { question, setQuestion } = useQuestionDraft('a', id)
  const activity = useContext(StudyActivity)
  const publish = activity?.publish
  useEffect(() => {
    publish?.({ reviewed_today: 4, mistakes: 9, due: 6 } as PracticeSummary)
  }, [publish])
  return (
    <>
      <input aria-label="问题" value={question} onChange={e => setQuestion(e.target.value)} />
      <button ref={activity?.attach} onClick={open}>
        相机
      </button>
    </>
  )
}
it('keeps course text separate only for the current session, and clears the active draft on new chat', () => {
  const open = vi.fn()
  const tree = (id: string, scope = 'a') => (
    <StudySession key={scope}>
      <Editor id={id} key={id} open={open} />
      <QuickPractice photo />
      <PracticeMetrics />
    </StudySession>
  )
  const view = render(tree('c1'))
  const input = () => screen.getByLabelText('问题')
  fireEvent.change(input(), { target: { value: '函数' } })
  view.rerender(tree('c2'))
  expect(input()).toHaveValue('')
  fireEvent.change(input(), { target: { value: '线代' } })
  view.rerender(tree('c1'))
  expect(input()).toHaveValue('函数')
  act(() => {
    window.dispatchEvent(new Event('cn-new-dialog'))
  })
  expect(input()).toHaveValue('')
  view.rerender(tree('c2'))
  expect(input()).toHaveValue('线代')
  view.rerender(tree('c2', 'b'))
  expect(input()).toHaveValue('')
  expect(screen.getByText('4')).toBeVisible()
  expect(screen.getByRole('link', { name: /我的错题/ })).toHaveAttribute(
    'href',
    expect.stringContaining('view=mistakes')
  )
  fireEvent.click(screen.getByText('拍照答题'))
  expect(open).toHaveBeenCalledOnce()
})
