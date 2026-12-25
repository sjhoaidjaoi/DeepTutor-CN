import { expect, it } from 'vitest'
import {
  selectedText,
  localAnswer,
  tree,
  restore,
  type Leaf,
  type Reading,
} from '@/components/learning/closebook/readerModel'

it('matches only PDF text inside the selection', () => {
  expect(
    selectedText(
      [
        [0, 0, 0.1, 0.1, '标题'],
        [0.3, 0.3, 0.4, 0.4, '机会成本'],
      ],
      { top: 0.24, left: 0.25, width: 0.3, height: 0.3 }
    )
  ).toBe('机会成本')
})
it('separates sibling questions, ancestors and descendants', () => {
  const b = (id: string, parent?: string): Leaf => ({
    id,
    parent,
    quote: '',
    page: 1,
    prompt: id,
    answer: id,
    ai: false,
  })
  expect(tree([b('A'), b('B'), b('C', 'A'), b('D', 'D')]).map(x => [x.leaf.id, x.depth])).toEqual([
    ['A', 0],
    ['C', 1],
    ['B', 0],
  ])
})
it('does not invent unrelated answers', () => {
  const d = {
    text: '定义一',
    points: [{ term: '机会成本', quote: '原文说明', prompt: '____' }],
  } as Reading
  expect(localAnswer(d, '地质年代', '')).toContain('未找到')
  expect(localAnswer(d, '是什么', '机会成本')).toContain('原文说明')
})
it('recovers from malformed storage and never falls back to a different book', () => {
  localStorage.setItem('broken', '{wrong')
  const j = restore('broken')
  j.notes[4] = '单元四'
  localStorage.setItem('book1', JSON.stringify(j))
  expect(restore('book1').notes[4]).toBe('单元四')
  expect(restore('book2').notes[4]).toBeUndefined()
})
