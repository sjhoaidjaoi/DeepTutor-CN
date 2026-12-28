'use client'

import { useCallback, useEffect, useMemo, useState, type SetStateAction } from 'react'
import {
  BookOpenCheck,
  ChevronRight,
  Download,
  FileUp,
  History,
  RefreshCw,
  Star,
  Trash2,
} from 'lucide-react'
import { Assistant, download, useFeed, useSection } from '../shared'
import { bank } from './bank'
import { Gallery } from './Gallery'
import { RevisionBook } from './RevisionBook'
import { ExamCardButton } from './CardButton'
import { cetLevels } from './catalog'
import './cet.css'
import {
  arrange,
  initial,
  kinds,
  levels,
  modes,
  newRun,
  unique,
  type Bank,
  type Mode,
  type Question,
} from './domain'
import { PrivateImport } from './import'
import { Paper } from './paper'
import { clock, Session } from './session'
import './style.css'

const help: Record<Mode, string> = {
  顺序练习: '按题库顺序练习，交卷后逐题看答案和解析。',
  随机练习: '随机抽取不重复的题目，可以重新抽取。',
  章节练习: '选择一个章节，集中练习同类知识点。',
  专项训练: '按题型和难度筛选，再针对一个考点练习。',
  历年试卷: '选择有年份的授权试题或自建试题。平台原创题不标为真题。',
  模拟考试: '倒计时结束自动交卷。离开页面不会暂停，重新打开时按原截止时间结算。',
  错题重练: '只练上次答错的题目。答对或自评正确后会移出错题集。',
  收藏练习: '从收藏中练习。作答和回顾时都可以收藏。',
  智能组卷: '按错题、未练题、历史错误率排序。可用 AI 辅助调整训练方向。',
  每日一练: '同一题库和筛选下，每天推荐至多 5 题。',
  自选组卷: '勾选下方题目后开始练习或下载，最多选择 50 题。',
}

function distinct<T>(values: T[]) {
  return [...new Set(values)]
}
const groups = { 大学英语: cetLevels }
const allSubjects = Object.values(groups).flat()

function opensBook() {
  return typeof window !== 'undefined' && location.hash.startsWith('#exams?') &&
    new URLSearchParams(location.hash.split('?')[1]).get('tab') === 'revise'
}

