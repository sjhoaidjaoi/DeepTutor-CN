'use client'

import { useTranslation } from 'react-i18next'
import { formatCurrencyMap, type UsageModelsItem } from '@/lib/usage-statistics'

export function UsageModelsTable({
  models,
  lang,
  onSelectModel,
}: {
  models: readonly UsageModelsItem[]
  lang: string
  onSelectModel?: (canonicalModelKey: string) => void
}) {
  const { t } = useTranslation()
  const n = (v?: number | null) => (v == null ? '—' : v.toLocaleString(lang))

  if (!models.length) {
    return (
      <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
        {t('No model usage records match the current filters.')}
      </div>
    )
  }

  return (
    <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
      <table className="w-full min-w-[780px] text-xs tabular-nums">
        <thead>
          <tr className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_45%,transparent)] text-[11px] text-[var(--muted-foreground)]">
            <th scope="col" className="px-3 py-3 text-left font-medium">
              {t('Model & Profile')}
            </th>
            <th scope="col" className="px-3 py-3 text-left font-medium">
              {t('Service type')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Input / Output')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Total tokens')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Calls / Sends')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Retries / Failed')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Estimated cost')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Unknown cost')}
            </th>
          </tr>
        </thead>
        <tbody>
          {models.map(item => {
            const unknownCount = item.cost_coverage?.unknown_cost_calls ?? 0
            return (
              <tr
                key={`${item.provider}:${item.profile_id}:${item.model}:${item.service_type}`}
                onClick={() => onSelectModel?.(item.canonical_model_key || item.model || '')}
                className="cursor-pointer border-b border-[var(--border)] last:border-0 hover:bg-[color-mix(in_srgb,var(--muted)_35%,transparent)]"
              >
                <th scope="row" className="px-3 py-3 text-left font-medium">
                  <span className="block">{item.model || item.canonical_model_key || t('Unknown')}</span>
                  <span className="mt-0.5 block text-[10px] font-normal text-[var(--muted-foreground)]">
                    {[item.provider, item.profile_id].filter(Boolean).join(' · ') || '—'}
                  </span>
                </th>
                <td className="px-3 py-3 text-left">
                  <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 text-[10px]">
                    {item.service_type || 'llm'}
                  </span>
                </td>
                <td className="px-3 py-3 text-right">
                  {n(item.prompt_tokens)} / {n(item.completion_tokens)}
                </td>
                <td className="px-3 py-3 text-right font-medium">{n(item.total_tokens)}</td>
                <td className="px-3 py-3 text-right">
                  {n(item.recorded_call_count)} / {n(item.exact_network_attempt_count)}
                </td>
                <td className="px-3 py-3 text-right">
                  {n(item.retry_count)} / {n(item.failed_response_count)}
                </td>
                <td className="px-3 py-3 text-right font-medium">
                  {Object.keys(item.estimated_costs_by_currency ?? {}).length
                    ? formatCurrencyMap(item.estimated_costs_by_currency)
                    : t('Cost unknown')}
                </td>
                <td className="px-3 py-3 text-right">{n(unknownCount)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
