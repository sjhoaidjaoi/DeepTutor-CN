import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import UsageSettingsSection from '@/features/settings/sections/UsageSettingsSection'
import { UsageFooter } from '@/features/chat/messages/UsageFooter'
import { activityCalendar, type UsageOverviewResponse, type UsageStatistics } from '@/lib/usage-statistics'
import type { UsageSummary } from '@/features/chat/messages/usage-summary'

const mocks = vi.hoisted(() => ({
  fetchStatistics: vi.fn(),
  fetchOverview: vi.fn(),
  fetchTrends: vi.fn(),
  fetchModels: vi.fn(),
  fetchTasks: vi.fn(),
  fetchCalls: vi.fn(),
  fetchPricing: vi.fn(),
  fetchAlerts: vi.fn(),
  fetchBudget: vi.fn(),
  downloadCsv: vi.fn(),
  savePricing: vi.fn(),
  saveAlerts: vi.fn(),
  push: vi.fn(),
}))

vi.mock('react-chartjs-2', () => ({
  Bar: () => <div data-testid="mock-bar-chart" />,
  Line: () => <div data-testid="mock-line-chart" />,
}))

vi.mock('@/lib/usage-statistics', async original => ({
  ...(await original<object>()),
  fetchUsageStatistics: mocks.fetchStatistics,
  fetchUsageOverview: mocks.fetchOverview,
  fetchUsageTrends: mocks.fetchTrends,
  fetchUsageModels: mocks.fetchModels,
  fetchUsageTasks: mocks.fetchTasks,
  fetchUsageCalls: mocks.fetchCalls,
  fetchUsagePricing: mocks.fetchPricing,
  fetchUsageAlerts: mocks.fetchAlerts,
  fetchModelBudgetSettings: mocks.fetchBudget,
  downloadUsageCsv: mocks.downloadCsv,
  saveCustomPriceRule: mocks.savePricing,
  saveUsageAlerts: mocks.saveAlerts,
}))

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push }),
  useSearchParams: () => new URLSearchParams('year=2026'),
}))

vi.mock('@/components/settings/shared', async original => ({
  ...(await original<object>()),
  SettingsPageHeader: ({ title }: { title: string }) => <h1>{title}</h1>,
}))

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, vars?: Record<string, unknown>) =>
      key.replace(/\{\{\s*(.*?)\s*\}\}/g, (_, k) => String(vars?.[k] ?? k)),
    i18n: { language: 'en' },
  }),
}))

const sampleYearly: UsageStatistics = {
  year: 2026,
  timezone: 'Asia/Shanghai',
  totals: {
    total_tokens: 1500,
    prompt_tokens: 1000,
    completion_tokens: 500,
    total_calls: 2,
    cache_read_input_tokens: 0,
    cache_creation_input_tokens: 0,
    cache_input_tokens: 0,
    cache_reported_calls: 0,
    cache_hit_rate: null,
    ttft_seconds: null,
    tokens_per_second: null,
    duration_seconds: 1.5,
    estimated_calls: 0,
  },
  days: activityCalendar([], 2026).dates,
  models: [],
  active_days: 0,
  sessions: 1,
  turns: 1,
  tracked_turns: 1,
  updated_at: 1767225600,
}

const sampleOverview: UsageOverviewResponse = {
  window: { preset: 'last_30d', timezone: 'Asia/Shanghai', start_date: '2026-11-10', end_date: '2026-12-09' },
  data_scope: 'normal',
  counts: {
    logical_request_count: 2,
    recorded_call_count: 3,
    exact_network_attempt_count: 3,
    invocation_only_count: 0,
    unknown_send_count: 0,
    successful_response_count: 2,
    failed_response_count: 1,
    rejected_before_send_count: 0,
    retry_count: 1,
    fallback_count: 0,
  },
  tokens: {
    prompt_tokens: 1000,
    completion_tokens: 500,
    total_tokens: 1500,
    cache_read_input_tokens: 200,
    cache_creation_input_tokens: 0,
    reasoning_tokens: 50,
    embedding_tokens: 300,
    unknown_usage_request_count: 1,
    by_source: {},
  },
  estimated_costs_by_currency: { CNY: '0.012', USD: '0.05' },
  cost_coverage: {
    known_cost_calls: 2,
    unknown_cost_calls: 1,
    partial_cost_calls: 1,
    not_sent_calls: 0,
    local_compute_calls: 0,
    reestimated_calls: 0,
    coverage_ratio: 0.6667,
    has_incomplete_coverage: true,
    unknown_reasons: { 'USAGE_UNKNOWN:usage_unknown': 1 },
    calls_by_currency: { CNY: 1, USD: 1 },
  },
  disclaimer: 'Estimated only',
  budget_status: { runtime_mode: 'normal', precision: 'unrestricted', scopes: {} },
  cost_alerts: {
    settings: { enabled: true, currency: 'CNY', daily_limit: '0.01', monthly_limit: '1.0', thresholds_percent: [50, 80, 100] },
    daily_estimated_spent: '0.012',
    monthly_estimated_spent: '0.012',
    daily_unknown_cost_calls: 1,
    monthly_unknown_cost_calls: 1,
    incomplete_coverage_warning: true,
    triggered_alerts: [
      {
        period: 'daily',
        currency: 'CNY',
        estimated_spent: '0.012',
        alert_limit: '0.01',
        percent_reached: 120,
        highest_threshold_percent: 100,
        unknown_cost_calls: 1,
        incomplete_coverage_warning: true,
        is_soft_alert: true,
        is_hard_limit: false,
      },
    ],
    is_soft_alert: true,
    is_hard_limit: false,
    notice: 'Soft alert',
  },
}

