'use client'

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react'
import { BookOpen, Bookmark, CloudUpload, ExternalLink, FilePenLine, Search, X } from 'lucide-react'
import { useSection, type PublicPaper } from '../shared'
import { type Bank, type Mode, type Question, type Run, objective } from './domain'
import {
  type Edition,
  catalog,
  cetLevels,
  publicId,
  sheetKey,
  matches,
  openEdition,
  resume,
  suspend,
} from './catalog'
import { PrivateImport } from './import'
import PublicSheet, { type Draft } from './PublicSheet'
import { OpenExam } from './OpenExam'
import { Sheet } from './Sheet'
import { Prep } from './Prep'
import { RevisionBook } from './RevisionBook'

const categories = ['全部', '历年真题', '原创练习', '私人试卷'] as const
type Category = (typeof categories)[number]
type Props = {
  data: Bank
  setBank: Dispatch<SetStateAction<Bank>>
  practice: (mode: Mode, level: string) => void
  star: (id: string) => void
  published: Question[]
  all: Question[]
  approve: (rows: Question[]) => boolean
  message: string
  notify: (s: string) => void
  feed: {
    error: string
    updated: string
    catalog?: PublicPaper[]
    catalogStatus?: string
    catalogUpdated?: string
    sync?: { configured: boolean; state: string; added: number; checked: string }
  }
}
function Cover({ item, draft, open }: { item: Edition; draft?: Run; open: () => void }) {
  const { external, title, questions, source, subject } = item
  return (
    <button className="cet-cover" onClick={open} aria-label={title}>
      <span className="cet-badges">
        {external?.interactive ? (
          <>
            <span>
              {external.combined
                ? '合卷'
                : item.year && item.year >= 2024
                  ? '在线作答'
                  : '尝试分题'}
            </span>
            {external.playable && <span>听力</span>}
          </>
        ) : external ? (
          <>
            <span>{external.combined ? '外链·合卷' : '公开外链'}</span>
            {external.answers && <span>答案链接</span>}
          </>
        ) : (
          <>
            <span>答案</span>
            <span>解析</span>
          </>
        )}
      </span>
      <span className="cet-art" data-level={subject} aria-hidden="true">
        <b>{subject === '英语六级' ? 'CET-6' : subject === '英语四级' ? 'CET-4' : subject}</b>
        <span>
          {item.year
            ? [item.year, item.month && String(item.month).padStart(2, '0')]
                .filter(Boolean)
                .join(' / ')
            : source}
        </span>
        {!!item.paper && <em>卷 {item.paper}</em>}
      </span>
      <span className="cet-name">
        {title}
        {external && !external.interactive && <ExternalLink size={13} aria-label="外部来源" />}
      </span>
      <span className="cet-byline">
        {subject.slice(2)} ·{' '}
        {external
          ? external.interactive
            ? '历年真题'
            : external.source
          : source + ' · ' + questions.length + ' 题'}
      </span>
      {draft && (
        <span className="cet-progress">
          {draft.finished === undefined ? '继续作答' : '查看解析'} · {draft.answers.filter(Boolean).length}/{draft.questions.length}
        </span>
      )}
    </button>
  )
}

