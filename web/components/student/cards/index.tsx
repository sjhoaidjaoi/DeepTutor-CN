'use client'

import { useEffect, useMemo, useState } from 'react'
import { download, useSection, useStudentTime } from '../shared'
import { CARDS_QUEUED_EVENT, drainCardDrafts } from './bridge'
import {
  cardMasteryStatus,
  createCard,
  exportAnkiTsv,
  initialCards,
  MAX_CARDS,
  reviewCard,
  sourceKindLabels,
  statusLabels,
  type CardMasteryStatus,
  type CardMode,
  type CardSourceKind,
  type CardsState,
  type Confidence,
  type RecallCard,
  type ReviewRating,
} from './model'
import './cards.css'

const confidenceOptions: [Confidence, string][] = [
  ['high', '很有把握'],
  ['mid', '有点犹豫'],
  ['low', '没把握'],
]

const ratingOptions: [ReviewRating, string][] = [
  ['again', '没想起 / 答错'],
  ['hard', '勉强想起'],
  ['good', '基本准确'],
  ['easy', '脱口而出'],
]

function mergeQueued(prev: CardsState, drafts: ReturnType<typeof drainCardDrafts>): CardsState {
  if (!drafts.length) return prev
  const nextItems = [...prev.items]
  for (const draft of drafts) {
    if (nextItems.length >= MAX_CARDS) break
    const front = draft.front.trim()
    if (!front) continue
    if (nextItems.some(c => c.front === front && c.source.label === draft.source.label)) continue
    nextItems.unshift(createCard(draft))
  }
  return { items: nextItems }
}