export default function ExamCenter() {
  const [book, openBook] = useState(opensBook)
  useEffect(() => {
    const follow = () => openBook(opensBook())
    window.addEventListener('hashchange', follow)
    return () => window.removeEventListener('hashchange', follow)
  }, [])
  const [stored, save] = useSection<Bank>('exams', initial)
  // Present a restored worksheet on the shelf without writing to the bank on mount.
  // Timed and single-question practice sessions keep their own resume rules.
  const [restored] = useState(() => stored.run?.folio && !opensBook() ? stored.run : null)
  const data = useMemo<Bank>(() => {
    if (!restored || stored.run !== restored) return stored
    const drafts = (stored.drafts || []).filter(d => d.folio !== restored.folio)
    return { ...stored, run: null, drafts: [{ ...restored }, ...drafts] }
  }, [stored, restored])
  const set = useCallback((action: SetStateAction<Bank>) => {
    save(current => {
      const previous = current === stored ? data : current
      return typeof action === 'function' ? action(previous) : action
    })
  }, [stored, data, save])
  const feed = useFeed<Question>('exams')
  const [classic, legacy] = useState(() => Boolean(data.run && !data.run.folio))
  const published = useMemo(
    () =>
      feed.items
        .map(q => ({
          ...q,
          id: 'feed-' + q.id,
          year: q.year ?? undefined,
          transcript: q.transcript ?? undefined,
          url: q.url ?? undefined,
        }))
        .filter(q => allSubjects.includes(q.subject)),
    [feed.items]
  )
  const all = useMemo(
    () =>
      unique([...bank, ...data.privateQuestions, ...published, ...(data.archived || [])]).filter(
        q => allSubjects.includes(q.subject)
      ),
    [data.privateQuestions, published, data.archived]
  )
  const [subject, setSubject] = useState('英语四级')
  const [chapter, setChapter] = useState('')
  const [kind, setKind] = useState('')
  const [year, setYear] = useState('')
  const [level, setLevel] = useState('')
  const [query, search] = useState('')
  const [onlyMine, mine] = useState(false)
  const [mode, setMode] = useState<Mode>('顺序练习')
  const [panel, show] = useState<'import' | 'paper' | 'history' | 'practice'>('practice')
  const [size, setSize] = useState('10')
  const [minutes, setMinutes] = useState('20')
  const [seed, reshuffle] = useState(0)
  const [chosen, choose] = useState<string[]>([])
  const [message, notify] = useState('')
  const [launchError, setLaunchError] = useState('')
  const [remove, askRemove] = useState('')
  const source = onlyMine ? data.privateQuestions.filter(q => allSubjects.includes(q.subject)) : all
  const privateIds = new Set(data.privateQuestions.map(q => q.id))
  const onSubject = source.filter(q => !subject || q.subject === subject)
  const chapters = distinct(onSubject.map(q => q.chapter))
  const years = distinct(onSubject.flatMap(q => (q.year ? [q.year] : []))).sort((a, b) => b - a)
  const activeChapter = chapter || (mode === '章节练习' ? chapters[0] || '' : '')
  const activeKind = kind || (mode === '专项训练' ? onSubject[0]?.kind || '' : '')
  const activeYear = year || (mode === '历年试卷' ? String(years[0] || '') : '')
  const moreSubjects = distinct(all.map(q => q.subject).filter(s => !allSubjects.includes(s)))
  const eligible = onSubject.filter(
    q =>
      (!activeChapter || q.chapter === activeChapter) &&
      (!activeKind || q.kind === activeKind) &&
      (!level || q.difficulty === level) &&
      (!activeYear || String(q.year) === activeYear) &&
      [q.stem, q.chapter, q.source, q.subject]
        .join(' ')
        .toLowerCase()
        .includes(query.toLowerCase().trim())
  )
  const day = new Date().toLocaleDateString('sv-SE')
  const selected = arrange(eligible, data, mode, mode === '随机练习' ? String(seed) : day, chosen)
  const limit = mode === '自选组卷' || mode === '每日一练' ? 50 : Number(size)
  const questions =
    Number.isInteger(limit) && limit >= 1 && limit <= 50 ? selected.slice(0, limit) : []
  const timed = mode === '模拟考试'
  const available =
    questions.length > 0 &&
    (!timed ||
      (Number.isInteger(Number(minutes)) && Number(minutes) >= 1 && Number(minutes) <= 240))
  const title = [subject || '综合', activeYear && activeYear + ' 年', activeChapter, mode]
    .filter(Boolean)
    .join(' · ')
  const wrong = onSubject.filter(q => data.records[q.id]?.wrong).length
  const favorites = onSubject.filter(q => data.favorites.includes(q.id)).length
  const stats = onSubject.map(q => data.records[q.id]).filter(Boolean)
  const total = stats.reduce((s, r) => s + r.attempts, 0)
  const missed = stats.reduce((s, r) => s + r.misses, 0)
  function reset() {
    setChapter('')
    setYear('')
    setKind('')
    setLevel('')
    search('')
    choose([])
    askRemove('')
    notify('')
  }
  function changeSubject(value: string) {
    reset()
    setSubject(value)
  }
  function switchMode(m: Mode) {
    if (m === '随机练习') reshuffle(Math.random())
    setMode(m)
    reset()
    show('practice')
  }
  function star(id: string) {
    set(prev => ({
      ...prev,
      archived:
        prev.run?.extracted && !prev.favorites.includes(id)
          ? unique([
              ...prev.run.questions.filter(q => q.id === id && (!q.options.length || q.answer)),
              ...(prev.archived || []),
            ])
          : prev.archived,
      favorites: prev.favorites.includes(id)
        ? prev.favorites.filter(v => v !== id)
        : [...prev.favorites, id],
    }))
  }
  function approve(rows: Question[]) {
    if (rows.some(q => !allSubjects.includes(q.subject))) {
      notify('请将科目填写为英语四级或英语六级。')
      return false
    }
    const bundle = crypto.randomUUID()
    rows = rows.map(q => ({ ...q, bundle }))
    const next = [...rows, ...data.privateQuestions]
    if (new Blob([JSON.stringify(next)]).size > 7 * 1024 * 1024) {
      notify('个人题库内容已超过 7 MB，请先导出并移除不再需要的题目。')
      return false
    }
    set(prev => ({ ...prev, privateQuestions: [...rows, ...prev.privateQuestions] }))
    switchMode('顺序练习')
    setSubject('')
    mine(true)
    notify('已加入 ' + rows.length + ' 道私人试题，仅在当前工作区可见。')
    return true
  }
  function erase(id: string) {
    set(prev => {
      const records = { ...prev.records }
      delete records[id]
      return {
        ...prev,
        records,
        drafts: prev.drafts?.filter(r => !r.questions.some(q => q.id === id)),
        privateQuestions: prev.privateQuestions.filter(q => q.id !== id),
        favorites: prev.favorites.filter(k => k !== id),
      }
    })
    choose(old => old.filter(k => k !== id))
    askRemove('')
  }
  function start(at: number) {
    if (!available) return
    const run = newRun(questions, title, at, timed ? Number(minutes) : 0)
    const room = new Blob([JSON.stringify({ ...data, run })]).size + questions.length * 5000 * 4
    if (room > 11 * 1024 * 1024) {
      setLaunchError('试卷较大，请减少题数后再试。')
      return
    }
    setLaunchError('')
    set(prev => ({ ...prev, run }))
    show('practice')
  }
  if (book)
    return (
      <div className="ex-wrap cet-gallery">
        <div className="sv-row ex-between">
          <h2>我的订正本</h2>
          <a href="#exams">{data.run ? '返回当前试卷' : '返回四六级真题'}</a>
        </div>
        {data.revisions?.length ? (
          <RevisionBook bank={data} setBank={set} expanded />
        ) : (
          <p>暂无订正记录，交卷后可以从写作或翻译题开始订正。</p>
        )}
      </div>
    )
  if (!classic || data.run?.folio)
    return (
      <Gallery
        data={data}
        setBank={set}
        star={star}
        published={published}
        feed={feed}
        all={all}
        approve={approve}
        message={message}
        notify={notify}
        practice={(mode, level) => {
          legacy(true)
          mine(false)
          changeSubject(level)
          switchMode(mode)
        }}
      />
    )
  if (data.run)
    return <Session run={data.run} favorites={data.favorites} setBank={set} star={star} />
  const practice = panel === 'practice' || panel === 'paper'
  return (
    <div className="ex-wrap">
      <header className="sv-row ex-between">
        <div>
          <button
            onClick={() => {
              legacy(false)
              notify('')
            }}
          >
            返回试卷库
          </button>
          <h2>刷题中心</h2>
          <p className="sv-muted">按科目练习，整理错题，打印自己的复习卷。</p>
        </div>
        <div className="sv-row">
          <button
            aria-pressed={panel === 'history'}
            onClick={() => show(panel === 'history' ? 'practice' : 'history')}
          >
            <History size={15} />
            {panel === 'history' ? '返回练习' : '练习记录'}
          </button>
          <button
            aria-pressed={panel === 'import'}
            onClick={() => {
              show(panel === 'import' ? 'practice' : 'import')
              notify('')
            }}
          >
            <FileUp size={15} />
            {panel === 'import' ? '取消导入' : '导入试卷'}
          </button>
        </div>
      </header>
      {message && <div role="status">{message}</div>}
      {panel === 'import' && <PrivateImport all={all} subject={subject} approve={approve} />}
      {panel === 'history' && (
        <section className="sv-card">
          <h3>最近 50 次交卷</h3>
          {!data.recent.length && (
            <p className="sv-muted">交卷后，这里会保留每次练习的客观题结果和时长。</p>
          )}
          {data.recent.map((r, j) => (
            <div className="ex-history" key={r.at + '-' + j}>
              <div>
                {r.title}
                <div className="sv-muted">{new Date(r.at).toLocaleString('zh-CN')}</div>
              </div>
              <span>
                {r.total} 题 ·{' '}
                {r.objective ? '客观题答对 ' + r.correct + '/' + r.objective : '主观练习'} · 用时{' '}
                {clock(r.seconds)}
              </span>
            </div>
          ))}
        </section>
      )}
      {practice && (
        <>
          <div className="sv-card ex-settings">
            <div className="sv-row ex-between">
              <div className="sv-row">
                <label>
                  <BookOpenCheck size={16} /> 科目{' '}
                  <select
                    aria-label="练习科目"
                    value={subject}
                    onChange={e => changeSubject(e.target.value)}
                  >
                    <option value="">全部科目</option>
                    {Object.entries(groups).map(([label, names]) => (
                      <optgroup label={label} key={label}>
                        {names.map(name => (
                          <option key={name}>{name}</option>
                        ))}
                      </optgroup>
                    ))}
                    {moreSubjects.length > 0 && (
                      <optgroup label="其他题库">
                        {moreSubjects.map(s => (
                          <option key={s}>{s}</option>
                        ))}
                      </optgroup>
                    )}
                  </select>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={onlyMine}
                    onChange={e => {
                      mine(e.target.checked)
                      changeSubject('')
                    }}
                  />{' '}
                  仅看私人题库（{data.privateQuestions.length}）
                </label>
                {onlyMine && data.privateQuestions.length > 0 && (
                  <button
                    onClick={() =>
                      download(
                        '私人题库.json',
                        new Blob([JSON.stringify(data.privateQuestions, null, 2)], {
                          type: 'application/json',
                        })
                      )
                    }
                  >
                    导出私人题库
                  </button>
                )}
              </div>
              <span className="sv-muted">
                已练 {stats.length} / {onSubject.length} 题 ·{' '}
                {total
                  ? '累计答对 ' + Math.round(((total - missed) * 100) / total) + '%（含自评）'
                  : '暂无练习记录'}
              </span>
            </div>
            <div className="ex-modes" role="group" aria-label="练习模式">
              {modes.map(m => (
                <button
                  key={m}
                  aria-pressed={mode === m}
                  aria-label={m}
                  onClick={() => switchMode(m)}
                >
                  {m}
                  {m === '错题重练' ? ' ' + wrong : m === '收藏练习' ? ' ' + favorites : ''}
                </button>
              ))}
            </div>
            <div className="sv-muted">{help[mode]}</div>
            <div className="sv-row">
              <select
                aria-label="章节"
                value={activeChapter}
                onChange={e => setChapter(e.target.value)}
              >
                {(mode !== '章节练习' || !chapters.length) && <option value="">全部章节</option>}
                {chapters.map(c => (
                  <option key={c}>{c}</option>
                ))}
              </select>
              <select aria-label="题型" value={activeKind} onChange={e => setKind(e.target.value)}>
                {mode !== '专项训练' && <option value="">全部题型</option>}
                {kinds.map(k => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              <select aria-label="难度" value={level} onChange={e => setLevel(e.target.value)}>
                <option value="">全部难度</option>
                {levels.map(k => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              <select
                aria-label="试卷年份"
                value={activeYear}
                onChange={e => setYear(e.target.value)}
              >
                {(mode !== '历年试卷' || !years.length) && <option value="">全部年份</option>}
                {years.map(y => (
                  <option value={y} key={y}>
                    {y} 年
                  </option>
                ))}
              </select>
              <input
                aria-label="搜索题目"
                placeholder="搜索题干或来源"
                type="search"
                value={query}
                onChange={e => search(e.target.value)}
              />
              <button onClick={reset}>清空筛选</button>
            </div>
            <div className="sv-row ex-between">
              <div className="sv-row">
                {mode !== '自选组卷' && mode !== '每日一练' && (
                  <label>
                    最多{' '}
                    <input
                      type="number"
                      min={1}
                      max={50}
                      value={size}
                      onChange={e => setSize(e.target.value)}
                    />{' '}
                    题
                  </label>
                )}
                {timed && (
                  <label>
                    限时{' '}
                    <input
                      type="number"
                      min={1}
                      max={240}
                      value={minutes}
                      onChange={e => setMinutes(e.target.value)}
                    />{' '}
                    分钟
                  </label>
                )}
                {mode === '随机练习' && (
                  <button onClick={() => reshuffle(Math.random())}>
                    <RefreshCw size={14} />
                    重新抽取
                  </button>
                )}
                <span className="sv-muted">本卷 {questions.length} 题</span>
              </div>
              <div className="sv-row">
                <button
                  disabled={!questions.length}
                  aria-pressed={panel === 'paper'}
                  onClick={() => show(panel === 'paper' ? 'practice' : 'paper')}
                >
                  <Download size={15} />
                  {panel === 'paper' ? '收起排版' : '试卷下载与打印'}
                </button>
                <button
                  disabled={!available}
                  className="sv-primary"
                  onClick={() => start(Date.now())}
                >
                  {timed ? '开始考试' : '开始练习'}
                  <ChevronRight size={15} />
                </button>
              </div>
            </div>
            {launchError && <p role="alert">{launchError}</p>}
            {!available && (
              <div role="status" className="sv-muted">
                {!selected.length
                  ? mode === '历年试卷'
                    ? '当前没有对应年份的授权卷或私人卷，可导入试卷并核对年份。'
                    : mode === '自选组卷'
                      ? '请从下方勾选要练习的题目。'
                      : '当前筛选下没有匹配题目，可切换模式或导入试卷。'
                  : '题量应为 1 至 50 的整数，考试时长应为 1 至 240 分钟的整数。'}
              </div>
            )}
          </div>
          {panel === 'paper' && questions.length > 0 && (
            <Paper title={title} questions={questions} />
          )}
          {mode === '智能组卷' && questions.length > 0 && (
            <Assistant
              task="exams"
              context={
                '训练方向为 ' +
                title +
                '。按历史表现优先选出的题目如下，请为我生成难度相近的新题并将答案放在最后。\n' +
                questions.map(q => q.chapter + ' · ' + q.stem.slice(0, 160)).join('\n')
              }
            />
          )}
          <section className="sv-card">
            <div className="sv-row ex-between">
              <h3>{mode === '自选组卷' ? '勾选题目' : '本卷题目'}</h3>
              <span className="sv-muted">
                原创模拟 {bank.length} 题 · 授权来源 {feed.items.length} 题 · 私人{' '}
                {data.privateQuestions.length} 题
              </span>
            </div>
            {feed.error && (
              <p role="status">授权题库更新失败，请稍后重试。原创与私人题仍可使用。</p>
            )}
            <div className="ex-list">
              {(mode === '自选组卷' ? eligible : questions).map((q, j) => (
                <div className="ex-item" key={q.id}>
                  {mode === '自选组卷' ? (
                    <input
                      aria-label={'选入第 ' + (j + 1) + ' 题'}
                      type="checkbox"
                      checked={chosen.includes(q.id)}
                      disabled={!chosen.includes(q.id) && chosen.length >= 50}
                      onChange={e =>
                        choose(
                          e.target.checked ? [...chosen, q.id] : chosen.filter(k => k !== q.id)
                        )
                      }
                    />
                  ) : (
                    <span className="sv-muted">{String(j + 1).padStart(2, '0')}</span>
                  )}
                  <div className="ex-preview">
                    <div>{q.stem}</div>
                    <span className="sv-muted">
                      {q.subject} · {q.chapter} · {q.kind} · {q.difficulty} · {q.source}{' '}
                      {q.year && ' · ' + q.year + ' 年'}
                      {data.records[q.id]?.wrong ? ' · 待订正' : ''}
                    </span>
                  </div>
                  {data.records[q.id]?.wrong && (
                    <ExamCardButton question={q} cause={data.causes?.[q.id]} />
                  )}
                  <button
                    aria-label={'收藏第 ' + (j + 1) + ' 题'}
                    aria-pressed={data.favorites.includes(q.id)}
                    onClick={() => star(q.id)}
                  >
                    <Star
                      size={16}
                      fill={data.favorites.includes(q.id) ? 'currentColor' : 'none'}
                    />
                  </button>
                  {privateIds.has(q.id) &&
                    (remove === q.id ? (
                      <span className="sv-row">
                        <button onClick={() => askRemove('')}>取消</button>
                        <button onClick={() => erase(q.id)}>确认删除</button>
                      </span>
                    ) : (
                      <button
                        aria-label={'删除第 ' + (j + 1) + ' 题'}
                        onClick={() => askRemove(q.id)}
                      >
                        <Trash2 size={15} />
                      </button>
                    ))}
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
