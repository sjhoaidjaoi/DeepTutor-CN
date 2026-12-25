import { useState } from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ExamCenter from '@/components/student/exams'
import { bank } from '@/components/student/exams/bank'
import { catalog, matches, openEdition, suspend } from '@/components/student/exams/catalog'
import {
  answerAt,
  finish,
  initial,
  validate,
  unique,
  type Question,
} from '@/components/student/exams/domain'
import { blank, compose } from '@/components/student/exams/paper'
import type { PublicPaper } from '@/components/student/shared'

const feed = {
  catalog: [] as PublicPaper[],
  items: [] as Question[],
  error: '',
  updated: '2026-01-02',
}
const restore = vi.hoisted(() => ({ bank: undefined as unknown }))
vi.mock('@/components/student/shared', () => ({
  useSection: (name: string, start: unknown) => useState(name === 'exams' ? restore.bank ?? start : start),
  useFeed: () => feed,
  Assistant: () => null,
  word: vi.fn(),
  download: vi.fn(),
  extract: vi.fn(),
}))
vi.mock('@/components/student/exams/PublicSheet', () => ({
  default: ({ paper, back }: { paper: PublicPaper; back: () => void }) => (
    <button onClick={back}>{paper.source}</button>
  ),
}))
const link: PublicPaper = {
  subject: '英语四级',
  year: 2025,
  month: 6,
  paper: 1,
  url: 'https://example.org/exam',
  source: '测试目录',
}
const q: Question = {
  ...bank[0],
  ...link,
  id: 'a',
  position: 1,
  section: 'Reading',
  passage: 'Passage to be repeated once',
  source: '测试夹具',
}
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
afterEach(() => {
  restore.bank = undefined
  feed.catalog = []
  feed.items = []
  history.replaceState(null, '', '#exams')
})

it('shows the full shelf before resuming a stored worksheet and preserves answers', () => {
  const edition = catalog([], [], [])[0]
  const stored = answerAt(openEdition(initial, edition, 50), 'A', 60)
  restore.bank = stored
  feed.catalog = [{ ...link, year: 2020, interactive: false }]
  render(<ExamCenter />)
  expect(screen.getByLabelText('搜索试卷')).toBeVisible()
  expect(screen.getByText(/2020年6月大学英语四级/)).toBeVisible()
  fireEvent.change(screen.getByLabelText('试卷年份'), { target: { value: '2020' } })
  expect(screen.queryByText(edition.title)).toBeNull()
  click('全部试卷')
  click('继续作答')
  expect(screen.getByText(/已答.*1.*10/)).toBeVisible()
  click('返回试卷库')
  expect(screen.getByRole('button', { name: '继续作答' })).toBeVisible()
  expect(stored.run?.answers[0]).toBe('A')
})

