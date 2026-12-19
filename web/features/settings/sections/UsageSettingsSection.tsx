'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Download, RefreshCw } from 'lucide-react'
import { useRouter, useSearchParams } from 'next/navigation'
import { useTranslation } from 'react-i18next'
import { SettingsPageHeader } from '@/components/settings/shared'
import { usageInputClass, usageSelectClass, usageSubPanelClass } from '../components/usage/styles'
import {
  downloadUsageCsv,
  fetchModelBudgetSettings,
  fetchUsageAlerts,
  fetchUsageCalls,
  fetchUsageModels,
  fetchUsageOverview,
  fetchUsagePricing,
  fetchUsageStatistics,
  fetchUsageTasks,
  fetchUsageTrends,
  usageYear,
  type ModelBudgetSnapshot,
  type UsageAlertsPageResponse,
  type UsageCallsResponse,
  type UsageDataScope,
  type UsageModelsResponse,
  type UsageOverviewResponse,
  type UsagePreset,
  type UsagePricingResponse,
  type UsageQueryParams,
  type UsageStatistics,
  type UsageTasksResponse,
  type UsageTrendsResponse,
} from '@/lib/usage-statistics'
import UsageActivity from '../components/UsageActivity'
import { UsageBudgetAlertsPanel } from '../components/usage/UsageBudgetAlertsPanel'
import { UsageCallsTable } from '../components/usage/UsageCallsTable'
import { UsageModelsTable } from '../components/usage/UsageModelsTable'
import { UsageOverviewCards } from '../components/usage/UsageOverviewCards'
import { UsagePricingPanel } from '../components/usage/UsagePricingPanel'
import { UsageTasksTable } from '../components/usage/UsageTasksTable'
import { UsageTrendCharts } from '../components/usage/UsageTrendCharts'
import { isApiError } from '@/shared/api/errors'

type CenterTab = 'overview' | 'models' | 'tasks' | 'calls' | 'budget' | 'pricing'

const PRESETS: { key: UsagePreset; labelKey: string }[] = [
  { key: 'today', labelKey: 'Today' },
  { key: 'yesterday', labelKey: 'Yesterday' },
  { key: 'last_7d', labelKey: 'Last 7 days' },
  { key: 'last_30d', labelKey: 'Last 30 days' },
  { key: 'this_month', labelKey: 'This month' },
  { key: 'custom', labelKey: 'Custom' },
]