describe('Phase 02.7 Usage Management Center UI & Chat Turn UsageFooter', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.fetchStatistics.mockResolvedValue(sampleYearly)
    mocks.fetchOverview.mockResolvedValue(sampleOverview)
    mocks.fetchTrends.mockResolvedValue({
      window: { timezone: 'Asia/Shanghai', start_date: '2026-12-08', end_date: '2026-12-09' },
      data_scope: 'normal',
      days: [
        {
          date: '2026-12-09',
          prompt_tokens: 1000,
          completion_tokens: 500,
          total_tokens: 1500,
          recorded_call_count: 3,
          exact_network_attempt_count: 3,
          retry_count: 1,
          failed_response_count: 1,
          estimated_costs_by_currency: { CNY: '0.012' },
          unknown_cost_calls: 1,
        },
      ],
    })
    mocks.fetchModels.mockResolvedValue({
      window: { timezone: 'Asia/Shanghai', start_date: '2026-12-08', end_date: '2026-12-09' },
      models: [
        {
          provider: 'dashscope',
          profile_id: 'cn-main',
          model: 'qwen-plus',
          canonical_model_key: 'dashscope:cn-main:qwen-plus',
          service_type: 'llm',
          logical_request_count: 1,
          recorded_call_count: 2,
          exact_network_attempt_count: 2,
          invocation_only_count: 0,
          unknown_send_count: 0,
          successful_response_count: 1,
          failed_response_count: 1,
          rejected_before_send_count: 0,
          retry_count: 1,
          fallback_count: 0,
          prompt_tokens: 1000,
          completion_tokens: 500,
          total_tokens: 1500,
          cache_read_input_tokens: 0,
          cache_creation_input_tokens: 0,
          reasoning_tokens: 0,
          embedding_tokens: 0,
          unknown_usage_request_count: 1,
          estimated_costs_by_currency: { CNY: '0.012' },
          cost_coverage: sampleOverview.cost_coverage,
        },
      ],
    })
    mocks.fetchTasks.mockResolvedValue({
      window: { timezone: 'Asia/Shanghai', start_date: '2026-12-08', end_date: '2026-12-09' },
      tasks: [
        {
          task_kind: 'course_qa',
          background: false,
          logical_request_count: 1,
          recorded_call_count: 2,
          exact_network_attempt_count: 2,
          invocation_only_count: 0,
          unknown_send_count: 0,
          successful_response_count: 1,
          failed_response_count: 1,
          rejected_before_send_count: 0,
          retry_count: 1,
          fallback_count: 0,
          prompt_tokens: 1000,
          completion_tokens: 500,
          total_tokens: 1500,
          cache_read_input_tokens: 0,
          cache_creation_input_tokens: 0,
          reasoning_tokens: 0,
          embedding_tokens: 0,
          unknown_usage_request_count: 1,
          estimated_costs_by_currency: { CNY: '0.012' },
          cost_coverage: sampleOverview.cost_coverage,
        },
      ],
    })
    mocks.fetchCalls.mockResolvedValue({
      window: { timezone: 'Asia/Shanghai', start_date: '2026-12-08', end_date: '2026-12-09' },
      total: 1,
      page: 1,
      page_size: 20,
      has_more: false,
      items: [
        {
          entry_id: 'mreq_call_1',
          source_origin: 'reconciled',
          call_id: 'call_1',
          request_id: 'mreq_call_1',
          logical_request_id: 'mreq_logical_1',
          parent_request_id: '',
          attempt_id: 'mreq_call_1',
          attempt_index: 1,
          timestamp: 1765267200,
          timestamp_iso: '2026-12-09T08:00:00Z',
          session_id: 's1',
          turn_id: 't1',
          task_id: 'tk1',
          task_kind: 'course_qa',
          background: false,
          provider: 'dashscope',
          profile_id: 'cn-main',
          model: 'qwen-plus',
          canonical_model_key: 'dashscope:cn-main:qwen-plus',
          configured_model_key: 'dashscope:cn-main:qwen-plus',
          service_type: 'llm',
          status: 'success',
          response_status: 'http_200',
          http_status: 200,
          failure_category: '',
          budget_rejection_reason: '',
          sent_evidence: 'exact_network_sent',
          actually_sent: true,
          budget_precision: 'exact_network',
          is_retry: true,
          is_fallback: false,
          is_test_data: false,
          runtime_mode: 'normal',
          token_usage_source: 'PROVIDER_REPORTED',
          prompt_tokens: 1000,
          completion_tokens: 500,
          total_tokens: 1500,
          cache_read_input_tokens: 0,
          cache_creation_input_tokens: 0,
          reasoning_tokens: 0,
          duration_seconds: 0.85,
          partial_response: false,
          cancellation_status: 'none',
          cost: {
            status: 'ESTIMATED_FROM_PROVIDER_USAGE',
            is_known: true,
            total_cost: '0.012',
            currency: 'CNY',
            price_rule_id: 'cny-qwen',
            price_version_id: 'v1',
            price_source: 'user_custom',
            price_checked_at: '2026-12-09',
            reestimated_with_current_price: false,
            reason: 'estimated',
            billable_tokens_breakdown: {},
          },
        },
      ],
    })
    mocks.fetchPricing.mockResolvedValue({
      official_rules: [],
      custom_rules: [],
      notes: { estimated_only: 'Estimated', unknown_not_free: 'Unknown stays unknown', local_compute_note: 'Local note' },
    })
    mocks.fetchAlerts.mockResolvedValue({
      alerts: sampleOverview.cost_alerts,
      budget_status: { runtime_mode: 'normal', precision: 'unrestricted', scopes: { global: { used: 3, limit: 10000, remaining: 9997 } } },
      can_edit_request_budget: false,
    })
    mocks.downloadCsv.mockResolvedValue({ filename: 'deeptutor-usage-last_30d.csv', rowCount: 1, truncated: false })
  })

  it('renders separated currency costs, switches tabs, opens call detail, and triggers CSV export', async () => {
    render(<UsageSettingsSection />)
    expect(await screen.findByTestId('overview-estimated-cost')).toHaveTextContent('CNY 0.012 · USD 0.05')
    expect(screen.getByText(/Incomplete cost coverage: 1 call\(s\) have unknown cost/)).toBeVisible()

    // Switch to Model stats tab
    fireEvent.click(screen.getByRole('tab', { name: 'Model stats' }))
    expect(await screen.findByText('qwen-plus')).toBeVisible()

    // Switch to Call details tab and open detail dialog
    fireEvent.click(screen.getByRole('tab', { name: 'Call details' }))
    const rowText = await screen.findByText('qwen-plus')
    fireEvent.click(rowText)
    expect(await screen.findByTestId('call-detail-panel')).toHaveTextContent('mreq_logical_1')

    // Trigger CSV export
    fireEvent.click(screen.getByTestId('export-usage-csv-btn'))
    await waitFor(() => expect(mocks.downloadCsv).toHaveBeenCalledTimes(1))
  })

  it('shows multi-call breakdown and estimated costs in UsageFooter for complex turns', () => {
    const turn: UsageSummary = {
      total_tokens: 900,
      prompt_tokens: 600,
      completion_tokens: 300,
      total_calls: 2,
      retry_calls: 1,
      fallback_calls: 1,
      estimated_cost_summary: {
        by_currency: { CNY: '0.004' },
        per_call: [
          { status: 'USAGE_UNKNOWN', is_known: false, total_cost: null, currency: null },
          { status: 'ESTIMATED_FROM_PROVIDER_USAGE', is_known: true, total_cost: '0.004', currency: 'CNY' },
        ],
      },
      call_details: [
        { call_id: 'c1', model: 'qwen-plus', status: 'failed', is_retry: false },
        { call_id: 'c2', model: 'qwen-turbo', total_tokens: 900, status: 'completed', is_retry: true, is_fallback: true },
      ],
    }
    render(<UsageFooter turn={turn} session={turn} />)
    fireEvent.click(screen.getByRole('button', { name: /900 tokens/ }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('CNY 0.004')
    expect(dialog).toHaveTextContent('Recorded calls: 2')
    expect(dialog).toHaveTextContent('Call breakdown (2)')
    expect(dialog).toHaveTextContent('qwen-plus')
    expect(dialog).toHaveTextContent('qwen-turbo')
  })
})
