'use client'

import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { usageInputClass as inputClass, usageSelectClass as selectClass, usageSubPanelClass as subPanelClass } from './styles'
import {
  saveCustomPriceRule,
  type UsagePriceRuleView,
  type UsagePricingResponse,
} from '@/lib/usage-statistics'

export function UsagePricingPanel({
  pricingData,
  onSaved,
}: {
  pricingData: UsagePricingResponse | null
  onSaved: () => void
}) {
  const { t } = useTranslation()
  const [providerId, setProviderId] = useState('dashscope')
  const [profileId, setProfileId] = useState('')
  const [vendorModelId, setVendorModelId] = useState('')
  const [serviceType, setServiceType] = useState<'llm' | 'embedding'>('llm')
  const [currency, setCurrency] = useState('CNY')
  const [priceUnit, setPriceUnit] = useState<'per_1m_tokens' | 'per_1k_tokens'>('per_1m_tokens')
  const [inputPrice, setInputPrice] = useState('')
  const [outputPrice, setOutputPrice] = useState('')
  const [notes, setNotes] = useState('')
  const [saving, setSaving] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)

  const handleSave = async (e: FormEvent) => {
    e.preventDefault()
    if (!vendorModelId.trim() || !inputPrice.trim()) {
      setFeedback(t('Please enter model name and input price.'))
      return
    }
    setSaving(true)
    setFeedback(null)
    try {
      await saveCustomPriceRule({
        canonical_model_key: profileId.trim()
          ? `${providerId.trim().toLowerCase()}:${profileId.trim()}:${vendorModelId.trim()}`
          : '',
        provider_id: providerId.trim(),
        profile_id: profileId.trim(),
        vendor_model_id: vendorModelId.trim(),
        service_type: serviceType,
        currency: currency.trim() || 'CNY',
        price_unit: priceUnit,
        pricing_mode: 'flat',
        reasoning_pricing_rule: 'included_in_output',
        input_price: inputPrice.trim(),
        output_price: outputPrice.trim() || null,
        notes: notes.trim(),
      })
      setFeedback(t('Custom price version saved.'))
      setVendorModelId('')
      setInputPrice('')
      setOutputPrice('')
      setNotes('')
      onSaved()
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : t('Failed to save custom price rule.'))
    } finally {
      setSaving(false)
    }
  }

  const renderTable = (rules: readonly UsagePriceRuleView[], emptyText: string) => {
    if (!rules.length) {
      return (
        <div className="rounded-xl border border-dashed border-[var(--border)] px-4 py-6 text-center text-xs text-[var(--muted-foreground)]">
          {emptyText}
        </div>
      )
    }
    return (
      <div className="overflow-x-auto rounded-xl border border-[var(--border)]">
        <table className="w-full min-w-[780px] text-xs tabular-nums">
          <thead>
            <tr className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--muted)_45%,transparent)] text-[11px] text-[var(--muted-foreground)]">
              <th scope="col" className="px-3 py-2.5 text-left font-medium">
                {t('Model & Provider')}
              </th>
              <th scope="col" className="px-3 py-2.5 text-left font-medium">
                {t('Currency & Unit')}
              </th>
              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                {t('Input / Output price')}
              </th>
              <th scope="col" className="px-3 py-2.5 text-left font-medium">
                {t('Evidence & Source')}
              </th>
              <th scope="col" className="px-3 py-2.5 text-left font-medium">
                {t('Version & Checked')}
              </th>
            </tr>
          </thead>
          <tbody>
            {rules.map(r => (
              <tr
                key={`${r.rule_id}:${r.version_id}`}
                className="border-b border-[var(--border)] last:border-0"
              >
                <th scope="row" className="px-3 py-2.5 text-left font-medium">
                  <span className="block">{r.vendor_model_id || r.canonical_model_key}</span>
                  <span className="block text-[10px] font-normal text-[var(--muted-foreground)]">
                    {[r.provider_id, r.profile_id, r.service_type].filter(Boolean).join(' · ')}
                  </span>
                </th>
                <td className="px-3 py-2.5 text-left">
                  {r.currency || '—'} · {r.price_unit}
                </td>
                <td className="px-3 py-2.5 text-right">
                  {r.input_price ?? t('Unknown')} / {r.output_price ?? t('Unknown')}
                </td>
                <td className="px-3 py-2.5 text-left">
                  <span className="block font-medium">{r.evidence_status}</span>
                  <span className="block max-w-[260px] truncate text-[10px] text-[var(--muted-foreground)]">
                    {r.notes || r.source_ref || r.source_type}
                  </span>
                </td>
                <td className="px-3 py-2.5 text-left text-[11px] text-[var(--muted-foreground)]">
                  <span className="block">{r.version_id}</span>
                  <span className="block">{r.checked_at}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <div className={`${subPanelClass} space-y-2 p-4 text-xs text-[var(--muted-foreground)]`}>
        <p>{pricingData?.notes?.estimated_only}</p>
        <p>{pricingData?.notes?.unknown_not_free}</p>
        <p>{pricingData?.notes?.local_compute_note}</p>
      </div>

      <section className="space-y-3">
        <h3 className="text-sm font-medium">{t('User custom pricing rules (versioned)')}</h3>
        {renderTable(pricingData?.custom_rules ?? [], t('No user custom pricing rules configured yet.'))}

        <form onSubmit={handleSave} className={`${subPanelClass} space-y-3 p-4`}>
          <h4 className="text-xs font-medium">{t('Add or update custom price version')}</h4>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Provider')}</span>
              <input
                type="text"
                value={providerId}
                data-testid="usage-price-provider"
                onChange={e => setProviderId(e.target.value)}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">
                {t('Profile (optional)')}
              </span>
              <input
                type="text"
                value={profileId}
                data-testid="usage-price-profile"
                onChange={e => setProfileId(e.target.value)}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Model ID')}</span>
              <input
                type="text"
                value={vendorModelId}
                data-testid="usage-price-model"
                placeholder="qwen-plus"
                onChange={e => setVendorModelId(e.target.value)}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Service type')}</span>
              <select
                value={serviceType}
                onChange={e => setServiceType(e.target.value as 'llm' | 'embedding')}
                className={selectClass}
              >
                <option value="llm">llm</option>
                <option value="embedding">embedding</option>
              </select>
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Currency')}</span>
              <select
                value={currency}
                onChange={e => setCurrency(e.target.value)}
                className={selectClass}
              >
                <option value="CNY">CNY</option>
                <option value="USD">USD</option>
              </select>
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Price unit')}</span>
              <select
                value={priceUnit}
                onChange={e =>
                  setPriceUnit(e.target.value as 'per_1m_tokens' | 'per_1k_tokens')
                }
                className={selectClass}
              >
                <option value="per_1m_tokens">{t('Per 1M tokens')}</option>
                <option value="per_1k_tokens">{t('Per 1K tokens')}</option>
              </select>
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Input price')}</span>
              <input
                type="text"
                value={inputPrice}
                data-testid="usage-price-input"
                placeholder="2.0"
                onChange={e => setInputPrice(e.target.value)}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Output price')}</span>
              <input
                type="text"
                value={outputPrice}
                data-testid="usage-price-output"
                placeholder="6.0"
                onChange={e => setOutputPrice(e.target.value)}
                className={inputClass}
              />
            </label>
            <label className="text-xs">
              <span className="mb-1 block text-[var(--muted-foreground)]">{t('Notes')}</span>
              <input
                type="text"
                value={notes}
                onChange={e => setNotes(e.target.value)}
                className={inputClass}
              />
            </label>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="submit"
              disabled={saving}
              data-testid="usage-price-save"
              className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-xs font-medium text-[var(--primary-foreground)] disabled:opacity-50"
            >
              {saving ? t('Saving…') : t('Save custom price')}
            </button>
            {feedback && (
              <span className="text-xs text-[var(--muted-foreground)]">{feedback}</span>
            )}
          </div>
        </form>
      </section>

      <section className="space-y-3">
        <h3 className="text-sm font-medium">{t('Official & local compute provenance catalog')}</h3>
        {renderTable(pricingData?.official_rules ?? [], t('No catalog rules loaded.'))}
      </section>
    </div>
  )
}
