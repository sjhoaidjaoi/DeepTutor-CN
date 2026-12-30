import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import {
  StudyHub,
  StudyNavigation,
  StudyShelf,
} from '@/components/learning/practice/StudyNavigation'
import { studyTools } from '@/components/learning/practice/studyTools'
vi.mock('next/navigation', () => ({ usePathname: () => '/learning/practice' }))
vi.mock('@/hooks/useAuthStatus', () => ({ useAuthStatus: () => ({ userId: 'test' }) }))
vi.mock('@/components/learning/practice/useStudyTools', () => ({
  useStudyTools: () => studyTools({ local: true, surfaces: null, available: () => true }),
}))
beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_CN_CHAT_HOME', '1')
  history.replaceState(null, '', '/learning/practice?dt_workspace=test#more')
})
afterEach(() => vi.unstubAllEnvs())
it('keeps every permitted destination under the five sections, including aliases', () => {
  render(
    <StudyShelf>
      <StudyNavigation />
      <StudyHub section="more" />
    </StudyShelf>
  )
  expect(within(screen.getByRole('navigation')).getAllByRole('link')).toHaveLength(5)
  expect(screen.getByRole('link', { name: '更多' })).toHaveAttribute('aria-current', 'page')
  for (const t of studyTools({ local: true, surfaces: null, available: () => true })) {
    expect(screen.getAllByRole('link').some(a => a.textContent?.startsWith(t.label))).toBe(true)
  }
  fireEvent.change(screen.getByPlaceholderText('搜索工具或别名'), { target: { value: '排程沙盘' } })
  expect(screen.getByRole('link', { name: /学习规划/ })).toHaveAttribute('href', '#planning')
})
it('persists at most three tools and scopes pins by workspace', () => {
  const tree = (
    <StudyShelf>
      <StudyHub section="more" />
    </StudyShelf>
  )
  const view = render(tree)
  for (const t of ['笔记', '记忆卡片', '课表', '竞赛发现'])
    fireEvent.click(screen.getByLabelText('固定到首页' + t))
  expect(screen.getByRole('status')).toHaveTextContent('可固定 3 个工具')
  expect(screen.getAllByLabelText(/^取消固定/)).toHaveLength(3)
  view.unmount()
  const again = render(tree)
  expect(screen.getByLabelText('取消固定笔记')).toBeTruthy()
  again.unmount()
  history.replaceState(null, '', '/learning/practice?dt_workspace=elsewhere')
  render(tree)
  expect(screen.getByLabelText('固定到首页笔记')).toBeTruthy()
})
