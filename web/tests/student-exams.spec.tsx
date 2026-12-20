import { useState } from 'react'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ExamCenter from '@/components/student/exams'
import { bank } from '@/components/student/exams/bank'
import {
  answerAt,
  arrange,
  finish,
  initial,
  mark,
  newRun,
  parseImport,
  template,
  unique,
  validate,
  type Question,
} from '@/components/student/exams/domain'
import { blank, compose, markdown } from '@/components/student/exams/paper'
import { word } from '@/components/student/shared'

const external = { items: [] as Question[], error: '', updated: '' }
vi.mock('@/components/student/shared', () => ({
  useSection: (_name: string, initial: unknown) => useState(initial),
  useFeed: () => external,
  Assistant: ({ context }: { context: string }) => <span data-testid="assistant">{context}</span>,
  word: vi.fn(),
  download: vi.fn(),
  extract: vi.fn(),
}))

afterEach(() => {
  vi.useRealTimers()
  external.items = []
})
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const field = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
const first = bank[0]
const essay = bank.find(q => q.kind === '写作')!
const audio = bank.find(q => q.kind === '听力')!

it('keeps all original questions unique, valid, referenced, and distinct from past papers', () => {
  expect(unique(bank)).toHaveLength(bank.length)
  expect(bank.filter(q => q.subject === '英语四级')).toHaveLength(10)
  expect(bank.filter(q => q.subject === '英语六级')).toHaveLength(8)
  for (const q of bank) {
    expect(validate(q)).toBe('')
    expect(q.source).toContain('原创')
    expect(q.year).toBeUndefined()
  }
})

it('recognizes labelled blocks, ignoring given ids and normalizing spacing for repeats', () => {
  const rows = parseImport(template + '\n---\n' + template, '高等数学')
  expect(rows).toHaveLength(2)
  expect(rows[0]).toMatchObject({ kind: '单选', subject: '英语四级', answer: 'B' })
  expect(rows[1].id).not.toBe(rows[0].id)
  expect(
    unique([...rows, { ...rows[0], id: 'new', stem: rows[0].stem.replace(' ', '    ') }])
  ).toHaveLength(1)
  const [q] = parseImport(
    JSON.stringify({ ...audio, id: '__proto__', url: 'javascript:alert(1)' }),
    ''
  )
  expect(q.id).toMatch(/^private-/)
  expect(q.url).toBeUndefined()
  expect(validate(q)).toBe('')
})
it('requires repair of malformed materials rather than guessing an answer', () => {
  expect(() => parseImport(template.replace('B.', 'C.'), '')).toThrow('选项')
  expect(() => parseImport(template + '\n' + template, '')).toThrow('重复')
  expect(() => parseImport('[}]', '')).toThrow('JSON')
  expect(() => parseImport('[]', '')).toThrow('100')
  expect(() => parseImport('x'.repeat(160001), '')).toThrow()
  expect(validate({ ...first, answer: 'E' })).toContain('答案')
  expect(validate({ ...first, options: ['A', 'Ａ'] })).toContain('重复')
  expect(validate({ ...first, year: 2101 })).toContain('年份')
  expect(validate({ ...audio, transcript: '' })).toContain('听力')
  expect(validate({ ...essay, options: ['A', 'B'] })).toContain('主观')
})

