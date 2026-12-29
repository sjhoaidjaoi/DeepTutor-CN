import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  cardMasteryStatus,
  createCard,
  DAY_MS,
  exportAnkiTsv,
  reviewCard,
} from '@/components/student/cards/model'
import { layoutKnowledgeGraph, solveC2Plan, type KnowledgeNode } from '@/components/student/mastery-solver'
import { ExamCardButton } from '@/components/student/exams/CardButton'
import { drainCardDrafts } from '@/components/student/cards/bridge'
import type { Question } from '@/components/student/exams/domain'
import { VerificationCard } from '@/components/learning/practice/VerificationCard'
import { buildContestRoadmap } from '@/components/student/contests/RacePlan'
import type { EventRow } from '@/components/student/agenda'
import type { Contest } from '@/components/student/contests/model'

const memory: Record<string, unknown> = {
  cards: { items: [] },
  exams: { records: {}, recent: [], revisions: [] },
  schedule: { rows: [], seen: [], alerts: false },
  growth: {
    entries: [],
    target: 3.5,
    masteryNodes: [
      { id: 'custom:1', title: '有向图通路计数', course: '离散数学', minutes: 6, state: 'false_mastery', requires: [], source: 'custom' },
      { id: 'custom:2', title: '动态规划状态转移', course: '算法', minutes: 10, state: 'due', requires: [], source: 'custom' },
    ],
  },
}

vi.mock('@/components/student/shared', async () => {
  const React = await import('react')
  return {
    useStudentTime: () => Date.parse('2027-03-01T10:00:00+08:00'),
    download: vi.fn(),
    useSection: <T,>(area: string, initial: T) => {
      const [val, setVal] = React.useState<T>(() => (memory[area] as T) ?? initial)
      const setter = (next: T | ((prev: T) => T)) => {
        setVal(prev => {
          const out = typeof next === 'function' ? (next as (p: T) => T)(prev) : next
          memory[area] = out
          return out
        })
      }
      return [val, setter] as const
    },
    useOptionalSection: <T,>(area: string, initial: T) => {
      const [val, setVal] = React.useState<T>(() => (memory[area] as T) ?? initial)
      const setter = (next: T | ((prev: T) => T)) => {
        setVal(prev => {
          const out = typeof next === 'function' ? (next as (p: T) => T)(prev) : next
          memory[area] = out
          return out
        })
      }
      return [val, setter] as const
    },
  }
})

import { C2TimeSandbox, MasteryHeatmap } from '@/components/student/MasterySandbox'

describe('cards spaced repetition & mastery classification', () => {
  it('marks high-confidence miss as false mastery and 24h unassisted pass as verified', () => {
    const t0 = 1_700_000_000_000
    const card = createCard(
      { front: '为什么二分查找要求有序？', back: '保证单调淘汰一半区间', source: { kind: 'dialog', label: '算法课', page: 3 } },
      t0
    )
    const missed = reviewCard(card, 'again', 'high', false, t0)
    expect(missed.highConfidenceMisses).toBe(1)
    expect(cardMasteryStatus(missed, t0)).toBe('false_mastery')

    const passed = reviewCard(missed, 'good', 'mid', false, t0 + DAY_MS + 1000)
    expect(passed.verifiedIndependent).toBe(true)
    expect(cardMasteryStatus(passed, t0 + DAY_MS + 2000)).toBe('verified')

    const tsv = exportAnkiTsv([passed])
    expect(tsv).toContain('为什么二分查找要求有序？')
    expect(tsv).toContain('算法课 P3')
  })
})

