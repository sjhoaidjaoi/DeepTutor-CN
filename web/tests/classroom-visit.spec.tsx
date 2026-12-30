import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ClassroomSeed } from '@/components/learning/classroom/ClassroomBridge'
import { Lessons } from '@/components/learning/classroom/Classroom'
import type { CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/student/shared', async () => {
  const { useState } = await import('react')
  return { useSection: (_: string, initial: unknown) => useState(initial) }
})
const course: Course = {
  id: 'math',
  course: '数学',
  term: '春',
  archived: 0,
  revision: 1,
  links: [],
}
const port = { workspace: '' } as CourseActions
const latest = {
  request: 'new',
  topic: '最新课堂',
  status: 'succeeded',
  stage: 'new-stage',
  created: 100,
  opened_ms: null,
}
const last = {
  ...latest,
  request: 'old',
  topic: '上次的课堂',
  stage: 'old-stage',
  opened_ms: 200000,
  created: 10,
}
const jobs = [latest, last]
const call = vi.mocked(study)
afterEach(() => vi.resetAllMocks())

it('only reports a loaded completed player, not a list, a preview or a second load', async () => {
  call.mockResolvedValueOnce({ engine: 'ready', jobs }).mockResolvedValueOnce({ opened_ms: 300000 })
  render(<Lessons course={course} port={port} />)
  const resume = await screen.findByRole('region', { name: '继续学习' })
  expect(resume).toHaveTextContent('上次的课堂')
  expect(screen.getByText('最近创建的可进入课堂').closest('article')).toHaveTextContent('最新课堂')
  fireEvent.click(within(resume).getByRole('button', { name: '继续上次课堂' }))
  const frame = screen.getByTitle('OpenMAIC 互动课堂')
  expect(frame).toHaveAttribute('src', 'http://127.0.0.1:19069/classroom/old-stage')
  expect(call).toHaveBeenCalledTimes(1)
  await act(async () => {
    fireEvent.load(frame)
    fireEvent.load(frame)
  })
  expect(call).toHaveBeenCalledTimes(2)
  expect(call).toHaveBeenLastCalledWith('', 'courses/math/classroom', {
    action: 'opened',
    request: 'old',
    stage: 'old-stage',
  })
})

it('falls back to the list when a stored stage is missing and does not reopen it', async () => {
  call.mockResolvedValueOnce({ engine: 'ready', jobs }).mockRejectedValueOnce(new Error('404'))
  render(<Lessons course={course} port={port} />)
  fireEvent.click(await screen.findByText('继续上次课堂'))
  fireEvent.load(screen.getByTitle('OpenMAIC 互动课堂'))
  expect(await screen.findByText(/这节课堂已失效/)).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('请刷新记录')
  expect(screen.queryByTitle('OpenMAIC 互动课堂')).toBeNull()
  expect(screen.queryByText('继续上次课堂')).toBeNull()
  expect(screen.getByText('进入课堂').closest('article')).toHaveTextContent('最新课堂')
})

it('gives a running job priority and leaves previews out of visit history', async () => {
  const pending = {
    ...latest,
    created: Date.now() / 1000,
    status: 'running',
    stage: 'preview',
    progress: 60,
  }
  call.mockResolvedValueOnce({ engine: 'ready', jobs: [pending, last] })
  render(<Lessons course={course} port={port} />)
  const progress = await screen.findByRole('region', { name: '本次课堂' })
  expect(screen.queryByText('继续上次课堂')).toBeNull()
  fireEvent.click(within(progress).getByText('预览已生成内容'))
  fireEvent.load(screen.getByTitle('OpenMAIC 互动课堂'))
  expect(call).toHaveBeenCalledTimes(1)
})

it('keeps a late visit response out of another course', async () => {
  let finish!: (value: unknown) => void
  call
    .mockResolvedValueOnce({ engine: 'ready', jobs })
    .mockImplementationOnce(
      () =>
        new Promise(r => {
          finish = r
        })
    )
    .mockResolvedValueOnce({ engine: 'ready', jobs: [latest] })
  const { rerender } = render(<Lessons key="math" course={course} port={port} />)
  fireEvent.click(await screen.findByText('继续上次课堂'))
  fireEvent.load(screen.getByTitle('OpenMAIC 互动课堂'))
  rerender(<Lessons key="science" course={{ ...course, id: 'science' }} port={port} />)
  await screen.findByText('进入课堂')
  await act(async () => finish({ opened_ms: 400000 }))
  expect(screen.queryByText('继续上次课堂')).toBeNull()
  expect(screen.queryByText('上次的课堂')).toBeNull()
})


it.each([true,false])('revalidates a home visit against the current list before opening (valid=%s)',async valid=>{
  call.mockResolvedValueOnce({engine:'ready',jobs})
  render(<ClassroomSeed.Provider value={{course:course.id,resume:{...last,stage:valid?last.stage:'stale'}}}>
    <Lessons course={course} port={port}/>
  </ClassroomSeed.Provider>)
  if(valid){
    expect(await screen.findByTitle('OpenMAIC 互动课堂')).toHaveAttribute('src','http://127.0.0.1:19069/classroom/old-stage')
  }else{
    await screen.findByText(/上次课堂已变化/)
    expect(screen.queryByTitle('OpenMAIC 互动课堂')).toBeNull()
  }
  expect(call).toHaveBeenCalledOnce()
  expect(call).toHaveBeenCalledWith('','courses/math/classroom',{action:'list'})
})
