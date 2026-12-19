'use client'

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronDown, Coins, DatabaseZap, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { UsageSummary } from './usage-summary'

export function UsageFooter({ turn, session }: { turn: UsageSummary; session: UsageSummary }) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState<'turn' | 'session'>('turn')
  const anchor = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const id = useId()
  const [position, setPosition] = useState({ top: 0, left: 0 })
  const summary = scope === 'turn' ? turn : session
  const shown = summary
  const number = (n?: number | null) => (n == null ? '—' : n.toLocaleString(i18n.language))
  const rate = (n?: number | null) => (n == null ? '—' : `${(n * 100).toFixed(1)}%`)
  const compact = new Intl.NumberFormat(i18n.language, {
    notation: 'compact',
    maximumFractionDigits: 1,
  })
  const tokenFigure = compact.format(turn.total_tokens ?? 0)
  const hitFigure = rate(turn.cache_hit_rate)
  const seconds = (n?: number | null) =>
    n == null ? '—' : t('{{value}} s', { value: n.toFixed(2) })
  const cacheKnown = Boolean(summary.cache_reported_calls)
  const uncached = cacheKnown
    ? Math.max(
        0,
        (summary.cache_input_tokens ?? 0) -
          (shown.cache_read_input_tokens ?? 0) -
          (shown.cache_creation_input_tokens ?? 0)
      )
    : null

  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const rect = anchor.current?.getBoundingClientRect()
      const box = panel.current?.getBoundingClientRect()
      if (!rect || !box) return
      const above = rect.top - box.height - 8
      setPosition({
        left: Math.max(12, Math.min(rect.right - box.width, window.innerWidth - box.width - 12)),
        top: Math.max(
          12,
          above >= 12 ? above : Math.min(rect.bottom + 8, window.innerHeight - box.height - 12)
        ),
      })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, scope])

  useEffect(() => {
    if (!open) return
    const dismiss = (e: PointerEvent) => {
      if (!panel.current?.contains(e.target as Node) && !anchor.current?.contains(e.target as Node))
        setOpen(false)
    }
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        anchor.current?.focus()
      }
    }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('keydown', escape)
    panel.current?.focus()
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('keydown', escape)
    }
  }, [open])

  const rows = [
    [t('Input tokens'), number(shown.prompt_tokens)],
    [t('Uncached input'), number(uncached)],
    [t('Cache read'), cacheKnown ? number(shown.cache_read_input_tokens) : '—'],
    [
      t('Cache write'),
      number(summary.cache_write_reported_calls ? summary.cache_creation_input_tokens : null),
    ],
    [t('Output tokens'), number(shown.completion_tokens)],
    [t('Reasoning tokens'), number(shown.reasoning_tokens)],
    [t('Cache hit rate'), rate(shown.cache_hit_rate)],
    [t('Model time'), seconds(shown.duration_seconds)],
    [t('TTFT'), seconds(shown.ttft_seconds)],
    [
      t('TPS'),
      shown.tokens_per_second == null
        ? '—'
        : t('{{value}} tok/s', { value: shown.tokens_per_second.toFixed(1) }),
    ],
  ]
  return (
    <>
      {/* Each figure carries its own icon. Where the row is narrow the words
          drop away and the two icons stand for them: the slot this sits in is
          the container measured, and the full wording stays the name. */}
      <button
        ref={anchor}
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-haspopup="dialog"
        aria-label={`${tokenFigure} ${t('tokens')}, ${t('Cache hit rate')} ${hitFigure}`}
        onClick={() => setOpen(!open)}
        className="inline-flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] tabular-nums text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--primary)] [@container(max-width:240px)]:gap-2 [@container(max-width:240px)]:px-2"
      >
        <span className="inline-flex items-center gap-1">
          <Coins size={12} strokeWidth={1.8} aria-hidden="true" />
          {tokenFigure}
          <span className="[@container(max-width:240px)]:hidden">{t('tokens')}</span>
        </span>
        <span className="inline-flex items-center gap-1">
          <DatabaseZap size={12} strokeWidth={1.8} aria-hidden="true" />
          <span className="[@container(max-width:240px)]:hidden">{t('Cache hit rate')}</span>
          {hitFigure}
        </span>
        <ChevronDown
          size={12}
          aria-hidden="true"
          className={`-ml-1 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>
      {open &&
        createPortal(
          <div
            ref={panel}
            id={id}
            role="dialog"
            aria-label={t('Token usage and performance')}
            tabIndex={-1}
            style={position}
            className="fixed z-[100] w-[272px] max-w-[calc(100vw-24px)] max-h-[calc(100dvh-24px)] overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--background)] p-3 text-xs text-[var(--foreground)] shadow-lg outline-none"
          >
            <div
              className="mb-3 flex items-center gap-1"
              role="group"
              aria-label={t('Statistics scope')}
            >
              {(['turn', 'session'] as const).map(value => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={scope === value}
                  onClick={() => {
                    setScope(value)
                  }}
                  className={`flex-1 rounded-md px-2 py-1 text-[11px] transition-colors ${scope === value ? 'bg-[var(--muted)] font-medium' : 'text-[var(--muted-foreground)] hover:bg-[var(--muted)]/50'}`}
                >
                  {value === 'turn' ? t('This turn') : t('This session')}
                </button>
              ))}
              <button
                type="button"
                aria-label={t('Close')}
                onClick={() => {
                  setOpen(false)
                  anchor.current?.focus()
                }}
                className="ml-1 rounded p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
              >
                <X size={13} />
              </button>
            </div>
            <div className="mb-2 flex items-baseline justify-between border-b border-[var(--border)] pb-2">
              <span className="font-medium">{t('Total tokens')}</span>
              <span className="text-base font-semibold tabular-nums">
                {number(shown.total_tokens)}
              </span>
            </div>
            <dl className="space-y-1.5">
              {rows.map(([label, value]) => (
                <div key={label} className="flex items-baseline justify-between gap-4">
                  <dt className="text-[11px] leading-4 text-[var(--muted-foreground)]">{label}</dt>
                  <dd className="shrink-0 text-[11px] leading-4 font-medium tabular-nums">
                    {value}
                  </dd>
                </div>
              ))}
            </dl>
            {(shown.call_details?.length ||
              shown.estimated_cost_summary ||
              shown.ledger_pending ||
              (shown.retry_calls ?? 0) > 0 ||
              (shown.fallback_calls ?? 0) > 0) && (
              <div className="mt-3 space-y-2 border-t border-[var(--border)] pt-2.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[var(--muted-foreground)]">{t('Estimated cost')}</span>
                  <span className="font-medium tabular-nums">
                    {shown.ledger_pending
                      ? t('Pending ledger update')
                      : Object.keys(shown.estimated_cost_summary?.by_currency ?? {}).length
                        ? Object.entries(shown.estimated_cost_summary!.by_currency!)
                            .map(([c, v]) => `${c} ${v}`)
                            .join(' · ')
                        : t('Cost unknown')}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-[var(--muted-foreground)]">
                  <span>
                    {t('Recorded calls: {{count}}', {
                      count: shown.call_details?.length || shown.total_calls || 0,
                    })}
                  </span>
                  {(shown.retry_calls ?? 0) > 0 && (
                    <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-700 dark:text-amber-300">
                      {t('Retries {{count}}', { count: shown.retry_calls ?? 0 })}
                    </span>
                  )}
                  {(shown.fallback_calls ?? 0) > 0 && (
                    <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-blue-700 dark:text-blue-300">
                      {t('Fallback {{count}}', { count: shown.fallback_calls ?? 0 })}
                    </span>
                  )}
                </div>
                {(shown.call_details?.length ?? 0) > 0 && (
                  <details className="rounded-lg border border-[var(--border)] p-1.5">
                    <summary className="cursor-pointer select-none text-[10px] font-medium text-[var(--muted-foreground)]">
                      {t('Call breakdown ({{count}})', {
                        count: shown.call_details!.length,
                      })}
                    </summary>
                    <ul className="mt-1.5 max-h-36 space-y-1 overflow-y-auto text-[10px]">
                      {shown.call_details!.map((c, idx) => {
                        const perCallCost = shown.estimated_cost_summary?.per_call?.[idx]
                        return (
                          <li
                            key={c.call_id || `${idx}-${c.model}`}
                            className="flex flex-col rounded bg-[color-mix(in_srgb,var(--muted)_35%,transparent)] px-1.5 py-1"
                          >
                            <div className="flex items-center justify-between gap-2 font-medium">
                              <span className="truncate">{c.canonical_model_key || c.model || '—'}</span>
                              <span className="shrink-0 tabular-nums">
                                {c.total_tokens != null ? `${number(c.total_tokens)} tok` : t('Unknown')}
                              </span>
                            </div>
                            <div className="flex items-center justify-between gap-2 text-[var(--muted-foreground)]">
                              <span>
                                {c.status || 'completed'}
                                {c.is_retry ? ` · ${t('Retry')}` : ''}
                                {c.is_fallback ? ` · ${t('Fallback')}` : ''}
                              </span>
                              <span>
                                {perCallCost?.is_known && perCallCost.total_cost != null && perCallCost.currency
                                  ? `${perCallCost.currency} ${perCallCost.total_cost}`
                                  : t('Cost unknown')}
                              </span>
                            </div>
                          </li>
                        )
                      })}
                    </ul>
                  </details>
                )}
              </div>
            )}
          </div>,
          document.body
        )}
    </>
  )
}
