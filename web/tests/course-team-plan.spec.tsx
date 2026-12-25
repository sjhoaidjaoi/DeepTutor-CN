import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { TeamPlan, type PlanRow } from '@/components/learning/practice/TeamPlan'

const source = {
  filename: '讲义.md',
  page: 1,
  section: '出栈',
  ref: 's',
  course_id: 'b',
  course: '数据结构',
  quote: '非空才允许出栈。',
}
const foreign = {
  ...source,
  course_id: 'a',
  ref: 't',
  course: '程序设计',
  quote: '二分查找要求有序。',
}
const link = { id: 's', kb: 'kb', filename: source.filename, page: 1, digest: 'v', doubt_id: '' }
const course = { id: 'b', course: '数据结构', term: '春', revision: 1, archived: 0, links: [link] }
const row: PlanRow = {
  course: '数据结构',
  course_id: 'b',
  topic: '出栈条件',
  title: '比较空栈与非空栈',
  goal: 'stack',
  focus: 'pop',
  minutes: 7,
  evidence: [2],
  ref: 's',
}
const props = {
  current: 'a',
  courses: [course],
  sources: [foreign, source],
  locked: false,
  plan: [row],
}

it('shows just the matched material and only hands off after explicit confirmation', () => {
  const transfer = vi.fn()
  render(<TeamPlan {...props} transfer={transfer} />)
  fireEvent.click(screen.getByText(/查看原文/))
  expect(screen.getByText(source.quote)).toBeVisible()
  expect(screen.queryByText(foreign.quote)).toBeNull()
  expect(screen.queryByText(/第 1 页/)).toBeNull()
  const open = () => fireEvent.click(screen.getByRole('button', { name: /切换至/ }))
  open()
  expect(screen.getByText(/数据结构 · 春/)).toHaveTextContent('7 分钟')
  fireEvent.click(screen.getByText('取消'))
  expect(transfer).not.toHaveBeenCalled()
  open()
  fireEvent.click(screen.getByText('确认带入'))
  expect(transfer).toHaveBeenCalledExactlyOnceWith(
    's',
    { goal: 'stack', focus: 'pop', minutes: 7 },
    'b'
  )
})

it.each([[1], [0], [2, 3], [-1], []].map(evidence => ({ evidence })))(
  'never uses an unmatched source ($evidence)',
  ({ evidence }) => {
    render(<TeamPlan {...props} plan={[{ ...row, evidence }]} transfer={vi.fn()} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByText(/查看原文/)).toBeNull()
  }
)

it('disables a stale document, an active assessment and incomplete evidence', () => {
  const view = render(<TeamPlan {...props} transfer={vi.fn()} locked />)
  expect(screen.queryByRole('button')).toBeNull()
  view.rerender(
    <TeamPlan
      {...props}
      transfer={vi.fn()}
      courses={[{ ...course, links: [{ ...link, unavailable: true }] }]}
    />
  )
  expect(screen.getByRole('status')).toHaveTextContent('重新生成')
  expect(screen.queryByRole('button')).toBeNull()
  view.rerender(
    <TeamPlan
      {...props}
      transfer={vi.fn()}
      plan={[{ ...row, goal: '', evidence: [], gap: '缺少出栈条件' }]}
    />
  )
  expect(screen.getByText(/依据不足/)).toBeVisible()
  expect(screen.queryByRole('button')).toBeNull()
})
