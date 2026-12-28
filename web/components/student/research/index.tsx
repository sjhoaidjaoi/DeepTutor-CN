'use client'

import { useState } from 'react'
import { download, extract, useSection, useStudentRequest } from '../shared'
import { createCard, initialCards, MAX_CARDS, type CardsState } from '../cards/model'
import { INITIAL as INITIAL_NOTES, blank, type Library } from '../notes/model'
import {
  initialResearch,
  type CompareResult,
  type ResearchPaper,
  type ResearchState,
  type VerifyResult,
} from './model'
import './research.css'

type Tab = 'papers' | 'compare' | 'verify'

function highlightQuote(text: string, quote: string) {
  const clean = quote.trim()
  if (!clean) return text
  const idx = text.indexOf(clean)
  if (idx < 0) return text
  return (
    <>
      {text.slice(0, idx)}
      <mark>{text.slice(idx, idx + clean.length)}</mark>
      {text.slice(idx + clean.length)}
    </>
  )
}

function makeVerifyMarkdown(result: VerifyResult, draft: string) {
  const s = result.summary
  const lines = [
    '# 科研写作防幻觉核验报告',
    '',
    `- 总核验声明：${s.total}`,
    `- 原文证实：${s.verified}`,
    `- 数值偏差：${s.mismatch}`,
    `- 原文未提及：${s.unverified}`,
    `- 引用问题：${s.citation_issues}`,
    `- 量纲问题：${s.dimension_issues}`,
    '',
    '## 逐条核验明细',
    '',
  ]
  result.items.forEach((item, i) => {
    const label =
      item.status === 'verified'
        ? '原文证实'
        : item.status === 'mismatch'
          ? '数值偏差'
          : '原文未提及'
    lines.push(`### ${i + 1}. [${label}] ${item.claim}`)
    lines.push(`- 核验说明：${item.note}`)
    if (item.evidence) {
      lines.push(`- 来源：${item.evidence.paper}（P${item.evidence.page}）`)
      lines.push(`> ${item.evidence.quote}`)
    }
    item.citationIssues.forEach(issue => lines.push(`- 引用警告：${issue}`))
    item.dimensionIssues.forEach(issue => lines.push(`- 量纲警告：${issue}`))
    lines.push('')
  })
  lines.push('## 原始草稿', '', draft)
  return lines.join('\n')
}

