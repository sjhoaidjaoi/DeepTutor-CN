'use client'

import { useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import type { Drill } from '@/lib/course-library'
import { Prompt } from './C1Evidence'

const btn =
  'rounded-lg border border-border bg-background px-2 py-2 disabled:opacity-50 hover:bg-muted sm:px-3'

type Props = {
  active: Drill
  answer: string
  setAnswer: (value: string) => void
  sources: { id: string; label: string }[]
  send: (action: 'submit' | 'hint' | 'skip') => void
}

export function TrainingAnswer({ active, answer, setAnswer, sources, send }: Props) {
  const { t } = useTranslation()
  const composing = useRef(false)
  const hintId = useId()
  return (
    <form
      className="min-w-0 space-y-3 rounded-xl border border-border bg-card p-3 [overflow-wrap:anywhere] sm:p-4"
      onSubmit={e => {
        e.preventDefault()
        if (!composing.current && answer.trim()) send('submit')
      }}
    >
      <strong>
        {t('study.' + active.condition)} · {t('c1.role.' + active.role)} ·{' '}
        {t(
          active.pending_review
            ? 'study.pending_review'
            : active.eligible
              ? 'study.independent'
              : 'study.practice'
        )}
      </strong>
      {active.source_invalid ? (
        <p>{t('study.unavailable')}</p>
      ) : (
        active.citation_id && (
          <p className="break-words text-xs">
            {sources.find(s => s.id === active.citation_id)?.label ?? t('study.unavailable')}
          </p>
        )
      )}
      <Prompt row={active} />
      <p className="text-xs text-muted-foreground">{t('c1.reason.' + active.reason)}</p>
      {active.helped && (
        <p>
          {active.item.prompt
            ? '先写出公式，再代入数据，检查方向和正负号。'
            : t(
                active.item.array
                  ? active.item.rule === 'exit' || active.item.rule === 'reads'
                    ? 'c1.edgeHint'
                    : 'study.binaryHint'
                  : 'study.stackHint'
              )}
        </p>
      )}
      <label className="block">
        {t('study.answer')}{' '}
        <input
          value={answer}
          required
          maxLength={80}
          className="mt-1 min-w-0 w-full rounded-lg border border-border bg-background px-3 py-2"
          onCompositionStart={() => {
            composing.current = true
          }}
          onCompositionEnd={() => {
            composing.current = false
          }}
          onKeyDown={event => {
            if (
              event.key === 'Enter' &&
              (composing.current ||
                event.nativeEvent.isComposing ||
                event.keyCode === 229 ||
                event.repeat)
            ) {
              event.preventDefault()
            }
          }}
          onChange={e => setAnswer(e.target.value)}
        />
      </label>
      {!active.helped && (
        <p id={hintId} className="text-xs leading-5 text-muted-foreground">
          {t('c1.hintNote')}
        </p>
      )}
      <div className="flex flex-wrap gap-1.5 sm:gap-2">
        <button
          type="submit"
          disabled={!answer.trim()}
          className="rounded-lg bg-primary px-3 py-2 font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50 sm:px-4"
        >
          {t('study.submit')}
        </button>
        <button
          type="button"
          className={btn}
          disabled={active.helped}
          aria-describedby={active.helped ? undefined : hintId}
          onClick={() => void send('hint')}
        >
          {t('study.hint')}
        </button>
        <button type="button" className={btn} onClick={() => void send('skip')}>
          {t('study.skip')}
        </button>
      </div>
    </form>
  )
}
