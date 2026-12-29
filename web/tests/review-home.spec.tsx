import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { initI18n } from '@/i18n/init'
import { ReviewHome } from '@/components/learning/practice/ReviewHome'
import { HomeSurface } from '@/components/learning/practice/toolNavigation'
import { study, type Execution } from '@/lib/course-library'
import * as api from '@/lib/practice-api'

vi.mock('next/navigation', () => ({
  usePathname: () => '/learning/practice',
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams('dt_workspace=class'),
}))
vi.mock('@/lib/cn-study-api', () => ({ courseQuestions: async () => [] }))
vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/learning/practice/LiveLesson', () => ({
  LiveLesson: () => <input aria-label="课程对话草稿" />,
}))
vi.mock('@/components/learning/practice/CourseTraining', () => ({
  CourseTraining: () => <div>原训练会话</div>,
}))
vi.mock('@/components/learning/practice/PracticeInsights', () => ({
  PracticeInsights: () => <div>复习统计图</div>,
}))
vi.mock('@/components/common/MarkdownRenderer', () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}))
vi.mock('@/lib/practice-api', async original => ({
  ...(await original<typeof api>()),
  getPracticeSummary: vi.fn(),
  getPracticeQueue: vi.fn(),
  getPracticeQuestion: vi.fn(),
}))

initI18n('en')
const summary = {
  total: 50,
  due: 26,
  reviewed_today: 4,
  overdue: 2,
  mistakes: 5,
  next_due_at: null,
  day_end: 100,
  timezone: 'UTC',
}
const question = {
  entry: {
    id: 8,
    question: '第三章测试题',
    question_type: 'single_choice',
    options: { A: '甲', B: '乙' },
    correct_answer: 'A',
    explanation: '秘密解析',
  },
  content_workspace_id: 'other',
  state: { version: 1 },
} as unknown as api.PracticeQuestion
const counts = vi.mocked(api.getPracticeSummary)
const queue = vi.mocked(api.getPracticeQueue)
const turn = vi.mocked(api.getPracticeQuestion)
beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_CN_CHAT_HOME', '1')
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  counts.mockResolvedValue(summary)
  queue.mockResolvedValue([question])
  turn.mockResolvedValue(question)
})
afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
  vi.resetAllMocks()
})
function mount(state?: Execution['state'], drafts = 1, empty = false) {
  vi.mocked(study).mockImplementation(async (_scope, path) => {
    if (path === 'courses')
      return {
        libraries: {},
        courses: empty
          ? []
          : [
              {
                id: 'c',
                course: '算法',
                term: '秋',
                revision: 1,
                links: [],
                archived: 0,
                timed_attempt: state === 'paused' || state === 'running',
              },
            ],
      }
    if (path.endsWith('/progress'))
      return {
        needs_retest: state ? 5 : 0,
        needs_review: 0,
        queue: state ? { state, remaining: 3 } : null,
      }
    if (path === 'student/next')
      return { drafts, revisions: 0, deadline: { name: '期末考试', at: '2027-05-01' } }
    throw Error('unexpected: ' + path)
  })
  render(
    <HomeSurface.Provider value>
      <ReviewHome />
    </HomeSurface.Provider>
  )
}
const nav = async () => within(await screen.findByRole('navigation', { name: '接下来做什么' }))
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
it('shows only the due total and batch limit, keeps deadlines visible and preserves drafts on exit', async () => {
  mount('ready')
  const card = await nav()
  expect(card.getByText(/到期 26 题，本组最多 20 题/)).toBeVisible()
  expect(await card.findByText(/还有 2 项/)).toBeVisible()
  expect(card.getByText('期末考试')).toBeVisible()
  expect(queue).not.toHaveBeenCalled()
  expect(turn).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('课程对话草稿'), { target: { value: '别丢失' } })
  click("Start today's review")
  expect(await screen.findByText('第三章测试题')).toBeVisible()
  expect(screen.queryByText('秘密解析')).toBeNull()
  expect(turn).toHaveBeenCalledWith(8, 'other')
  expect(queue).toHaveBeenCalledOnce()
  counts.mockResolvedValue({ ...summary, due: 25 })
  fireEvent.click(screen.getByRole('dialog').querySelector('button')!)
  await card.findByText(/到期 25 题/)
  expect(screen.getByLabelText('课程对话草稿')).toHaveValue('别丢失')
})
it.each(['running', 'paused'] as const)(
  'returns to %s training without requesting a review queue',
  async state => {
    mount(state)
    fireEvent.click(await screen.findByRole('button', { name: '返回当前训练' }))
    expect(await screen.findByRole('dialog', { name: '复习规划' })).toBeVisible()
    expect(screen.getByText('原训练会话')).toBeVisible()
    expect(queue).not.toHaveBeenCalled()
  }
)
it('prioritizes the saved plan over the exam, without starting a timer', async () => {
  counts.mockResolvedValue({ ...summary, due: 0 })
  mount('ready')
  const card = await nav()
  fireEvent.click(await card.findByRole('button', { name: '查看复习计划' }))
  expect(await screen.findByRole('dialog', { name: '复习规划' })).toBeVisible()
  expect(queue).not.toHaveBeenCalled()
})
it('links to an existing paper when there are no reviews or plans', async () => {
  counts.mockResolvedValue({ ...summary, due: 0 })
  mount()
  expect(await (await nav()).findByRole('link', { name: '继续作答' })).toHaveAttribute(
    'href',
    '#exams'
  )
})
it('offers the question bank even without a course or tasks', async () => {
  counts.mockResolvedValue({ ...summary, due: 0 })
  mount(undefined, 0, true)
  fireEvent.click(await screen.findByRole('button', { name: '查看题库' }))
  expect(await screen.findByRole('dialog', { name: '题库与今日复习' })).toBeVisible()
  const start = screen.getByRole('button', { name: "Start today's review" })
  expect(start).toBeDisabled()
  expect(start).toHaveAccessibleDescription(/caught up/i)
  expect(queue).not.toHaveBeenCalled()
})
it('shows retry instead of zero and handles a stale empty queue', async () => {
  counts.mockRejectedValueOnce(new Error('offline'))
  queue.mockResolvedValue([])
  mount(undefined, 0)
  const card = await nav()
  expect(card.getByRole('alert')).toHaveTextContent('暂时无法读取复习数量')
  fireEvent.click(card.getByRole('button', { name: 'Retry' }))
  await card.findByText(/到期 26 题/)
  counts.mockResolvedValue({ ...summary, due: 0 })
  await act(async () => {
    click("Start today's review")
  })
  expect(card.queryByText(/到期 26 题/)).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(turn).not.toHaveBeenCalled()
})