export default function Cards() {
  const [state, set] = useSection<CardsState>('cards', initialCards)
  const now = useStudentTime()
  const [statusFilter, setStatusFilter] = useState<'all' | CardMasteryStatus>('all')
  const [sourceFilter, setSourceFilter] = useState<'all' | CardSourceKind>('all')
  const [query, setQuery] = useState('')
  const [notice, setNotice] = useState('')

  // New card form
  const [front, setFront] = useState('')
  const [back, setBack] = useState('')
  const [mode, setMode] = useState<CardMode>('feynman')
  const [label, setLabel] = useState('')
  const [tagsText, setTagsText] = useState('')

  // Review drawer state
  const [reviewingId, setReviewingId] = useState<string | null>(null)
  const [confidence, setConfidence] = useState<Confidence | ''>('')
  const [attemptText, setAttemptText] = useState('')
  const [revealed, setRevealed] = useState(false)
  const [usedHint, setUsedHint] = useState(false)

  // Drain any queued cards sent from chat/photo/research outside StudentProvider
  useEffect(() => {
    const flush = () => {
      const drafts = drainCardDrafts()
      if (drafts.length) {
        set(prev => mergeQueued(prev, drafts))
        setNotice(`已导入 ${drafts.length} 张来自其他模块的记忆卡`)
      }
    }
    flush()
    window.addEventListener(CARDS_QUEUED_EVENT, flush)
    return () => window.removeEventListener(CARDS_QUEUED_EVENT, flush)
  }, [set])

  const counts = useMemo(() => {
    const res = { total: state.items.length, due: 0, false_mastery: 0, verified: 0 }
    for (const card of state.items) {
      const st = cardMasteryStatus(card, now)
      if (st === 'false_mastery') res.false_mastery += 1
      if (st === 'verified') res.verified += 1
      if (card.dueAt <= now) res.due += 1
    }
    return res
  }, [state.items, now])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return state.items.filter(card => {
      const st = cardMasteryStatus(card, now)
      if (statusFilter !== 'all' && st !== statusFilter) return false
      if (sourceFilter !== 'all' && card.source.kind !== sourceFilter) return false
      if (q && !(card.front + card.back + card.source.label + card.tags.join(' ')).toLowerCase().includes(q))
        return false
      return true
    })
  }, [state.items, statusFilter, sourceFilter, query, now])

  const reviewing = useMemo(
    () => state.items.find(c => c.id === reviewingId) ?? null,
    [state.items, reviewingId]
  )

  function openReview(card: RecallCard) {
    setReviewingId(card.id)
    setConfidence('')
    setAttemptText('')
    setRevealed(false)
    setUsedHint(false)
    setNotice('')
  }

  function startNextDue() {
    const dueCard =
      state.items.find(c => cardMasteryStatus(c, now) === 'false_mastery') ||
      state.items.find(c => c.dueAt <= now) ||
      state.items[0]
    if (dueCard) openReview(dueCard)
  }

  function handleRate(rating: ReviewRating) {
    if (!reviewing || !confidence) return
    const updated = reviewCard(reviewing, rating, confidence, usedHint, now)
    set(prev => ({
      items: prev.items.map(c => (c.id === updated.id ? updated : c)),
    }))
    const msg =
      rating === 'again' && confidence === 'high'
        ? `已标记为「假会 · 高把握误判」，将在 ${updated.intervalDays} 天后优先复测。`
        : updated.verifiedIndependent && !reviewing.verifiedIndependent
          ? `通过隔日无提示独立复测，已标记为「真会」，下次复习 ${updated.intervalDays} 天后。`
          : `已记录本次复测，下次复习约 ${updated.intervalDays} 天后。`
    setNotice(msg)
    setReviewingId(null)
  }

  return (
    <div className="sv-stack">
      <section className="rc-stats" aria-label="记忆卡统计">
        <div className="rc-stat">
          <span>总卡数</span>
          <strong>{counts.total}</strong>
        </div>
        <div className="rc-stat" data-tone="accent">
          <span>今日到期</span>
          <strong>{counts.due}</strong>
        </div>
        <div className="rc-stat" data-tone="danger">
          <span>假会错卡</span>
          <strong>{counts.false_mastery}</strong>
        </div>
        <div className="rc-stat" data-tone="success">
          <span>已独立验证</span>
          <strong>{counts.verified}</strong>
        </div>
      </section>

      {notice && (
        <p role="status" className="sv-muted">
          {notice}
        </p>
      )}

      {reviewing && (
        <section className="rc-review-box" aria-label="合卷复测抽屉">
          <div className="sv-row" style={{ justifyContent: 'space-between' }}>
            <div className="sv-row">
              <strong>合卷复测 · {reviewing.mode === 'cloze' ? '挖空回忆' : '费曼复述'}</strong>
              <span className="rc-badge">
                {sourceKindLabels[reviewing.source.kind]} · {reviewing.source.label}
                {reviewing.source.page ? ` P${reviewing.source.page}` : ''}
              </span>
            </div>
            <button type="button" onClick={() => setReviewingId(null)}>
              退出复测
            </button>
          </div>

          <p style={{ fontSize: 16, fontWeight: 500, whiteSpace: 'pre-wrap' }}>{reviewing.front}</p>

          <div>
            <p className="sv-muted" style={{ marginBottom: 6 }}>
              第 1 步：看答案前，先如实选择你现在的把握度
            </p>
            <div className="rc-conf-group" role="group" aria-label="自报把握度">
              {confidenceOptions.map(([val, text]) => (
                <button
                  key={val}
                  type="button"
                  className="rc-conf-btn"
                  aria-pressed={confidence === val}
                  onClick={() => setConfidence(val)}
                >
                  {text}
                </button>
              ))}
            </div>
          </div>

          <label className="block">
            <span className="sv-muted">可选：合卷写下你的费曼复述或答案草稿</span>
            <textarea
              className="w-full"
              rows={3}
              value={attemptText}
              onChange={e => setAttemptText(e.target.value)}
              placeholder="用自己的话复述关键原理、公式条件或核心结论…"
            />
          </label>

          {!revealed ? (
            <div className="sv-row">
              <button
                type="button"
                className="sv-primary"
                disabled={!confidence}
                onClick={() => setRevealed(true)}
              >
                查看参考答案
              </button>
              <button
                type="button"
                disabled={!confidence}
                onClick={() => {
                  setUsedHint(true)
                  setRevealed(true)
                }}
              >
                借助提示查看（不计入真会）
              </button>
            </div>
          ) : (
            <div className="sv-stack" style={{ gap: 10 }}>
              <div className="rc-answer-box">
                <div className="sv-muted" style={{ fontSize: 12, marginBottom: 4 }}>
                  参考答案
                </div>
                {reviewing.back}
              </div>
              <p className="sv-muted">第 2 步：对照参考答案评定本次掌握程度</p>
              <div className="sv-row">
                {ratingOptions.map(([val, text]) => (
                  <button
                    key={val}
                    type="button"
                    className={val === 'good' ? 'sv-primary' : ''}
                    onClick={() => handleRate(val)}
                  >
                    {text}
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      <section className="sv-card">
        <div className="sv-row" style={{ justifyContent: 'space-between' }}>
          <h2>新建记忆卡</h2>
          <div className="sv-row">
            <button
              type="button"
              className="sv-primary"
              disabled={!state.items.length}
              onClick={startNextDue}
            >
              开始合卷复测
            </button>
            <button
              type="button"
              disabled={!state.items.length}
              onClick={() =>
                download(
                  '知翎记忆卡-Anki.tsv',
                  new Blob([exportAnkiTsv(state.items)], { type: 'text/tab-separated-values;charset=utf-8' })
                )
              }
            >
              导出 Anki TSV
            </button>
          </div>
        </div>
        <form
          className="sv-stack"
          style={{ gap: 10 }}
          onSubmit={e => {
            e.preventDefault()
            if (!front.trim() || !back.trim()) return
            if (state.items.length >= MAX_CARDS) {
              setNotice(`最多保存 ${MAX_CARDS} 张卡片`)
              return
            }
            const card = createCard({
              front,
              back,
              mode,
              source: { kind: 'manual', label: label || '手动录入' },
              tags: tagsText.split(/[,，\s]+/),
            })
            set(prev => ({ items: [card, ...prev.items] }))
            setFront('')
            setBack('')
            setLabel('')
            setTagsText('')
            setNotice('已新增记忆卡')
          }}
        >
          <div className="sv-row">
            <label>
              题型
              <select value={mode} onChange={e => setMode(e.target.value as CardMode)}>
                <option value="feynman">费曼复述</option>
                <option value="cloze">挖空回忆</option>
              </select>
            </label>
            <label>
              课程或出处
              <input
                value={label}
                onChange={e => setLabel(e.target.value)}
                placeholder="如 高等数学 · 第3章"
                maxLength={80}
              />
            </label>
            <label>
              标签
              <input
                value={tagsText}
                onChange={e => setTagsText(e.target.value)}
                placeholder="空格分隔"
                maxLength={80}
              />
            </label>
          </div>
          <label className="block">
            正面（问题 / 挖空句）
            <textarea
              className="w-full"
              required
              rows={2}
              value={front}
              onChange={e => setFront(e.target.value)}
              placeholder="例如：为什么二分查找要求数组有序？"
            />
          </label>
          <label className="block">
            背面（答案 / 原理要点）
            <textarea
              className="w-full"
              required
              rows={2}
              value={back}
              onChange={e => setBack(e.target.value)}
              placeholder="写出关键条件、公式推导或原页要点…"
            />
          </label>
          <div className="sv-row">
            <button type="submit" className="sv-primary">
              加入卡片库
            </button>
          </div>
        </form>
      </section>

      <section className="sv-card">
        <div className="sv-row">
          <select
            aria-label="按掌握状态筛选"
            value={statusFilter}
            onChange={e => setStatusFilter(e.target.value as 'all' | CardMasteryStatus)}
          >
            <option value="all">全部状态</option>
            <option value="false_mastery">假会 · 高把握误判</option>
            <option value="due">待复习</option>
            <option value="learning">巩固中</option>
            <option value="verified">真会 · 独立复测通过</option>
          </select>
          <select
            aria-label="按来源筛选"
            value={sourceFilter}
            onChange={e => setSourceFilter(e.target.value as 'all' | CardSourceKind)}
          >
            <option value="all">全部来源</option>
            {(Object.entries(sourceKindLabels) as [CardSourceKind, string][]).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <input
            aria-label="搜索卡片"
            placeholder="搜索题干、出处或标签"
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
        </div>

        {!filtered.length ? (
          <p className="sv-blank">
            暂无匹配的记忆卡。可在课程对话、科研工作台或笔记中一键入卡，或在此手动创建。
          </p>
        ) : (
          <div className="rc-card-list">
            {filtered.map(card => {
              const st = cardMasteryStatus(card, now)
              return (
                <article key={card.id} className="rc-card-item">
                  <div className="sv-row" style={{ justifyContent: 'space-between' }}>
                    <div className="sv-row">
                      <span className="rc-badge" data-status={st}>
                        {statusLabels[st]}
                      </span>
                      <span className="sv-muted">
                        {sourceKindLabels[card.source.kind]} · {card.source.label}
                        {card.source.page ? ` P${card.source.page}` : ''}
                      </span>
                      {card.highConfidenceMisses > 0 && (
                        <span className="sv-muted">高把握误判 {card.highConfidenceMisses} 次</span>
                      )}
                    </div>
                    <div className="sv-row">
                      <button type="button" onClick={() => openReview(card)}>
                        复测
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          set(prev => ({ items: prev.items.filter(c => c.id !== card.id) }))
                        }}
                      >
                        移除
                      </button>
                    </div>
                  </div>
                  <p style={{ fontWeight: 500, whiteSpace: 'pre-wrap' }}>{card.front}</p>
                  <p className="sv-muted" style={{ whiteSpace: 'pre-wrap' }}>
                    {card.back}
                  </p>
                </article>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
