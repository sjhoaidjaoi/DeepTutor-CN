import { expect, it } from 'vitest'
import {
  INITIAL,
  calendar,
  matches,
  link,
  timeAt,
  advance,
  type Contest,
  type Preferences,
} from '@/components/student/contests/model'

const contest: Contest = {
  id: 'alg',
  title: '校园算法挑战',
  summary: '样题',
  tags: ['编程'],
  majors: ['计算机'],
  url: 'https://contest.example.edu/',
  deadline: '2027-04-10',
  open: '2027-04-02',
  date: '2027-04-20',
}
const subscribed: Preferences = { ...INITIAL, major: '计算机科学与技术', stars: [contest.id] }
const at = (day: string) => Date.parse('2027-04-' + day + 'T09:00:00+08:00')
it('recommends by study field and interests, retaining open contests', () => {
  expect(matches(contest, subscribed)).toContain('计算机')
  expect(matches(contest, { ...INITIAL, major: '食品科学' })).toEqual([])
  expect(matches(contest, { ...INITIAL, interests: ['编程'] })).toEqual(['编程'])
  expect(matches({ ...contest, majors: [] }, INITIAL)).toContain('不限专业')
})
it('keeps deadlines in China time, skips invalid dates and untrusted links', () => {
  expect(timeAt('2027-02-29')).toBeNull()
  expect(timeAt('2027-03-10T10:00')).toBeNull()
  expect(timeAt('2027-04-10', true)).toBe(Date.parse('2027-04-10T15:59:59Z'))
  expect(timeAt('2027-04-10T02:00:00Z')).toBe(Date.parse('2027-04-10T10:00:00+08:00'))
  expect(link('javascript:alert(1)')).toBeUndefined()
  expect(link('https://a@b.invalid')).toBeUndefined()
  expect(link(contest.url)).toEqual(contest.url)
})
it('does not repeat notifications and catches the nearest deadline when the student returns', () => {
  const initial = advance(subscribed, [contest], at('01'))
  expect(initial.mail).toHaveLength(1)
  const registered = advance(initial, [contest], at('02'))
  expect(registered.mail[0].text).toMatch(/报名.*开始/)
  const late = advance(registered, [contest], at('08'))
  expect(late.mail.filter(m => m.text.includes('截止'))).toHaveLength(1)
  expect(advance(late, [contest], at('08'))).toBe(late)
  const lastDay = advance(late, [contest], at('10'))
  expect(lastDay.mail).toHaveLength(4)
  expect(advance(lastDay, [contest], at('11'))).toBe(lastDay)
})
it('respects disabled subscriptions, detects changes, results, and reopened deadlines', () => {
  const silent = advance({ ...subscribed, reminders: [] }, [contest], at('01'))
  expect(silent.mail).toHaveLength(0)
  const initial = advance(subscribed, [contest], at('01'))
  const later = { ...contest, deadline: '2027-04-12', rules: '允许跨校组队', result: '已公示' }
  const changed = advance(initial, [later], at('04'))
  expect(changed.mail.some(m => m.text.includes('变更'))).toBe(true)
  expect(changed.mail.some(m => m.text.includes('结果'))).toBe(true)
  expect(advance(changed, [later], at('04'))).toBe(changed)
})
it('does not send unrelated notices, marks private choices and avoids sample alerts', () => {
  expect(advance(INITIAL, [contest], at('01')).mail).toHaveLength(0)
  expect(advance(subscribed, [{ ...contest, demo: true }], at('01')).mail).toHaveLength(0)
})
it('exports escaped and line-folded calendar text with deadline alerts and stable UIDs', () => {
  const data = calendar(
    { ...contest, title: '数学'.repeat(13) + ',\nURL:fake' },
    subscribed.reminders,
    at('01')
  )
  expect(data).toContain('DTSTART;VALUE=DATE:20270410')
  expect(data).toContain('TRIGGER:-P3D')
  expect(data).not.toContain('\r\nURL:fake')
  expect(data.match(/BEGIN:VEVENT/g)).toHaveLength(3)
  expect(data.split('\r\n').every(line => new TextEncoder().encode(line).length <= 75)).toBeTruthy()
  expect(
    calendar({ ...contest, open: undefined, deadline: 'bad', date: undefined }, [], at('01'))
  ).toBe('')
})

it('prunes retired notices only after loading a valid release', () => {
  const first = advance(subscribed, [contest], at('01'))
  expect(advance(first, [], at('02'))).toBe(first)
  const retired = advance(first, [], at('02'), true)
  expect(retired.tracked).toEqual({})
  expect(retired.mail).toEqual(first.mail)
})
it('can pause reminders for one saved contest and leave other calendar alarms intact', () => {
  const muted = { ...subscribed, muted: ['alg'] }
  const next = advance(muted, [contest], at('09'))
  expect(next.mail).toHaveLength(0)
  expect(next.tracked['entry:alg'].level).toBe(1)
  const data = calendar(
    [contest, { ...contest, id: 'other' }],
    muted.reminders,
    at('01'),
    muted.muted
  )
  expect(data.match(/BEGIN:VEVENT/g)).toHaveLength(6)
  expect(data.match(/BEGIN:VALARM/g)).toHaveLength(3)
})

it('does not announce a withdrawn competition as new to a newly subscribed student', () => {
  const item = { ...contest, registrationStatus: 'withdrawn' as const }
  const state = advance(subscribed, [item], at('03'))
  expect(state.mail).toHaveLength(0)
  const restored = advance(state, [contest], at('04'))
  expect(restored.mail.some(m => m.text.includes('变更'))).toBe(true)
})