it('opens a compact bank, preserves import and analytics, and uses only one practice session', async () => {
  mount()
  await nav()
  click('题库与今日复习')
  const panel = within(await screen.findByRole('dialog', { name: '题库与今日复习' }))
  expect(panel.queryByRole('heading', { level: 1 })).toBeNull()
  expect(panel.getByRole('link', { name: /Manage question bank/ })).toHaveAttribute(
    'href',
    '/space/questions?dt_workspace=class'
  )
  fireEvent.click(panel.getByText('Practice analytics'))
  expect(panel.getByText('复习统计图')).toBeVisible()
  fireEvent.click(panel.getByRole('button', { name: 'Import questions' }))
  expect(panel.getByRole('combobox', { name: 'Import into' })).toBeVisible()
  fireEvent.click(panel.getByRole('button', { name: 'Close import' }))
  fireEvent.click(panel.getByRole('button', { name: "Start today's review" }))
  const heading = await screen.findByRole('heading', { name: '第三章测试题' })
  expect(heading).toHaveFocus()
  expect(queue).toHaveBeenCalledOnce()
  expect(turn).toHaveBeenCalledOnce()
  await act(async () => { click('Back to practice') })
  expect(panel.getByRole('button', { name: "Start today's review" })).toHaveFocus()
  expect(panel.getByRole('heading', { name: "Today's review" })).toBeVisible()
})
it('cancels a slow bank launch when the panel closes', async () => {
  let resolve!: (result: api.PracticeQuestion[]) => void
  queue.mockReturnValueOnce(
    new Promise(finish => {
      resolve = finish
    })
  )
  mount()
  await nav()
  click('题库与今日复习')
  const panel = within(await screen.findByRole('dialog'))
  fireEvent.click(panel.getByRole('button', { name: "Start today's review" }))
  fireEvent.click(panel.getByRole('button', { name: '关闭面板' }))
  await act(async () => {
    resolve([question])
  })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(turn).not.toHaveBeenCalled()
})
it('does not allow a second session while training is paused', async () => {
  mount('paused')
  await screen.findByText('返回当前训练')
  click('题库与今日复习')
  const panel = within(await screen.findByRole('dialog'))
  expect(panel.getByRole('button', { name: "Start today's review" })).toBeDisabled()
  expect(panel.getByText(/请先结束当前训练/)).toBeVisible()
  expect(queue).not.toHaveBeenCalled()
})
