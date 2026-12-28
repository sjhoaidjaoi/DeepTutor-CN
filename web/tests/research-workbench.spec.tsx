import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'

const store: Record<string, unknown> = {
  research: { papers: [], lastDraft: '' },
  cards: { items: [] },
  notes: { books: [{ id: 'home', parent: '', title: '我的笔记' }], pages: [], current: '', images: {} },
}

const mockRequest = vi.fn(async (path: string, body?: unknown) => {
  if (path === '/research/parse') {
    const b = body as { filename: string }
    return {
      filename: b.filename,
      title: b.filename.includes('b') ? 'Paper Two' : 'Paper One',
      authors: ['Alice Zhang'],
      year: '2025',
      venue: 'NeurIPS',
      doi: '10.1000/xyz',
      pageCount: 2,
      pages: [
        { page: 1, text: 'Abstract: Hallucination hurts reliability. Accuracy: 94.2%.' },
        { page: 2, text: 'Method: Cross verification reduces errors significantly.' },
      ],
      problem: { page: 1, quote: 'Hallucination hurts reliability.' },
      method: { page: 2, quote: 'Cross verification reduces errors significantly.' },
      experiment: { page: 1, quote: 'Accuracy: 94.2%.' },
      limitations: { page: null, quote: '' },
      metrics: [{ name: 'Accuracy', value: '94.2%', page: 1, quote: 'Accuracy: 94.2%.' }],
      keywords: ['hallucination', 'verification'],
      bibtex: '@article{zhang2025, title={Paper One}}',
      gbt7714: 'Alice Zhang. Paper One[J/OL]. NeurIPS, 2025.',
    }
  }
  if (path === '/research/compare') {
    return {
      columns: [
        { id: '1', title: 'Paper One', year: '2025', venue: 'NeurIPS' },
        { id: '2', title: 'Paper Two', year: '2025', venue: 'NeurIPS' },
      ],
      rows: [{ dimension: '研究问题', cells: ['Hallucination hurts.', 'Noise hurts.'] }],
      commonKeywords: ['hallucination'],
      highlights: ['共性关键词：hallucination'],
      markdown: '# 跨文献对比矩阵\n\n| 对比维度 | Paper One | Paper Two |',
    }
  }
  if (path === '/research/verify') {
    return {
      summary: { total: 2, verified: 1, mismatch: 1, unverified: 0, citation_issues: 0, dimension_issues: 1 },
      items: [
        {
          claim: 'Accuracy is 94.2%.',
          status: 'verified',
          note: '与原文一致：Accuracy 94.2%（P1）',
          evidence: { paper: 'Paper One', page: 1, quote: 'Accuracy: 94.2%.' },
          citationIssues: [],
          dimensionIssues: [],
        },
        {
          claim: 'Accuracy is 99.0%, and 5 m + 2 s.',
          status: 'mismatch',
          note: '草稿称 Accuracy 为 99.0%，但原文记录为 94.2%（P1）',
          evidence: { paper: 'Paper One', page: 1, quote: 'Accuracy: 94.2%.' },
          citationIssues: [],
          dimensionIssues: ['量纲不一致：5m 与 2s 不能直接相加减'],
        },
      ],
    }
  }
  return {}
})

vi.mock('@/components/student/shared', async () => {
  const React = await import('react')
  return {
    useStudentRequest: () => mockRequest,
    extract: vi.fn(async () => 'Sample text'),
    download: vi.fn(),
    useSection: <T,>(area: string, initial: T) => {
      const [val, setVal] = React.useState<T>(() => (store[area] as T) ?? initial)
      const setter = (next: T | ((prev: T) => T)) => {
        setVal(prev => {
          const out = typeof next === 'function' ? (next as (p: T) => T)(prev) : next
          store[area] = out
          return out
        })
      }
      return [val, setter] as const
    },
    Assistant: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  }
})

import ResearchWorkbench from '@/components/student/research'

describe('ResearchWorkbench', () => {
  it('parses paper, locates original page, pushes card, compares, saves to notes, and verifies draft', async () => {
    render(<ResearchWorkbench />)

    // Parse Paper One
    fireEvent.change(screen.getByLabelText('论文文件名或标题'), { target: { value: 'a.txt' } })
    fireEvent.change(screen.getByLabelText('粘贴论文文本'), { target: { value: 'Paper one text content' } })
    fireEvent.click(screen.getByText('解析论文结构'))
    await waitFor(() => expect(screen.getByText('Paper One')).toBeTruthy())

    // Page locator highlight
    fireEvent.click(screen.getAllByText('定位 P1')[0])
    expect(screen.getByLabelText('原文页码定位').textContent).toContain('Hallucination hurts reliability.')

    // One-click to global cards
    fireEvent.click(screen.getAllByText('一划入卡')[0])
    expect((store.cards as { items: unknown[] }).items.length).toBe(1)

    // Parse Paper Two and compare
    fireEvent.change(screen.getByLabelText('论文文件名或标题'), { target: { value: 'b.txt' } })
    fireEvent.change(screen.getByLabelText('粘贴论文文本'), { target: { value: 'Paper two text content' } })
    fireEvent.click(screen.getByText('解析论文结构'))
    await waitFor(() => expect(screen.getByText('Paper Two')).toBeTruthy())

    fireEvent.click(screen.getByRole('tab', { name: '跨文献对比矩阵' }))
    fireEvent.click(screen.getByText('生成对比矩阵'))
    await waitFor(() => expect(screen.getByText('跨文献横向对比矩阵')).toBeTruthy())

    fireEvent.click(screen.getByText('一键存入笔记'))
    expect((store.notes as { pages: { title: string }[] }).pages[0].title).toContain('跨文献对比')

    // Verify draft
    fireEvent.click(screen.getByRole('tab', { name: '写作防幻觉核验' }))
    fireEvent.change(screen.getByLabelText('待核验草稿'), {
      target: { value: 'Accuracy is 94.2%.\nAccuracy is 99.0%, and 5 m + 2 s.' },
    })
    fireEvent.click(screen.getByText('开始核验'))
    await waitFor(() => expect(screen.getByText('数值偏差', { selector: '.rw-badge' })).toBeTruthy())
    expect(screen.getByText('量纲不一致：5m 与 2s 不能直接相加减')).toBeTruthy()
  })
})