describe('C2 solver and sandbox', () => {
  it('prioritizes false mastery under tight budget and respects prerequisites', () => {
    const nodes: KnowledgeNode[] = [
      { id: 'pre', title: '基础定义', course: '高数', minutes: 4, state: 'learning', requires: [], source: 'custom' },
      { id: 'adv', title: '综合应用', course: '高数', minutes: 4, state: 'false_mastery', requires: ['pre'], source: 'custom' },
      { id: 'big', title: '长篇复习', course: '高数', minutes: 20, state: 'due', requires: [], source: 'custom' },
    ]
    const tight = solveC2Plan(nodes, 6)
    expect(tight.chosen.map(x => x.node.id)).toEqual(['pre'])
    expect(tight.deferred.find(x => x.node.id === 'adv')?.reason).toContain('剩余 2 分钟不足')
    expect(tight.deferred.find(x => x.node.id === 'big')?.reason).toContain('超出当前 6 分钟预算')

    const prereqNodes: KnowledgeNode[] = [
      { id: 'pre2', title: '前置长任务', course: '高数', minutes: 10, state: 'learning', requires: [], source: 'custom' },
      { id: 'adv2', title: '后续短任务', course: '高数', minutes: 4, state: 'false_mastery', requires: ['pre2'], source: 'custom' },
    ]
    const blocked = solveC2Plan(prereqNodes, 6)
    expect(blocked.chosen).toHaveLength(0)
    expect(blocked.deferred.find(x => x.node.id === 'adv2')?.reason).toContain('先修')

    const enough = solveC2Plan(nodes, 10)
    expect(enough.chosen.map(x => x.node.id)).toEqual(['pre', 'adv'])
  })

  it('updates MasteryHeatmap SVG graph, toggles grid view, and links prerequisites', () => {
    const layout = layoutKnowledgeGraph([
      { id: 'a', title: '基础', course: '高数', minutes: 5, state: 'verified', requires: [], source: 'custom' },
      { id: 'b', title: '进阶', course: '高数', minutes: 8, state: 'false_mastery', requires: ['a'], source: 'custom' },
      { id: 'c', title: '环A', course: '高数', minutes: 4, state: 'due', requires: ['d'], source: 'custom' },
      { id: 'd', title: '环B', course: '高数', minutes: 4, state: 'due', requires: ['c'], source: 'custom' },
    ])
    expect(layout.nodes.find(n => n.node.id === 'a')?.layer).toBe(0)
    expect(layout.nodes.find(n => n.node.id === 'b')?.layer).toBe(1)
    expect(layout.edges.some(e => e.id === 'a->b')).toBe(true)

    render(
      <>
        <MasteryHeatmap />
        <C2TimeSandbox />
      </>
    )
    expect(screen.getByRole('img', { name: '知识掌握度拓扑图谱' })).toBeTruthy()
    const filters = screen.getByRole('group', { name: '按掌握状态筛选' }).querySelectorAll('button')
    expect(filters).toHaveLength(4)
    fireEvent.click(filters[0])
    expect(filters[0]).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(filters[0])
    expect(filters[0]).toHaveAttribute('aria-pressed', 'false')
    fireEvent.change(screen.getByLabelText('新增知识点名称'), { target: { value: '矩阵乘方验算' } })
    fireEvent.change(screen.getByLabelText('前置先修知识点'), { target: { value: 'custom:1' } })
    fireEvent.click(screen.getByRole('button', { name: '添加节点' }))
    const svg = screen.getByRole('img', { name: '知识掌握度拓扑图谱' })
    expect(svg.querySelector('path[data-edge^="custom:1->"]')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '状态网格' }))
    expect(screen.queryByRole('img', { name: '知识掌握度拓扑图谱' })).toBeNull()
    expect(screen.getAllByText('有向图通路计数').length).toBeGreaterThanOrEqual(1)

    fireEvent.click(screen.getByRole('button', { name: '6 分钟' }))
    expect(screen.getByText(/本轮优先排入（1 项）/)).toBeTruthy()
    expect(screen.getByText(/本轮暂缓/)).toBeTruthy()
  })

  it('saves a CET wrong question into global recall cards via ExamCardButton', () => {
    drainCardDrafts()
    const q: Question = {
      id: 'cet-1',
      subject: '英语四级',
      chapter: '阅读',
      kind: '单选',
      stem: 'What is the main idea?',
      options: ['Alpha', 'Beta'],
      answer: 'B',
      source: '真题',
      difficulty: '基础',
      explanation: '第二段给出主旨。',
    }
    render(<ExamCardButton question={q} cause="审题偏差" />)
    fireEvent.click(screen.getByRole('button', { name: '存入记忆卡' }))
    expect(screen.getByText('已存入记忆卡')).toBeTruthy()
    expect(screen.getByRole('link', { name: '去合卷复测 →' }).getAttribute('href')).toBe('#cards')
    const saved = drainCardDrafts()
    expect(saved).toHaveLength(1)
    expect(saved[0].source.kind).toBe('exam')
    expect(saved[0].back).toContain('参考答案：B')
    expect(saved[0].back).toContain('错因：审题偏差')
  })
})

describe('VerificationCard', () => {
  it('renders cross-model, dual-view, deterministic badges and expands trace facts', () => {
    render(
      <VerificationCard
        roles={['千问 · 双视图识别', 'DeepSeek · 列式推导', '本机 · 矩阵乘方核对']}
        verification={{
          roles: ['千问 · 双视图识别', 'DeepSeek · 列式推导', '本机 · 矩阵乘方核对'],
          summary: '已通过像素与矩阵交叉验算',
          verified_facts: 'A^4 总和 = 32',
          dual_view: true,
          deterministic_check: true,
          cross_model: true,
        }}
        refsCount={2}
        summaryLabel="查看解答分工"
      />
    )
    expect(screen.getByText('已参考教材 · 2 处')).toBeTruthy()
    expect(screen.getByText(/跨模型(复核|协作)/)).toBeTruthy()
    expect(screen.getByText('双视图识图')).toBeTruthy()
    expect(screen.getByText('本机精确验算')).toBeTruthy()
    fireEvent.click(screen.getByText(/查看解答分工/))
    expect(screen.getByText('本机核验摘要：A^4 总和 = 32')).toBeTruthy()
  })
})

describe('buildContestRoadmap', () => {
  it('avoids existing scheduled classes and creates deterministic roadmap ids', () => {
    const now = Date.parse('2027-03-01T10:00:00+08:00')
    const contest: Contest = {
      id: 'math2027',
      title: '全国数模',
      url: 'https://example.org',
      tags: ['建模'],
      majors: ['不限'],
      summary: '国赛',
      deadline: '2027-03-10',
      date: '2027-03-20',
    }
    const existing: EventRow[] = [
      { id: 'cls1', name: '晚课', kind: '课程', at: '2027-03-01T18:00', minutes: 120, weeks: 1, place: 'A101' },
    ]
    const slots = buildContestRoadmap(contest, existing, 18, 22, now)
    expect(slots.length).toBeGreaterThanOrEqual(4)
    expect(slots.every(s => s.id.startsWith('roadmap:math2027:'))).toBe(true)
    const conflicts = slots.filter(s => s.at.startsWith('2027-03-01T18:') || s.at.startsWith('2027-03-01T19:'))
    expect(conflicts).toHaveLength(0)
  })
})
