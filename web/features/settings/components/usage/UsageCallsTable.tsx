'use client'

import { useState } from 'react'
import { ChevronLeft, ChevronRight, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { usageSubPanelClass as subPanelClass } from './styles'
import type { UsageCallRecord, UsageCallsResponse } from '@/lib/usage-statistics'

export function UsageCallsTable({
  callsData,
  lang,
  page,
  onPageChange,
}: {
  callsData: UsageCallsResponse | null
  lang: string
  page: number
  onPageChange: (nextPage: number) => void
}) {
  const { t } = useTranslation()
  const [selected, setSelected] = useState<UsageCallRecord | null>(null)
  const items = callsData?.items ?? []
  const total = callsData?.total ?? 0
  const pageSize = callsData?.page_size ?? 20
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const n = (v?: number | null) => (v == null ? '—' : v.toLocaleString(lang))

  const formatCostCell = (row: UsageCallRecord) => {
    const cost = row.cost
    if (cost?.status === 'NOT_SENT') return t('Not sent')
    if (cost?.status === 'NO_EXTERNAL_API_FEE_LOCAL_COMPUTE') return t('Local compute')
    if (cost?.is_known && cost.total_cost != null && cost.currency) {
      return `${cost.currency} ${cost.total_cost}`
    }
    if (cost?.status === 'ESTIMATED_PARTIAL') {
      const knownParts = [
        cost.input_cost != null ? `${t('Input')} ${cost.input_cost}` : null,
        cost.output_cost != null ? `${t('Output')} ${cost.output_cost}` : null,
      ].filter(Boolean)
      return knownParts.length
        ? `${t('Partially known')}: ${knownParts.join(' / ')}`
        : t('Partially known (usage incomplete)')
    }
    return t('Cost unknown')
  }

  return (
    <div className="space-y-4">
      {!items.length ? (
        <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
          {t('No call records match the current filters.')}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
          <table className="w-full min-w-[900px] text-xs tabular-nums">
            <thead>
              <tr className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_45%,transparent)] text-[11px] text-[var(--muted-foreground)]">
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Time')}
                </th>
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Actual model')}
                </th>
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Service & task')}
                </th>
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Status & evidence')}
                </th>
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Token source')}
                </th>
                <th scope="col" className="px-3 py-3 text-right font-medium">
                  {t('Tokens')}
                </th>
                <th scope="col" className="px-3 py-3 text-right font-medium">
                  {t('Estimated cost')}
                </th>
                <th scope="col" className="px-3 py-3 text-left font-medium">
                  {t('Failure category')}
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map(row => (
                <tr
                  key={row.entry_id}
                  data-entry-id={row.entry_id}
                  onClick={() => setSelected(row)}
                  className="cursor-pointer border-b border-[var(--border)] last:border-0 hover:bg-[color-mix(in_srgb,var(--muted)_35%,transparent)]"
                >
                  <td className="whitespace-nowrap px-3 py-3 text-[11px] text-[var(--muted-foreground)]">
                    {new Date(row.timestamp * 1000).toLocaleString(lang)}
                  </td>
                  <th scope="row" className="px-3 py-3 text-left font-medium">
                    <span className="block">{row.model || row.canonical_model_key || t('Unknown')}</span>
                    <span className="mt-0.5 block text-[10px] font-normal text-[var(--muted-foreground)]">
                      {[row.provider, row.profile_id].filter(Boolean).join(' · ') || '—'}
                    </span>
                  </th>
                  <td className="px-3 py-3 text-left">
                    <span className="block">{row.service_type}</span>
                    <span className="mt-0.5 block text-[10px] text-[var(--muted-foreground)]">
                      {row.task_kind}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-left">
                    <div className="flex flex-wrap items-center gap-1">
                      <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 text-[10px]">
                        {row.status}
                      </span>
                      {row.is_retry && (
                        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">
                          {t('Retry')}
                        </span>
                      )}
                      {row.is_fallback && (
                        <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-[10px] text-blue-700 dark:text-blue-300">
                          {t('Fallback')}
                        </span>
                      )}
                    </div>
                    <span className="mt-0.5 block text-[10px] text-[var(--muted-foreground)]">
                      {row.sent_evidence}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-left text-[11px]">{row.token_usage_source}</td>
                  <td className="px-3 py-3 text-right">
                    {row.total_tokens == null ? t('Unknown') : n(row.total_tokens)}
                  </td>
                  <td className="px-3 py-3 text-right font-medium">{formatCostCell(row)}</td>
                  <td className="px-3 py-3 text-left text-[11px] text-[var(--muted-foreground)]">
                    {row.failure_category || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
        <span>
          {t('Showing page {{page}} of {{totalPages}} ({{total}} records)', {
            page,
            totalPages,
            total,
          })}
        </span>
        <div className="inline-flex items-center gap-2">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
            aria-label={t('Previous page')}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1.5 hover:bg-[var(--muted)] disabled:opacity-40"
          >
            <ChevronLeft size={14} />
            {t('Previous')}
          </button>
          <button
            type="button"
            disabled={!callsData?.has_more}
            onClick={() => onPageChange(page + 1)}
            aria-label={t('Next page')}
            className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] px-2.5 py-1.5 hover:bg-[var(--muted)] disabled:opacity-40"
          >
            {t('Next')}
            <ChevronRight size={14} />
          </button>
        </div>
      </div>

      {selected && (
        <div
          role="dialog"
          aria-label={t('Call record details')}
          data-testid="call-detail-panel"
          className={`${subPanelClass} space-y-3 p-4 text-xs`}
        >
          <div className="flex items-center justify-between border-b border-[var(--border)] pb-2">
            <h4 className="text-sm font-medium">{t('Call record details')}</h4>
            <button
              type="button"
              aria-label={t('Close details')}
              onClick={() => setSelected(null)}
              className="rounded p-1 hover:bg-[var(--muted)]"
            >
              <X size={14} />
            </button>
          </div>
          <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Call ID / Entry ID')}</dt>
              <dd className="mt-0.5 break-all font-mono text-[11px]">{selected.entry_id}</dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Logical request ID')}</dt>
              <dd className="mt-0.5 break-all font-mono text-[11px]">
                {selected.logical_request_id || '—'}
              </dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Actual model')}</dt>
              <dd className="mt-0.5 font-medium">{selected.canonical_model_key || selected.model}</dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Configured model')}</dt>
              <dd className="mt-0.5">{selected.configured_model_key || '—'}</dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Send evidence & precision')}</dt>
              <dd className="mt-0.5">
                {selected.sent_evidence} ({selected.budget_precision})
              </dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Token breakdown')}</dt>
              <dd className="mt-0.5 tabular-nums">
                {t('In {{inT}} · Out {{outT}} · Cache {{cacheT}} · Reasoning {{reasonT}}', {
                  inT: n(selected.prompt_tokens),
                  outT: n(selected.completion_tokens),
                  cacheT: n(selected.cache_read_input_tokens),
                  reasonT: n(selected.reasoning_tokens),
                })}
              </dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Cost status & basis')}</dt>
              <dd className="mt-0.5">
                {selected.cost?.status}
                {selected.cost?.reason ? ` (${selected.cost.reason})` : ''}
              </dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Price version')}</dt>
              <dd className="mt-0.5">
                {selected.cost?.price_rule_id
                  ? `${selected.cost.price_rule_id} / ${selected.cost.price_version_id}`
                  : '—'}
              </dd>
            </div>
            <div>
              <dt className="text-[var(--muted-foreground)]">{t('Duration')}</dt>
              <dd className="mt-0.5 tabular-nums">
                {selected.duration_seconds == null
                  ? '—'
                  : t('{{value}} s', { value: selected.duration_seconds.toFixed(3) })}
              </dd>
            </div>
          </dl>
        </div>
      )}
    </div>
  )
}
