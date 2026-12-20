import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import Contests, { ContestWatch } from '@/components/student/contests'
import {
  INITIAL,
  chinaDay,
  eventBadge,
  eventDate,
  type Contest,
} from '@/components/student/contests/model'
import { StudentProvider } from '@/components/student/shared'

const mock = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ apiFetch: mock }))
afterEach(() => vi.unstubAllGlobals())
const news: Contest = {
  id: 'algs',
  title: '算法能力赛',
  tags: ['编程'],
  majors: ['计算机'],
  summary: '算法训练',
  url: 'https://example.edu/',
}

function api(items: Contest[] = [], preferences = INITIAL) {
  let posts: {
    id: string
    title: string
    contact: string
    contest: string
    created: string
    mine: boolean
  }[] = []
  const writes: Record<string, unknown>[] = []
  mock.mockImplementation((uri: string, init: RequestInit) => {
    const path = new URL(uri, location.href).pathname.split('/').pop()
    if (path === 'desk')
      return Response.json({
        sections: { contests: { data: preferences, revision: 1 } },
        quota: { tasks: [], enabled: false, daily: 0, used: 0, tier: '测试' },
      })
    if (path === 'contests') return Response.json({ items, updated: '2026-01-01T03:30:00Z' })
    if (path === 'save') return Response.json({ revision: 2 })
    if (path === 'teams') {
      if (init.body) {
        const data = JSON.parse(String(init.body))
        writes.push(data)
        posts = data.id ? [] : [{ ...data, mine: true, created: '2026-01-01', id: 'p1' }]
      }
      return Response.json(posts)
    }
    throw new Error('未预期的请求')
  })
  return writes
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const fill = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } })

it('uses official notices with opt-in preferences, opens the inbox, and leaves AI offline', async () => {
  api([news])
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  await screen.findByText(/最近同步/)
  expect(screen.queryByText(news.title)).toBeNull()
  click('偏好与提醒')
  fill('专业', '计算机科学与技术')
  click('保存偏好')
  expect(await screen.findByText(news.title)).toBeVisible()
  click('收藏算法能力赛')
  click('我的收藏')
  click('站内消息 · 1')
  click('查看竞赛')
  expect(screen.getByRole('link', { name: '官方通知' })).toHaveAttribute('href', news.url)
  expect(screen.getByRole('button', { name: '站内消息' })).toBeVisible()
  click('学习助手')
  expect(screen.getByLabelText<HTMLTextAreaElement>('发送内容预览').value).toContain('算法训练')
  expect(screen.getByRole('button', { name: /确认发送/ })).toBeDisabled()
  expect(mock.mock.calls.some(([path]) => path.includes('/assist'))).toBe(false)
})

it('permits a personal deadline, detects reminders, and removes private records', async () => {
  api()
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  await screen.findByText('添加竞赛')
  click('添加竞赛')
  fill('竞赛名称', '私人笔记大赛')
  fill('报名截止日期', chinaDay(Date.now() + 86400000))
  fill('开放报名（选填）', chinaDay(Date.now() + 86400000 * 2))
  click('保存竞赛')
  expect(screen.getByRole('alert')).toHaveTextContent('不能晚于截止日期')
  fill('开放报名（选填）', '')
  click('保存竞赛')
  const card = screen.getByRole('article', { name: '私人笔记大赛' })
  expect(within(card).getByRole('button', { name: '导出日历' })).toBeVisible()
  expect(within(card).queryByText('寻找队友')).toBeNull()
  expect(await screen.findByText(/站内消息 · 1/)).toBeVisible()
  click('删除竞赛')
  click('确认删除')
  expect(screen.queryByText('私人笔记大赛')).toBeNull()
  expect(screen.getByRole('button', { name: '站内消息' })).toBeVisible()
})

it('requires express consent before publishing and supports withdrawal', async () => {
  const writes = api([{ ...news, majors: [] }])
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  await screen.findByText(news.title)
  click('查看详情')
  fireEvent.click(screen.getByText('寻找队友'))
  await screen.findByText(/还没有招募/)
  click('发起组队')
  fill('招募内容', '需要分析数据的队友')
  fill('公开联系代号', '虚拟测试')
  click('确认公开发布')
  expect(writes).toHaveLength(0)
  fireEvent.click(screen.getByLabelText('我同意公开以上内容'))
  click('确认公开发布')
  await screen.findByText('撤下招募')
  expect(writes[0]).toMatchObject({
    title: '需要分析数据的队友',
    contact: '虚拟测试',
    consent: true,
  })
  click('撤下招募')
  click('确认撤下')
  await screen.findByText('已撤下招募')
  expect(writes[1]).toMatchObject({ id: 'p1' })
})

