'use client'

import { useTranslation } from 'react-i18next'
import { usageSubPanelClass as subPanelClass } from './styles'
import { formatCurrencyMap, type UsageOverviewResponse } from '@/lib/usage-statistics'

export function UsageOverviewCards({
  overview,
  lang,
}: {
  overview: UsageOverviewResponse
  lang: string
}) {
  const { t } = useTranslation()
  const n = (v?: number | null) => (v == null ? '—' : v.toLocaleString(lang))
  const counts = overview.counts
  const tokens = overview.tokens
  const cov = overview.cost_coverage
  const costs = overview.estimated_costs_by_currency ?? {}
  const costEntries = Object.entries(costs)
  const hasKnownCost = costEntries.length > 0
  const unknownCostCount = cov?.unknown_cost_calls ?? 0
  const coverageRatio =
    cov?.coverage_ratio == null ? '—' : `${(cov.coverage_ratio * 100).toFixed(1)}%`

  const estimatedLabel =
    hasKnownCost && unknownCostCount > 0
      ? t('Estimated cost (known portion)')
      : t('Estimated cost')

  return (
    <div className="space-y-4">
      {unknownCostCount > 0 && (
        <div
          role="note"
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-700 dark:text-amber-300"
        >
          <p className="font-medium">
            {t(
              'Incomplete cost coverage: {{unknown}} call(s) have unknown cost (coverage {{coverage}}). Totals reflect the known portion only and do not imply remaining calls are free.',
              { unknown: unknownCostCount, coverage: coverageRatio }
            )}
          </p>
        </div>
      )}

      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className={`${subPanelClass} p-4`}>
          <dt className="text-xs text-[var(--muted-foreground)]">{estimatedLabel}</dt>
          <dd
            data-testid="overview-estimated-cost"
            className="mt-1.5 text-lg font-semibold tracking-tight tabular-nums"
          >
            {hasKnownCost ? formatCurrencyMap(costs) : t('Cost unknown')}
          </dd>
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            {t('Coverage {{coverage}} · Unknown {{unknown}} · Not sent {{notSent}}', {
              coverage: coverageRatio,
              unknown: unknownCostCount,
              notSent: cov?.not_sent_calls ?? 0,
            })}
          </p>
        </div>

        <div className={`${subPanelClass} p-4`}>
          <dt className="text-xs text-[var(--muted-foreground)]">{t('Input / Output tokens')}</dt>
          <dd className="mt-1.5 text-lg font-semibold tracking-tight tabular-nums">
            {n(tokens?.prompt_tokens)} / {n(tokens?.completion_tokens)}
          </dd>
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            {t('Cache read {{cache}} · Reasoning {{reasoning}} · Embedding {{emb}}', {
              cache: n(tokens?.cache_read_input_tokens),
              reasoning: n(tokens?.reasoning_tokens),
              emb: n(tokens?.embedding_tokens),
            })}
          </p>
        </div>

        <div className={`${subPanelClass} p-4`}>
          <dt className="text-xs text-[var(--muted-foreground)]">
            {t('Model calls / Confirmed sends')}
          </dt>
          <dd
            data-testid="overview-recorded-count"
            className="mt-1.5 text-lg font-semibold tracking-tight tabular-nums"
          >
            {n(counts?.recorded_call_count)} / {n(counts?.exact_network_attempt_count)}
          </dd>
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            {t('Logical {{logical}} · Invocation only {{inv}} · Unknown send {{unk}}', {
              logical: n(counts?.logical_request_count),
              inv: n(counts?.invocation_only_count),
              unk: n(counts?.unknown_send_count),
            })}
          </p>
        </div>

        <div className={`${subPanelClass} p-4`}>
          <dt className="text-xs text-[var(--muted-foreground)]">
            {t('Retries / Failures / Rejected')}
          </dt>
          <dd className="mt-1.5 text-lg font-semibold tracking-tight tabular-nums">
            {n(counts?.retry_count)} / {n(counts?.failed_response_count)} /{' '}
            {n(counts?.rejected_before_send_count)}
          </dd>
          <p className="mt-1 text-[11px] text-[var(--muted-foreground)]">
            {t('Unknown usage {{unkUsage}} · Fallback {{fb}}', {
              unkUsage: n(tokens?.unknown_usage_request_count),
              fb: n(counts?.fallback_count),
            })}
          </p>
        </div>
      </dl>

      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted-foreground)]">
        <span>
          {t(
            'Note: All displayed amounts are estimated costs based on configured rates, not official vendor bills.'
          )}
        </span>
        {overview.data_scope !== 'normal' && (
          <span className="rounded-md bg-amber-500/15 px-2 py-0.5 font-medium text-amber-700 dark:text-amber-300">
            {t('Current data scope: {{scope}} (includes non-production test rows)', {
              scope: overview.data_scope,
            })}
          </span>
        )}
      </div>
    </div>
  )
}
