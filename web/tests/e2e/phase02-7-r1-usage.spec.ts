import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const EXPECTED = JSON.parse(process.env.PHASE02_7_R1_EXPECTED || '{}') as Record<
  string,
  { recorded?: number; cny?: string; usd?: string; partial?: number; not_sent?: number; unknown?: number }
>
const ARTIFACT_DIR = process.env.PHASE02_7_R1_ARTIFACT_DIR || ''
const LOG_DIR = process.env.PHASE02_7_R1_LOG_DIR || path.join(process.cwd(), 'logs')

type PhaseCounts = Record<string, number>
const perPhase: Record<string, PhaseCounts> = {}
let phase = 'init'
const phaseDurations: Record<string, number> = {}

function markPhase(next: string) {
  phase = next
  perPhase[phase] = {}
}

function countRequest(url: string) {
  const parsed = new URL(url)
  if (!parsed.pathname.startsWith('/api/settings/usage/') && parsed.pathname !== '/api/settings/model-budget') {
    return
  }
  const key = `${parsed.pathname}${parsed.searchParams.get('preset') ? `:${parsed.searchParams.get('preset')}` : ''}`
  perPhase[phase] = perPhase[phase] || {}
  perPhase[phase][key] = (perPhase[phase][key] || 0) + 1
}

type JsonResponse = {
  ok(): boolean
  status(): number
  url(): string
  json(): Promise<unknown>
}

async function jsonOf<T = unknown>(response: JsonResponse): Promise<T> {
  expect(response.ok(), `unexpected HTTP ${response.status()} for ${response.url()}`).toBeTruthy()
  return (await response.json()) as T
}

async function waitOverview(page: Page, preset: string, extra = '') {
  const started = Date.now()
  const [response] = await Promise.all([
    page.waitForResponse(r => {
      const u = new URL(r.url())
      return (
        u.pathname === '/api/settings/usage/overview' &&
        u.searchParams.get('preset') === preset &&
        (!extra || r.url().includes(extra))
      )
    }),
    page.locator(`[data-preset="${preset}"]`).click(),
  ])
  const duration = Date.now() - started
  phaseDurations[phase] = duration
  return { data: await jsonOf<any>(response), duration }
}

function expectWindow(data: any, expected: { recorded?: number; cny?: string; usd?: string; partial?: number; not_sent?: number; unknown?: number }) {
  expect(data.counts.recorded_call_count).toBe(expected.recorded)
  const cny = Number(data.estimated_costs_by_currency?.CNY || '0')
  const usd = Number(data.estimated_costs_by_currency?.USD || '0')
  expect(cny).toBeCloseTo(Number(expected.cny || '0'), 9)
  expect(usd).toBeCloseTo(Number(expected.usd || '0'), 9)
  if (expected.partial != null) expect(data.cost_coverage.partial_cost_calls).toBe(expected.partial)
  if (expected.not_sent != null) expect(data.cost_coverage.not_sent_calls).toBe(expected.not_sent)
  if (expected.unknown != null) expect(data.cost_coverage.unknown_cost_calls).toBe(expected.unknown)
}

