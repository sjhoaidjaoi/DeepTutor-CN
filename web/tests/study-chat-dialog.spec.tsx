import { useState } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { courseBooks } from '@/components/learning/practice/TextbookMenu'
import { HomeDialog } from '@/components/learning/practice/HomeDialog'
import { study, streamLesson } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn(), streamLesson: vi.fn() }))
vi.mock('@/components/learning/practice/StudyNext', () => ({ StudyNext: () => null }))
const course = {
  id: 'c',
  course: '算法',
  term: '秋',
  revision: 1,
  archived: 0,
  dialog_model: 'test',
  links: [{ id: 'r', filename: '讲义.md', kb: 'k', page: 1, digest: 'd', doubt_id: '' }],
}
const read = vi.fn()
const upload = vi.fn()
const answer = { question: '你好', answer: '欢迎提问', roles: ['对话'], refs: [], model: 'test' }
const stream = vi.mocked(streamLesson)
function Demo({ multi = false }: { multi?: boolean }) {
  const [draft, setDraft] = useState('')
  const [busy, block] = useState(false)
  return (
    <HomeDialog
      course={
        multi
          ? {
              ...course,
              dialog_models: { conversation: 'doubao-test', reasoning: 'deepseek-test' },
            }
          : course
      }
      workspace="w"
      draft={draft}
      setDraft={setDraft}
      busy={busy}
      block={block}
      upload={upload}
      read={read}
      notice=""
    />
  )
}
afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.clearAllMocks()
})
async function ask(text: string) {
  await waitFor(() => expect(screen.getByLabelText('向课程提问')).toBeEnabled())
  fireEvent.change(screen.getByLabelText('向课程提问'), { target: { value: text } })
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }))
  })
}

it('starts online without course data, preserves context and restores after reload', async () => {
  stream.mockResolvedValue(answer)
  const view = render(<Demo />)
  await ask('你好')
  await screen.findByText('欢迎提问')
  expect(stream.mock.calls[0][2]).toMatchObject({ textbook_ids: [], revision: 0 })
  const previous = stream.mock.calls[0][2] as { ident: string }
  view.unmount()
  vi.mocked(study).mockResolvedValue({ turns: [answer], revision: 1, items: [] })
  render(<Demo />)
  await screen.findByText('欢迎提问')
  await ask('上一句')
  await waitFor(() => expect(screen.getAllByText('欢迎提问')).toHaveLength(2))
  expect(stream.mock.calls[1][2]).toMatchObject({ revision: 1, ident: previous.ident })
  fireEvent.click(screen.getByRole('button', { name: '新对话' }))
  expect(screen.queryByText('欢迎提问')).toBeNull()
})

it('requires explicit material selection and allows switching back', async () => {
  stream.mockResolvedValue(answer)
  render(<Demo />)
  await waitFor(() => expect(screen.getByLabelText('智能模式')).toBeEnabled())
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('checkbox'))
  await ask('你好')
  await screen.findByText('欢迎提问')
  expect(stream.mock.calls[0][2]).toMatchObject({ textbook_ids: ['r'] })
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('checkbox'))
  await ask('继续')
  await waitFor(() => expect(screen.getAllByText('欢迎提问')).toHaveLength(2))
  expect(stream.mock.calls[1][2]).toMatchObject({ textbook_ids: [] })
  fireEvent.click(screen.getByText('教材自测'))
  expect(read).toHaveBeenCalled()
})

it('recovers draft on limit and avoids double submit', async () => {
  render(<Demo />)
  stream.mockRejectedValueOnce(new Error('429'))
  await ask('需要答案')
  expect(await screen.findByRole('alert')).toHaveTextContent('模型额度')
  expect(screen.getByLabelText('向课程提问')).toHaveValue('需要答案')
  expect(stream).toHaveBeenCalledTimes(1)
})

it('automatically requests multiple models and shows the actual audit trail', async () => {
  stream.mockResolvedValue({
    ...answer,
    shared: true,
    roles: ['数学', '核验'],
    model: 'qwen-test',
    trace: [
      { role: '数学', model: 'deepseek-test', elapsed_ms: 1100 },
      { role: '核验', model: 'qwen-test', elapsed_ms: 800 },
    ],
  })
  render(<Demo multi />)
  await ask('解方程')
  await screen.findByText(/跨模型复核/)
  expect(stream.mock.calls[0][2]).toMatchObject({ textbook_ids: [] })
  expect(screen.getByText(/DeepSeek → 通义千问/)).toBeInTheDocument()
  expect(screen.getByText(/deepseek-test/)).toHaveTextContent('1.10 秒')
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('checkbox'))
  await ask('答案')
  expect(stream.mock.calls[1][2]).toMatchObject({ textbook_ids: ['r'] })
})

