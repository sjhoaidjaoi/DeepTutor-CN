import { fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import Notes from '@/components/student/notes'
import {
  INITIAL,
  moveBook,
  flatten,
  reorder,
  blank,
  change,
  snapshot,
  compact,
  importMarkdown,
  exportMarkdown,
  outline,
  findPages,
} from '@/components/student/notes/model'
import { download, word } from '@/components/student/shared'

vi.mock('@/components/student/shared', async () => {
  const { useState } = await import('react')
  return {
    useSection: (_key: string, value: unknown) => useState(value),
    Assistant: ({ context }: { context: string }) => <div data-testid="ai-text">{context}</div>,
    download: vi.fn(),
    word: vi.fn().mockResolvedValue(undefined),
  }
})

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const type = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } })
describe('学生笔记本', () => {
  it('links an incorrect cloze back to the original note and supports a retry', async () => {
    render(<Notes />)
    click('源码')
    type('Markdown 正文', '函数求导使用链式法则。')
    const area = screen.getByLabelText('Markdown 正文') as HTMLTextAreaElement
    area.focus()
    area.setSelectionRange(6, 10)
    fireEvent.select(area)
    click('选文制卡')
    type('填入笔记原文', '不确定')
    click('核对原文')
    expect(screen.getByText('原文为“链式法则”')).toBeInTheDocument()
    click('定位原文')
    await waitFor(() => expect(area).toHaveFocus())
    expect(area.value.slice(area.selectionStart, area.selectionEnd)).toBe('链式法则')
    click('错卡重练')
    click('第 1 题 · 待订正')
    type('填入笔记原文', '链式法则')
    click('核对原文')
    expect(screen.getByText('与原文一致')).toBeInTheDocument()
  })
  it('rejects circular hierarchy and moves siblings in both directions', () => {
    const books = [
      ...INITIAL.books,
      { id: 'a', title: '高数', parent: 'home' },
      { id: 'b', title: '导数', parent: 'a' },
    ]
    expect(moveBook(books, 'home', 'b')).toBe(books)
    expect(moveBook(books, 'home', 'home')).toBe(books)
    expect(moveBook(books, 'b', 'unknown')).toBe(books)
    const moved = moveBook(books, 'b', '')
    expect(flatten(reorder(moved, 'b', 'home')).map(b => b.id)).toEqual(['b', 'home', 'a'])
    expect(reorder(books, 'home', 'b').map(b => b.id)).toEqual(['a', 'b', 'home'])
  })
  it('creates nested books and moves, pins, stars, filters and restores a note', () => {
    render(<Notes />)
    click('源码')
    for (const name of ['第一学期', '高等数学']) {
      click('新建笔记本')
      type('笔记本名称', name)
      click('创建笔记本')
    }
    click('新建笔记')
    click('源码')
    expect(screen.getByLabelText('所属笔记本')).toHaveDisplayValue('第一学期 / 高等数学')
    type('笔记标题', '极限')
    type('笔记标签', '期末,理科')
    type('Markdown 正文', '数列的极限')
    fireEvent.click(screen.getByText('更多'))
    click('置顶')
    click('收藏')
    click('收藏夹')
    expect(screen.getByLabelText('笔记标题')).toHaveValue('极限')
    type('搜索笔记', '#理科')
    expect(screen.getByLabelText('Markdown 正文')).toHaveValue('数列的极限')
    type('搜索笔记', '数列')
    expect(screen.getByLabelText('笔记标题')).toHaveValue('极限')
    type('所属笔记本', 'home')
    expect(screen.getByLabelText('所属笔记本')).toHaveDisplayValue('我的笔记')
    click('移入回收站')
    click('回收站')
    expect(screen.getByLabelText('笔记标题')).toBeDisabled()
    click('恢复笔记')
    click('源码')
    expect(screen.getByLabelText('Markdown 正文')).toHaveValue('数列的极限')
  })
  it('searches descendants, hides deleted notes and matches tags exactly', () => {
    const books = [...INITIAL.books, { id: 'a', title: '高数', parent: 'home' }]
    const p = { ...blank('abc', 'a'), tags: '高数,阶段考试', body: 'Sequence' }
    const state = { ...INITIAL, books, pages: [p, { ...p, id: 'z', trash: true }] }
    expect(findPages(state, 'home', 'SEQu', 'all')).toEqual([p])
    expect(findPages(state, 'home', '#阶段', 'all')).toHaveLength(0)
    expect(findPages(state, 'home', '#高数', 'trash')[0].id).toBe('z')
  })
  it('keeps exact Markdown, navigates wiki links and shows backlinks', () => {
    render(<Notes />)
    click('源码')
    type('笔记标题', '基础篇')
    click('新建笔记')
    click('源码')
    type('笔记标题', '复习篇')
    const body =
      '## 本章\n\n[[基础篇]] 与 **重点**\n\n| 符号 | 含义 |\n| --- | --- |\n| $x$ | 自变量 |'
    type('Markdown 正文', body)
    click('阅读')
    expect(screen.getByRole('heading', { name: '本章' })).toBeInTheDocument()
    expect(screen.getByRole('table')).toHaveTextContent('自变量')
    expect(document.querySelector('.katex')).not.toBeNull()
    fireEvent.click(
      within(screen.getByLabelText('笔记预览')).getByRole('button', { name: '基础篇' })
    )
    expect(screen.getByLabelText('笔记标题')).toHaveValue('基础篇')
    fireEvent.click(screen.getByText('更多'))
    click('目录与双链')
    fireEvent.click(
      within(screen.getByLabelText('笔记编辑区')).getByRole('button', { name: '复习篇' })
    )
    expect(screen.getByLabelText('Markdown 正文')).toHaveValue(body)
  })
  it('does not silently fetch external images or import raw HTML, script or dangerous links', () => {
    render(<Notes />)
    click('源码')
    type(
      'Markdown 正文',
      '![x](https://invalid.test/ref.png) [点我](javascript:alert)\n\n<script>boom()</script>\n\n<img src="https://invalid.test/x">'
    )
    click('阅读')
    const view = screen.getByLabelText('笔记预览')
    expect(view.querySelector('img,script,a')).toBeNull()
    expect(view).toHaveTextContent('未载入外部资源')
  })
  it('roundtrips local image references and retains assets in history until cleared', () => {
    const source = '![图](data:image/png;base64,YQ==)'
    const { body, images } = importMarkdown(source)
    expect(body).not.toContain('base64')
    expect(exportMarkdown(body, images)).toBe(source)
    const page = change({ ...blank('a', 'home'), body }, { body: 'new' }, 100000)
    expect(compact({ ...INITIAL, images, pages: [page] }).images).toEqual(images)
    expect(compact({ ...INITIAL, images, pages: [{ ...page, versions: [] }] }).images).toEqual({})
  })
  it('restores a checkpoint without losing latest version; exports exact original text', async () => {
    render(<Notes />)
    click('源码')
    type('笔记标题', '导数')
    type('Markdown 正文', '初稿')
    fireEvent.click(screen.getByText('更多'))
    click('历史版本')
    click('保存当前版本')
    type('Markdown 正文', '修订版')
    const row = screen.getByText(/导数 · 2 字/).closest('details')!
    fireEvent.click(row.querySelector('summary')!)
    fireEvent.click(within(row).getByRole('button', { name: '恢复此版本' }))
    expect(screen.getByLabelText('Markdown 正文')).toHaveValue('初稿')
    click('历史版本')
    expect(screen.getByText('修订版')).toBeInTheDocument()
    click('导出与打印')
    click('下载 Markdown')
    click('下载 Word')
    expect(download).toHaveBeenCalledWith('导数.md', expect.any(Blob))
    await waitFor(() => expect(word).toHaveBeenCalledWith('导数', '# 导数\n\n初稿'))
  })
  it('sends selected text to the assistant and wraps it in Markdown via toolbar', () => {
    render(<Notes />)
    click('源码')
    type('Markdown 正文', '仅选这段文字')
    const input = screen.getByLabelText('Markdown 正文') as HTMLTextAreaElement
    input.focus()
    input.setSelectionRange(2, 4)
    fireEvent.select(input)
    expect(screen.getByTestId('ai-text')).toHaveTextContent(/^这段$/)
    fireEvent.click(screen.getByText('格式与插入'))
    click('加粗')
    expect(input.value).toBe('仅选**这段**文字')
  })
  it('avoids duplicate checkpoints and ignores code fences in the outline', () => {
    const p = snapshot({
      ...blank('abc', 'home'),
      title: '示例',
      body: '# 标题\n\n```js\n# x\n```\n\n## 小节',
    })
    expect(outline(p.body).map(x => x.text)).toEqual(['标题', '小节'])
    expect(snapshot(p)).toBe(p)
    expect(() => importMarkdown('a'.repeat(120001))).toThrow(/过长/)
  })
})
