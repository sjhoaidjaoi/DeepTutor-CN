import { afterEach, it, expect, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { Lessons } from '@/components/learning/classroom/Classroom'
import type { CourseActions } from '@/components/learning/practice/materialActions'
import { study, type Course } from '@/lib/course-library'

vi.mock('@/lib/course-library', () => ({ study: vi.fn() }))
vi.mock('@/components/student/shared', async () => {
  const { useState } = await import('react')
  return { useSection: (_key: string, initial: unknown) => useState(initial) }
})
const course: Course = { id: 'c1', course: '课程', term: '春', revision: 1, archived: 0, links: [] }
const port = { workspace: '' } as CourseActions
const job = {
  request: 'target',
  topic: '本节课',
  status: 'queued',
  book: '',
  page: 0,
  stage: null,
  created: Date.now() / 1000,
  progress: 0,
}
const older = { ...job, topic: '历史', request: 'old', status: 'succeeded', stage: 'other' }
const ready = { ...job, status: 'succeeded', stage: 'correct' }
const result = () => within(screen.getByRole('region', { name: '本次课堂' }))
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.resetAllMocks()
})
async function tick(ms = 4500) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}
async function mount() {
  vi.useFakeTimers()
  await act(async () => {
    render(<Lessons course={course} port={port} />)
  })
}
it('submits once, follows the request through queue, preview and completion', async () => {
  vi.spyOn(crypto, 'randomUUID').mockReturnValue('target' as ReturnType<typeof crypto.randomUUID>)
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs: [older], engine: 'ready' })
    .mockResolvedValueOnce({ jobs: [older, job] })
    .mockResolvedValueOnce({
      jobs: [older, { ...job, status: 'running', progress: 37, stage: 'partial' }],
    })
    .mockResolvedValueOnce({ jobs: [older, ready] })
  await mount()
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: '本节课' } })
  const form = screen.getByRole('form')
  await act(async () => {
    fireEvent.submit(form)
    fireEvent.submit(form)
  })
  expect(study).toHaveBeenCalledTimes(2)
  expect(result().getByText('等待生成')).toBeTruthy()
  expect(result().queryByText('进入课堂')).toBeNull()
  await tick()
  expect(result().getByText('37%')).toBeTruthy()
  fireEvent.click(result().getByText('预览已生成内容'))
  await tick(9000)
  expect(study).toHaveBeenCalledTimes(3)
  fireEvent.click(screen.getByText('← 我的课堂'))
  await tick()
  expect(study).toHaveBeenLastCalledWith('', 'courses/c1/classroom', {
    action: 'refresh',
    request: 'target',
  })
  fireEvent.click(result().getByText('进入课堂'))
  expect(screen.getByTitle('OpenMAIC 互动课堂').getAttribute('src')).toMatch(/\/correct$/)
})
it('pauses after an outage and manually checks only the interrupted job', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs: [job], engine: 'ready' })
    .mockRejectedValueOnce(new Error('502'))
    .mockResolvedValueOnce({ jobs: [ready] })
  await mount()
  await tick()
  await tick(12000)
  expect(study).toHaveBeenCalledTimes(2)
  await act(async () => {
    fireEvent.click(result().getByText('检查本次记录'))
  })
  expect(result().getByText('进入课堂')).toBeTruthy()
  expect(study).toHaveBeenCalledTimes(3)
})
it('keeps older jobs manually queryable without automatic creation', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs: [{ ...job, created: 1 }], engine: 'ready' })
    .mockResolvedValueOnce({ jobs: [ready] })
  await mount()
  await tick(10000)
  expect(study).toHaveBeenCalledTimes(1)
  await act(async () => {
    fireEvent.click(screen.getByText('查询进度'))
  })
  expect(study).toHaveBeenLastCalledWith('', 'courses/c1/classroom', {
    action: 'refresh',
    request: 'target',
  })
  expect(result().getByText('进入课堂')).toBeTruthy()
})
it('checks history without resubmitting after a lost response', async () => {
  vi.mocked(study)
    .mockResolvedValueOnce({ jobs: [], engine: 'ready' })
    .mockRejectedValueOnce(new Error('502'))
    .mockResolvedValueOnce({ jobs: [older], engine: 'ready' })
  await mount()
  fireEvent.change(screen.getByLabelText('课堂主题'), { target: { value: '本节课' } })
  await act(async () => {
    fireEvent.click(screen.getByText('生成课堂'))
  })
  expect(result().getByText(/提交未确认/)).toBeTruthy()
  await act(async () => {
    fireEvent.click(result().getByText('检查本次记录'))
  })
  expect(study).toHaveBeenLastCalledWith('', 'courses/c1/classroom', { action: 'list' })
  expect(result().queryByText('进入课堂')).toBeNull()
  await tick(10000)
  expect(study).toHaveBeenCalledTimes(3)
})
