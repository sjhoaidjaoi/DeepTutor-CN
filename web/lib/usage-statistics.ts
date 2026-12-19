import type { components } from '@/contracts/generated/api'
import { apiFetch, requestJson } from '@/shared/api/client'

export type UsageStatistics = components['schemas']['UsageStatistics']
export type DailyUsage = components['schemas']['DailyUsage']
export type UsageOverviewResponse = components['schemas']['UsageOverviewResponse']
export type UsageTrendsResponse = components['schemas']['UsageTrendsResponse']
export type UsageModelsResponse = components['schemas']['UsageModelsResponse']
export type UsageModelsItem = components['schemas']['UsageModelBreakdownItem']
export type UsageTasksResponse = components['schemas']['UsageTasksResponse']
export type UsageTasksItem = components['schemas']['UsageTaskBreakdownItem']
export type UsageCallsResponse = components['schemas']['UsageCallsResponse']
export type UsageCallRecord = components['schemas']['UsageCallRecord']
export type UsagePricingResponse = components['schemas']['UsagePricingResponse']
export type UsagePriceRuleView = components['schemas']['UsagePriceRuleView']
export type CustomPriceRuleRequest = components['schemas']['CustomPriceRuleRequest']
export type UsageAlertsPageResponse = components['schemas']['UsageAlertsPageResponse']
export type UsageAlertsUpdateRequest = components['schemas']['UsageAlertsUpdateRequest']

export type UsagePreset = 'today' | 'yesterday' | 'last_7d' | 'last_30d' | 'this_month' | 'custom'
export type UsageDataScope = 'normal' | 'test' | 'all'

export interface UsageQueryParams {
  preset?: UsagePreset
  timezone?: string
  start_date?: string
  end_date?: string
  data_scope?: UsageDataScope
  provider?: string
  model?: string
  service_type?: string
  task_kind?: string
  status?: string
  background?: boolean
  page?: number
  page_size?: number
  allow_reestimate_with_latest?: boolean
}

export interface ModelBudgetSnapshot {
  settings: Record<string, unknown>
  effective: Record<string, unknown>
  status: Record<string, unknown>
  bounds: Record<string, unknown>
}

export function buildUsageQueryString(params: UsageQueryParams = {}): string {
  const timezone =
    params.timezone ||
    (typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : 'Asia/Shanghai') ||
    'Asia/Shanghai'
  const query = new URLSearchParams({
    preset: params.preset || 'last_30d',
    timezone,
    data_scope: params.data_scope || 'normal',
  })
  if (params.preset === 'custom' && params.start_date) query.set('start_date', params.start_date)
  if (params.preset === 'custom' && params.end_date) query.set('end_date', params.end_date)
  if (params.provider) query.set('provider', params.provider)
  if (params.model) query.set('model', params.model)
  if (params.service_type) query.set('service_type', params.service_type)
  if (params.task_kind) query.set('task_kind', params.task_kind)
  if (params.status) query.set('status', params.status)
  if (params.background !== undefined) query.set('background', String(params.background))
  if (params.page !== undefined) query.set('page', String(params.page))
  if (params.page_size !== undefined) query.set('page_size', String(params.page_size))
  if (params.allow_reestimate_with_latest) query.set('allow_reestimate_with_latest', 'true')
  return query.toString()
}

export async function fetchUsageStatistics(
  year: number,
  signal?: AbortSignal
): Promise<UsageStatistics> {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const query = new URLSearchParams({ year: String(year), timezone })
  return requestJson<UsageStatistics>(`/api/settings/usage?${query}`, { signal, scope: 'settings' })
}

export async function fetchUsageOverview(
  params: UsageQueryParams = {},
  signal?: AbortSignal
): Promise<UsageOverviewResponse> {
  const qs = buildUsageQueryString(params)
  return requestJson<UsageOverviewResponse>(`/api/settings/usage/overview?${qs}`, {
    signal,
    scope: 'settings',
  })
}

export async function fetchUsageTrends(
  params: UsageQueryParams = {},
  signal?: AbortSignal
): Promise<UsageTrendsResponse> {
  const qs = buildUsageQueryString(params)
  return requestJson<UsageTrendsResponse>(`/api/settings/usage/trends?${qs}`, {
    signal,
    scope: 'settings',
  })
}

export async function fetchUsageModels(
  params: UsageQueryParams = {},
  signal?: AbortSignal
): Promise<UsageModelsResponse> {
  const qs = buildUsageQueryString(params)
  return requestJson<UsageModelsResponse>(`/api/settings/usage/models?${qs}`, {
    signal,
    scope: 'settings',
  })
}