it('keeps repeated stems in their original positions and orders periods before samples', () => {
  const cards = catalog(
    [{ ...q, id: 'b', position: 2 }, q, { ...q, subject: '高等数学' }],
    [link, { ...link, month: 12 }],
    [{ ...q, id: 'c' }]
  )
  expect(cards.slice(0, 3).map(c => c.source)).toEqual(['公开目录', '真题', '私人试卷'])
  expect(cards[1].questions.map(t => t.id)).toEqual(['a', 'b'])
  expect(cards[1].external).toBeUndefined()
  expect(matches(cards[1], '2025年6月 CET-4 第1套')).toBe(true)
  expect(cards.every(c => /^英语[四六]级$/.test(c.subject))).toBe(true)
  expect(compose('卷一', cards[1].questions, blank).filter(l => l.text === q.passage)).toHaveLength(
    1
  )
})
it('keeps each suspended paper intact when its source changes, without double counting results', () => {
  const cards = catalog([], [], [])
  const first = answerAt(openEdition(initial, cards[0], 1), 'C', 20)
  const second = answerAt(openEdition(first, cards[1], 50), 'D', 100)
  const restored = openEdition(second, { ...cards[0], questions: [q] }, 150)
  expect(restored.run).toEqual(first.run)
  expect(restored.drafts).toEqual([second.run])
  const done = finish(finish(restored, 160), 190)
  expect(suspend(done).drafts).toEqual([second.run])
  expect(done.recent).toHaveLength(1)
})
it('does not mistake a December suffix for another exam year', () => {
  const row = catalog([], [{ ...link, year: 2020, month: 12 }], [])[0]
  expect(matches(row, '2012')).toBe(false)
  expect(matches(row, '2020年12月')).toBe(true)
  expect(matches(row, '2020.12 CET-4')).toBe(true)
  expect(matches(row, '2020年')).toBe(true)
})
it('keeps separate history for repeated stems in different papers', () => {
  expect(unique([q, { ...q, id: 'b', paper: 2 }, q]).map(x => x.id)).toEqual(['a', 'b'])
})
it('supports reading match options A through O', () => {
  const options = Array.from({ length: 15 }, (_, i) => 'Option ' + i)
  expect(validate({ ...q, options, answer: 'O' })).toBe('')
  expect(validate({ ...q, options, answer: 'P' })).toBeTruthy()
  expect(validate({ ...q, options: [...options, 'Extra'] })).toBeTruthy()
})
it('opens a public paper by direct link and keeps combined sets distinct', () => {
  feed.catalog = [
    { ...link, paper: 2, combined: '2–3' },
    { ...link, paper: 3, combined: '2–3' },
  ]
  history.replaceState(null, '', '#exams?paper=4-2025-6-2')
  render(<ExamCenter />)
  click('测试目录')
  expect(screen.getByText(/真题卷（二）/)).toBeVisible()
  expect(screen.getByText(/真题卷（三）/)).toBeVisible()
  click('历年真题')
  expect(screen.queryByText(/综合练习/)).toBeNull()
})
it('uses the published local edition on a direct link and waits for consent before loading audio', () => {
  feed.catalog = [link]
  feed.items = [
    {
      ...q,
      kind: '听力',
      transcript: 'Simulated transcript',
      audio: 'https://example.org/mock.mp3',
    },
    { ...q, id: 'q2', position: 2 },
  ]
  history.replaceState(null, '', '#exams?paper=4-2025-6-1')
  const { container } = render(<ExamCenter />)
  expect(screen.getByRole('heading', { name: '刷试卷' })).toBeVisible()
  expect(container.querySelector('audio')).not.toHaveAttribute('src')
  expect(screen.getAllByText('Passage to be repeated once')).toHaveLength(1)
  expect(screen.queryByText('Simulated transcript')).toBeNull()
  expect(screen.getByLabelText('听力倍速')).toBeVisible()
  click('返回试卷库')
  expect(screen.getByRole('heading', { name: '四六级真题' })).toBeVisible()
})
it('filters samples by level, saves a complete worksheet and reveals scoring only after submission', () => {
  render(<ExamCenter />)
  click('原创练习')
  fireEvent.change(screen.getByLabelText('试卷级别'), { target: { value: '英语六级' } })
  expect(screen.queryByText('大学英语四级综合练习（一）')).toBeNull()
  click('大学英语六级综合练习（一）')
  const answer = 'D The trial may not represent all students.'
  click(answer)
  click('草稿')
  fireEvent.change(screen.getByLabelText('草稿内容'), { target: { value: 'short note' } })
  click('暂存')
  click('继续作答')
  click('草稿')
  expect(screen.getByLabelText('草稿内容')).toHaveValue('short note')
  expect(screen.queryByText('参考答案')).toBeNull()
  expect(screen.getByRole('button', { name: answer })).toHaveAttribute('aria-pressed', 'true')
  click('提交试卷')
  click('确认交卷')
  expect(screen.getByText('客观题答对 1 / 6')).toBeVisible()
  expect(screen.getAllByText('参考答案')).toHaveLength(8)
  click('完成回顾')
  expect(screen.queryByText('继续作答')).toBeNull()
})
it('can create and practice a private paper and return to the gallery', () => {
  render(<ExamCenter />)
  click('导入试卷')
  click('插入示例题')
  click('解析并预览')
  click('核对无误，加入个人题库')
  expect(screen.getByText(/已加入 1 道私人试题/)).toBeVisible()
  click('个人词汇练习')
  click('B on')
  click('提交试卷')
  click('确认交卷')
  expect(screen.getByText('客观题答对 1 / 1')).toBeVisible()
  click('完成回顾')
  click('在线背书')
  click('查看答案')
  click('下一题')
  expect(
    within(screen.getByRole('heading', { name: '在线背书' }).closest('section')!).getByText(
      '查看答案'
    )
  ).toBeVisible()
})