it('scores only once at the deadline, excludes essays and records self assessment separately', () => {
  const start = { ...initial, run: newRun([first, essay], '考试', 50, 1) }
  const late = answerAt(start, 'A', 60050)
  expect(late.run?.answers[0]).toBe('')
  expect(late.recent[0]).toMatchObject({
    correct: 0,
    objective: 1,
    total: 2,
    seconds: 60,
    at: 60050,
  })
  expect(finish(late, 65000)).toBe(late)
  expect(answerAt(late, 'A', 60051)).toBe(late)
  const submitted = finish(answerAt(start, 'A', 60049), 60050)
  expect(submitted.recent[0].correct).toBe(1)
  expect(submitted.records[essay.id]).toBeUndefined()
  const self = mark({ ...submitted, run: { ...submitted.run!, index: 1 } }, false)
  expect(self.records[essay.id]).toMatchObject({ wrong: true, misses: 1 })
  expect(mark(self, true)).toBe(self)
})
it('makes daily sets reproducible and prioritizes mistakes ahead of unseen questions', () => {
  const state = {
    ...initial,
    favorites: [essay.id],
    records: { [audio.id]: { attempts: 1, misses: 1, wrong: true } },
  }
  const get = (mode: Parameters<typeof arrange>[2]) =>
    arrange(bank, state, mode, '2026-12-19', [first.id])
  expect(get('每日一练')).toHaveLength(5)
  expect(get('每日一练')).toEqual(get('每日一练'))
  expect(get('智能组卷')[0].id).toBe(audio.id)
  expect(get('错题重练')).toEqual([audio])
  expect(get('收藏练习')).toEqual([essay])
  expect(get('自选组卷')).toEqual([first])
  expect(get('历年试卷')).toEqual([])
  expect(unique(get('随机练习'))).toHaveLength(bank.length)
})
it('keeps answers and transcripts off blank pages and provides distinct printable sheets', () => {
  const raw = markdown(compose('四级', [audio, essay], blank))
  expect(raw).not.toContain('参考答案')
  expect(raw).not.toContain(audio.transcript)
  expect(raw).not.toContain(essay.answer)
  const report = compose('四级', [audio, essay], {
    ...blank,
    key: 'end',
    detail: true,
    card: true,
    sets: 2,
  })
  expect(report.filter(l => l.role === 'heading')).toHaveLength(6)
  expect(report.filter(l => l.role === 'page')).toHaveLength(5)
  expect(markdown(report)).toContain(audio.transcript)
  expect(markdown(report)).toContain(essay.explanation)
  expect(
    markdown(compose('四级', [first], { ...blank, questions: false, card: true }))
  ).not.toContain(first.stem)
})

it('grades a submitted exercise, retries a mistake and clears it only when corrected', () => {
  render(<ExamCenter />)
  click('专项练习')
  field('最多 题', '1')
  click('开始练习')
  expect(screen.queryByText('参考答案')).toBeNull()
  click('B observe')
  click('提交试卷')
  click('确认交卷')
  expect(screen.getByText('客观题答对 0 / 1')).toBeVisible()
  expect(screen.getByTestId('assistant')).toHaveTextContent(first.explanation)
  click('返回题库')
  click('错题重练')
  click('开始练习')
  click('A reserve')
  click('提交试卷')
  click('确认交卷')
  expect(screen.getByText('客观题答对 1 / 1')).toBeVisible()
  click('返回题库')
  expect(screen.getByRole('button', { name: '开始练习' })).toBeDisabled()
  click('练习记录')
  expect(screen.getByText(/客观题答对 1\/1/)).toBeVisible()
})
it('uses active filters, automatically closes a timed paper and disables late edits', () => {
  vi.useFakeTimers()
  render(<ExamCenter />)
  click('专项练习')
  click('模拟考试')
  field('题型', '单选')
  field('限时 分钟', '1')
  click('开始考试')
  click('A reserve')
  act(() => vi.advanceTimersByTime(61000))
  expect(screen.getByText(/时间到/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'B observe' })).toBeDisabled()
})
it('only publishes personal imports after preview and blocks duplicates', () => {
  render(<ExamCenter />)
  click('专项练习')
  click('导入试卷')
  click('插入示例题')
  click('解析并预览')
  click('核对无误，加入个人题库')
  expect(screen.getByText(/已加入 1 道私人试题/)).toBeVisible()
  click('导入试卷')
  click('插入示例题')
  click('解析并预览')
  expect(screen.getByRole('button', { name: '核对无误，加入个人题库' })).toBeDisabled()
  expect(screen.getByText(/原文重复/)).toBeVisible()
})
it('supports Word generation from reviewed external papers with year and media options', async () => {
  external.items = [
    {
      ...first,
      id: '__proto__',
      stem: 'Which response is appropriate?',
      source: '测试授权',
      year: 2020,
    },
  ]
  render(<ExamCenter />)
  click('专项练习')
  click('历年试卷')
  click('试卷下载与打印')
  click('教师解析版')
  field('纸张', 'A3')
  await act(async () => {
    click('下载 Word')
  })
  expect(word).toHaveBeenCalledWith(
    expect.stringContaining('2020'),
    expect.stringContaining(first.explanation),
    'A3'
  )
})
it('keeps the personal writing answer separate from the model reference while taking the test', () => {
  render(<ExamCenter />)
  click('专项练习')
  click('专项训练')
  field('题型', '写作')
  click('开始练习')
  expect(screen.queryByTestId('assistant')).toBeNull()
  field('我的作答', 'My introduction')
  click('提交试卷')
  click('确认交卷')
  expect(screen.getByTestId('assistant')).toHaveTextContent('My introduction')
  click('加入错题')
  expect(screen.getByRole('button', { name: /重练本次错题/ })).toBeVisible()
})
