import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { CourseTeam } from '@/components/learning/practice/CourseTeam'
import { study } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/learning/practice/courseBridge', () => ({ useTeamHandoff: () => null }))
const c = { id: 'a', course: '高数', term: '春', revision: 1, archived: 0, links: [] }
const props = {
  course: c,
  workspace: 'w',
  active: false,
  transfer: vi.fn(),
  courses: [c, { ...c, id: 'b', course: '算法' }, { ...c, id: 'c', course: '旧课', archived: 1 }],
}
const button = () => screen.getByRole('button', { name: '协作学习' })
beforeEach(() => vi.resetAllMocks())

it('uses only selected courses and invalidates prior answers', async () => {
  const request = vi.mocked(study)
  request.mockResolvedValue({
    parallel: false,
    branches: [{ role: 'teacher', text: '先看极限', steps: [], status: 'done' }],
    sources: [],
    memory: [],
    plan: [],
    deferred: [],
    trace: [],
  })
  render(<CourseTeam {...props} />)
  fireEvent.click(button())
  expect(screen.queryByText(/旧课/)).toBeNull()
  fireEvent.change(screen.getByLabelText('学习目标'), { target: { value: '复习极限' } })
  fireEvent.click(screen.getByLabelText(/算法/))
  fireEvent.click(screen.getByText('生成学习方案'))
  await screen.findByText('先看极限')
  expect(request).toHaveBeenCalledWith('w', 'courses/a/team', {
    question: '复习极限',
    others: ['b'],
    minutes: 20,
    code: '',
  })
  fireEvent.click(screen.getByLabelText(/算法/))
  expect(screen.queryByText('先看极限')).toBeNull()
})
it('masks the panel during an assessment', () => {
  const view = render(<CourseTeam {...props} />)
  fireEvent.click(button())
  view.rerender(<CourseTeam {...props} active />)
  expect(screen.queryByLabelText('学习目标')).toBeNull()
})
it('explains a protected request without leaking the error', async () => {
  vi.mocked(study).mockRejectedValue(new Error('409'))
  render(<CourseTeam {...props} />)
  fireEvent.click(button())
  fireEvent.change(screen.getByLabelText('学习目标'), { target: { value: '对比' } })
  fireEvent.click(screen.getByText('生成学习方案'))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('作答'))
})
it('requires consent for each personal task and revokes it when details change', async () => {
  vi.mocked(study).mockRejectedValue(new Error('409'))
  render(<CourseTeam {...props} course={{ ...c, team_model_available: true }} />)
  fireEvent.click(button())
  fireEvent.change(screen.getByLabelText('学习目标'), { target: { value: '讲解' } })
  const consent = screen.getByLabelText(/仅本次同意/) as HTMLInputElement
  expect(consent.checked).toBe(false)
  fireEvent.click(consent)
  expect(consent.checked).toBe(true)
  fireEvent.click(screen.getByLabelText(/算法/))
  expect(consent.checked).toBe(false)
  fireEvent.click(consent)
  fireEvent.click(screen.getByText('生成学习方案'))
  await screen.findByRole('alert')
  expect(vi.mocked(study).mock.calls[0][2]).toMatchObject({ use_model: true })
  expect(consent.checked).toBe(false)
})