it('leaves routing to the server and shows recovery without a fictitious model', async () => {
  stream.mockResolvedValue({
    ...answer,
    model: 'qwen-test',
    trace: [{ role: '对话', model: 'qwen-test', fallback_from: 'doubao-test', elapsed_ms: 1750 }],
  })
  render(<Demo multi />)
  await waitFor(() => expect(screen.getByLabelText('智能模式')).toBeEnabled())
  fireEvent.click(screen.getByLabelText('智能模式'))
  expect(screen.queryByText('仅用通义千问')).toBeNull()
  expect(screen.queryByText('通用模式')).toBeNull()
  expect(screen.queryByText('仅教材模式')).toBeNull()
  await ask('你好')
  expect(stream.mock.calls[0][2]).not.toHaveProperty('strategy')
  expect(stream.mock.calls[0][2]).not.toHaveProperty('explain')
  await screen.findByText('已切换备用模型')
  expect(screen.queryByText(/跨模型复核/)).toBeNull()
})

it('renders automatic guides without manual model controls', async () => {
  stream.mockResolvedValueOnce({
    ...answer,
    shared: true,
    roles: ['教学', '通俗讲解'],
    guide: {
      intuition: '从天平开始想。',
      why: '两边同时改变才能平衡。',
      check: '你能代回去验证吗？',
    },
  })
  render(<Demo multi />)
  await ask('解释移项')
  expect(stream.mock.calls[0][2]).toMatchObject({ textbook_ids: [] })
  await screen.findByText('从天平开始想。')
  expect(screen.getByText('欢迎提问')).toBeInTheDocument()
  expect(screen.getByText(/你能代回去验证吗/)).toBeInTheDocument()
  fireEvent.click(screen.getByLabelText('智能模式'))
  expect(screen.queryByRole('button', { name: /通俗讲解/ })).toBeNull()
  stream.mockResolvedValueOnce({ ...answer, shared: true })
  await ask('第二题')
  expect(stream.mock.calls[1][2]).toMatchObject({ textbook_ids: [] })
})

it('keeps the original if the student aide could not finish and hides the switch with sources', async () => {
  stream.mockResolvedValueOnce({ ...answer, shared: true, guide_status: 'unavailable' })
  render(<Demo multi />)
  await ask('解释原因')
  await screen.findByText(/豆包讲解暂不可用/)
  expect(screen.getByText('欢迎提问')).toBeInTheDocument()
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('checkbox'))
  expect(screen.queryByRole('button', { name: /通俗讲解/ })).toBeNull()
  stream.mockResolvedValueOnce(answer)
  await ask('根据课程资料讲解')
  expect(stream.mock.calls[1][2]).toMatchObject({ textbook_ids: ['r'] })
})

it('binds one book across its linked pages, and excludes unavailable documents', () => {
  const page = course.links[0]
  const books = courseBooks({
    ...course,
    links: [
      { ...page, id: 'r2', page: 2 },
      page,
      { ...page, id: 'other', kb: 'other' },
      { ...page, id: 'lost', digest: 'missing', unavailable: true },
    ],
  })
  expect(books).toHaveLength(2)
  expect(books[0]).toMatchObject({ id: 'r', count: 2 })
})

it('keeps textbook selection in the tab, opens outside the composer and can unbind', async () => {
  const view = render(<Demo multi />)
  await waitFor(() => expect(screen.getByLabelText('智能模式')).toBeEnabled())
  fireEvent.click(screen.getByLabelText('智能模式'))
  const panel = screen.getByRole('dialog', { name: '绑定教材' })
  expect(view.container.contains(panel)).toBe(false)
  fireEvent.click(screen.getByRole('checkbox'))
  expect(screen.getByRole('checkbox')).toBeChecked()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByLabelText('智能模式')).toHaveFocus()
  view.unmount()
  render(<Demo multi />)
  await screen.findByLabelText('管理已绑定教材')
  fireEvent.click(screen.getByLabelText('解除全部教材绑定'))
  expect(screen.queryByLabelText('管理已绑定教材')).toBeNull()
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('button', { name: '上传教材' }))
  expect(upload).toHaveBeenCalledOnce()
})

it('marks search misses and makes source evidence easy to find', async () => {
  stream.mockResolvedValueOnce({ ...answer, searched: true })
  render(<Demo multi />)
  await waitFor(() => expect(screen.getByLabelText('智能模式')).toBeEnabled())
  fireEvent.click(screen.getByLabelText('智能模式'))
  fireEvent.click(screen.getByRole('checkbox'))
  await ask('熊猫吃什么')
  await screen.findByText('教材未匹配 · 通用回答')
  stream.mockResolvedValueOnce({
    ...answer,
    searched: true,
    refs: [{ filename: '讲义.md', page: 2, quote: '链式法则' }],
  })
  await ask('解释链式法则')
  await screen.findByText('已参考教材 · 1 处')
  expect(screen.getByText(/第 2 页/)).toBeInTheDocument()
})
