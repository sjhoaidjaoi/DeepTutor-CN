import { afterEach, it, expect, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import {
  ClassroomBridge,
  ClassroomEntry,
  ClassroomSeed,
  prepareEntry,
} from '@/components/learning/classroom/ClassroomBridge'
import { Lessons } from '@/components/learning/classroom/Classroom'
import type { CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
const first = { id: 'first', kb: 'k', filename: '教材.pdf', page: 1, digest: 'v1', doubt_id: '' }
const third = { ...first, id: 'third', page: 3 }
const course: Course = {
  course: '课程',
  term: '秋',
  id: 'c1',
  archived: 0,
  revision: 1,
  links: [third, first],
}
const port = { current: course, workspace: '', busy: false, locked: false } as CourseActions
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  vi.unstubAllGlobals()
})

async function load(entry: Parameters<typeof prepareEntry>[1], target = course) {
  vi.mocked(study).mockResolvedValue({ jobs: [], engine: 'ready' })
  render(
    <ClassroomSeed.Provider value={prepareEntry(course, entry)}>
      <Lessons course={target} port={port} />
    </ClassroomSeed.Provider>
  )
  await screen.findByText(/还没有课堂/)
  expect(study).toHaveBeenCalledTimes(1)
  expect(study).toHaveBeenCalledWith('', 'courses/' + target.id + '/classroom', { action: 'list' })
}
it('preselects the exact material page and waits for confirmation', async () => {
  await load({ material: third })
  expect((screen.getByLabelText('参考教材') as HTMLSelectElement).value).toBe('first')
  expect((screen.getByLabelText('参考页') as HTMLSelectElement).value).toBe('3')
  vi.mocked(study).mockImplementationOnce(async (_workspace, _path, payload) => ({
    jobs: [{ ...payload, stage: 'quiz', status: 'succeeded', created: 100, topic: '第三页' }],
  }))
  fireEvent.click(screen.getByText('生成随堂练习'))
  await screen.findByText(/随堂练习已创建/)
  expect(screen.getByRole('region', { name: '本次课堂' }).textContent).toContain('进入课堂')
  expect(study).toHaveBeenLastCalledWith(
    '',
    'courses/c1/classroom',
    expect.objectContaining({ book: 'first', page: 3, action: 'practice' })
  )
})
it('never guesses a source page from a lecture slide', async () => {
  await load({ book: 'first' })
  expect((screen.getByLabelText('参考页') as HTMLSelectElement).value).toBe('')
  expect(screen.getByText('生成随堂练习').hasAttribute('disabled')).toBe(true)
})
it('rejects a stale book, unknown page and mismatched course', async () => {
  expect(prepareEntry(course, { material: { ...third, digest: 'v2' } })).toBeNull()
  expect(prepareEntry(course, { book: 'first', page: 7 })).toBeNull()
  await load({ question: '私有草稿' }, { ...course, id: 'other' })
  expect((screen.getByLabelText('课堂主题') as HTMLTextAreaElement).value).toBe('')
})
it('prefills only a draft and discloses a truncated question', async () => {
  await load({ question: '学'.repeat(220) })
  expect((screen.getByLabelText('课堂主题') as HTMLTextAreaElement).value).toHaveLength(180)
  expect(screen.getByText(/仅带入问题前 180 字/)).toBeTruthy()
})
it('opens only on an explicit action and never puts a question in the URL', () => {
  vi.stubGlobal('location', { origin: 'http://127.0.0.1:19066', hash: '' })
  const close = vi.fn()
  const button = <ClassroomEntry course={course} entry={{ question: '私有问题' }} close={close} />
  const root = render(<ClassroomBridge port={port}>{button}</ClassroomBridge>)
  expect(location.hash).toBe('')
  fireEvent.click(screen.getByText('用此问题生成课堂'))
  expect(location.hash).toBe('classroom')
  expect(close).toHaveBeenCalledOnce()
  for (const patch of [
    { locked: true },
    { workspace: 'team' },
    { current: { ...course, id: 'another' } },
  ]) {
    root.rerender(<ClassroomBridge port={{ ...port, ...patch }}>{button}</ClassroomBridge>)
    expect(screen.queryByText('用此问题生成课堂')).toBeNull()
  }
})

it('restores only the current course draft on return, without storing the question between visits', async () => {
  vi.stubGlobal('location', { origin: 'http://127.0.0.1:19066', hash: '#classroom' })
  vi.mocked(study).mockResolvedValue({ jobs: [], engine: 'ready' })
  const view = (id: string, visible = true) => (
    <ClassroomBridge port={port}>
      {visible && <Lessons key={id} course={{ ...course, id }} port={port} />}
    </ClassroomBridge>
  )
  const root = render(view('first'))
  await screen.findByText(/还没有课堂/)
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: '未发出的草稿' } })
  root.rerender(view('first', false))
  root.rerender(view('other'))
  await screen.findByText(/还没有课堂/)
  expect(screen.getByLabelText('课堂主题')).toHaveValue('')
  root.rerender(view('first'))
  await screen.findByText(/还没有课堂/)
  expect(screen.getByLabelText('课堂主题')).toHaveValue('未发出的草稿')
  expect(
    vi.mocked(study).mock.calls.every(args => (args[2] as { action: string }).action === 'list')
  ).toBe(true)
  root.unmount()
  render(view('first'))
  await screen.findByText(/还没有课堂/)
  expect(screen.getByLabelText('课堂主题')).toHaveValue('')
})