export async function fetchUsageTasks(
  params: UsageQueryParams = {},
  signal?: AbortSignal
): Promise<UsageTasksResponse> {
  const qs = buildUsageQueryString(params)
  return requestJson<UsageTasksResponse>(`/api/settings/usage/tasks?${qs}`, {
    signal,
    scope: 'settings',
  })
}

export async function fetchUsageCalls(
  params: UsageQueryParams = {},
  signal?: AbortSignal
): Promise<UsageCallsResponse> {
  const qs = buildUsageQueryString(params)
  return requestJson<UsageCallsResponse>(`/api/settings/usage/calls?${qs}`, {
    signal,
    scope: 'settings',
  })
}

export async function fetchUsagePricing(signal?: AbortSignal): Promise<UsagePricingResponse> {
  return requestJson<UsagePricingResponse>('/api/settings/usage/pricing', {
    signal,
    scope: 'settings',
  })
}

export async function saveCustomPriceRule(
  payload: CustomPriceRuleRequest
): Promise<UsagePricingResponse> {
  return requestJson<UsagePricingResponse>('/api/settings/usage/pricing', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    scope: 'settings',
  })
}

export async function fetchUsageAlerts(
  timezone?: string,
  signal?: AbortSignal
): Promise<UsageAlertsPageResponse> {
  const tz =
    timezone ||
    (typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : 'Asia/Shanghai') ||
    'Asia/Shanghai'
  const query = new URLSearchParams({ timezone: tz })
  return requestJson<UsageAlertsPageResponse>(`/api/settings/usage/alerts?${query}`, {
    signal,
    scope: 'settings',
  })
}

export async function saveUsageAlerts(
  payload: UsageAlertsUpdateRequest,
  timezone?: string
): Promise<UsageAlertsPageResponse> {
  const tz =
    timezone ||
    (typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : 'Asia/Shanghai') ||
    'Asia/Shanghai'
  const query = new URLSearchParams({ timezone: tz })
  return requestJson<UsageAlertsPageResponse>(`/api/settings/usage/alerts?${query}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    scope: 'settings',
  })
}

export async function fetchModelBudgetSettings(signal?: AbortSignal): Promise<ModelBudgetSnapshot> {
  return requestJson<ModelBudgetSnapshot>('/api/settings/model-budget', {
    signal,
    scope: 'settings',
  })
}

export async function saveModelBudgetSettings(
  payload: Record<string, unknown>
): Promise<ModelBudgetSnapshot> {
  return requestJson<ModelBudgetSnapshot>('/api/settings/model-budget', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    scope: 'settings',
  })
}

export async function downloadUsageCsv(
  params: UsageQueryParams = {}
): Promise<{ filename: string; rowCount: number; truncated: boolean }> {
  const qs = buildUsageQueryString(params)
  const response = await apiFetch(`/api/settings/usage/export.csv?${qs}`)
  if (!response.ok) {
    throw new Error(`CSV export failed (HTTP ${response.status})`)
  }
  const blob = await response.blob()
  const rowCount = Number(response.headers.get('x-export-row-count') || '0')
  const truncated = response.headers.get('x-export-truncated') === 'true'
  const filename = `deeptutor-usage-${params.preset || 'last_30d'}.csv`
  if (typeof window !== 'undefined' && typeof document !== 'undefined') {
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  }
  return { filename, rowCount, truncated }
}

export function formatCurrencyMap(costs?: Record<string, string> | null): string {
  if (!costs) return '—'
  const entries = Object.entries(costs)
  if (!entries.length) return '—'
  return entries.map(([currency, amount]) => `${currency} ${amount}`).join(' · ')
}

export function usageYear(value: string | null, current: number): number {
  const year = Number(value)
  return Number.isInteger(year) && year >= 1970 && year <= current ? year : current
}

/** UTC calendar arithmetic avoids DST gaps; the API already bins in local time. */
export function activityCalendar(days: readonly DailyUsage[], year: number) {
  const byDate = new Map(days.map(day => [day.date, day]))
  const start = new Date(Date.UTC(year, 0, 1))
  const offset = (start.getUTCDay() + 6) % 7
  const dates: DailyUsage[] = []
  for (
    let day = new Date(start);
    day.getUTCFullYear() === year;
    day.setUTCDate(day.getUTCDate() + 1)
  ) {
    const date = day.toISOString().slice(0, 10)
    dates.push(
      byDate.get(date) ?? { date, total_tokens: 0, total_calls: 0, turns: 0, tracked_turns: 0 }
    )
  }
  const weeks: (DailyUsage | null)[][] = []
  for (let week = 0; week < Math.ceil((offset + dates.length) / 7); week++) {
    weeks.push(
      Array.from({ length: 7 }, (_, weekday) => dates[week * 7 + weekday - offset] ?? null)
    )
  }
  return { weeks, dates, offset }
}
