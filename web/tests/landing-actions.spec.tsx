import { render, screen, fireEvent } from '@testing-library/react'
import { it, expect, vi } from 'vitest'
import { StudyLanding } from '@/components/learning/practice/StudyLanding'
import { ShelfContext } from '@/components/learning/practice/StudyNavigation'
import { NextAction } from '@/components/learning/practice/NextAction'
import type { DailyReview } from '@/components/learning/practice/DailyReviewContext'
import type { StudyTool } from '@/components/learning/practice/studyTools'
it('starts the live queue once, exposes plan, exam and deadline, and retries without displaying a false zero', () => {
  const start = vi.fn(),
    retry = vi.fn(),
    train = vi.fn(),
    bank = vi.fn()
  const tree = (error = false, allowed = true) => (
    <ShelfContext.Provider
      value={{
        tools: allowed ? [{ id: 'classroom' } as StudyTool] : [],
        pins: [],
        message: '',
        toggle: vi.fn(),
      }}
    >
      <StudyLanding
        label="首页"
        footer={<textarea />}
        next={
          <NextAction
            daily={
              { start, retry, summary: { due: 26 }, summaryError: error } as unknown as DailyReview
            }
            training={train}
            plan="剩余 5 项"
            drafts={1}
            revisions={1}
            link={s => '#' + s}
            openBank={bank}
            deadline={{ name: '期末考', at: '2027-02-02' }}
          />
        }
      >
        {null}
      </StudyLanding>
    </ShelfContext.Provider>
  )
  const view = render(tree())
  expect(screen.getByRole('link', { name: 'AI 互动课堂' })).toHaveAttribute('href', '#classroom')
  expect(screen.getByText(/期末考/)).toBeVisible()
  expect(screen.getByText(/继续作答/)).toHaveAttribute('href', '#exams')
  expect(start).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('到期 26 题，本组最多 20 题'))
  expect(start).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByText('刷题练习'))
  fireEvent.click(screen.getByText('剩余 5 项'))
  expect(train).toHaveBeenCalledTimes(2)
  view.rerender(tree(true, false))
  expect(screen.queryByText('AI 互动课堂')).toBeNull()
  expect(screen.queryByText(/到期/)).toBeNull()
  fireEvent.click(screen.getByRole('alert'))
  expect(retry).toHaveBeenCalledOnce()
  expect(bank).not.toHaveBeenCalled()
})
