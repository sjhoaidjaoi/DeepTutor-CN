import { expect, it, vi } from 'vitest'
import { apiFetch } from '@/lib/api'
import { streamLesson } from '@/lib/course-library'

vi.mock('@/lib/api', () => ({ apiFetch: vi.fn() }))
vi.mock('@/lib/workspace-scope', () => ({
  scopedUrl: (path: string, id: string) => path + '?workspace=' + id,
}))

function load(text: string) {
  const bytes = new TextEncoder().encode(text)
  vi.mocked(apiFetch).mockResolvedValueOnce(
    new Response(
      new ReadableStream({
        start(c) {
          for (const b of bytes) c.enqueue(new Uint8Array([b]))
          c.close()
        },
      })
    )
  )
  const calls: string[] = []
  const promise = streamLesson<string>(
    'w1',
    'lesson',
    { action: 'ask' },
    new AbortController().signal,
    t => calls.push(t),
    s => calls.push(s)
  )
  return { calls, promise }
}

it('decodes split Chinese characters, frame boundaries and scoped results', async () => {
  const { calls, promise } = load(
    'data: {"type":"start","task":"检索"}\r\n\r\ndata: {"type":"content","text":"结果"}\n\ndata: {"type":"final","task":"结束"}\n\n'
  )
  expect(await promise).toBe('结束')
  expect(calls).toEqual(['检索', '结果'])
  expect(vi.mocked(apiFetch).mock.calls.at(-1)?.[0]).toContain('/lesson/stream?workspace=w1')
})
it('does not retry truncated or conflicting paid requests', async () => {
  vi.mocked(apiFetch).mockClear()
  await expect(load('data: {"type":"progress","task":"讲解"}\n\n').promise).rejects.toThrow(
    'incomplete'
  )
  await expect(load('data: {"type":"error","status":409}\n\n').promise).rejects.toThrow('409')
  expect(apiFetch).toHaveBeenCalledTimes(2)
})

it('delivers provisional characters and clears a rejected draft', async () => {
  const { calls, promise } = load(
    'data: {"type":"delta","text":"甲"}\n\ndata: {"type":"delta","text":"乙"}\n\ndata: {"type":"discard"}\n\ndata: {"type":"final","task":"更正"}\n\n'
  )
  expect(await promise).toBe('更正')
  expect(calls).toEqual(['甲', '乙', ''])
})
