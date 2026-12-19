'use client'

import { useMemo, useState } from 'react'
import {
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Legend,
  LinearScale,
  LineElement,
  PointElement,
  Tooltip as ChartTooltip,
} from 'chart.js'
import { Bar, Line } from 'react-chartjs-2'
import { useTranslation } from 'react-i18next'
import { usageSubPanelClass as subPanelClass } from './styles'
import type { UsageTrendsResponse } from '@/lib/usage-statistics'

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  BarElement,
  ChartTooltip,
  Legend
)

type TrendMetric = 'tokens' | 'cost' | 'calls'

export function UsageTrendCharts({ trends }: { trends: UsageTrendsResponse }) {
  const { t } = useTranslation()
  const [metric, setMetric] = useState<TrendMetric>('tokens')
  const days = useMemo(() => trends.days ?? [], [trends.days])
  const labels = useMemo(() => days.map(d => d.date.slice(5)), [days])

  const currencies = useMemo(() => {
    const set = new Set<string>()
    for (const d of days) {
      for (const c of Object.keys(d.estimated_costs_by_currency ?? {})) set.add(c)
    }
    return [...set].sort()
  }, [days])

  const chartData = useMemo(() => {
    if (metric === 'tokens') {
      return {
        labels,
        datasets: [
          {
            label: t('Input tokens'),
            data: days.map(d => d.prompt_tokens ?? 0),
            backgroundColor: 'rgba(16, 185, 129, 0.72)',
            borderColor: 'rgb(16, 185, 129)',
            borderRadius: 4,
          },
          {
            label: t('Output tokens'),
            data: days.map(d => d.completion_tokens ?? 0),
            backgroundColor: 'rgba(59, 130, 246, 0.72)',
            borderColor: 'rgb(59, 130, 246)',
            borderRadius: 4,
          },
        ],
      }
    }
    if (metric === 'calls') {
      return {
        labels,
        datasets: [
          {
            label: t('Recorded calls'),
            data: days.map(d => d.recorded_call_count ?? 0),
            backgroundColor: 'rgba(99, 102, 241, 0.75)',
            borderColor: 'rgb(99, 102, 241)',
            borderRadius: 4,
          },
          {
            label: t('Retries'),
            data: days.map(d => d.retry_count ?? 0),
            backgroundColor: 'rgba(245, 158, 11, 0.8)',
            borderColor: 'rgb(245, 158, 11)',
            borderRadius: 4,
          },
          {
            label: t('Failed calls'),
            data: days.map(d => d.failed_response_count ?? 0),
            backgroundColor: 'rgba(239, 68, 68, 0.8)',
            borderColor: 'rgb(239, 68, 68)',
            borderRadius: 4,
          },
        ],
      }
    }
    const palette = ['rgb(16, 185, 129)', 'rgb(59, 130, 246)', 'rgb(168, 85, 247)']
    const effectiveCurrencies = currencies.length ? currencies : ['CNY']
    return {
      labels,
      datasets: effectiveCurrencies.map((cur, idx) => ({
        label: `${cur} (${t('Estimated cost')})`,
        data: days.map(d => Number(d.estimated_costs_by_currency?.[cur] ?? 0)),
        borderColor: palette[idx % palette.length],
        backgroundColor: palette[idx % palette.length],
        tension: 0.25,
      })),
    }
  }, [metric, days, labels, currencies, t])

  const options = useMemo(
    () => ({
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'top' as const,
          labels: { boxWidth: 12, font: { size: 11 } },
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 10, font: { size: 10 } } },
        y: { beginAtZero: true, ticks: { font: { size: 10 } } },
      },
    }),
    []
  )

  return (
    <section className={`${subPanelClass} p-4`} aria-label={t('Usage trends')}>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{t('Daily usage trends')}</h3>
        <div className="inline-flex rounded-lg border border-[var(--border)] p-0.5 text-xs">
          {(
            [
              ['tokens', t('Token trend')],
              ['cost', t('Estimated cost trend')],
              ['calls', t('Call count trend')],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={metric === key}
              onClick={() => setMetric(key)}
              className={`rounded-md px-2.5 py-1 transition-colors ${
                metric === key
                  ? 'bg-[var(--accent)] font-medium text-[var(--foreground)]'
                  : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {!days.length ? (
        <div className="py-10 text-center text-xs text-[var(--muted-foreground)]">
          {t('No trend points available for this date range.')}
        </div>
      ) : (
        <div className="h-60 w-full">
          {metric === 'cost' ? (
            <Line data={chartData} options={options} />
          ) : (
            <Bar data={chartData} options={options} />
          )}
        </div>
      )}
    </section>
  )
}
