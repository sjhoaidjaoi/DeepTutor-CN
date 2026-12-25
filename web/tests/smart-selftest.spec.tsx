import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, cleanup, render, screen, waitFor } from '@testing-library/react'
import SmartTest from '@/components/learning/closebook/SmartTest'
import { checklist } from '@/components/learning/closebook/Recall'
import { CurrentDialog, type CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/learning/practice/StudyChat', () => ({ displayName: (text: string) => text }))
const course: Course = {
  course: '课程',
  term: '秋',
  id: 'cid',
  archived: 0,
  revision: 1,
  links: [{ id: 'book', filename: '课本.md', kb: 'kb', digest: 'v1', page: 1, doubt_id: '' }],
}
const port: CourseActions = {
  workspace: 'space',
  current: course,
  courses: [course],
  busy: false,
  locked: false,
  pick: vi.fn(),
  reload: vi.fn(),
  open: vi.fn(),
}
const fresh = { book: 'book', revision: '', history: [], size: 1, feedback: [] }
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  history.replaceState(null, '', '#closebook')
})

it('requires a scoped book and never starts a second paper on a failed submit', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce(fresh)
    .mockResolvedValueOnce({
      ...fresh,
      revision: 'r1',
      mode: 'first',
      questions: [{ prompt: '____指的是某一个概念。', choices: [], page: 1 }],
    })
    .mockRejectedValueOnce(new Error('409'))
  render(<SmartTest port={port} active />)
  fireEvent.click(await screen.findByText('生成并开始'))
  fireEvent.change(await screen.findByLabelText('填空答案'), { target: { value: '概念' } })
  expect(button('下一题').disabled).toBe(true)
  fireEvent.click(screen.getByText('有点把握'))
  fireEvent.click(button('交卷并批改'))
  await screen.findByRole('alert')
  expect(study).toHaveBeenLastCalledWith('space', 'courses/cid/self-test', {
    action: 'submit',
    book: 'book',
    revision: 'r1',
    answers: [{ text: '概念', confidence: 1 }],
  })
  expect(screen.queryByText('生成并开始')).toBeNull()
})
it('hands a draft to the correct course and book only', async () => {
  const prepare = vi.fn()
  vi.mocked(study).mockResolvedValue({
    ...fresh,
    history: [{ at: 42, mode: 'first', count: 1, correct: 0 }],
    feedback: [
      { quote: '贴现率是一个例子。', answer: '贴现率', correct: false, confidence: 2, page: 1 },
    ],
  })
  const ui = (workspace: string) => (
    <CurrentDialog.Provider value={{ workspace, course, prepare }}>
      <SmartTest port={port} active />
    </CurrentDialog.Provider>
  )
  const view = render(ui('other'))
  await screen.findByText('很确定却答错')
  expect(screen.queryByText('带入课程对话')).toBeNull()
  view.rerender(ui('space'))
  fireEvent.click(button('带入课程对话'))
  expect(prepare).toHaveBeenCalledWith('book', expect.stringContaining('贴现率'))
})
it('does not silently replace a revoked selection or use an archived course', async () => {
  history.replaceState(null, '', '#closebook?book=stale')
  render(<SmartTest port={port} active />)
  await waitFor(() => expect(screen.getByRole('alert').textContent).toMatch(/未关联/))
  expect(study).not.toHaveBeenCalled()
})
it('offers an upload path without a readable book', () => {
  render(<SmartTest port={{ ...port, current: { ...course, links: [] } }} active />)
  expect(screen.getByText('去上传教材').getAttribute('href')).toBe('#resources')
  expect(study).not.toHaveBeenCalled()
})

const report = {
  ...fresh,
  revision: 'r5',
  history: [{ at: 42, mode: 'first', count: 4, correct: 2 }],
  feedback: ['苹果', '梨子', '橘子', '桃子'].map((answer, i) => ({
    answer,
    quote: answer + '是一种水果。',
    correct: i % 2 === 1,
    confidence: [2, 1, 0, 2][i],
    page: i + 1,
    unit: '段',
  })),
}
it('filters all four combinations without changing the student history', async () => {
  vi.mocked(study).mockResolvedValue(report)
  render(<SmartTest port={port} active />)
  await screen.findByText('把握度与结果')
  for (const [i, name] of ['确定却错', '犹豫答对', '犹豫答错', '确定答对'].entries()) {
    fireEvent.click(screen.getByText(name))
    expect(screen.getAllByRole('article')).toHaveLength(1)
    expect(screen.getByRole('article').textContent).toContain(report.feedback[i].answer)
  }
  fireEvent.click(button('全部 4 题'))
  expect(screen.getAllByRole('article')).toHaveLength(4)
  expect(study).toHaveBeenCalledTimes(1)
})
it('does not give hints for a mixed report with a delayed task', async () => {
  vi.mocked(study).mockResolvedValue({ ...report, blind: true })
  render(<SmartTest port={port} active />)
  await screen.findByText('到了隔日复测时间')
  expect(screen.queryByText('合卷回想')).toBeNull()
  expect(screen.queryByText(/苹果/)).toBeNull()
})
it('does not keep a previous analysis on screen when changing book or losing access', async () => {
  vi.mocked(study).mockResolvedValueOnce(report).mockRejectedValueOnce(new Error('410'))
  const view = render(<SmartTest port={port} active />)
  await screen.findByText('把握度与结果')
  view.rerender(<SmartTest port={{ ...port, current: { ...course, revision: 2 } }} active />)
  await screen.findByRole('alert')
  expect(screen.queryByText('合卷回想')).toBeNull()
  expect(screen.queryByText(/苹果/)).toBeNull()
})
it('exports tasks and page numbers without book content or answers', () => {
  const task = {
    label: '秘密',
    reason: '秘密',
    minutes: 3,
    page: 5,
    unit: '页',
    due: false,
    wrong: true,
    next_at: 1730000000000,
  }
  const text = checklist({
    budget: 3,
    spent: 0,
    minutes: 3,
    scheduled: [task],
    deferred: [{ ...task, unit: '秘密' }],
    waiting: [task],
  })
  expect(text).not.toContain('秘密')
  expect(text).toContain('第 5 页')
  expect(text).toContain('等待复测')
})
