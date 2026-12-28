'use client'

import { useState } from 'react'
import { useSection } from '../shared'
import { createCard, initialCards, MAX_CARDS, type CardsState } from '../cards/model'
import type { Card, Page } from './model'

type Props = {
  page: Page
  selection: string
  offset: () => number | undefined
  save: (page: Page) => boolean
  locate: (a: number, b: number) => void
}
function position(body: string, card: Card) {
  const i = body.indexOf(card.prefix + card.answer + card.suffix)
  if (i >= 0) return i + card.prefix.length
  // Avoid jumping to an unrelated occurrence after the note was edited.
  const unique = body.indexOf(card.answer)
  return unique === body.lastIndexOf(card.answer) ? unique : -1
}
const clean = (s: string) => s.normalize('NFKC').replace(/\s+/g, ' ').trim()

export default function Recall({ page, selection, offset, save, locate }: Props) {
  const [, setGlobalCards] = useSection<CardsState>('cards', initialCards)
  const cards = page.cards ?? []
  const [active, setActive] = useState('')
  const [mistakes, filter] = useState(false)
  const [message, report] = useState('')
  const [value, write] = useState('')
  const [result, mark] = useState('')
  const card = cards.find(c => c.id === active)
  function open(id: string) {
    setActive(id)
    write('')
    mark('')
    report('')
  }
  function create() {
    const text = selection.trim()
    const start = offset()
    const at =
      typeof start === 'number' && page.body.slice(start, start + selection.length) === selection
        ? start + selection.indexOf(text)
        : page.body.indexOf(text)
    if (!text || text.length > 100 || at < 0 || text.includes('\n'))
      return report('请在源码或双栏中选中一处原文，最多 100 字，限单行。')
    if (cards.length >= 100) return report('这篇笔记已达到 100 张卡片上限。')
    const prefix = page.body.slice(Math.max(0, at - 70), at)
    const suffix = page.body.slice(at + text.length, at + text.length + 70)
    if (!(prefix + suffix).trim()) return report('请保留题目的上下文，只选需要挖空的词句。')
    const existing = cards.find(
      c => c.prefix === prefix && c.suffix === suffix && c.answer === text
    )
    if (existing) return open(existing.id)
    const id = crypto.randomUUID()
    if (
      save({
        ...page,
        cards: [{ id, prefix, suffix, answer: text, attempts: 0, mistakes: 0 }, ...cards],
      })
    ) {
      filter(false)
      open(id)
    }
  }
  return (
    <div>
      <div className="sv-row">
        <button onClick={create}>选文制卡</button>
        <button
          type="button"
          onClick={() => {
            const text = selection.trim()
            if (!text || text.length > 200)
              return report('请先选中一段笔记内容（最多 200 字）再加入全局记忆卡。')
            const title = page.title.trim() || '未命名笔记'
            setGlobalCards(prev => {
              if (prev.items.length >= MAX_CARDS) return prev
              const front = `《${title}》：请回忆以下要点的核心含义或前提`
              const nextCard = createCard({
                front: text.length < 40 ? `${title} · 什么是「${text}」？` : front,
                back: text,
                mode: 'feynman',
                source: { kind: 'note', label: title },
                tags: ['课堂笔记'],
              })
              if (prev.items.some(c => c.back === nextCard.back && c.source.label === title))
                return prev
              return { items: [nextCard, ...prev.items] }
            })
            report('已加入全局记忆卡，可在「记忆卡片」中合卷复测。')
          }}
        >
          加入全局记忆卡
        </button>
        {!!cards.length && (
          <button
            onClick={() => {
              open(cards[0].id)
              filter(false)
            }}
          >
            复习卡 · {cards.length}
          </button>
        )}
        {cards.some(c => c.mistakes > 0) && (
          <button
            onClick={() => {
              open('')
              filter(true)
            }}
          >
            错卡重练
          </button>
        )}
      </div>
      {message && <p role="status">{message}</p>}
      {!card && cards.length > 0 && (
        <details key={String(mistakes)} open={mistakes} className="sv-n-panel">
          <summary>{mistakes ? '错卡记录' : '挖空自测'} · 本地练习，不计入独立复测</summary>
          <div className="sv-row">
            {cards.map((item, i) =>
              mistakes && !item.mistakes ? null : (
                <button key={item.id} onClick={() => open(item.id)}>
                  第 {i + 1} 题 ·{' '}
                  {item.attempts ? (item.last === 'ok' ? '已答对' : '待订正') : '待练习'}
                </button>
              )
            )}
          </div>
        </details>
      )}
      {card && (
        <form
          className="sv-n-panel"
          onSubmit={e => {
            e.preventDefault()
            if (!value.trim() || result) return
            const ok = clean(value) === clean(card.answer)
            const next: Card = {
              ...card,
              attempts: card.attempts + 1,
              mistakes: card.mistakes + (ok ? 0 : 1),
              last: ok ? 'ok' : 'miss',
            }
            if (save({ ...page, cards: cards.map(c => (c.id === card.id ? next : c)) }))
              mark(ok ? '与原文一致' : '原文为“' + card.answer + '”')
          }}
        >
          <p>挖空自测 · 依据制卡时的原文核对</p>
          <p>
            {card.prefix.replaceAll(card.answer, '____')}
            <b> ____ </b>
            {card.suffix.replaceAll(card.answer, '____')}
          </p>
          <div className="sv-row">
            {!result ? (
              <>
                <input
                  aria-label="填入笔记原文"
                  value={value}
                  maxLength={100}
                  onChange={e => write(e.target.value)}
                />
                <button type="submit" disabled={!value.trim()}>
                  核对原文
                </button>
              </>
            ) : (
              <>
                <strong>{result}</strong>
                <button type="button" onClick={() => open(card.id)}>
                  再练一次
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => {
                const at = position(page.body, card)
                if (at < 0) return report('原文已变更，无法唯一定位。可重新选文制卡。')
                locate(at, at + card.answer.length)
              }}
            >
              定位原文
            </button>
            <button type="button" onClick={() => open('')}>
              收起自测
            </button>
            <button
              type="button"
              onClick={() => {
                if (
                  window.confirm('删除此卡片及其自测记录？') &&
                  save({ ...page, cards: cards.filter(c => c.id !== card.id) })
                )
                  open('')
              }}
            >
              删除卡片
            </button>
          </div>
        </form>
      )}
    </div>
  )
}