test('Phase 02.7-R1 browser closure: alerts, budget, pricing, filters and status states', async ({ page }) => {
  page.on('request', request => countRequest(request.url()))
  markPhase('init')
  const initialOverview = page.waitForResponse(r => r.url().includes('/api/settings/usage/overview'))
  const initialTrends = page.waitForResponse(r => r.url().includes('/api/settings/usage/trends'))
  await page.goto('/settings/usage')
  await Promise.all([initialOverview, initialTrends])
  await expect(page.getByTestId('overview-recorded-count')).toBeVisible()

  // Date preset labels are localized in Chinese.
  for (const text of ['今天', '昨天', '近 7 天', '近 30 天', '本月']) {
    await expect(page.locator('[data-preset]').filter({ hasText: text }).first()).toBeVisible()
  }

  const initCounts = { ...perPhase.init }
  expect(initCounts['/api/settings/usage/overview:last_30d']).toBe(1)
  expect(initCounts['/api/settings/usage/trends:last_30d']).toBe(1)
  expect(initCounts['/api/settings/usage/pricing']).toBeUndefined()
  expect(initCounts['/api/settings/usage/alerts']).toBeUndefined()

  // ---- Date presets: strict counts and currency deltas -------------------
  markPhase('presets')
  const today = await waitOverview(page, 'today')
  expectWindow(today.data, EXPECTED.today || {})
  await expect(page.getByTestId('overview-estimated-cost')).toContainText(EXPECTED.today?.cny || '')

  const yesterday = await waitOverview(page, 'yesterday')
  expectWindow(yesterday.data, EXPECTED.yesterday || {})

  const last7 = await waitOverview(page, 'last_7d')
  expectWindow(last7.data, EXPECTED.last_7d || {})

  const last30 = await waitOverview(page, 'last_30d')
  expectWindow(last30.data, EXPECTED.last_30d || {})

  const thisMonth = await waitOverview(page, 'this_month')
  expectWindow(thisMonth.data, EXPECTED.this_month || {})

  // Custom date range = yesterday only.
  await page.locator('[data-preset="custom"]').click()
  const customPromise = page.waitForResponse(r => {
    const u = new URL(r.url())
    return u.pathname === '/api/settings/usage/overview' && u.searchParams.get('preset') === 'custom'
  })
  const boundaries = (EXPECTED as any).day_boundaries || {}
  await page.getByTestId('usage-custom-start').fill(boundaries.yesterday_start || '')
  await page.getByTestId('usage-custom-end').fill(boundaries.yesterday_start || '')
  const custom = await jsonOf<any>(await customPromise)
  expectWindow(custom, EXPECTED.custom_yesterday || {})

  // Rapid switching must settle on the newest query, not an older response.
  await page.locator('[data-preset="today"]').click()
  await page.locator('[data-preset="last_30d"]').click()
  const rapidResponse = page.waitForResponse(r => {
    const u = new URL(r.url())
    return u.pathname === '/api/settings/usage/overview' && u.searchParams.get('preset') === 'yesterday'
  })
  await page.locator('[data-preset="yesterday"]').click()
  await jsonOf<any>(await rapidResponse)
  await expect(page.getByTestId('overview-estimated-cost')).toContainText(EXPECTED.yesterday?.cny || '')

  // ---- Model + task filters, calls, trends and CSV agree ----------------
  markPhase('filters')
  await waitOverview(page, 'last_30d')
  const modelWait = page.waitForResponse(r => {
    const u = new URL(r.url())
    return u.pathname === '/api/settings/usage/overview' && u.searchParams.get('model') === 'qwen-plus'
  })
  await page.getByTestId('usage-model-filter').fill('qwen-plus')
  const modelResponse = await modelWait
  const modelData = await jsonOf<any>(modelResponse)
  expectWindow(modelData, {
    recorded: EXPECTED.qwen_last_30d?.recorded,
    cny: EXPECTED.qwen_last_30d?.cny,
    unknown: EXPECTED.qwen_last_30d?.unknown,
  })

  const filteredWait = page.waitForResponse(r => {
    const u = new URL(r.url())
    return (
      u.pathname === '/api/settings/usage/overview' &&
      u.searchParams.get('model') === 'qwen-plus' &&
      u.searchParams.get('task_kind') === 'course_qa'
    )
  })
  await page.getByTestId('usage-task-filter').fill('course_qa')
  const filteredResponse = await filteredWait
  const filteredData = await jsonOf<any>(filteredResponse)
  expectWindow(filteredData, {
    recorded: EXPECTED.course_qa_last_30d?.recorded,
    cny: EXPECTED.course_qa_last_30d?.cny,
    unknown: EXPECTED.course_qa_last_30d?.unknown,
  })

  const callsResponsePromise = page.waitForResponse(r => {
    const u = new URL(r.url())
    return (
      u.pathname === '/api/settings/usage/calls' &&
      u.searchParams.get('model') === 'qwen-plus' &&
      u.searchParams.get('task_kind') === 'course_qa'
    )
  })
  await page.locator('[data-usage-tab="calls"]').click()
  const callsData = await jsonOf<any>(await callsResponsePromise)
  expect(callsData.total).toBe(EXPECTED.course_qa_last_30d?.recorded)
  expect(callsData.items.length).toBe(EXPECTED.course_qa_last_30d?.recorded)

  const trendsUrl =
    '/api/settings/usage/trends?preset=last_30d&data_scope=normal&model=qwen-plus&task_kind=course_qa'
  const trends = await jsonOf<any>(await page.request.get(trendsUrl))
  const trendTotal = (trends.days || []).reduce((sum: number, day: any) => sum + Number(day.recorded_call_count || 0), 0)
  expect(trendTotal).toBe(filteredData.counts.recorded_call_count)

  const csvUrl =
    '/api/settings/usage/export.csv?preset=last_30d&data_scope=normal&model=qwen-plus&task_kind=course_qa'
  const csvResponse = await page.request.get(csvUrl)
  expect(csvResponse.ok()).toBeTruthy()
  const csvText = await csvResponse.text()
  const csvRows = csvText.split(/\r?\n/).filter(line => line.trim().length > 0).length - 1
  expect(csvRows).toBe(callsData.total)

  // Pagination only reloads call details.
  markPhase('calls_page_2')
  const clearedFilters = page.waitForResponse(r => r.url().includes('/api/settings/usage/calls') && !r.url().includes('page=2'))
  await page.getByTestId('usage-model-filter').fill('')
  await page.getByTestId('usage-task-filter').fill('')
  await clearedFilters
  const nextPage = page.waitForResponse(r => r.url().includes('/api/settings/usage/calls') && r.url().includes('page=2'))
  await page.getByRole('button', { name: /下一页|Next page/ }).click()
  const page2 = await jsonOf<any>(await nextPage)
  expect(page2.page).toBe(2)
  const page2Calls = Object.keys(perPhase.calls_page_2 || {}).filter(key => key.startsWith('/api/settings/usage/calls'))
  expect(page2Calls.length).toBeGreaterThan(0)
  expect(Object.keys(perPhase.calls_page_2 || {}).filter(key => !key.startsWith('/api/settings/usage/calls'))).toHaveLength(0)

  // Partial / not-sent / local-estimated states are visible in call details.
  markPhase('status_rows')
  const todayCalls = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/calls') && r.url().includes('preset=today')
  )
  await page.locator('[data-preset="today"]').click()
  await todayCalls

  const partialCalls = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/calls') && r.url().includes('task_kind=course_qa')
  )
  await page.getByTestId('usage-task-filter').fill('course_qa')
  await partialCalls
  await expect(page.locator('[data-entry-id="r1_today_partial"]')).toContainText(/部分已知|Partially known/)

  const notSentCalls = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/calls') && r.url().includes('task_kind=homework_grading')
  )
  await page.getByTestId('usage-task-filter').fill('homework_grading')
  await notSentCalls
  await expect(page.locator('[data-entry-id="r1_today_not_sent"]')).toContainText(/未发送|Not sent/)

  const localCalls = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/calls') && r.url().includes('task_kind=coding_assist')
  )
  await page.getByTestId('usage-task-filter').fill('coding_assist')
  await localCalls
  await expect(page.locator('[data-entry-id="r1_today_local"]')).toContainText(/LOCAL_ESTIMATED|本地/)

  if (ARTIFACT_DIR) {
    fs.mkdirSync(path.join(ARTIFACT_DIR, 'screenshots'), { recursive: true })
    await page.screenshot({
      path: path.join(ARTIFACT_DIR, 'screenshots', 'r1-partial-usage-status.png'),
      fullPage: true,
    })
  }

  // ---- Cost alert save + reload + coverage warning ----------------------
  markPhase('alerts')
  const initialAlerts = page.waitForResponse(r => r.url().includes('/api/settings/usage/alerts'))
  await page.locator('[data-usage-tab="budget"]').click()
  await initialAlerts
  await expect(page.getByTestId('usage-alert-daily')).toHaveValue('0.004')
  await expect(page.getByRole('note').filter({ hasText: /未知|unknown/i })).toBeVisible()
  await page.getByTestId('usage-alert-daily').fill('0.0045')
  const alertPut = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/alerts') && r.request().method() === 'PUT'
  )
  await page.getByTestId('usage-alert-save').click()
  const alertPayload = await jsonOf<any>(await alertPut)
  expect(alertPayload.alerts.settings.daily_limit).toBe('0.0045')
  await expect(page.getByRole('status').first()).toBeVisible()

  const alertsAfterReload = page.waitForResponse(r => r.url().includes('/api/settings/usage/alerts'))
  await page.reload()
  await page.locator('[data-usage-tab="budget"]').click()
  await alertsAfterReload
  await expect(page.getByTestId('usage-alert-daily')).toHaveValue('0.0045')
  await expect(page.getByRole('status').first()).toBeVisible()
  const alertsApi = await jsonOf<any>(await page.request.get('/api/settings/usage/alerts'))
  expect(alertsApi.alerts.settings.daily_limit).toBe('0.0045')

  if (ARTIFACT_DIR) {
    await page.screenshot({
      path: path.join(ARTIFACT_DIR, 'screenshots', 'r1-alerts-saved.png'),
      fullPage: true,
    })
  }

  // ---- Request budget save + async initial value + reload ---------------
  markPhase('budget')
  const budgetLimit = String((EXPECTED as any).budget_limit)
  await expect(page.getByTestId('usage-budget-llm')).toHaveValue('100')
  await page.getByTestId('usage-budget-llm').fill(budgetLimit)
  const budgetPut = page.waitForResponse(
    r => r.url().includes('/api/settings/model-budget') && r.request().method() === 'PUT'
  )
  await page.getByTestId('usage-budget-save').click()
  const budgetPayload = await jsonOf<any>(await budgetPut)
  expect(Number(budgetPayload.settings.llm_max_calls)).toBe(Number(budgetLimit))

  const budgetAfterReload = page.waitForResponse(r => r.url().includes('/api/settings/model-budget'))
  await page.reload()
  await page.locator('[data-usage-tab="budget"]').click()
  await budgetAfterReload
  await expect(page.getByTestId('usage-budget-llm')).toHaveValue(budgetLimit)
  const budgetApi = await jsonOf<any>(await page.request.get('/api/settings/model-budget'))
  expect(Number(budgetApi.settings.llm_max_calls)).toBe(Number(budgetLimit))

  if (ARTIFACT_DIR) {
    await page.screenshot({
      path: path.join(ARTIFACT_DIR, 'screenshots', 'r1-budget-saved.png'),
      fullPage: true,
    })
  }

  // ---- Custom model price save + version + historical isolation ---------
  markPhase('pricing')
  const initialPricing = page.waitForResponse(r => r.url().includes('/api/settings/usage/pricing'))
  await page.locator('[data-usage-tab="pricing"]').click()
  await initialPricing
  await page.getByTestId('usage-price-provider').fill('r1vendor')
  await page.getByTestId('usage-price-profile').fill('r1profile')
  await page.getByTestId('usage-price-model').fill('r1-model')
  await page.getByTestId('usage-price-input').fill('2')
  await page.getByTestId('usage-price-output').fill('6')
  const pricingPut = page.waitForResponse(
    r => r.url().includes('/api/settings/usage/pricing') && r.request().method() === 'PUT'
  )
  await page.getByTestId('usage-price-save').click()
  await jsonOf<any>(await pricingPut)
  await expect(page.getByText('r1-model').first()).toBeVisible()
  const pricingAfterSave = await jsonOf<any>(await page.request.get('/api/settings/usage/pricing'))
  const versionAfterSave = (pricingAfterSave.custom_rules || []).find(
    (rule: any) => rule.canonical_model_key === 'r1vendor:r1profile:r1-model'
  )?.version_id
  expect(versionAfterSave).toBeTruthy()

  if (ARTIFACT_DIR) {
    await page.screenshot({
      path: path.join(ARTIFACT_DIR, 'screenshots', 'r1-price-saved.png'),
      fullPage: true,
    })
  }

  const pricingAfterReload = page.waitForResponse(r => r.url().includes('/api/settings/usage/pricing'))
  await page.reload()
  await page.locator('[data-usage-tab="pricing"]').click()
  await pricingAfterReload
  await expect(page.getByText('r1-model').first()).toBeVisible()
  const pricingApi = await jsonOf<any>(await page.request.get('/api/settings/usage/pricing'))
  const savedRule = (pricingApi.custom_rules || []).find(
    (rule: any) => rule.canonical_model_key === 'r1vendor:r1profile:r1-model'
  )
  expect(savedRule).toBeTruthy()
  expect(savedRule.version_id).toBe(versionAfterSave)

  // Historical call is not silently repriced by the new rule.
  markPhase('historical_check')
  await page.locator('[data-preset="today"]').click()
  await page.locator('[data-usage-tab="calls"]').click()
  const historicalCalls = page.waitForResponse(
    r =>
      r.url().includes('/api/settings/usage/calls') &&
      r.url().includes('model=r1-model') &&
      !r.url().includes('task_kind=')
  )
  await page.getByTestId('usage-task-filter').fill('')
  await page.getByTestId('usage-model-filter').fill('r1-model')
  await historicalCalls
  await expect(page.locator('[data-entry-id="r1_today_hist_price"]')).toContainText(/未知|unknown/i)

  if (ARTIFACT_DIR) {
    await page.screenshot({
      path: path.join(ARTIFACT_DIR, 'screenshots', 'r1-filter-results.png'),
      fullPage: true,
    })
  }

  // ---- API request-count evidence ---------------------------------------
  fs.mkdirSync(LOG_DIR, { recursive: true })
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-api-counts.json'),
    JSON.stringify({ per_phase: perPhase, phase_durations_ms: phaseDurations }, null, 2),
    'utf-8'
  )
})
