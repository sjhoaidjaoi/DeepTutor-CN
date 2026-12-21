import { expect, it, vi, afterEach } from 'vitest'
import { fireEvent, render, screen, cleanup } from '@testing-library/react'
import {
  add,
  bank,
  empty,
  restore,
  save,
  schedule,
  correctMiss,
  counter,
  DAY,
  due,
} from '@/components/learning/closebook/engine'
import CloseBook from '@/components/learning/closebook/CloseBook'
import { toolFromHash } from '@/components/learning/practice/toolNavigation'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})
const attempt = (choice: number, confidence = 2, at = 100) => ({ choice, confidence, at })

it('keeps both the home panel and legacy tools addressable', () => {
  expect(toolFromHash('#closebook')).toBe('closebook')
  expect(toolFromHash('#notes')).toBe('notes')
  expect(toolFromHash('#__proto__')).toBe('')
})

const results = [
  ['40%', '60%', '60%'],
  ['13.33%', '22.22%', '6.67%'],
  ['36%', '51%', '64%'],
]
const alternate = [
  [80, 80, 75],
  [16, 25, 9],
  [32, 42, 48],
]
bank.forEach((group, t) =>
  group.forEach((q, p) => {
    it(
      'matches the hand-counted sample, unique distractors and reverse question ' + t + '/' + p,
      () => {
        expect(q.marks).toHaveLength(100)
        expect(new Set(q.choices.map(c => c.value)).size).toBe(4)
        expect(q.choices[q.correct].value).toBe(results[t][p])
        expect(q.choices.every(c => c.reason && c.math)).toBe(true)
        for (const v of q.views) expect(v.match.every(k => v.space.includes(k))).toBe(true)
        const v = q.views[0]
        const n = q.marks.filter(x => v.match.includes(x)).length
        const total = q.marks.filter(x => v.space.includes(x)).length
        expect(+((100 * n) / total).toFixed(2) + '%').toBe(results[t][p])
        expect(counter(t, p).answer).toBe(alternate[t][p])
      }
    )
  })
)

it('rejects edits, skipped phases, invalid values and future attempts', () => {
  const h = add(empty(), 0, 0, attempt(1, 0))
  expect(() => add(h, 0, 0, attempt(2))).toThrow()
  expect(() => add(h, 1, 1, attempt(2))).toThrow()
  for (const a of [
    attempt(-1),
    attempt(4),
    attempt(2, 3),
    attempt(2, 1.2),
    attempt(2, 1, 0),
    attempt(2, 1, 101),
    { ...attempt(0), correction: 80 },
  ]) {
    expect(() => restore(save([[a], [], []]), 100)).toThrow()
  }
  for (const s of ['null', '{}', '[]', 'not json', save([[], []])])
    expect(() => restore(s, 100)).toThrow()
  expect(restore(save(h), 110)).toEqual(h)
})
it('distinguishes an immediate check, an assisted correction and the full 24h gate', () => {
  const h = add(add(empty(), 0, 0, attempt(0)), 0, 1, attempt(1, 1, 250))
  expect(due(h[0])).toBe(DAY + 250)
  expect(schedule(h, 6, 300).ready[0].action).toBe('反向订正')
  expect(() => correctMiss(h, 0, 1, 10)).toThrow()
  const fixed = correctMiss(h, 0, 1, 80)
  expect(h[0][1].correction).toBeUndefined()
  expect(restore(save(fixed), 300)).toEqual(fixed)
  expect(schedule(fixed, 10, DAY + 249).waiting).toHaveLength(1)
  expect(() => add(fixed, 0, 2, attempt(3, 2, DAY + 249))).toThrow()
  expect(schedule(fixed, 10, DAY + 250).ready[0].p).toBe(2)
  const passed = add(fixed, 0, 2, attempt(3, 2, DAY + 250))
  expect(schedule(passed, 10, DAY + 251).ready.every(task => task.t !== 0)).toBe(true)
  expect(() => correctMiss(passed, 0, 2, 75)).toThrow()
})
it('prioritizes confident errors, accounts for deferred work and never overbooks', () => {
  const h = add(add(add(empty(), 0, 0, attempt(2, 0)), 1, 0, attempt(1, 2)), 2, 0, attempt(0, 1))
  expect(schedule(h, 6, 110).ready.map(x => x.t)).toEqual([1])
  expect(schedule(h, 3, 110).ready[0].t).toBe(2)
  for (let m = 0; m <= 15; m++) {
    const { ready, later, left } = schedule(h, m, 110)
    expect(left).toBeGreaterThanOrEqual(0)
    expect(ready.reduce((n, t) => n + t.minutes, left)).toBe(m)
    expect(new Set([...ready, ...later].map(x => x.t)).size).toBe(3)
  }
})
it('requires a judgment, guards the initial attempt and leaves AI sending to the student', () => {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  const ask = vi.fn()
  render(<CloseBook ask={ask} />)
  const submit = screen.getByRole('button', { name: '查看判断' }) as HTMLButtonElement
  expect(submit.disabled).toBe(true)
  fireEvent.click(screen.getAllByRole('radio')[0])
  expect(submit.disabled).toBe(true)
  fireEvent.click(screen.getByText('很确定'))
  fireEvent.click(submit)
  expect(screen.getByText('很确定，却选错了')).toBeTruthy()
  expect(ask).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('带到课程对话'))
  expect(ask.mock.calls[0][0]).toContain('80%')
  expect(ask.mock.calls[0][0]).toContain('40%')
  fireEvent.click(screen.getByText('换题验证'))
  expect(screen.queryByText('带到课程对话')).toBeNull()
  expect(screen.getByText('先独立判断，交卷后再展开图解。')).toBeTruthy()
})