function Recite({ items }: { items: Question[] }) {
  const [index, move] = useState(0)
  const [revealed, flip] = useState(false)
  const q = items[index % items.length]
  if (!q) return <p>当前级别暂无可背诵的试题。</p>
  const answer = objective(q) ? q.options[q.answer.charCodeAt(0) - 65] : q.answer
  return (
    <section className="sv-card cet-recite">
      <div className="sv-row ex-between">
        <h3>在线背书</h3>
        <span className="sv-muted">
          {q.subject} · {q.chapter} · {(index % items.length) + 1} / {items.length}
        </span>
      </div>
      <p>{q.transcript || q.stem}</p>
      {revealed && (
        <div className="ex-analysis">
          {q.transcript && q.stem}
          <p>{answer}</p>
          <p>{q.explanation}</p>
        </div>
      )}
      <div className="sv-row">
        <button
          onClick={() => {
            move((index + items.length - 1) % items.length)
            flip(false)
          }}
        >
          上一题
        </button>
        <button className="sv-primary" onClick={() => flip(!revealed)}>
          {revealed ? '收起答案' : '查看答案'}
        </button>
        <button
          onClick={() => {
            move((index + 1) % items.length)
            flip(false)
          }}
        >
          下一题
        </button>
      </div>
    </section>
  )
}
function status({ error, sync, catalogUpdated, catalogStatus }: Props['feed']) {
  if (error) return error
  const date = (value?: string) =>
    value
      ? ' · ' +
        new Date(value).toLocaleString('zh-CN', {
          month: 'numeric',
          day: 'numeric',
          hour: '2-digit',
          minute: '2-digit',
        })
      : ''
  if (!sync?.configured) {
    if (catalogStatus === 'ok') return '公开目录已更新' + date(catalogUpdated)
    if (catalogStatus === 'cached') return '公开目录缓存' + date(catalogUpdated)
    if (catalogStatus === 'offline') return '公开目录暂不可用'
    return '暂无自动更新来源'
  }
  const label: Record<string, string> = {
    ok: sync.added ? '已新增 ' + sync.added + ' 套' : '已检查更新',
    pending: '等待新卷发布',
    partial: '部分来源未更新',
    error: '更新失败，保留已有试卷',
  }
  return (label[sync.state] || '自动更新未开启') + date(sync.checked)
}
const top = () => document.querySelector('.sv-body')?.scrollTo?.({ top: 0 })
export function Gallery({
  data,
  setBank,
  practice,
  star,
  published,
  all,
  feed,
  approve,
  message,
  notify,
}: Props) {
  const [level, select] = useState('')
  const [category, pick] = useState<Category>('全部')
  const [includeArchives, expand] = useState(true)
  const [query, search] = useState('')
  const [tool, show] = useState<'import' | 'recite' | ''>('')
  const [external, view] = useState<PublicPaper>()
  const [discard, confirmDiscard] = useState('')
  const [sheets] = useSection<Record<string, Draft>>('sheets', {})
  const saved = (feed.catalog || [])
    .filter(p => sheets[sheetKey(p)])
    .sort((a, b) => (sheets[sheetKey(b)].modified || 0) - (sheets[sheetKey(a)].modified || 0))
  const items = useMemo(
    () => catalog(published, feed.catalog || [], data.privateQuestions),
    [published, feed.catalog, data.privateQuestions]
  )
  const archive = (i: Edition) =>
    i.external?.interactive !== undefined && (!i.external.interactive || (i.year || 0) < 2024)
  const [year, setYear] = useState('')
  const years = [...new Set(items.flatMap(item => item.year ? [item.year] : []))].sort((a,b) => b-a)
  const visible = items.filter(
    item =>
      (!year || String(item.year) === year) &&
      (includeArchives || !archive(item) || Boolean(query.trim())) &&
      (!level || level === item.subject) &&
      (category === '全部' || (category === '历年真题' ? item.year : item.source === category)) &&
      matches(item, query)
  )
  const drafts = data.drafts || []
  const open = useCallback(
    (item: Edition) => {
      show('')
      notify('')
      if (item.external?.interactive && data.drafts?.some(r => r.folio === item.id)) {
        history.replaceState(history.state, '', '#exams')
        view(undefined)
        setBank(openEdition(data, item, Date.now()))
      } else if (item.external) {
        if (data.run) setBank(suspend)
        if (location.hash.startsWith('#exams'))
          history.replaceState(history.state, '', '#exams?paper=' + item.id)
        view(item.external)
      } else {
        const next = openEdition(data, item, Date.now())
        if (
          new Blob([JSON.stringify(next)]).size + item.questions.length * 20000 >
          11 * 1024 * 1024
        ) {
          notify('当前空间不足，请先完成或删除暂存的试卷。')
          return
        }
        view(undefined)
        setBank(next)
      }
      top()
    },
    [data, setBank, notify]
  )
  useEffect(() => {
    const read = () => {
      if (!location.hash.startsWith('#exams?')) return
      const id = new URLSearchParams(location.hash.split('?')[1]).get('paper')
      if (!id) return
      const match = items.find(i => i.id === id)
      if (!match && !feed.updated && !feed.catalogStatus && !feed.error) return
      if (external && id === publicId(external)) return
      if (!match?.external) history.replaceState(history.state, '', '#exams')
      if (match) open(match)
      else notify('暂时找不到这套试卷，可以搜索年份或级别。')
    }
    read()
    const follow = () => {
      if (location.hash === '#exams') view(undefined)
      else read()
    }
    window.addEventListener('hashchange', follow)
    return () => window.removeEventListener('hashchange', follow)
  }, [external, items, feed.updated, feed.catalogStatus, feed.error, notify, open])
  if (external?.interactive) {
    const item = items.find(e => e.id === publicId(external))
    if (item)
      return (
        <OpenExam
          key={item.id}
          item={item}
          back={() => {
            history.replaceState(history.state, '', '#exams')
            view(undefined)
            top()
          }}
          ready={({ questions, ...extracted }) => {
            const next = openEdition(data, { ...item, questions }, Date.now())
            if (!next.run) return '无法创建练习。'
            next.run.extracted ??= extracted
            if (new Blob([JSON.stringify(next)]).size + 70000 > 5 * 1024 * 1024)
              return '练习空间不足，请先完成或清理暂存的试卷。'
            history.replaceState(history.state, '', '#exams')
            setBank(next)
            view(undefined)
            top()
            return ''
          }}
        />
      )
  }
  if (external)
    return (
      <PublicSheet
        key={sheetKey(external)}
        paper={external}
        back={() => {
          history.replaceState(history.state, '', '#exams')
          view(undefined)
          top()
        }}
      />
    )
  if (data.run)
    return (
      <Sheet
        run={data.run}
        revisions={data.revisions}
        causes={data.causes}
        favorites={data.favorites}
        setBank={setBank}
        star={star}
        back={() => {
          setBank(suspend)
          top()
        }}
      />
    )
  const levelItems = all.filter(q => !level || q.subject === level)
  const wrong = levelItems.filter(q => data.records[q.id]?.wrong).length
  return (
    <div className="ex-wrap cet-gallery">
      <div className="cet-top">
        <h2>四六级真题</h2>
        <label className="cet-search">
          <Search size={18} />
          <input
            type="search"
            placeholder="搜索试卷、年份或关键词"
            aria-label="搜索试卷"
            value={query}
            onChange={e => search(e.target.value)}
          />
        </label>
        <button onClick={() => practice('顺序练习', level || cetLevels[0])}>
          <FilePenLine size={16} />
          专项练习
        </button>
      </div>
      <div className="cet-shortcuts">
        <button
          aria-pressed={tool === 'import'}
          onClick={() => {
            show(tool === 'import' ? '' : 'import')
            notify('')
          }}
        >
          <CloudUpload />
          {tool === 'import' ? '取消导入' : '导入试卷'}
        </button>
        <button
          aria-pressed={tool === 'recite'}
          onClick={() => {
            show(tool === 'recite' ? '' : 'recite')
            notify('')
          }}
        >
          <BookOpen />
          在线背书
        </button>
        <button onClick={() => practice('错题重练', level)}>
          <Bookmark />
          错题整理{wrong > 0 && <span>{wrong}</span>}
        </button>
      </div>
      <div className="cet-extra">
        <Prep all={all} bank={data} setBank={setBank} />
        <RevisionBook bank={data} setBank={setBank} />
      </div>
      {message && <div role="status">{message}</div>}
      {tool === 'import' && (
        <PrivateImport
          all={all}
          subject={level || cetLevels[0]}
          approve={rows => {
            if (!approve(rows)) return
            search('')
            show('')
            select('')
            pick('私人试卷')
            setYear('')
            top()
          }}
        />
      )}
      {tool === 'recite' && <Recite key={level} items={levelItems} />}
      {saved.length > 0 && (
        <details className="cet-saved">
          <summary>我的原卷答题卡（{saved.length}）</summary>
          {saved.map(p => {
            const draft = sheets[sheetKey(p)]
            return (
              <div className="sv-row cet-draft" key={sheetKey(p)}>
                <span>
                  {p.year} 年 {p.month} 月 · {p.subject}第 {p.paper} 套 ·{' '}
                  {Object.values(draft.answers).filter(Boolean).length} / 55
                </span>
                <button
                  onClick={() => {
                    view({ ...p, interactive: false })
                    top()
                  }}
                >
                  {draft.checked ? '核对原卷' : '继续对照作答'}
                </button>
              </div>
            )
          })}
        </details>
      )}
      {drafts.map(r => (
        <div key={r.folio} className="sv-row cet-draft">
          <span>
            {r.finished === undefined ? '暂存' : '已交卷'} · {r.title}（{r.answers.filter(Boolean).length}/{r.questions.length}）
          </span>
          <button
            onClick={() => {
              setBank(prev => resume(prev, r))
              top()
            }}
          >
            {r.finished === undefined ? '继续作答' : '查看解析'}
          </button>
          {discard === r.folio ? (
            <>
              <button
                onClick={() => {
                  setBank(prev => ({
                    ...prev,
                    drafts: prev.drafts?.filter(d => d.folio !== r.folio),
                  }))
                  confirmDiscard('')
                }}
              >
                确认删除草稿
              </button>
              <button onClick={() => confirmDiscard('')}>取消</button>
            </>
          ) : (
            <button
              aria-label={'删除草稿 ' + r.title}
              onClick={() => confirmDiscard(r.folio || '')}
            >
              <X size={15} />
            </button>
          )}
        </div>
      ))}
      <div className="cet-tabs">
        <div>
          {categories.map(categoryName => (
            <button
              key={categoryName}
              aria-pressed={category === categoryName}
              onClick={() => {
                pick(categoryName)
                if (categoryName === '全部') {
                  search('')
                  select('')
                  expand(true)
                }
                setYear('')
              }}
            >
              {categoryName === '全部' ? '全部试卷' : categoryName}
            </button>
          ))}
        </div>
        <span className="sv-muted" role="status">
          {status(feed)}
        </span>
      </div>
      <div className="sv-row ex-between cet-filter">
        <select aria-label="试卷级别" value={level} onChange={e => select(e.target.value)}>
          <option value="">全部级别</option>
          {cetLevels.map(s => (
            <option key={s}>{s}</option>
          ))}
        </select>
        {years.length > 0 && (category === '全部' || category === '历年真题') && (
          <select aria-label="试卷年份" value={year} onChange={e => setYear(e.target.value)}>
            <option value="">全部年份</option>
            {years.map(y => <option value={y} key={y}>{y} 年</option>)}
          </select>
        )}
        {items.some(archive) && (category === '全部' || category === '历年真题') && (
          <label className="sv-row sv-muted">
            <input
              type="checkbox"
              checked={includeArchives}
              onChange={e => expand(e.target.checked)}
            />
            包含往年资料与合卷 · 部分无法分题
          </label>
        )}
        <span className="sv-muted">共 {visible.length} 套</span>
      </div>
      {visible.length ? (
        <div className="cet-shelf">
          {visible.map(item => (
            <Cover
              item={item}
              draft={drafts.find(d => d.folio === item.id)}
              open={() => open(item)}
              key={item.id}
            />
          ))}
        </div>
      ) : (
        <div className="sv-card cet-empty">
          <h3>
            {query
              ? '没有找到匹配的试卷'
              : category === '历年真题'
                ? '当前级别暂无已发布的真题'
                : category === '私人试卷'
                  ? '还没有导入试卷'
                  : '暂无试卷'}
          </h3>
          <button
            onClick={() => {
              search('')
              pick('全部')
              select('')
              setYear('')
              expand(true)
            }}
          >
            查看全部试卷
          </button>
        </div>
      )}
    </div>
  )
}
