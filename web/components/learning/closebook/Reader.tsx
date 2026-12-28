'use client'
import { ClassroomEntry } from '../classroom/ClassroomBridge'
import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { createPortal } from 'react-dom'
import {
  BookOpen,
  GitFork,
  NotebookPen,
  Star,
  ChevronLeft,
  ChevronRight,
  Scan,
  Download,
  ArrowUp,
  PanelLeft,
  Plus,
  Link2,
  ZoomIn,
  ZoomOut,
  Files,
  Bookmark,
  Search,
  CornerUpLeft,
} from 'lucide-react'
import { study, streamLesson, uploadLesson, type Course } from '@/lib/course-library'
import { courseBooks } from '../practice/TextbookMenu'
import type { CourseActions } from '../practice/materialActions'
import { selfTestUrl } from './materialTest'
import { recoveryPrincipal } from '@/lib/recovery-principal'
import {
  restore,
  locate,
  guide,
  reflect,
  selectedText,
  tree,
  exportNotes,
  localAnswer,
  type Card,
  type Reading,
  type Area,
  type Leaf,
} from './readerModel'
import './reader.css'

type Props = {
  port: CourseActions
  workspace: string
  course: Course
  book: string
  name: string
  exit: () => void
}
const tabs = ['同步精讲', '对话树', '笔记', '习题', '复习本'] as const
function Drill({ page, add }: { page: Reading; add: (c: Card) => void }) {
  const [i, next] = useState(0)
  const [text, write] = useState('')
  const [checked, check] = useState(false)
  const p = page.points[i]
  if (!p) return null
  const normalize = (s: string) => s.normalize('NFKC').trim().replace(/\s+/g, '')
  return (
    <form
      className="hj-practice"
      onSubmit={e => {
        e.preventDefault()
        if (text.trim()) check(true)
      }}
    >
      <small>
        本页随练　{i + 1} / {page.points.length}　不计入自测成绩
      </small>
      <p>{p.prompt}</p>
      <input
        maxLength={100}
        aria-label="随练答案"
        placeholder="补全空缺的内容"
        value={text}
        onChange={e => {
          write(e.target.value)
          check(false)
        }}
      />
      {checked && (
        <p role="status">
          {normalize(text) === normalize(p.term)
            ? '与原文一致'
            : '原文为“' + p.term + '”，请核对你的表述。'}
        </p>
      )}
      <div className="hj-line">
        <button className="hj-blue" type="submit" disabled={!text.trim()}>
          核对原文
        </button>
        <button
          type="button"
          onClick={() => add({ page: page.page, prompt: p.prompt, answer: p.term })}
        >
          收藏此题
        </button>
        {page.points.length > 1 && (
          <button
            type="button"
            onClick={() => {
              next((i + 1) % page.points.length)
              write('')
              check(false)
            }}
          >
            换一题
          </button>
        )}
      </div>
    </form>
  )
}
type Tab = (typeof tabs)[number]

