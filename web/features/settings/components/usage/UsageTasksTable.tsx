'use client'

import { useTranslation } from 'react-i18next'
import { formatCurrencyMap, type UsageTasksItem } from '@/lib/usage-statistics'

export function UsageTasksTable({
  tasks,
  lang,
  onSelectTask,
}: {
  tasks: readonly UsageTasksItem[]
  lang: string
  onSelectTask?: (taskKind: string) => void
}) {
  const { t } = useTranslation()
  const n = (v?: number | null) => (v == null ? '—' : v.toLocaleString(lang))

  if (!tasks.length) {
    return (
      <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
        {t('No task breakdown records match the current filters.')}
      </div>
    )
  }

  return (
    <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
      <table className="w-full min-w-[720px] text-xs tabular-nums">
        <thead>
          <tr className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_45%,transparent)] text-[11px] text-[var(--muted-foreground)]">
            <th scope="col" className="px-3 py-3 text-left font-medium">
              {t('Task kind')}
            </th>
            <th scope="col" className="px-3 py-3 text-left font-medium">
              {t('Execution mode')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Calls')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Retries / Fallback / Failed')}
            </th>
            <th scope="col" className="px-3 py-3 text-right font-medium">
              {t('Total tokens')}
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
          {tasks.map(item => (
            <tr
              key={`${item.task_kind}:${item.background}`}
              onClick={() => onSelectTask?.(item.task_kind || '')}
              className="cursor-pointer border-b border-[var(--border)] last:border-0 hover:bg-[color-mix(in_srgb,var(--muted)_35%,transparent)]"
            >
              <th scope="row" className="px-3 py-3 text-left font-medium">
                {item.task_kind || 'unspecified'}
              </th>
              <td className="px-3 py-3 text-left">
                <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 text-[10px]">
                  {item.background ? t('Background') : t('Foreground')}
                </span>
              </td>
              <td className="px-3 py-3 text-right">{n(item.recorded_call_count)}</td>
              <td className="px-3 py-3 text-right">
                {n(item.retry_count)} / {n(item.fallback_count)} / {n(item.failed_response_count)}
              </td>
              <td className="px-3 py-3 text-right font-medium">{n(item.total_tokens)}</td>
              <td className="px-3 py-3 text-right font-medium">
                {Object.keys(item.estimated_costs_by_currency ?? {}).length
                  ? formatCurrencyMap(item.estimated_costs_by_currency)
                  : t('Cost unknown')}
              </td>
              <td className="px-3 py-3 text-right">
                {n(item.cost_coverage?.unknown_cost_calls)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