export default function ResearchWorkbench() {
  const request = useStudentRequest()
  const [state, set] = useSection<ResearchState>('research', initialResearch)
  const [, setCards] = useSection<CardsState>('cards', initialCards)
  const [, setNotes] = useSection<Library>('notes', INITIAL_NOTES)

  const [tab, setTab] = useState<Tab>('papers')
  const [pasteTitle, setPasteTitle] = useState('')
  const [pasteText, setPasteText] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  // Original page locator
  const [locator, setLocator] = useState<{ paperId: string; page: number; quote: string } | null>(null)

  // Compare selection
  const [selectedIds, setSelectedIds] = useState<string[]>([])

  // Verify draft
  const [draft, setDraft] = useState(state.lastDraft || '')
  const [verifyScopeIds, setVerifyScopeIds] = useState<string[]>([])
  const [verifyResult, setVerifyResult] = useState<VerifyResult | null>(null)

  function toggleId(list: string[], id: string, setter: (next: string[]) => void) {
    setter(list.includes(id) ? list.filter(x => x !== id) : [...list, id])
  }

  async function ingest(filename: string, text: string) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const parsed = await request<Omit<ResearchPaper, 'id' | 'addedAt'>>('/research/parse', {
        filename,
        text,
      })
      const id =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : 'paper-' + Date.now()
      const paper: ResearchPaper = { ...parsed, id, addedAt: Date.now() }
      set(prev => ({
        ...prev,
        papers: [paper, ...prev.papers].slice(0, 20),
      }))
      setSelectedIds(prev => (prev.includes(id) ? prev : [...prev, id].slice(-6)))
      setVerifyScopeIds(prev => (prev.includes(id) ? prev : [...prev, id]))
      setPasteTitle('')
      setPasteText('')
      setNotice(`已解析《${paper.title}》（${paper.pageCount} 页，提取 ${paper.metrics.length} 项量化指标）`)
    } catch {
      setError('论文解析失败，请确认文本不为空且未超过 200,000 字。')
    } finally {
      setBusy(false)
    }
  }

  async function handleFileUpload(file: File) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const text = await extract(file)
      if (!text.trim()) throw new Error('empty')
      await ingest(file.name, text)
    } catch {
      setError('无法提取该文件内容，请上传含文字层的 PDF、TXT 或 Markdown 文件。')
      setBusy(false)
    }
  }

  async function handleCompare() {
    const chosen = state.papers.filter(p => selectedIds.includes(p.id))
    if (chosen.length < 2 || chosen.length > 6) {
      setError('请勾选 2 至 6 篇已解析的论文再生成对比矩阵。')
      return
    }
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const res = await request<CompareResult>('/research/compare', { papers: chosen })
      set(prev => ({ ...prev, lastCompare: res }))
      setNotice(`已生成 ${chosen.length} 篇论文的跨文献对比矩阵。`)
    } catch {
      setError('生成对比矩阵失败，请稍后重试。')
    } finally {
      setBusy(false)
    }
  }

  async function handleVerify() {
    if (!draft.trim()) {
      setError('请先输入待核验的文献综述或实验报告草稿。')
      return
    }
    const chosen =
      verifyScopeIds.length > 0
        ? state.papers.filter(p => verifyScopeIds.includes(p.id))
        : state.papers
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const res = await request<VerifyResult>('/research/verify', {
        draft,
        papers: chosen,
      })
      setVerifyResult(res)
      set(prev => ({ ...prev, lastDraft: draft }))
      setNotice(
        `核验完成：证实 ${res.summary.verified} 条，数值偏差 ${res.summary.mismatch} 条，未提及 ${res.summary.unverified} 条。`
      )
    } catch {
      setError('核验未完成，请检查草稿长度或稍后重试。')
    } finally {
      setBusy(false)
    }
  }

  function pushCard(paper: ResearchPaper, dimName: string, quote: string, page: number | null) {
    if (!quote.trim()) return
    setCards(prev => {
      if (prev.items.length >= MAX_CARDS) return prev
      const front = `《${paper.title}》的${dimName}是什么？`
      if (prev.items.some(c => c.front === front && c.source.label === paper.title)) return prev
      return {
        items: [
          createCard({
            front,
            back: quote,
            mode: 'feynman',
            source: { kind: 'research', label: paper.title, page: page ?? undefined },
            tags: ['科研文献', dimName],
          }),
          ...prev.items,
        ],
      }
    })
    setNotice(`已将「${dimName}」加入全局记忆卡（可在 #cards 中合卷复测）。`)
  }

  function saveCompareToNotes(compare: CompareResult) {
    const id =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : 'note-' + Date.now()
    const title = `跨文献对比（${compare.columns.length} 篇）`
    setNotes(prev => {
      const bookId = prev.books[0]?.id || 'home'
      const page = {
        ...blank(id, bookId),
        title,
        body: compare.markdown,
        tags: '科研,文献对比',
        updated: Date.now(),
      }
      return { ...prev, pages: [page, ...prev.pages], current: id }
    })
    setNotice('已将对比矩阵写入笔记（可在「笔记」中继续编辑）。')
  }

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text)
      setNotice(`已复制 ${label}`)
    } catch {
      setNotice(`${label} 已生成，浏览器未授予剪贴板权限。`)
    }
  }

  return (
    <div className="sv-stack">
      <nav className="rw-tabs" role="tablist" aria-label="科研工作台视图">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'papers'}
          className="rw-tab"
          onClick={() => setTab('papers')}
        >
          论文精读与溯源 ({state.papers.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'compare'}
          className="rw-tab"
          onClick={() => setTab('compare')}
        >
          跨文献对比矩阵
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'verify'}
          className="rw-tab"
          onClick={() => setTab('verify')}
        >
          写作防幻觉核验
        </button>
      </nav>

      {notice && (
        <p role="status" className="sv-muted">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" style={{ color: '#b42318', fontSize: 13 }}>
          {error}
        </p>
      )}

      {tab === 'papers' && (
        <div className="sv-stack">
          <section className="sv-card">
            <div className="sv-row" style={{ justifyContent: 'space-between' }}>
              <h2>导入论文</h2>
              <label className="sv-primary" style={{ cursor: 'pointer', padding: '7px 14px', borderRadius: 10 }}>
                上传 PDF / TXT / MD
                <input
                  type="file"
                  hidden
                  accept=".pdf,.txt,.md,application/pdf,text/plain,text/markdown"
                  disabled={busy}
                  onChange={e => {
                    const file = e.target.files?.[0]
                    e.target.value = ''
                    if (file) void handleFileUpload(file)
                  }}
                />
              </label>
            </div>
            <p className="sv-muted">
              本机确定性解析研究问题、核心方法、实验设定、关键指标与局限性，所有条目均绑定原文页码，不编造缺失字段。
            </p>
            <form
              className="sv-stack"
              style={{ gap: 10 }}
              onSubmit={e => {
                e.preventDefault()
                void ingest(pasteTitle.trim() || 'paper.txt', pasteText)
              }}
            >
              <input
                aria-label="论文文件名或标题"
                placeholder="可选：论文标题或文件名（如 attention-is-all-you-need.txt）"
                value={pasteTitle}
                onChange={e => setPasteTitle(e.target.value)}
                maxLength={160}
              />
              <textarea
                aria-label="粘贴论文文本"
                rows={4}
                required
                placeholder="直接粘贴论文摘要、方法、实验与结论全文…"
                value={pasteText}
                onChange={e => setPasteText(e.target.value)}
              />
              <div className="sv-row">
                <button type="submit" className="sv-primary" disabled={busy || !pasteText.trim()}>
                  {busy ? '正在解析…' : '解析论文结构'}
                </button>
              </div>
            </form>
          </section>

          {!state.papers.length ? (
            <section className="sv-card">
              <p className="sv-blank">尚未导入论文。上传或粘贴一篇中英文论文即可开始结构化精读与溯源。</p>
            </section>
          ) : (
            state.papers.map(paper => {
              const dims: [string, PaperDimView][] = [
                ['研究问题', paper.problem],
                ['核心方法', paper.method],
                ['实验设定', paper.experiment],
                ['局限性', paper.limitations],
              ]
              const activeLocator =
                locator && locator.paperId === paper.id ? locator : null
              const locatorPage = activeLocator
                ? paper.pages.find(p => p.page === activeLocator.page)
                : null

              return (
                <article key={paper.id} className="rw-paper-card">
                  <div className="sv-row" style={{ justifyContent: 'space-between' }}>
                    <div>
                      <h3 style={{ fontSize: 17, fontWeight: 600 }}>{paper.title}</h3>
                      <p className="sv-muted">
                        {[
                          paper.authors.join(', ') || '作者未注明',
                          paper.venue,
                          paper.year,
                          `${paper.pageCount} 页`,
                          paper.doi ? `DOI: ${paper.doi}` : '',
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </p>
                    </div>
                    <div className="sv-row">
                      <button type="button" onClick={() => void copyText(paper.bibtex, 'BibTeX')}>
                        复制 BibTeX
                      </button>
                      <button type="button" onClick={() => void copyText(paper.gbt7714, 'GB/T 7714')}>
                        复制 GB/T 7714
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          set(prev => ({ ...prev, papers: prev.papers.filter(p => p.id !== paper.id) }))
                          setSelectedIds(prev => prev.filter(id => id !== paper.id))
                          setVerifyScopeIds(prev => prev.filter(id => id !== paper.id))
                        }}
                      >
                        移除
                      </button>
                    </div>
                  </div>

                  <div className="rw-dim-grid">
                    {dims.map(([name, item]) => (
                      <div key={name} className="rw-dim">
                        <div className="rw-dim-head">
                          <span>{name}</span>
                          <div className="sv-row" style={{ gap: 6 }}>
                            {item.page && (
                              <button
                                type="button"
                                className="rw-page-btn"
                                onClick={() =>
                                  setLocator({ paperId: paper.id, page: item.page!, quote: item.quote })
                                }
                              >
                                定位 P{item.page}
                              </button>
                            )}
                            {item.quote && (
                              <button
                                type="button"
                                className="rw-page-btn"
                                onClick={() => pushCard(paper, name, item.quote, item.page)}
                              >
                                一划入卡
                              </button>
                            )}
                          </div>
                        </div>
                        <p style={{ fontSize: 13 }}>
                          {item.quote || '原文未显式分段'}
                        </p>
                      </div>
                    ))}
                  </div>

                  {paper.metrics.length > 0 && (
                    <div>
                      <strong style={{ fontSize: 13 }}>关键量化指标</strong>
                      <div className="sv-row" style={{ marginTop: 6 }}>
                        {paper.metrics.slice(0, 10).map((m, idx) => (
                          <button
                            key={idx}
                            type="button"
                            className="rw-page-btn"
                            onClick={() =>
                              setLocator({ paperId: paper.id, page: m.page, quote: m.quote })
                            }
                          >
                            {m.name}: {m.value} (P{m.page})
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {locatorPage && activeLocator && (
                    <div className="rw-locator" aria-label="原文页码定位">
                      <div className="sv-row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
                        <strong>原文第 {locatorPage.page} 页高亮</strong>
                        <button type="button" onClick={() => setLocator(null)}>
                          收起原文
                        </button>
                      </div>
                      {highlightQuote(locatorPage.text, activeLocator.quote)}
                    </div>
                  )}
                </article>
              )
            })
          )}
        </div>
      )}

      {tab === 'compare' && (
        <div className="sv-stack">
          <section className="sv-card">
            <h2>选择待对比论文（2–6 篇）</h2>
            {state.papers.length < 2 ? (
              <p className="sv-muted">请先在「论文精读与溯源」中导入至少 2 篇论文。</p>
            ) : (
              <>
                <div className="sv-stack" style={{ gap: 8 }}>
                  {state.papers.map(paper => (
                    <label key={paper.id} className="rw-check">
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(paper.id)}
                        onChange={() => toggleId(selectedIds, paper.id, setSelectedIds)}
                      />
                      <span>
                        <strong>{paper.title}</strong>
                        {paper.year ? ` (${paper.year})` : ''}
                      </span>
                    </label>
                  ))}
                </div>
                <div className="sv-row">
                  <button
                    type="button"
                    className="sv-primary"
                    disabled={busy || selectedIds.length < 2 || selectedIds.length > 6}
                    onClick={() => void handleCompare()}
                  >
                    生成对比矩阵
                  </button>
                </div>
              </>
            )}
          </section>

          {state.lastCompare && (
            <section className="sv-card">
              <div className="sv-row" style={{ justifyContent: 'space-between' }}>
                <h2>跨文献横向对比矩阵</h2>
                <div className="sv-row">
                  <button
                    type="button"
                    onClick={() => saveCompareToNotes(state.lastCompare!)}
                  >
                    一键存入笔记
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      download('跨文献对比矩阵.md', new Blob([state.lastCompare!.markdown]))
                    }
                  >
                    导出 Markdown
                  </button>
                </div>
              </div>
              <div className="rw-table-wrap">
                <table className="rw-table">
                  <thead>
                    <tr>
                      <th>对比维度</th>
                      {state.lastCompare.columns.map(col => (
                        <th key={col.id}>
                          {col.title}
                          {col.year ? ` (${col.year})` : ''}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {state.lastCompare.rows.map(row => (
                      <tr key={row.dimension}>
                        <td>
                          <strong>{row.dimension}</strong>
                        </td>
                        {row.cells.map((cell, i) => (
                          <td key={i}>{cell}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div>
                <strong style={{ fontSize: 13 }}>共性与差异摘要</strong>
                <ul style={{ marginTop: 6, paddingLeft: 18, fontSize: 13 }}>
                  {state.lastCompare.highlights.map((h, i) => (
                    <li key={i}>{h}</li>
                  ))}
                </ul>
              </div>
            </section>
          )}
        </div>
      )}

      {tab === 'verify' && (
        <div className="sv-stack">
          <section className="sv-card">
            <h2>科研写作防幻觉核验</h2>
            <p className="sv-muted">
              逐句检查草稿中的文献引用是否存在、指标数值是否与已导入原文一致，以及显式物理/工程量纲是否自洽。
            </p>
            {state.papers.length > 0 && (
              <div className="sv-row">
                <span className="sv-muted">核验文献范围（不选则默认全部）：</span>
                {state.papers.map((paper, idx) => (
                  <label key={paper.id} className="rw-check">
                    <input
                      type="checkbox"
                      checked={verifyScopeIds.includes(paper.id)}
                      onChange={() => toggleId(verifyScopeIds, paper.id, setVerifyScopeIds)}
                    />
                    <span style={{ fontSize: 13 }}>
                      [{idx + 1}] {paper.title.slice(0, 24)}
                    </span>
                  </label>
                ))}
              </div>
            )}
            <textarea
              aria-label="待核验草稿"
              rows={6}
              value={draft}
              onChange={e => setDraft(e.target.value)}
              placeholder="例如：根据 [1]，所提方法在测试集上的准确率达到 94.2%。同时实验中速度为 5 m/s²，引用了 [9] 的结论。"
            />
            <div className="sv-row">
              <button
                type="button"
                className="sv-primary"
                disabled={busy || !draft.trim()}
                onClick={() => void handleVerify()}
              >
                {busy ? '正在核验…' : '开始核验'}
              </button>
              {verifyResult && (
                <button
                  type="button"
                  onClick={() =>
                    download(
                      '写作防幻觉核验报告.md',
                      new Blob([makeVerifyMarkdown(verifyResult, draft)])
                    )
                  }
                >
                  导出核验报告
                </button>
              )}
            </div>
          </section>

          {verifyResult && (
            <section className="sv-card">
              <div className="sv-metrics">
                <div>
                  <span>原文证实</span>
                  <strong style={{ color: '#067647' }}>{verifyResult.summary.verified}</strong>
                </div>
                <div>
                  <span>数值偏差</span>
                  <strong style={{ color: '#b42318' }}>{verifyResult.summary.mismatch}</strong>
                </div>
                <div>
                  <span>原文未提及</span>
                  <strong style={{ color: '#b54708' }}>{verifyResult.summary.unverified}</strong>
                </div>
                <div>
                  <span>引用/量纲问题</span>
                  <strong style={{ color: '#5925dc' }}>
                    {verifyResult.summary.citation_issues + verifyResult.summary.dimension_issues}
                  </strong>
                </div>
              </div>
              <div className="sv-stack" style={{ gap: 10 }}>
                {verifyResult.items.map((item, i) => (
                  <article key={i} className="rw-verify-item">
                    <div className="sv-row">
                      <span className="rw-badge" data-status={item.status}>
                        {item.status === 'verified'
                          ? '原文证实'
                          : item.status === 'mismatch'
                            ? '数值偏差'
                            : '原文未提及'}
                      </span>
                      {item.citationIssues.map((issue, j) => (
                        <span key={'c' + j} className="rw-badge" data-status="issue">
                          {issue}
                        </span>
                      ))}
                      {item.dimensionIssues.map((issue, j) => (
                        <span key={'d' + j} className="rw-badge" data-status="issue">
                          {issue}
                        </span>
                      ))}
                    </div>
                    <p style={{ fontWeight: 500 }}>{item.claim}</p>
                    <p className="sv-muted">{item.note}</p>
                    {item.evidence && (
                      <blockquote
                        style={{
                          borderLeft: '2px solid #225fb3',
                          paddingLeft: 10,
                          fontSize: 12,
                          color: 'var(--muted-foreground)',
                        }}
                      >
                        {item.evidence.paper} · P{item.evidence.page}：{item.evidence.quote}
                      </blockquote>
                    )}
                  </article>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  )
}

type PaperDimView = { page: number | null; quote: string }
