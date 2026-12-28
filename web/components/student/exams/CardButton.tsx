'use client'

import { useState } from 'react'
import { enqueueCardDraft } from '../cards/bridge'
import type { CardDraft } from '../cards/model'
import { objective, type Question } from './domain'

export function buildExamCardDraft(question: Question, cause?: string): CardDraft {
  const optionLines =
    objective(question) && question.options?.length
      ? '\n' +
        question.options
          .slice(0, 6)
          .map((opt, idx) => `${String.fromCharCode(65 + idx)}. ${opt}`)
          .join('\n')
      : ''
  const front = `${question.subject} · ${question.chapter}：${question.stem}${optionLines}`
  const parts = [
    `参考答案：${question.answer || '待核'}`,
    `解析：${question.explanation || '请对照原文复核'}`,
    ...(cause ? [`错因：${cause}`] : []),
  ]
  return {
    front,
    back: parts.join('\n'),
    mode: 'feynman',
    source: {
      kind: 'exam',
      label: `${question.subject} · ${question.chapter}`,
    },
    tags: ['四六级错题', question.subject, question.kind, ...(cause ? [cause] : [])],
  }
}

export function ExamCardButton({ question, cause }: { question: Question; cause?: string }) {
  const [saved, setSaved] = useState(false)

  function handleSave() {
    enqueueCardDraft(buildExamCardDraft(question, cause))
    setSaved(true)
  }

  return (
    <span className="sv-row" style={{ gap: 8, display: 'inline-flex' }}>
      <button type="button" onClick={handleSave}>
        {saved ? '已存入记忆卡' : '存入记忆卡'}
      </button>
      {saved && (
        <a href="#cards" className="sv-muted" style={{ fontSize: 12 }}>
          去合卷复测 →
        </a>
      )}
    </span>
  )
}
