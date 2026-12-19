'use client'

import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { usageInputClass as inputClass, usageSelectClass as selectClass, usageSubPanelClass as subPanelClass } from './styles'
import {
  saveModelBudgetSettings,
  saveUsageAlerts,
  type UsageAlertsPageResponse,
} from '@/lib/usage-statistics'

export function UsageBudgetAlertsPanel({
  alertsPage,
  budgetConfig,
  onUpdated,
}: {
  alertsPage: UsageAlertsPageResponse | null
  budgetConfig: Record<string, unknown> | null
  onUpdated: () => void
}) {
  const { t } = useTranslation()
  const evaluation = alertsPage?.alerts
  const cfg = evaluation?.settings
  const statusObj = (alertsPage?.budget_status ?? {}) as Record<string, unknown>
  const scopes = (statusObj.scopes ?? {}) as Record<
    string,
    { limit?: number | null; used?: number | null; remaining?: number | null; enforced?: boolean }
  >

  const [enabled, setEnabled] = useState(Boolean(cfg?.enabled))
  const [currency, setCurrency] = useState(cfg?.currency || 'CNY')
  const [dailyLimit, setDailyLimit] = useState(cfg?.daily_limit || '')
  const [monthlyLimit, setMonthlyLimit] = useState(cfg?.monthly_limit || '')
  const [savingAlerts, setSavingAlerts] = useState(false)
  const [alertFeedback, setAlertFeedback] = useState<string | null>(null)

  const initialBudget = budgetConfig ?? {}
  const [budgetEnabled, setBudgetEnabled] = useState(Boolean(initialBudget.enabled))
  const [llmMax, setLlmMax] = useState(
    initialBudget.llm_max_calls == null ? '' : String(initialBudget.llm_max_calls)
  )
  const [embMax, setEmbMax] = useState(
    initialBudget.embedding_max_calls == null ? '' : String(initialBudget.embedding_max_calls)
  )
  const [sessMax, setSessMax] = useState(
    initialBudget.session_max_calls == null ? '' : String(initialBudget.session_max_calls)
  )
  const [globalMax, setGlobalMax] = useState(
    initialBudget.global_max_calls == null ? '' : String(initialBudget.global_max_calls)
  )
  const [savingBudget, setSavingBudget] = useState(false)
  const [budgetFeedback, setBudgetFeedback] = useState<string | null>(null)
  const alertsDirty = useRef(false)
  const budgetDirty = useRef(false)

  // The panel mounts before its static config arrives; seed the form from the
  // server values once loaded without clobbering unsaved user edits.
  useEffect(() => {
    if (!cfg || alertsDirty.current) return
    setEnabled(Boolean(cfg.enabled))
    setCurrency(cfg.currency || 'CNY')
    setDailyLimit(cfg.daily_limit || '')
    setMonthlyLimit(cfg.monthly_limit || '')
  }, [cfg])

  useEffect(() => {
    if (!budgetConfig || budgetDirty.current) return
    setBudgetEnabled(Boolean(budgetConfig.enabled))
    setLlmMax(
      budgetConfig.llm_max_calls == null ? '' : String(budgetConfig.llm_max_calls)
    )
    setEmbMax(
      budgetConfig.embedding_max_calls == null
        ? ''
        : String(budgetConfig.embedding_max_calls)
    )
    setSessMax(
      budgetConfig.session_max_calls == null
        ? ''
        : String(budgetConfig.session_max_calls)
    )
    setGlobalMax(
      budgetConfig.global_max_calls == null
        ? ''
        : String(budgetConfig.global_max_calls)
    )
  }, [budgetConfig])

  const handleSaveAlerts = async (e: FormEvent) => {
    e.preventDefault()
    setSavingAlerts(true)
    setAlertFeedback(null)
    try {
      await saveUsageAlerts({
        enabled,
        currency: currency || 'CNY',
        daily_limit: dailyLimit.trim() || null,
        monthly_limit: monthlyLimit.trim() || null,
        thresholds_percent: [50, 80, 100],
      })
      alertsDirty.current = false
      setAlertFeedback(t('Soft cost alert settings saved.'))
      onUpdated()
    } catch (err) {
      setAlertFeedback(err instanceof Error ? err.message : t('Failed to save cost alerts.'))
    } finally {
      setSavingAlerts(false)
    }
  }

  const handleSaveBudget = async (e: FormEvent) => {
    e.preventDefault()
    setSavingBudget(true)
    setBudgetFeedback(null)
    const parseIntOrNull = (raw: string) => (raw.trim() === '' ? null : Number(raw.trim()))
    try {
      await saveModelBudgetSettings({
        ...initialBudget,
        enabled: budgetEnabled,
        llm_max_calls: parseIntOrNull(llmMax),
        embedding_max_calls: parseIntOrNull(embMax),
        session_max_calls: parseIntOrNull(sessMax),
        global_max_calls: parseIntOrNull(globalMax),
      })
      budgetDirty.current = false
      setBudgetFeedback(t('Request budget settings updated.'))
      onUpdated()
    } catch (err) {
      setBudgetFeedback(err instanceof Error ? err.message : t('Failed to update request budget.'))
    } finally {
      setSavingBudget(false)
    }
  }

  return (
    <div className="space-y-6">
      <div
        role="note"
        className="rounded-xl border border-blue-500/35 bg-blue-500/10 px-4 py-3 text-xs text-blue-800 dark:text-blue-200"
      >
        <p className="font-medium">
          {t(
            'Request-count budgets are enforceable hard limits; cost alerts are soft advisory notices based on known estimated costs only, not real vendor billing.'
          )}
        </p>
      </div>

      {evaluation?.incomplete_coverage_warning && (
        <div
          role="note"
          className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-200"
        >
          {t(
            'Cost data is incomplete ({{unknown}} unknown call(s) this month); staying under the soft alert does not guarantee all real vendor charges remain below your target.',
            { unknown: evaluation.monthly_unknown_cost_calls }
          )}
        </div>
      )}

      {(evaluation?.triggered_alerts?.length ?? 0) > 0 && (
        <div className="space-y-2">
          {evaluation!.triggered_alerts!.map(item => (
            <div
              key={`${item.period}:${item.currency}`}
              role="status"
              className="rounded-xl border border-amber-500/50 bg-amber-500/15 px-4 py-2.5 text-xs text-amber-800 dark:text-amber-200"
            >
              {t(
                'Soft cost alert ({{period}}): estimated {{spent}} {{currency}} reached {{pct}}% of {{limit}} {{currency}} target (non-blocking).',
                {
                  period: item.period,
                  spent: item.estimated_spent,
                  currency: item.currency,
                  pct: item.percent_reached,
                  limit: item.alert_limit,
                }
              )}
            </div>
          ))}
        </div>
      )}

      <section className={`${subPanelClass} space-y-4 p-4`} aria-label={t('Request count budget')}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">{t('Request-count hard budget')}</h3>
          <span className="text-xs text-[var(--muted-foreground)]">
            {t('Mode: {{mode}} · Precision: {{precision}}', {
              mode: String(statusObj.runtime_mode ?? 'normal'),
              precision: String(statusObj.precision ?? 'unrestricted'),
            })}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {(['global', 'llm', 'embedding', 'session', 'task'] as const).map(scopeKey => {
            const sc = scopes[scopeKey] ?? {}
            return (
              <div
                key={scopeKey}
                className="rounded-lg border border-[var(--border)] bg-[var(--background)] p-3 text-xs"
              >
                <div className="font-medium uppercase text-[var(--muted-foreground)]">
                  {scopeKey}
                </div>
                <div className="mt-1 text-sm font-semibold tabular-nums">
                  {sc.used ?? '—'} / {sc.limit ?? t('Unlimited')}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--muted-foreground)]">
                  {t('Remaining')}: {sc.remaining ?? t('Unlimited')}
                </div>
              </div>
            )
          })}
        </div>

        {alertsPage?.can_edit_request_budget && budgetConfig && (
          <form onSubmit={handleSaveBudget} className="space-y-3 border-t border-[var(--border)] pt-3">
            <label className="flex items-center gap-2 text-xs font-medium">
              <input
                type="checkbox"
                data-testid="usage-budget-enabled"
                checked={budgetEnabled}
                onChange={e => {
                  budgetDirty.current = true
                  setBudgetEnabled(e.target.checked)
                }}
              />
              {t('Enable hard request-count budget')}
            </label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
              <label className="text-xs">
                <span className="mb-1 block text-[var(--muted-foreground)]">
                  {t('Global max calls')}
                </span>
                <input
                  type="number"
                  min={0}
                  data-testid="usage-budget-global"
                  value={globalMax}
                  onChange={e => {
                    budgetDirty.current = true
                    setGlobalMax(e.target.value)
                  }}
                  className={inputClass}
                />
              </label>
              <label className="text-xs">
                <span className="mb-1 block text-[var(--muted-foreground)]">
                  {t('LLM max calls')}
                </span>
                <input
                  type="number"
                  min={0}
                  data-testid="usage-budget-llm"
                  value={llmMax}
                  onChange={e => {
                    budgetDirty.current = true
                    setLlmMax(e.target.value)
                  }}
                  className={inputClass}
                />
              </label>
              <label className="text-xs">
                <span className="mb-1 block text-[var(--muted-foreground)]">
                  {t('Embedding max calls')}
                </span>
                <input
                  type="number"
                  min={0}
                  data-testid="usage-budget-embedding"
                  value={embMax}
                  onChange={e => {
                    budgetDirty.current = true
                    setEmbMax(e.target.value)
                  }}
                  className={inputClass}
                />
              </label>
              <label className="text-xs">
                <span className="mb-1 block text-[var(--muted-foreground)]">
                  {t('Session max calls')}
                </span>
                <input
                  type="number"
                  min={0}
                  data-testid="usage-budget-session"
                  value={sessMax}
                  onChange={e => {
                    budgetDirty.current = true
                    setSessMax(e.target.value)
                  }}
                  className={inputClass}
                />
              </label>
            </div>
            <div className="flex items-center gap-3">
              <button
                type="submit"
                data-testid="usage-budget-save"
                disabled={savingBudget}
                className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-xs font-medium text-[var(--primary-foreground)] disabled:opacity-50"
              >
                {savingBudget ? t('Saving…') : t('Save request budget')}
              </button>
              {budgetFeedback && (
                <span className="text-xs text-[var(--muted-foreground)]">{budgetFeedback}</span>
              )}
            </div>
          </form>
        )}
      </section>

      <section className={`${subPanelClass} space-y-4 p-4`} aria-label={t('Soft cost alerts')}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-medium">{t('Personal cost alert thresholds (soft reminder)')}</h3>
          <span className="text-xs text-[var(--muted-foreground)]">
            {t('Today {{day}} · This month {{month}} ({{currency}})', {
              day: evaluation?.daily_estimated_spent ?? '0',
              month: evaluation?.monthly_estimated_spent ?? '0',
              currency: cfg?.currency ?? 'CNY',
            })}
          </span>
        </div>

        <form onSubmit={handleSaveAlerts} className="space-y-3">
          <label className="flex items-center gap-2 text-xs font-medium">
            <input
              type="checkbox"
              data-testid="usage-alert-enabled"
              checked={enabled}
              onChange={e => {
                alertsDirty.current = true
                setEnabled(e.target.checked)
              }}
            />
            {t('Enable personal estimated-cost alerts (50% / 80% / 100%)')}
          </label>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Currency')}</span>
              <select
                data-testid="usage-alert-currency"
                value={currency}
                onChange={e => {
                  alertsDirty.current = true
                  setCurrency(e.target.value)
                }}
                className={selectClass}
              >
                <option value="CNY">CNY</option>
                <option value="USD">USD</option>
              </select>
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">
                {t('Daily alert target')}
              </span>
              <input
                type="text"
                data-testid="usage-alert-daily"
                value={dailyLimit}
                placeholder={t('Optional, e.g. 5.00')}
                onChange={e => {
                  alertsDirty.current = true
                  setDailyLimit(e.target.value)
                }}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">
                {t('Monthly alert target')}
              </span>
              <input
                type="text"
                data-testid="usage-alert-monthly"
                value={monthlyLimit}
                placeholder={t('Optional, e.g. 50.00')}
                onChange={e => {
                  alertsDirty.current = true
                  setMonthlyLimit(e.target.value)
                }}
                className={inputClass}
              />
            </label>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="submit"
              data-testid="usage-alert-save"
              disabled={savingAlerts}
              className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-xs font-medium text-[var(--primary-foreground)] disabled:opacity-50"
            >
              {savingAlerts ? t('Saving…') : t('Save cost alerts')}
            </button>
            {alertFeedback && (
              <span className="text-xs text-[var(--muted-foreground)]">{alertFeedback}</span>
            )}
          </div>
        </form>
      </section>
    </div>
  )
}
