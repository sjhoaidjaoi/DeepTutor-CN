import { expect, test } from 'vitest'
import {
  agendaTime,
  deadlineConflicts,
  parseSchedule,
  propose,
  occurrences,
  type EventRow,
} from '@/components/student/agenda'
import { citation, gpa, grade, tex, type Entry } from '@/components/student/growth-data'

const exam: EventRow = {
  name: '高数',
  kind: '考试',
  at: '2027-01-02T11:00',
  minutes: 90,
  weeks: 1,
  id: 'q',
  place: '',
}
test('repeat course occurrences include the final week', () => {
  const rows = parseSchedule('\uFEFF课程名,日期,时刻,分钟,周数,地址\n英语,2027-01-01,09:00,45,16,A')
  expect(occurrences(rows)).toHaveLength(16)
  expect(occurrences(rows).at(-1)?.at).toBe('2027-04-16T09:00')
})
test.each([
  'a,2027-02-31,09:00,60,1,A',
  'b,2027-02-02,12:60,60,1',
  'c,2027-02-20,09:00,60,0',
  'a,2027-02-12,10:00,900,15,B',
])('reject partial/bad imports %s', line => {
  expect(() => parseSchedule('英语,2027-01-01,09:00,45,16,A\n' + line)).toThrow()
})
test('block off class, include breaks, stop at exam', () => {
  const rows = parseSchedule('高数,2027-01-01,09:00,80,1,A')
  const plan = propose(rows, exam, 200, 9, 11, Date.parse('2027-01-01T08:00'))
  expect(plan.map(x => x.at)).toEqual(['2027-01-02T09:00', '2027-01-02T09:55'])
  expect(propose(rows, exam, 30, 11, 10, Date.parse('2027-01-01T08:00'))).toEqual([])
  expect(propose([], exam, 46, 9, 11, Date.parse('2027-01-02T09:00')).map(x => x.minutes)).toEqual([
    45, 1,
  ])
})
test('date-only registration deadlines stay date-only and do not reserve study time', () => {
  const deadline: EventRow = {
    ...exam,
    id: 'contest-deadline:track-a',
    kind: '报名截止',
    at: '2027-01-02',
    minutes: 0,
    contest: { id: 'track-a', deadline: '2027-01-02' },
  }
  expect(occurrences([deadline])[0].at).toBe('2027-01-02')
  expect(agendaTime(deadline.at)).toBe('2027-01-02（仅日期）')
  expect(deadlineConflicts([exam], deadline.at).map(row => row.id)).toEqual([exam.id])
  expect(deadlineConflicts([exam], '2027-01-02T12:30')).toEqual([])
  expect(propose([deadline], exam, 45, 9, 11, Date.parse('2027-01-02T09:00'))).toHaveLength(1)
})
test('target GPA includes failed courses with zero quality points', () => {
  expect([59, 60, 85, 100].map(grade)).toEqual([0, 1, 3.5, 4])
  const rows = [
    { type: '课程成绩', credits: 4, score: 100 },
    { type: '课程成绩', credits: 1, score: 59 },
  ] as Entry[]
  expect(gpa(rows, 3.5, 5)).toEqual({ average: 3.2, credits: 5, required: 3.8 })
  expect(gpa([], 4, 0).average).toBeNull()
})
test('reference layout and math tokens', () => {
  expect(citation('APA', 'A', 'B', 'C', '2025', 'D')).toBe('A (2025). B. C. D')
  expect(tex('x≤π')).toBe('x\\le \\pi')
})