it('can alert outside the contest tab without transmitting student details', async () => {
  const sent = vi.fn()
  vi.stubGlobal(
    'Notification',
    class {
      static permission = 'granted'
      constructor(...args: unknown[]) {
        sent(...args)
      }
    }
  )
  api([{ ...news, majors: [] }], { ...INITIAL, browser: true, school: '学校信息' })
  const open = vi.fn()
  render(
    <StudentProvider>
      <ContestWatch open={open} />
    </StudentProvider>
  )
  await waitFor(() => expect(sent).toHaveBeenCalledTimes(1))
  expect(JSON.stringify(sent.mock.calls)).not.toMatch(/学校信息|算法能力赛/)
  click(/竞赛提醒，未读 1 条/)
  expect(open).toHaveBeenCalledTimes(1)
})

it('distinguishes deadlines from activity dates and does not invent registration status', () => {
  const t = Date.parse('2026-08-12T09:15:00+08:00')
  expect(eventBadge(news, t)).toBe('查看公告')
  expect(eventBadge({ ...news, deadline: '2026-08-20' }, t)).toBe('8 天后截止')
  expect(eventBadge({ ...news, deadline: '2026-08-12' }, t)).toBe('今日截止')
  expect(eventBadge({ ...news, open: '2026-08-15', deadline: '2026-08-20' }, t)).toBe('即将报名')
  expect(eventBadge({ ...news, open: '2026-08-01', deadline: '2026-08-20' }, t)).toBe('报名中')
  expect(eventBadge({ ...news, deadline: '2026-08-11', date: '2026-08-22' }, t)).toBe('报名已截止')
  expect(eventBadge({ ...news, date: '2026-08-11' }, t)).toBe('已结束')
  const dated = {
    ...news,
    published: '2026-08-01T20:30:00Z',
    open: '2026-08-10',
    deadline: '2026-08-30',
  }
  expect(eventDate(dated, true)).toBe('2026-08-02 04:30 发布')
  expect(eventDate(dated, false)).toBe('报名 2026-08-10 至 2026-08-30')
})

it('offers separate news and activity views, sidebar controls and a full-catalogue summary search', async () => {
  api([
    { ...news, organizer: '程序设计社', location: '大学生活动中心', published: '2026-11-01' },
    { ...news, id: 'x', majors: [], title: '公开演讲', summary: '舞台练习' },
  ])
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  await screen.findByText(/最近同步/)
  expect(screen.getByText('共 1 条动态')).toBeVisible()
  expect(screen.queryByText(news.title)).toBeNull()
  click('收起竞赛导航')
  expect(screen.getByRole('button', { name: '展开竞赛导航' })).toHaveAttribute(
    'aria-expanded',
    'false'
  )
  click('展开竞赛导航')
  fill('搜索竞赛', '算法训练')
  click('搜索')
  expect(screen.getByText('2026-11-01 发布')).toBeVisible()
  expect(screen.getByText('程序设计社')).toBeVisible()
  expect(screen.queryByText('公开演讲')).toBeNull()
  click('清空搜索')
  expect(screen.getByText('共 2 条动态')).toBeVisible()
  click('赛事发现')
  expect(screen.getByText('共 2 项赛事')).toBeVisible()
  expect(screen.getByText('大学生活动中心')).toBeVisible()
  fill('搜索竞赛', '未知关键字')
  click('搜索')
  expect(screen.getByText('共 0 项赛事')).toBeVisible()
  click('查看全部竞赛')
  expect(screen.getByText('共 2 项赛事')).toBeVisible()
})

it('expands an encoded contest from the home feed even when not yet recommended', async () => {
  const url = location.href
  try {
    history.replaceState(null, '', '#contests?item=' + encodeURIComponent('campus:校赛#1'))
    api([{ ...news, id: 'campus:校赛#1' }])
    render(
      <StudentProvider>
        <Contests />
      </StudentProvider>
    )
    expect(await screen.findByRole('link', { name: '官方通知' })).toHaveAttribute('href', news.url)
    click('收起详情')
    expect(location.hash).toBe('#contests')
    expect(screen.queryByRole('link', { name: '官方通知' })).toBeNull()
  } finally {
    history.replaceState(null, '', url)
  }
})

it('offers a direct official signup, with updated metadata and no fallback contests', async () => {
  api([{ ...news, majors: [], register: 'https://school.example.edu/apply' }])
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  const link = await screen.findByRole('link', { name: '官方报名' })
  expect(link).toHaveAttribute('href', 'https://school.example.edu/apply')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  expect(screen.queryByText(/教学示例/)).toBeNull()
  click('查看详情')
  expect(screen.getByRole('link', { name: '报名入口' })).toHaveAttribute(
    'href',
    'https://school.example.edu/apply'
  )
})

it('leaves an empty approved catalogue empty and does not insert sample cards', async () => {
  api()
  render(
    <StudentProvider>
      <Contests />
    </StudentProvider>
  )
  await screen.findByText(/暂无已接入的竞赛公告/)
  expect(screen.queryByRole('article')).toBeNull()
  expect(screen.queryByText(/教学示例|演示/)).toBeNull()
})