export default function Reader({ port, workspace, course, book, name, exit }: Props) {
  const upload = useRef<HTMLInputElement>(null)
  const [uploading, progress] = useState('')
  const [uploadError, notify] = useState('')
  async function importBooks(files: File[]) {
    if (!files.length || busy || uploading) return
    if (
      files.length > 12 ||
      files.some(f => f.size > 12 * 1024 * 1024 || !/^.+\.(pdf|docx|pptx|md|txt)$/i.test(f.name))
    ) {
      notify('请选择最多 12 份 PDF、DOCX、PPTX、MD 或 TXT，单份不超过 12 MB。')
      return
    }
    if (!confirm('将 ' + files.length + ' 份课件加入「' + course.course + '」的本机资料，继续吗？'))
      return
    const hash = location.hash
    let current = course
    let id = ''
    notify('')
    try {
      for (const [i, file] of files.entries()) {
        if (location.hash !== hash) return
        progress('正在导入 ' + (i + 1) + ' / ' + files.length)
        const uploaded = await uploadLesson(workspace, current, file)
        const next = (await port.reload()).courses.find(c => c.id === course.id)
        if (!next) throw Error()
        current = next
        const link = next.links.find(
          l => l.kb === uploaded.kb && l.filename === uploaded.filename && !l.unavailable
        )
        if (!link) throw Error()
        id =
          courseBooks(next).find(
            b =>
              b.kb === link.kb &&
              next.links.some(l => l.id === b.id && l.filename === link.filename)
          )?.id || link.id
      }
      if (id && location.hash === hash) location.assign(selfTestUrl(id) + '&reader=1')
    } catch {
      notify('导入中断。已关联的课件保留，请检查文件名、文字层和课程状态。')
    } finally {
      progress('')
    }
  }
  const key = JSON.stringify([
    'reader13',
    recoveryPrincipal() ?? 'local',
    workspace,
    course.id,
    book,
    course.links.find(x => x.id === book)?.digest,
  ])
  const [journal, save] = useState(() => restore(key))
  const [target, move] = useState(journal.page)
  const [data, set] = useState<Reading>()
  const [failure, fail] = useState('')
  const [warning, warn] = useState('')
  const [tab, switchTab] = useState<Tab>('同步精讲')
  const [nav, toggle] = useState(() => window.innerWidth > 1000)
  const [keyword, search] = useState('')
  const [onlyStar, filter] = useState(false)
  const [selecting, select] = useState(false)
  const [box, crop] = useState<Area>()
  const [quote, mark] = useState('')
  const [question, type] = useState('')
  const [leaf, focus] = useState<Leaf>()
  const [busy, wait] = useState(false)
  const [sync, link] = useState(true)
  const [zoom, scale] = useState(100)
  const [original, showOriginal] = useState(true)
  const [revealed, reveal] = useState(-1)
  const [hint, tell] = useState('')
  const [revision, retry] = useState(0)
  const root = useRef<HTMLDialogElement>(null)
  const left = useRef<HTMLDivElement>(null)
  const right = useRef<HTMLDivElement>(null)
  const field = useRef<HTMLTextAreaElement>(null)
  const anchor = useRef<{ x: number; y: number } | null>(null)
  const controller = useRef<AbortController | null>(null)
  const path = 'courses/' + course.id
  useEffect(() => {
    const node = root.current!
    node.showModal()
    function refresh() {
      if (document.visibilityState === 'visible') {
        fail('')
        set(undefined)
        retry(i => i + 1)
      }
    }
    document.addEventListener('visibilitychange', refresh)
    return () => {
      document.removeEventListener('visibilitychange', refresh)
      controller.current?.abort()
      node.close()
    }
  }, [])
  useEffect(() => {
    let gone = false
    study<Reading>(workspace, path + '/reader', { book, page: target })
      .then(d => {
        if (gone) return
        set(d)
        save(j => ({ ...j, page: d.page }))
      })
      .catch(e => {
        if (!gone)
          fail(
            e.message === '409'
              ? '请先完成正在进行的练习或到期复测，再打开原文。'
              : '关联页暂时无法读取，请检查教材是否已变更。'
          )
      })
    return () => {
      gone = true
    }
  }, [workspace, path, book, target, revision, course.revision])
  useEffect(() => {
    if (!data || failure) return
    try {
      localStorage.setItem(key, JSON.stringify(journal))
      warn('')
    } catch {
      warn('空间不足，改动仅本次有效，请导出。')
    }
  }, [journal, key, data, failure])
  function go(page: number, branch?: Leaf, card?: Card) {
    if (busy) return
    if (page !== data?.page) {
      set(undefined)
      move(page)
      fail('')
    }
    focus(branch)
    crop(branch?.area || card?.area)
    mark(branch?.quote || card?.prompt || '')
    select(false)
    type('')
    tell('')
    showOriginal(true)
    switchTab('同步精讲')
    reveal(-1)
    if (window.innerWidth < 1001) toggle(false)
    left.current?.scrollTo(0, 0)
    right.current?.scrollTo(0, 0)
  }
  function change(t: Tab) {
    switchTab(t)
    reveal(-1)
    tell('')
    if (t === '同步精讲') {
      focus(undefined)
      mark('')
      crop(undefined)
    }
    right.current?.scrollTo(0, 0)
  }
  function align(from: HTMLDivElement, to: HTMLDivElement | null) {
    if (!sync || tab !== '同步精讲' || leaf || !to || from.scrollHeight <= from.clientHeight) return
    const y =
      (from.scrollTop / (from.scrollHeight - from.clientHeight)) *
      (to.scrollHeight - to.clientHeight)
    if (Math.abs(y - to.scrollTop) > 2) to.scrollTop = y
  }
  function pos(e: PointerEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect()
    const clamp = (v: number) => Math.min(1, Math.max(0, v))
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) }
  }
  function drag(e: PointerEvent<HTMLDivElement>) {
    const a = anchor.current
    if (!a) return
    const b = pos(e)
    const r = {
      left: Math.min(a.x, b.x),
      top: Math.min(a.y, b.y),
      width: Math.abs(b.x - a.x),
      height: Math.abs(b.y - a.y),
    }
    crop(r)
    return r
  }
  function add(c: Card) {
    if (journal.cards.some(v => v.page === c.page && v.prompt === c.prompt)) {
      tell('已在复习本中')
      return
    }
    if (journal.cards.length >= 160) {
      tell('复习本已满，请先整理')
      return
    }
    save({ ...journal, cards: [c, ...journal.cards] })
    tell('已加入复习本')
  }
  async function ask(ai: boolean, prompt = question.trim()) {
    if (!data || !prompt || busy) return
    if (journal.branches.length >= 100) {
      tell('本书已保存 100 个问题，请导出后整理分支。')
      return
    }
    const context = quote || leaf?.quote || ''
    if (
      ai &&
      !window.confirm(
        '将问题、选区或本页摘录、上一问摘要和检索到的教材片段交给平台通义。问题会保存在课程对话历史中，原图不发送。继续吗？'
      )
    )
      return
    const id = crypto.randomUUID()
    const signal = (controller.current = new AbortController()).signal
    wait(true)
    tell('')
    try {
      let answer = ''
      if (ai) {
        const input = [
          leaf ? '上一问 ' + leaf.prompt.slice(0, 80) + ' ' + leaf.answer.slice(0, 100) : '',
          '第 ' + data.page + data.unit + ' ' + (context || data.text).slice(0, 230),
          prompt,
        ]
          .filter(Boolean)
          .join('\n')
        const result = await streamLesson<{ answer: string }>(
          workspace,
          path + '/dialog',
          {
            ident: id,
            revision: 0,
            question: input,
            materials: true,
            textbook_ids: [book],
            strategy: 'qwen',
          },
          signal,
          () => {},
          () => {}
        )
        answer = result.answer
      } else answer = localAnswer(data, prompt, context)
      if (signal.aborted) return
      const next = {
        page: data.page,
        id,
        parent: leaf?.id,
        quote: context,
        area: box,
        prompt,
        answer,
        ai,
      }
      save(j => ({ ...j, branches: [...j.branches, next] }))
      focus(next)
      switchTab('同步精讲')
      type('')
      right.current?.scrollTo(0, 0)
    } catch {
      tell('未能完成精讲，问题已保留。可以改用本页检索。')
    } finally {
      wait(false)
    }
  }
  const index = data?.outline.findIndex(x => x.page === data.page) ?? 0
  const parent = journal.branches.find(b => b.id === leaf?.parent)
  const star = data && journal.stars.includes(data.page)
  const cards = data ? (tab === '习题' ? data.exercises : [...data.wrong, ...journal.cards]) : []
  const subtitle = data ? '第 ' + data.page + ' ' + data.unit : '读取中'
  const picture = data?.image && original
  const main = () => {
    focus(undefined)
    mark('')
    crop(undefined)
    type('')
    tell('')
    right.current?.scrollTo(0, 0)
  }
  return createPortal(
    <dialog
      className="hj-reader"
      aria-label="合卷研读"
      ref={root}
      onDragOver={e => {
        if (e.dataTransfer.types.includes('Files')) e.preventDefault()
      }}
      onDrop={e => {
        e.preventDefault()
        if (data) void importBooks(Array.from(e.dataTransfer.files))
      }}
      onCancel={e => {
        e.preventDefault()
        exit()
      }}
    >
      <div className="hj-head">
        <button aria-label="展开或收起目录" aria-expanded={nav} onClick={() => toggle(!nav)}>
          <PanelLeft />
        </button>
        <strong>
          <GitFork />
          合卷研读
        </strong>
        <span className="hj-title">
          {course.course}　/　{name}
        </span>
        <button
          disabled={!data}
          title="导出笔记和追问"
          aria-label="导出笔记"
          onClick={() => data && exportNotes(journal, data)}
        >
          <Download />
          <span>导出笔记</span>
        </button>
        <button className="hj-blue" onClick={exit}>
          <BookOpen />
          返回自测
        </button>
      </div>
      {failure ? (
        <div className="hj-message" role="alert">
          {failure}
          <button
            onClick={() => {
              move(0)
              fail('')
              retry(revision + 1)
            }}
          >
            重新读取
          </button>
        </div>
      ) : !data ? (
        <p className="hj-message" role="status">
          正在核对课件和复测状态…
        </p>
      ) : (
        <div className="hj-body">
          {nav && (
            <aside className="hj-nav">
              <select
                aria-label="切换研读课件"
                value={book}
                disabled={!!uploading || busy}
                onChange={e => location.assign(selfTestUrl(e.target.value) + '&reader=1')}
              >
                {courseBooks(course).map(b => (
                  <option value={b.id} key={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
              <input
                hidden
                ref={upload}
                aria-label="导入研读课件"
                type="file"
                multiple
                accept=".pdf,.pptx,.docx,.md,.txt"
                onChange={e => {
                  void importBooks(Array.from(e.target.files || []))
                  e.target.value = ''
                }}
              />
              <button
                className="hj-import"
                disabled={!!uploading || busy}
                onClick={() => upload.current?.click()}
              >
                <Plus />
                导入课件或试卷
              </button>
              <label>
                <Search />
                <input
                  aria-label="搜索目录和问题"
                  placeholder="搜索目录和问题"
                  value={keyword}
                  onChange={e => search(e.target.value)}
                />
              </label>
              <div className="hj-line">
                <b>学习目录</b>
                <button aria-pressed={onlyStar} onClick={() => filter(!onlyStar)}>
                  <Star />
                  重点
                </button>
              </div>
              {data.outline
                .filter(
                  o =>
                    (!onlyStar || journal.stars.includes(o.page)) &&
                    (o.title.includes(keyword) ||
                      String(o.page) === keyword ||
                      journal.branches.some(n => n.page === o.page && n.prompt.includes(keyword)))
                )
                .map(o => (
                  <div key={o.page}>
                    <button
                      className="hj-chapter"
                      aria-current={o.page === data.page}
                      onClick={() => go(o.page)}
                    >
                      <span>{journal.stars.includes(o.page) ? '★' : o.page}</span>
                      {o.title || '未命名'}
                    </button>
                    {tree(journal.branches.filter(b => b.page === o.page)).map(
                      ({ leaf: b, depth }) => (
                        <button
                          key={b.id}
                          className="hj-child"
                          style={{ paddingLeft: 16 + Math.min(depth, 4) * 12 }}
                          aria-current={b.id === leaf?.id}
                          onClick={() => go(b.page, b)}
                        >
                          <GitFork />
                          {b.prompt.slice(0, 26)}
                        </button>
                      )
                    )}
                  </div>
                ))}
              {onlyStar && !journal.stars.length && <p>在课件上标记重点页后，从这里快速回看。</p>}
              <small>{warning || '笔记和分支保存在此浏览器'}</small>
            </aside>
          )}
          <section className="hj-paper">
            <div className="hj-tools">
              <ClassroomEntry course={course} entry={{book, page: data.page}} disabled={busy} />
              <button
                aria-label="上一页"
                disabled={busy || index < 1}
                onClick={() => go(data.outline[index - 1].page)}
              >
                <ChevronLeft />
              </button>
              <span>
                {index + 1} / {data.outline.length}
              </span>
              <button
                aria-label="下一页"
                disabled={busy || index === data.outline.length - 1}
                onClick={() => go(data.outline[index + 1].page)}
              >
                <ChevronRight />
              </button>
              <button aria-label="缩小" disabled={zoom <= 70} onClick={() => scale(zoom - 15)}>
                <ZoomOut />
              </button>
              <button aria-label="放大" disabled={zoom >= 205} onClick={() => scale(zoom + 15)}>
                <ZoomIn />
              </button>
              {data.image && (
                <button
                  onClick={() => {
                    showOriginal(!original)
                    select(false)
                    crop(undefined)
                  }}
                >
                  {original ? '文字' : '原页'}
                </button>
              )}
              <button
                aria-pressed={sync}
                title="同步滚动"
                aria-label="同步滚动"
                onClick={() => link(!sync)}
              >
                <Link2 />
              </button>
            </div>
            <div
              className="hj-scroll"
              ref={left}
              onScroll={e => align(e.currentTarget, right.current)}
            >
              <article style={{ width: zoom + '%' }} className={star ? 'hj-star' : ''}>
                <div className="hj-line">
                  <b>{subtitle}</b>
                  <button
                    aria-pressed={!!star}
                    onClick={() =>
                      save({
                        ...journal,
                        stars: star
                          ? journal.stars.filter(p => p !== data.page)
                          : [...journal.stars, data.page],
                      })
                    }
                  >
                    <Star />
                    {star ? '已标重点' : '重点页'}
                  </button>
                  {picture && (
                    <button
                      disabled={busy}
                      aria-pressed={selecting}
                      onClick={() => select(!selecting)}
                    >
                      <Scan />
                      框选
                    </button>
                  )}
                </div>
                {picture ? (
                  <div
                    className={'hj-sheet' + (selecting ? ' hj-aim' : '')}
                    onPointerDown={e => {
                      if (!selecting || busy) return
                      anchor.current = pos(e)
                      e.currentTarget.setPointerCapture(e.pointerId)
                    }}
                    onPointerMove={drag}
                    onPointerCancel={() => {
                      anchor.current = null
                      crop(undefined)
                    }}
                    onPointerUp={e => {
                      const r = drag(e)
                      anchor.current = null
                      if (!r || r.width < 0.01 || r.height < 0.01) {
                        crop(undefined)
                        return
                      }
                      mark(selectedText(data.words, r))
                      select(false)
                      switchTab('同步精讲')
                      field.current?.focus()
                    }}
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={data.image!} alt={subtitle + '原件'} draggable={false} />
                    {box && (
                      <i
                        style={{
                          left: box.left * 100 + '%',
                          top: box.top * 100 + '%',
                          width: box.width * 100 + '%',
                          height: box.height * 100 + '%',
                        }}
                      />
                    )}
                  </div>
                ) : (
                  <div
                    className="hj-copy"
                    style={{ fontSize: (16 * zoom) / 100 }}
                    onMouseUp={() => {
                      const s = window.getSelection()?.toString().trim()
                      if (s) {
                        mark(s.slice(0, 500))
                        switchTab('同步精讲')
                      }
                    }}
                  >
                    {data.text.split('\n').map((line, i) =>
                      /^#+ /.test(line) ? (
                        <h2 key={i}>{line.replace(/^#+ /, '')}</h2>
                      ) : (
                        <p key={i} className={quote && line.includes(quote) ? 'hj-mark' : ''}>
                          {line}
                        </p>
                      )
                    )}
                  </div>
                )}
              </article>
              <p className="hj-caption">
                {picture
                  ? '框选原页中的公式或文字，提取文字后追问'
                  : '选中原文后，可以在精讲区另开一条追问'}
              </p>
            </div>
          </section>
          <section className="hj-guide">
            <div className="hj-tabs">
              {tabs.map(t => (
                <button disabled={busy} key={t} aria-pressed={t === tab} onClick={() => change(t)}>
                  {t}
                  {t === '对话树' && journal.branches.length ? ' ' + journal.branches.length : ''}
                </button>
              ))}
            </div>
            <div
              ref={right}
              className="hj-scroll"
              onScroll={e => align(e.currentTarget, left.current)}
            >
              {tab === '同步精讲' &&
                (leaf ? (
                  <div>
                    <div className="hj-line">
                      <button disabled={busy} onClick={main}>
                        <CornerUpLeft />
                        返回主线
                      </button>
                      {parent && (
                        <button disabled={busy} onClick={() => go(parent.page, parent)}>
                          上一问
                        </button>
                      )}
                    </div>
                    <h2>{leaf.prompt}</h2>
                    <small>
                      {leaf.ai ? '通义精讲' : '本页检索'}　{subtitle}
                    </small>
                    {leaf.quote && <blockquote>{leaf.quote}</blockquote>}
                    <p className="hj-answer">{leaf.answer}</p>
                    <button
                      onClick={() =>
                        add({
                          page: data.page,
                          prompt: leaf.prompt,
                          answer: leaf.answer,
                          area: leaf.area,
                        })
                      }
                    >
                      <Bookmark />
                      收入复习本
                    </button>
                    {journal.branches
                      .filter(b => b.parent === leaf.id)
                      .map(b => (
                        <button key={b.id} onClick={() => go(b.page, b)}>
                          <GitFork />
                          {b.prompt}
                        </button>
                      ))}
                  </div>
                ) : (
                  <>
                    <div className="hj-line">
                      <small>
                        <BookOpen /> {subtitle}　原文导读
                      </small>
                      {course.dialog_model && (
                        <button
                          disabled={busy}
                          onClick={() => void ask(true, '请对照本页逐条精讲，说明易混点，并举例。')}
                        >
                          AI 精讲
                        </button>
                      )}
                    </div>
                    <h2>{data.outline[index]?.title || name}</h2>
                    {!data.points.length && (
                      <p>本页没有可自动提取的定义。可以划词追问，或把习题存入复习本。</p>
                    )}
                    {data.points.map((p, i) => (
                      <div key={i} className="hj-point">
                        <h3>
                          {i + 1}. {guide(p)}
                        </h3>
                        <p>
                          {p.quote.split(p.term).map((s, k) => (
                            <span key={k}>
                              {k > 0 && <mark>{p.term}</mark>}
                              {s}
                            </span>
                          ))}
                        </p>
                        <p className="hj-reflect">{reflect(p)}</p>
                        <div className="hj-line">
                          <button
                            disabled={busy}
                            onClick={() => {
                              mark(p.quote)
                              const area = locate(data.words, p.quote)
                              showOriginal(!!area)
                              crop(area)
                              requestAnimationFrame(() =>
                                left.current
                                  ?.querySelector('.hj-mark,.hj-sheet i')
                                  ?.scrollIntoView({ block: 'nearest' })
                              )
                              field.current?.focus()
                            }}
                          >
                            <GitFork />
                            定位追问
                          </button>
                          <button
                            onClick={() =>
                              add({ page: data.page, prompt: p.prompt, answer: p.term })
                            }
                          >
                            <Plus />
                            速记卡
                          </button>
                        </div>
                      </div>
                    ))}
                  </>
                ))}
              {tab === '对话树' && (
                <>
                  <h2>对话树</h2>
                  <p>从课件发起追问，在任意回答下继续分支。</p>
                  {tree(journal.branches).map(({ leaf: b, depth }) => (
                    <div
                      key={b.id}
                      style={{ marginLeft: Math.min(depth, 4) * 14 }}
                      className="hj-branch"
                    >
                      <button onClick={() => go(b.page, b)}>
                        <GitFork />
                        {b.prompt}
                      </button>
                      <small>
                        第 {b.page} {data.unit}
                      </small>
                      {!journal.branches.some(x => x.parent === b.id) && (
                        <button
                          onClick={() => {
                            if (confirm('移除这一条末级追问？')) {
                              save({
                                ...journal,
                                branches: journal.branches.filter(x => x.id !== b.id),
                              })
                              main()
                            }
                          }}
                        >
                          移除
                        </button>
                      )}
                    </div>
                  ))}
                </>
              )}
              {tab === '笔记' && (
                <>
                  <h2>
                    <NotebookPen /> {subtitle}笔记
                  </h2>
                  <textarea
                    className="hj-notes"
                    aria-label="页边笔记"
                    placeholder="写下自己的理解，翻页时自动保存…"
                    value={journal.notes[data.page] || ''}
                    maxLength={6000}
                    onChange={e =>
                      save({ ...journal, notes: { ...journal.notes, [data.page]: e.target.value } })
                    }
                  />
                  <p>可从右上角导出 Markdown，再导入平台笔记本。</p>
                  {Object.entries(journal.notes)
                    .filter(([, s]) => s)
                    .map(([n, v]) => (
                      <button key={n} onClick={() => go(Number(n))}>
                        第 {n} {data.unit}　{v.slice(0, 26)}
                      </button>
                    ))}
                </>
              )}
              {(tab === '复习本' || tab === '习题') && (
                <>
                  <h2>
                    {tab === '习题' ? (
                      <>
                        <Files /> 原卷与习题
                      </>
                    ) : (
                      <>
                        <Bookmark /> 错题与速记卡
                      </>
                    )}
                  </h2>
                  <p>
                    {tab === '习题'
                      ? '按题号和问句从已关联的页面提取，相同题干只保留一条。请回原页查看完整题目。'
                      : '包含教材自测中尚未订正的错题和手动收藏。先独立作答，再翻看答案。'}
                  </p>
                  {tab === '习题' && <Drill key={data.page} page={data} add={add} />}
                  {!cards.length && (
                    <p>
                      {tab === '习题'
                        ? '未发现可识别的题干。可以从原文划词收题。'
                        : '在导读中点「速记卡」，即可加入复习本。'}
                    </p>
                  )}
                  {cards.map((c, i) => (
                    <div className="hj-point" key={i}>
                      <small>
                        第 {c.page} {data.unit}　
                        {tab === '复习本' && i < data.wrong.length ? '待订正' : ''}
                      </small>
                      <h3>{c.prompt}</h3>
                      {revealed === i && <blockquote>{c.answer}</blockquote>}
                      <div className="hj-line">
                        {c.answer && (
                          <button onClick={() => reveal(revealed === i ? -1 : i)}>
                            {revealed === i ? '收起答案' : '核对答案'}
                          </button>
                        )}
                        <button onClick={() => go(c.page, undefined, c)}>回到原页</button>
                        {course.dialog_model && c.page === data.page && (
                          <button
                            onClick={() => {
                              go(c.page, undefined, c)
                              type(
                                '请围绕这道题设计一道变式练习，保留知识点并更换情境，先不给出答案。'
                              )
                            }}
                          >
                            准备变式题
                          </button>
                        )}
                        {tab === '习题' ? (
                          <button onClick={() => add(c)}>收题</button>
                        ) : (
                          i >= data.wrong.length && (
                            <button
                              onClick={() => {
                                reveal(-1)
                                save({ ...journal, cards: journal.cards.filter(x => x !== c) })
                              }}
                            >
                              移除
                            </button>
                          )
                        )}
                      </div>
                    </div>
                  ))}
                  <button className="hj-blue" onClick={exit}>
                    去教材自测
                  </button>
                </>
              )}
            </div>
            {(uploading || uploadError || hint || warning) && (
              <small role="status">{uploading || uploadError || warning || hint}</small>
            )}
            {tab === '同步精讲' && (
              <form
                className="hj-ask"
                onSubmit={e => {
                  e.preventDefault()
                  void ask(false)
                }}
              >
                {(quote || box) && (
                  <div className="hj-selection">
                    <span>{quote || '选区未提取到文字，请描述图中内容'}</span>
                    {quote && (
                      <button
                        type="button"
                        onClick={() => add({ page: data.page, prompt: quote, area: box })}
                      >
                        收题
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label="取消引用"
                      onClick={() => {
                        crop(undefined)
                        mark('')
                      }}
                    >
                      ×
                    </button>
                  </div>
                )}
                <textarea
                  ref={field}
                  aria-label="分支问题"
                  rows={2}
                  disabled={busy}
                  value={question}
                  maxLength={200}
                  onChange={e => type(e.target.value)}
                  placeholder={leaf ? '沿这一问继续追问…' : '选中文字，或直接输入想追问的问题…'}
                />
                <div className="hj-line">
                  <small>
                    <GitFork />
                    {leaf ? '子分支' : '从本页分支'}
                  </small>
                  {busy ? (
                    <button type="button" onClick={() => controller.current?.abort()}>
                      停止生成
                    </button>
                  ) : (
                    <>
                      <button
                        type="submit"
                        className={course.dialog_model ? '' : 'hj-blue'}
                        disabled={!question.trim()}
                      >
                        本页检索 <ArrowUp />
                      </button>
                      {course.dialog_model && (
                        <button
                          type="button"
                          className="hj-blue"
                          disabled={!question.trim()}
                          onClick={() => void ask(true)}
                        >
                          问通义
                        </button>
                      )}
                    </>
                  )}
                </div>
              </form>
            )}
          </section>
        </div>
      )}
    </dialog>,
    document.body
  )
}