export default function UsageSettingsSection() {
  const { t, i18n } = useTranslation()
  const router = useRouter()
  const search = useSearchParams()
  const currentYear = new Date().getFullYear()
  const year = usageYear(search.get('year'), currentYear)

  // Preserved upstream yearly activity state
  const [snapshot, setSnapshot] = useState<{
    key: string
    data: UsageStatistics | null
    error: string | null
  } | null>(null)
  const [revision, setRevision] = useState(0)
  const requestKey = `${year}:${revision}`
  const data = snapshot?.data
  const loading = snapshot?.key !== requestKey
  const error = !loading && Boolean(snapshot?.error)

  // Phase 02.7 Usage & Cost Management Center state
  const [activeTab, setActiveTab] = useState<CenterTab>('overview')
  const [preset, setPreset] = useState<UsagePreset>('last_30d')
  const [customStart, setCustomStart] = useState('')
  const [customEnd, setCustomEnd] = useState('')
  const [dataScope, setDataScope] = useState<UsageDataScope>('normal')
  const [modelFilter, setModelFilter] = useState('')
  const [taskFilter, setTaskFilter] = useState('')
  const [callsPage, setCallsPage] = useState(1)

  const [centerLoading, setCenterLoading] = useState(false)
  const [centerError, setCenterError] = useState<{ status?: number; message: string } | null>(null)
  const [overview, setOverview] = useState<UsageOverviewResponse | null>(null)
  const [trends, setTrends] = useState<UsageTrendsResponse | null>(null)
  const [modelsResp, setModelsResp] = useState<UsageModelsResponse | null>(null)
  const [tasksResp, setTasksResp] = useState<UsageTasksResponse | null>(null)
  const [callsResp, setCallsResp] = useState<UsageCallsResponse | null>(null)
  const [pricingResp, setPricingResp] = useState<UsagePricingResponse | null>(null)
  const [alertsResp, setAlertsResp] = useState<UsageAlertsPageResponse | null>(null)
  const [budgetSnap, setBudgetSnap] = useState<ModelBudgetSnapshot | null>(null)
  const [exportNotice, setExportNotice] = useState<string | null>(null)

  const changeYear = (next: number) => {
    const query = new URLSearchParams(search.toString())
    query.set('year', String(next))
    router.push(`/settings/usage?${query}`, { scroll: false })
  }

  useEffect(() => {
    const controller = new AbortController()
    fetchUsageStatistics(year, controller.signal)
      .then(value => {
        if (!controller.signal.aborted) setSnapshot({ key: requestKey, data: value, error: null })
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setSnapshot(previous => ({
            key: requestKey,
            data: previous?.data ?? null,
            error:
              failure instanceof Error
                ? `${failure.message}${isApiError(failure) && failure.status ? ` (HTTP ${failure.status})` : ''}`
                : 'Unable to load usage statistics.',
          }))
      })
    return () => controller.abort()
  }, [year, requestKey])

  // Debounce free-text filters so typing does not trigger one full query per keystroke.
  const [debouncedModelFilter, setDebouncedModelFilter] = useState('')
  const [debouncedTaskFilter, setDebouncedTaskFilter] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedModelFilter(modelFilter.trim())
      setDebouncedTaskFilter(taskFilter.trim())
    }, 300)
    return () => window.clearTimeout(timer)
  }, [modelFilter, taskFilter])

  const queryParams: UsageQueryParams = {
    preset,
    start_date: preset === 'custom' ? customStart : undefined,
    end_date: preset === 'custom' ? customEnd : undefined,
    data_scope: dataScope,
    model: debouncedModelFilter || undefined,
    task_kind: debouncedTaskFilter || undefined,
    page: callsPage,
    page_size: 20,
  }

  const customRangeIncomplete = preset === 'custom' && (!customStart || !customEnd)
  useEffect(() => {
    setCenterLoading(false)
  }, [activeTab, preset])
  const centerErrorFrom = useCallback(
    (err: unknown) => {
      const status = isApiError(err) ? err.status : undefined
      const msg = err instanceof Error ? err.message : t('Failed to load usage analytics.')
      setCenterError({ status, message: msg })
    },
    [t]
  )

  // Query data is loaded per active tab so a page change or tab switch never
  // re-runs the whole ledger scan set.
  useEffect(() => {
    if (activeTab !== 'overview' || customRangeIncomplete) return
    const controller = new AbortController()
    setCenterLoading(true)
    setCenterError(null)
    Promise.all([
      fetchUsageOverview(queryParams, controller.signal),
      fetchUsageTrends(queryParams, controller.signal),
    ])
      .then(([ov, tr]) => {
        if (controller.signal.aborted) return
        setOverview(ov)
        setTrends(tr)
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
      .finally(() => {
        if (!controller.signal.aborted) setCenterLoading(false)
      })
    return () => controller.abort()
    // queryParams is intentionally represented by its primitive fields.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeTab,
    preset,
    customStart,
    customEnd,
    dataScope,
    debouncedModelFilter,
    debouncedTaskFilter,
    revision,
    customRangeIncomplete,
    centerErrorFrom,
  ])

  useEffect(() => {
    if (activeTab !== 'models' || customRangeIncomplete) return
    const controller = new AbortController()
    setCenterLoading(true)
    setCenterError(null)
    fetchUsageModels(queryParams, controller.signal)
      .then(value => {
        if (!controller.signal.aborted) setModelsResp(value)
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
      .finally(() => {
        if (!controller.signal.aborted) setCenterLoading(false)
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeTab,
    preset,
    customStart,
    customEnd,
    dataScope,
    debouncedModelFilter,
    debouncedTaskFilter,
    revision,
    customRangeIncomplete,
    centerErrorFrom,
  ])

  useEffect(() => {
    if (activeTab !== 'tasks' || customRangeIncomplete) return
    const controller = new AbortController()
    setCenterLoading(true)
    setCenterError(null)
    fetchUsageTasks(queryParams, controller.signal)
      .then(value => {
        if (!controller.signal.aborted) setTasksResp(value)
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
      .finally(() => {
        if (!controller.signal.aborted) setCenterLoading(false)
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeTab,
    preset,
    customStart,
    customEnd,
    dataScope,
    debouncedModelFilter,
    debouncedTaskFilter,
    revision,
    customRangeIncomplete,
    centerErrorFrom,
  ])

  useEffect(() => {
    if (activeTab !== 'calls' || customRangeIncomplete) return
    const controller = new AbortController()
    setCenterLoading(true)
    setCenterError(null)
    fetchUsageCalls(queryParams, controller.signal)
      .then(value => {
        if (!controller.signal.aborted) setCallsResp(value)
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
      .finally(() => {
        if (!controller.signal.aborted) setCenterLoading(false)
      })
    return () => controller.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeTab,
    preset,
    customStart,
    customEnd,
    dataScope,
    debouncedModelFilter,
    debouncedTaskFilter,
    callsPage,
    revision,
    customRangeIncomplete,
    centerErrorFrom,
  ])

  // Static configuration is loaded on first visit of its tab and after a save.
  const staticLoadedRef = useRef<{ budget: number | null; pricing: number | null }>({
    budget: null,
    pricing: null,
  })

  useEffect(() => {
    if (activeTab !== 'budget' || staticLoadedRef.current.budget === revision) return
    const controller = new AbortController()
    fetchUsageAlerts(undefined, controller.signal)
      .then(al => {
        if (controller.signal.aborted) return
        setAlertsResp(al)
        staticLoadedRef.current.budget = revision
        if (!al?.can_edit_request_budget) {
          setBudgetSnap(null)
          return
        }
        fetchModelBudgetSettings(controller.signal)
          .then(b => {
            if (!controller.signal.aborted) setBudgetSnap(b)
          })
          .catch(() => {
            // Non-fatal if budget settings endpoint is restricted
          })
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
    return () => controller.abort()
  }, [activeTab, revision, centerErrorFrom])

  useEffect(() => {
    if (activeTab !== 'pricing' || staticLoadedRef.current.pricing === revision) return
    const controller = new AbortController()
    fetchUsagePricing(controller.signal)
      .then(value => {
        if (controller.signal.aborted) return
        setPricingResp(value)
        staticLoadedRef.current.pricing = revision
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) centerErrorFrom(err)
      })
    return () => controller.abort()
  }, [activeTab, revision, centerErrorFrom])

  const handleExportCsv = async () => {
    setExportNotice(null)
    try {
      const res = await downloadUsageCsv(queryParams)
      setExportNotice(
        res.truncated
          ? t('Exported {{count}} rows (truncated at export cap).', { count: res.rowCount })
          : t('Exported {{count}} call records to CSV.', { count: res.rowCount })
      )
    } catch (err) {
      setExportNotice(err instanceof Error ? err.message : t('CSV export failed.'))
    }
  }

  const n = (value?: number | null) => (value == null ? '—' : value.toLocaleString(i18n.language))
  const percent = (value?: number | null) => (value == null ? '—' : `${(value * 100).toFixed(1)}%`)
  const visible = data?.year === year ? data : null
  const stats = visible?.totals
  const models = visible?.models.filter(model => model.model) ?? []
  const historical = visible?.models.filter(model => !model.model) ?? []

  return (
    <div className="space-y-8">
      <SettingsPageHeader
        title={t('Usage statistics')}
        description={t('Model usage across conversations, personalized learning, and background tasks.')}
      />

      {/* Phase 02.7 Usage, Cost Estimation & Model Invocation Management Center */}
      <section aria-label={t('Usage and cost management center')} className="space-y-5">
        <div className={`${usageSubPanelClass} space-y-4 p-4`}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('Date range presets')}>
              {PRESETS.map(p => (
                <button
                  key={p.key}
                  type="button"
                  data-preset={p.key}
                  aria-pressed={preset === p.key}
                  onClick={() => {
                    setPreset(p.key)
                    setCallsPage(1)
                  }}
                  className={`rounded-lg px-2.5 py-1.5 text-xs transition-colors ${
                    preset === p.key
                      ? 'bg-[var(--primary)] font-medium text-[var(--primary-foreground)]'
                      : 'border border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:bg-[var(--muted)]'
                  }`}
                >
                  {t(p.labelKey)}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handleExportCsv}
                data-testid="export-usage-csv-btn"
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-1.5 text-xs font-medium hover:bg-[var(--muted)]"
              >
                <Download size={14} />
                {t('Export CSV')}
              </button>
              <button
                type="button"
                aria-label={t('Refresh usage center')}
                disabled={centerLoading}
                onClick={() => setRevision(v => v + 1)}
                className="rounded-lg border border-[var(--border)] bg-[var(--background)] p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-40"
              >
                <RefreshCw size={14} className={centerLoading ? 'animate-spin' : ''} />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {preset === 'custom' && (
              <>
                <label className="text-xs">
                  <span className="mb-1 block text-[var(--muted-foreground)]">{t('Start date')}</span>
                  <input
                    type="date"
                    data-testid="usage-custom-start"
                    value={customStart}
                    onChange={e => {
                      setCustomStart(e.target.value)
                      setCallsPage(1)
                    }}
                    className={usageInputClass}
                  />
                </label>
                <label className="text-xs">
                  <span className="mb-1 block text-[var(--muted-foreground)]">{t('End date')}</span>
                  <input
                    type="date"
                    data-testid="usage-custom-end"
                    value={customEnd}
                    onChange={e => {
                      setCustomEnd(e.target.value)
                      setCallsPage(1)
                    }}
                    className={usageInputClass}
                  />
                </label>
              </>
            )}

            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Data scope')}</span>
              <select
                aria-label={t('Data scope')}
                value={dataScope}
                onChange={e => {
                  setDataScope(e.target.value as UsageDataScope)
                  setCallsPage(1)
                }}
                className={usageSelectClass}
              >
                <option value="normal">{t('Normal usage only')}</option>
                <option value="test">{t('Test & simulated data')}</option>
                <option value="all">{t('All records')}</option>
              </select>
            </label>

            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Filter by model')}</span>
              <input
                type="text"
                data-testid="usage-model-filter"
                value={modelFilter}
                placeholder={t('All models')}
                onChange={e => {
                  setModelFilter(e.target.value)
                  setCallsPage(1)
                }}
                className={usageInputClass}
              />
            </label>

            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Filter by task')}</span>
              <input
                type="text"
                data-testid="usage-task-filter"
                value={taskFilter}
                placeholder={t('All task kinds')}
                onChange={e => {
                  setTaskFilter(e.target.value)
                  setCallsPage(1)
                }}
                className={usageInputClass}
              />
            </label>
          </div>

          {exportNotice && (
            <p className="text-xs text-[var(--muted-foreground)]" role="status">
              {exportNotice}
            </p>
          )}
        </div>

        {/* Sub-navigation tabs */}
        <div
          className="flex flex-wrap gap-1.5 border-b border-[var(--border)] pb-2 text-xs"
          role="tablist"
          aria-label={t('Usage center sections')}
        >
          {(
            [
              ['overview', t('Overview & trends')],
              ['models', t('Model stats')],
              ['tasks', t('Task stats')],
              ['calls', t('Call details')],
              ['budget', t('Budget & alerts')],
              ['pricing', t('Pricing & notes')],
            ] as const
          ).map(([tabKey, tabLabel]) => (
            <button
              key={tabKey}
              type="button"
              role="tab"
              data-usage-tab={tabKey}
              aria-selected={activeTab === tabKey}
              onClick={() => {
                setActiveTab(tabKey)
                setCenterError(null)
              }}
              className={`rounded-lg px-3 py-1.5 transition-colors ${
                activeTab === tabKey
                  ? 'bg-[var(--accent)] font-medium text-[var(--foreground)]'
                  : 'text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]'
              }`}
            >
              {tabLabel}
            </button>
          ))}
        </div>

        {centerError && (
          <div className="rounded-xl border border-red-500/35 bg-red-500/10 px-4 py-3 text-xs text-red-700 dark:text-red-300">
            {centerError.status === 403
              ? t('You do not have permission to view this usage scope.')
              : centerError.message}
          </div>
        )}

        {activeTab === 'overview' && (
          <div className="space-y-5">
            {centerLoading && !overview ? (
              <div className="py-8 text-center text-xs text-[var(--muted-foreground)]">
                {t('Loading usage…')}
              </div>
            ) : overview ? (
              <UsageOverviewCards overview={overview} lang={i18n.language} />
            ) : null}
            {trends && <UsageTrendCharts trends={trends} />}
          </div>
        )}

        {activeTab === 'models' && (
          <UsageModelsTable
            models={modelsResp?.models ?? []}
            lang={i18n.language}
            onSelectModel={key => {
              setModelFilter(key)
              setCallsPage(1)
              setActiveTab('calls')
            }}
          />
        )}

        {activeTab === 'tasks' && (
          <UsageTasksTable
            tasks={tasksResp?.tasks ?? []}
            lang={i18n.language}
            onSelectTask={tk => {
              setTaskFilter(tk)
              setCallsPage(1)
              setActiveTab('calls')
            }}
          />
        )}

        {activeTab === 'calls' && (
          <UsageCallsTable
            callsData={callsResp}
            lang={i18n.language}
            page={callsPage}
            onPageChange={setCallsPage}
          />
        )}

        {activeTab === 'budget' && (
          <UsageBudgetAlertsPanel
            alertsPage={alertsResp}
            budgetConfig={budgetSnap?.settings ?? null}
            onUpdated={() => setRevision(v => v + 1)}
          />
        )}

        {activeTab === 'pricing' && (
          <UsagePricingPanel
            pricingData={pricingResp}
            onSaved={() => setRevision(v => v + 1)}
          />
        )}
      </section>

      {/* Preserved upstream yearly activity calendar & legacy summary */}
      <div className="border-t border-[var(--border)] pt-6">
        <div className="mb-6 flex items-center justify-between gap-3">
          <div className="inline-flex items-center gap-3 rounded-lg border border-[var(--border)] px-1 py-1">
            <button
              type="button"
              aria-label={t('Previous year')}
              disabled={year <= 1970}
              onClick={() => changeYear(year - 1)}
              className="rounded-md p-1.5 hover:bg-[var(--muted)] disabled:opacity-30"
            >
              <ChevronLeft size={15} />
            </button>
            <span className="min-w-12 text-center text-sm font-medium tabular-nums">{year}</span>
            <button
              type="button"
              aria-label={t('Next year')}
              disabled={year >= currentYear}
              onClick={() => changeYear(year + 1)}
              className="rounded-md p-1.5 hover:bg-[var(--muted)] disabled:opacity-30"
            >
              <ChevronRight size={15} />
            </button>
          </div>
          <button
            type="button"
            aria-label={t('Refresh usage')}
            disabled={loading}
            onClick={() => setRevision(value => value + 1)}
            className="rounded-lg p-2 text-[var(--muted-foreground)] hover:bg-[var(--muted)] disabled:opacity-40"
          >
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
        {error && (
          <div
            role="alert"
            className="mb-5 flex items-center justify-between rounded-lg bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-400"
          >
            <span>
              {t('Unable to load usage statistics.')}
              {snapshot?.error && <span className="mt-1 block break-words">{t(snapshot.error)}</span>}
            </span>
            <button
              type="button"
              onClick={() => setRevision(value => value + 1)}
              className="px-2 py-1 font-medium"
            >
              {t('Retry')}
            </button>
          </div>
        )}
        {loading && !visible && (
          <div role="status" className="py-16 text-center text-sm text-[var(--muted-foreground)]">
            {t('Loading usage…')}
          </div>
        )}
        {visible && (
          <div className="space-y-6" aria-busy={loading}>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
              {[
                [t('Total tokens'), visible.tracked_turns ? n(stats?.total_tokens) : '—'],
                [t('Input tokens'), visible.tracked_turns ? n(stats?.prompt_tokens) : '—'],
                [t('Output tokens'), visible.tracked_turns ? n(stats?.completion_tokens) : '—'],
                [t('Cache hit rate'), percent(stats?.cache_hit_rate)],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="mb-1.5 text-xs text-[var(--muted-foreground)]">{label}</dt>
                  <dd className="text-xl font-semibold tracking-tight tabular-nums">{value}</dd>
                </div>
              ))}
            </dl>
            <UsageActivity
              key={year}
              days={visible.days}
              year={year}
              activeDays={visible.active_days}
              turns={visible.turns}
            />
            <section aria-label={t('Usage by model')}>
              <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-sm font-medium">{t('Usage by model')}</h2>
                <span className="text-xs text-[var(--muted-foreground)]">
                  {t('{{calls}} LLM calls · {{sessions}} sessions', {
                    calls: n(stats?.total_calls),
                    sessions: n(visible.sessions),
                  })}
                </span>
              </div>
              {models.length ? (
                <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
                  <table className="w-full min-w-[720px] text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_40%,transparent)] text-[11px] text-[var(--muted-foreground)]">
                        {[
                          t('Model'),
                          t('Total tokens'),
                          t('Input tokens'),
                          t('Output tokens'),
                          t('Cache hit rate'),
                          t('LLM calls'),
                          t('TTFT'),
                          t('TPS'),
                        ].map((label, index) => (
                          <th
                            key={label}
                            scope="col"
                            className={`px-3 py-3 font-medium ${index ? 'text-right' : 'text-left'}`}
                          >
                            {label}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {models.map(model => (
                        <tr
                          key={JSON.stringify([model.provider, model.model])}
                          className="border-b border-[var(--border)] last:border-0 hover:bg-[color-mix(in_srgb,var(--muted)_30%,transparent)]"
                        >
                          <th
                            scope="row"
                            className="max-w-[220px] break-words px-3 py-3 text-left font-medium"
                          >
                            <span className="block">{model.model}</span>
                            {model.provider && (
                              <span className="mt-1 block text-[10px] font-normal text-[var(--muted-foreground)]">
                                {model.provider}
                              </span>
                            )}
                          </th>
                          <td className="px-3 py-3 text-right font-medium">
                            {n(model.total_tokens)}
                          </td>
                          <td className="px-3 py-3 text-right">{n(model.prompt_tokens)}</td>
                          <td className="px-3 py-3 text-right">{n(model.completion_tokens)}</td>
                          <td className="px-3 py-3 text-right">{percent(model.cache_hit_rate)}</td>
                          <td className="px-3 py-3 text-right">{n(model.total_calls)}</td>
                          <td className="whitespace-nowrap px-3 py-3 text-right">
                            {model.ttft_seconds == null
                              ? '—'
                              : t('{{value}} s', { value: model.ttft_seconds.toFixed(2) })}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 text-right">
                            {model.tokens_per_second == null
                              ? '—'
                              : t('{{value}} tok/s', { value: model.tokens_per_second.toFixed(1) })}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-[var(--border)] px-5 py-10 text-center text-sm text-[var(--muted-foreground)]">
                  {t('No recorded model usage for this year.')}
                </div>
              )}
              {historical.length > 0 && (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
                  <span>{t('Historical usage without recoverable model details')}</span>
                  <span className="tabular-nums">
                    {n(historical.reduce((sum, model) => sum + model.total_tokens, 0))} tokens
                  </span>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  )
}
