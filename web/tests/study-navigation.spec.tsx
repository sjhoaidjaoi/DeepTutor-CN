import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CommandPalette } from '@/components/sidebar/CommandPalette'
import { StudentShortcuts } from '@/components/learning/practice/StudentShortcuts'
import { matchStudyTools, studyHref, studyTools } from '@/components/learning/practice/studyTools'
import { panelFromHash, toolFromHash } from '@/components/learning/practice/toolNavigation'
import { useCoursePanel } from '@/components/learning/practice/useCoursePanel'
import { initI18n } from '@/i18n/init'

const push = vi.fn()
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  usePathname: () => '/learning/practice',
}))
vi.mock('@/hooks/useModules', () => ({
  useModules: () => ({ modules: [], available: () => true }),
}))
vi.mock('@/hooks/useAuthStatus', () => ({
  useAuthStatus: () => ({ enabled: false, userId: 'local-admin' }),
}))
vi.mock('@/features/capabilities/useCapabilityCatalog', () => ({ useCapabilityFilter: () => null }))
vi.mock('@/hooks/useLearningIndex', () => ({
  useLearningIndex: () => ({
    sources: { books: [], mastery: [], reading: [], watching: [], practice: [] },
  }),
}))
vi.mock('@/hooks/usePartnerNavigation', () => ({
  usePartnerNavigation: () => ({ data: { partners: [], groups: [] } }),
}))
initI18n('zh')
const access = { local: true, surfaces: null, available: () => true }

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_CN_CHAT_HOME', '1')
  vi.stubEnv('NEXT_PUBLIC_CN_COMMUNITY', '0')
  vi.stubEnv('NEXT_PUBLIC_AUTH_ENABLED', 'false')
  history.replaceState(null, '', '/learning/practice?dt_workspace=math')
  Element.prototype.scrollIntoView = vi.fn()
})
afterEach(() => {
  vi.unstubAllEnvs()
  history.replaceState(null, '', '/')
})

it('keeps all searchable names aligned with their destinations, including legacy aliases', () => {
  const tools = studyTools(access)
  expect(new Set(tools.map(t => t.id)).size).toBe(tools.length)
  for (const tool of tools) {
    expect(matchStudyTools(tools, tool.label)[0]).toBe(tool)
    const href = studyHref(tool, '/learning/practice')
    if (href.startsWith('#') && href !== '#dialog') {
      expect(panelFromHash(href) ?? toolFromHash(href)).toBe(tool.id)
    }
  }
  for (const query of ['AI互动课堂', 'open-maic', '随堂练习', 'ＡＩ 课堂']) {
    expect(matchStudyTools(tools, query)[0].id).toBe('classroom')
  }
  expect(matchStudyTools(tools, '排程沙盘')[0].id).toBe('planning')
  expect(matchStudyTools(tools, '复习规划')[0].id).toBe('training')
  expect(matchStudyTools(tools, '工具箱')[0].id).toBe('tools')
  expect(matchStudyTools(tools, '成长档案')[0].id).toBe('growth')
  expect(panelFromHash('#dialog?panel=constructor')).toBeNull()
  expect(
    studyHref(
      tools.find(t => t.id === 'notes')!,
      '/chat'
    )
  ).toBe('/learning/practice#notes')
  vi.stubEnv('NEXT_PUBLIC_CN_CHAT_HOME', '0')
  const standalone = studyTools(access)
  expect(standalone.find(t => t.id === 'notes')?.path).toBe('/learning/student#notes')
  expect(standalone.some(t => t.id === 'training')).toBe(false)
})

it('respects deployment, workspace, route and account scopes', () => {
  const ids = (overrides: Partial<Parameters<typeof studyTools>[0]>) =>
    studyTools({ ...access, ...overrides }).map(item => item.id)
  expect(ids({ local: false })).not.toContain('classroom')
  expect(ids({ surfaces: ['reading'] })).toEqual(['/learning/reading'])
  expect(ids({ available: path => path !== '/learning/student' })).not.toContain('notes')
  expect(ids({ available: path => path !== '/learning/practice' })).not.toContain('training')
  vi.stubEnv('NEXT_PUBLIC_CN_COMMUNITY', '1')
  expect(ids({})).toContain('community')
  expect(ids({})).not.toContain('classroom')
  expect(toolFromHash('#classroom')).toBe('')
  vi.stubEnv('NEXT_PUBLIC_CN_COMMUNITY', '0')
  vi.stubEnv('NEXT_PUBLIC_AUTH_ENABLED', 'true')
  expect(ids({})).not.toContain('classroom')
})

it('navigates in the same document on Enter, ignoring IME selection and preserving scope', () => {
  const close = vi.fn()
  render(
    <CommandPalette
      open
      onClose={close}
      categories={[]}
      allowedSurfaces={null}
      sessions={[]}
      onNewChat={vi.fn()}
    />
  )
  const input = screen.getByRole('combobox')
  fireEvent.change(input, { target: { value: '复习规划' } })
  expect(screen.getByRole('option', { selected: true })).toHaveTextContent('独立复测与复习')
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  expect(close).not.toHaveBeenCalled()
  fireEvent.keyDown(input, { key: 'Enter' })
  expect(close).toHaveBeenCalledOnce()
  expect(location.hash).toBe('#dialog?panel=training')
  expect(location.search).toBe('?dt_workspace=math')
  expect(push).not.toHaveBeenCalled()
})

it('opens the linked panel on entry and closes it when leaving, without starting any task', () => {
  history.replaceState(null, '', '#dialog?panel=training')
  const change = vi.fn()
  const { result } = renderHook(() => useCoursePanel(true, change, false, false))
  expect(change).toHaveBeenLastCalledWith('training')
  const move = (hash: string) =>
    act(() => {
      history.replaceState(null, '', hash)
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    })
  move('#planning')
  expect(change).toHaveBeenLastCalledWith(null)
  move('#dialog?panel=review')
  expect(change).toHaveBeenLastCalledWith('review')
  act(() => result.current())
  expect(location.hash).toBe('#dialog')
})

it('keeps workspace-restricted tools out of the menu', () => {
  render(<StudentShortcuts header />)
  expect(screen.queryByText('AI 互动课堂')).toBeNull()
  expect(screen.getByText('课件精讲').closest('a')).toHaveAttribute('href', '#closebook')
})

it('groups tools without hiding core shortcuts and keeps the two planning destinations distinct', () => {
  render(<StudentShortcuts header />)
  // jsdom does not implement the native popover top layer. Inspect its link targets here.
  screen.getByRole('navigation', {hidden: true}).removeAttribute('popover')
  const group = (name: string) =>
    screen.getByText(name, { selector: 'summary' }).closest('details')!
  for (const title of ['学习空间', '常用工具', '课程与复习']) expect(group(title).open).toBe(true)
  expect(group('更多工具').open).toBe(false)
  fireEvent.click(screen.getByText('更多工具', { selector: 'summary' }))
  expect(group('更多工具').open).toBe(true)
  const link = (name: string) => screen.getByRole('link', { name, exact: true })
  expect(link('学习规划')).toHaveAttribute('href', '#planning')
  expect(link('学习规划')).toHaveTextContent('排程沙盘')
  expect(link('独立复测与复习')).toHaveAttribute('href', '#dialog?panel=training')
  expect(link('工具箱')).toHaveAttribute('href', '#tools')
  expect(link('日历')).toHaveAttribute('href', '/calendar?dt_workspace=math')
  const labels = screen.getAllByRole('link').map(item => item.getAttribute('aria-label'))
  for (const tool of studyTools({ ...access, local: false })) expect(labels).toContain(tool.label)
})
