import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { apiFetch } from '@/lib/api'
import { type Course } from '@/lib/course-library'
import { usePhotoQuestion } from '@/components/learning/practice/PhotoQuestion'

vi.mock('@/lib/api', () => ({ apiFetch: vi.fn() }))

it('continues only the active thread and clears context on a new chat or book change', async () => {
  const course = {
    course: '离散数学', term: '春', id: 'cid', archived: 0, revision: 1,
    photo_available: true,
    links: [{ id: 'a', kb: 'k', filename: 'a.md', page: 1, digest: 'a', doubt_id: '' }],
  } as Course
  const bodies: { continuation?: string }[] = []
  vi.mocked(apiFetch).mockImplementation(async (_, options) => {
    bodies.push(JSON.parse(String(options?.body)))
    const result = { answer: '32条', refs: [], mode: 'general', continuation: 'a'.repeat(32) }
    return new Response(JSON.stringify({ result }) + '\n', {
      headers: { 'content-type': 'application/x-ndjson' },
    })
  })
  const { result, rerender } = renderHook(
    (selected: string) => usePhotoQuestion('', course, selected, false, false, '为什么', vi.fn()),
    { initialProps: '' }
  )
  const ask = () => act(async () => { await result.current.send() })
  await ask()
  await ask()
  expect(bodies[1].continuation).toBe('a'.repeat(32))
  act(() => { window.dispatchEvent(new Event('cn-new-dialog')) })
  await ask()
  expect(bodies[2].continuation).toBeFalsy()
  rerender('a')
  await ask()
  expect(bodies[3].continuation).toBeFalsy()
  rerender('')
  await ask()
  expect(bodies[4].continuation).toBeFalsy()
})
