'use client'

import { useState } from 'react'
import { useSection } from '../../student/shared'
import { blank, INITIAL, type Library } from '../../student/notes/model'
import { createCard, initialCards, MAX_CARDS, type CardsState } from '../../student/cards/model'

type Props = { course: string; topic: string; stage: string; page: number }

export default function Reflection({ course, topic, stage, page }: Props) {
  const [notes, setNotes] = useSection<Library>('notes', INITIAL)
  const [cards, setCards] = useSection<CardsState>('cards', initialCards)
  const [text, setText] = useState('')
  const label = ('课堂 · ' + stage + ' · ' + course).slice(0, 120)
  const front = '请用自己的话解释「' + topic + '」'
  const body = text.trim()
  const noteBody = body + '\n\n来源：' + label + (page ? ' · 教材第 ' + page + ' 页' : '')
  const saved = notes.pages.some(p => !p.trash && p.body === noteBody)
  const recorded = cards.items.some(c => c.source.label === label && c.back === body)
  const full = cards.items.length >= MAX_CARDS
  function saveNote() {
    const id = crypto.randomUUID()
    setNotes(prev => {
      const note = {
        ...blank(id, prev.books[0]?.id || 'home'),
        title: topic.slice(0, 70),
        tags: '互动课堂',
        body: noteBody,
        updated: Date.now(),
      }
      return { ...prev, pages: [note, ...prev.pages], current: id }
    })
  }
  function saveCard() {
    const card = createCard({
      front,
      back: body,
      mode: 'feynman',
      source: { kind: 'manual', label, page: page || undefined },
      tags: ['互动课堂', course.slice(0, 30)],
    })
    setCards(prev => ({ ...prev, items: [card, ...prev.items] }))
  }
  return (
    <details className="maic-reflection">
      <summary>课堂笔记与记忆卡</summary>
      <textarea
        aria-label="课堂收获"
        maxLength={1200}
        placeholder="写下关键结论、推导过程，或这次出错的原因。离开课堂前请保存。"
        value={text}
        onChange={e => setText(e.target.value)}
      />
      <div className="maic-row">
        <button disabled={!body || saved} onClick={saveNote}>
          {saved ? '已加入笔记' : '保存到笔记'}
        </button>
        <button disabled={!body || recorded || full} onClick={saveCard}>
          {recorded ? '已加入记忆卡' : full ? '记忆卡已达上限' : '生成记忆卡'}
        </button>
        {saved && <a href="#notes">查看笔记</a>}
        {recorded && <a href="#cards">去复习</a>}
      </div>
    </details>
  )
}
