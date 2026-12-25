'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useEffect, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  FolderPlus,
  Send,
  Import,
  Plus,
  Search,
  Star,
  Trash2,
  Pin,
  FileText,
  PanelLeft,
  Files,
} from 'lucide-react'
import { useSection } from '../shared'
import {
  blank,
  compact,
  findPages,
  flatten,
  importMarkdown,
  INITIAL,
  MAX_TOTAL,
  moveBook,
  nameOf,
  path,
  reorder,
  tagsOf,
  type Library,
  type Page,
} from './model'
import Editor from './Editor'
import './notes.css'

export default function Notes() {
  const [state, setState] = useSection<Library>('notes', INITIAL)
  const [filter, setFilter] = useState<'all' | 'star' | 'trash'>('all')
  const [book, setBook] = useState('')
  const [query, setQuery] = useState('')
  const [dialog, setDialog] = useState<'add' | 'edit' | null>(null)
  const [title, setTitle] = useState('')
  const [parent, setParent] = useState('')
  const [compactList, showList] = useState(false)
  const [focus, setFocus] = useState(false)
  const [message, setMessage] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const drag = useRef<{ type: 'page' | 'book'; id: string } | null>(null)
  const books = flatten(state.books)
  const selected = books.find(b => b.id === book)
  const pages = findPages(state, book, query, filter)
  const page = pages.find(p => p.id === state.current) ?? pages[0]
  const target = book || page?.book || books[0].id
  const latest = useRef(state)
  useEffect(() => {
    latest.current = state
  }, [state])
  function save(value: Library) {
    const imageBytes = Object.values(value.images).reduce((sum, data) => sum + data.length + 48, 0)
    if (new Blob([JSON.stringify({ ...value, images: {} })]).size + imageBytes > MAX_TOTAL) {
      setMessage('笔记空间已达到 10 MB 上限，这次修改没有保存。请导出备份并清理历史或回收站。')
      return false
    }
    setState(value)
    setMessage('')
    return true
  }
  function patch(item: Page, images = state.images) {
    const next = {
      ...state,
      current: item.id,
      pages: state.pages.map(p => (p.id === item.id ? item : p)),
      images,
    }
    // Keep temporarily broken asset references while editing. Native undo may recover them.
    const clearing =
      state.pages.find(p => p.id === item.id)?.versions.length && !item.versions.length
    const saved = save(clearing ? compact(next) : next)
    if (saved && query && !findPages(next, book, query, filter).some(p => p.id === item.id))
      setQuery('')
    return saved
  }
  function reset() {
    setQuery('')
    setBook('')
    setFilter('all')
    setDialog(null)
    setMessage('')
  }
  function open(id: string) {
    reset()
    save({ ...state, current: id })
  }
  function openLink(name: string) {
    const all = state.pages.filter(p => !p.trash && p.title.trim() === name)
    if (all.length === 1) open(all[0].id)
    else if (all.length > 1) {
      reset()
      setFocus(false)
      setQuery(name)
      setMessage('存在同名笔记，请从左侧列表选择。')
    } else if (name && window.confirm('创建笔记“' + name + '”？')) add(name)
  }
  function add(name = '', text = '') {
    try {
      const current = latest.current
      const data = importMarkdown(text)
      const id = crypto.randomUUID()
      const item = {
        ...blank(id, current.books.some(b => b.id === target) ? target : current.books[0].id),
        title: name.trim().slice(0, 120),
        body: data.body,
        updated: Date.now(),
      }
      if (
        save({
          ...current,
          current: id,
          pages: [item, ...current.pages],
          images: { ...current.images, ...data.images },
        })
      ) {
        reset()
        setBook(item.book)
        showList(false)
        requestAnimationFrame(() =>
          document.querySelector<HTMLInputElement>('[aria-label="笔记标题"]')?.focus()
        )
      }
    } catch (err) {
      setMessage(err instanceof Error ? err.message : '笔记导入失败。')
    }
  }
  async function upload(f: File) {
    if (!/\.(md|markdown|txt)$/i.test(f.name) || f.size > MAX_TOTAL)
      return setMessage('请选择 10 MB 以内的 Markdown 或 TXT 文件。')
    try {
      const raw = new TextDecoder('utf-8', { fatal: true }).decode(await f.arrayBuffer())
      add(f.name.replace(/\.[^.]+$/, ''), raw)
    } catch {
      setMessage('文件读取失败，请确认使用 UTF-8 编码。')
    }
  }
  function bookDialog(edit: boolean) {
    setDialog(edit ? 'edit' : 'add')
    setTitle(edit ? (selected?.title ?? '') : '')
    setParent(edit ? (selected?.parent ?? '') : book)
  }
  function submitBook() {
    const label = title.trim()
    if (!label) return
    const id = dialog === 'edit' && selected ? selected.id : crypto.randomUUID()
    if (books.some(b => b.id !== id && b.title === label && b.parent === parent))
      return setMessage('此目录下已有同名笔记本。')
    const updated =
      dialog === 'edit'
        ? moveBook(state.books, id, parent).map(b => (b.id === id ? { ...b, title: label } : b))
        : [...state.books, { id, parent, title: label }]
    if (save({ ...state, books: updated })) {
      reset()
      setBook(id)
    }
  }
  function drop(id: string, kind: 'book' | 'page') {
    const source = drag.current
    drag.current = null
    if (!source || source.id === id) return
    if (source.type === 'book' && kind === 'book')
      save({ ...state, books: reorder(state.books, source.id, id) })
    if (source.type !== 'page') return
    if (kind === 'book') {
      const item = state.pages.find(p => p.id === source.id)
      if (item && patch({ ...item, book: id })) {
        reset()
        setBook(id)
      }
    } else {
      const a = state.pages.find(p => p.id === source.id),
        b = state.pages.find(p => p.id === id)
      if (a?.pinned !== b?.pinned) return setMessage('置顶与普通笔记分组排序。')
      save({ ...state, pages: reorder(state.pages, source.id, id) })
    }
  }
  const canRemove =
    selected &&
    books.length > 1 &&
    !state.pages.some(p => p.book === book) &&
    !books.some(b => b.parent === book)
  return (
    <div
      className={'sv-notes' + (focus ? ' sv-n-focus' : '')}
      onKeyDown={e => {
        if (e.key === 'Escape') {
          setFocus(false)
          setDialog(null)
        }
      }}
    >
      {message && (
        <p className="sv-n-message" role="status">
          {message}
        </p>
      )}
      {!focus && (
        <div className="sv-row sv-n-head">
          <button className="sv-n-toggle" aria-expanded={compactList} onClick={() => showList(!compactList)}>
            <PanelLeft size={16} /> 目录
          </button>
          <button className="sv-primary" onClick={() => add()}>
            <Plus size={16} /> 新建笔记
          </button>
          {process.env.NEXT_PUBLIC_CN_COMMUNITY === '1' && page && !page.trash && (
            <button onClick={() => {
              save({ ...state, current: page.id })
              location.hash = 'community?view=compose&kind=note'
            }}>
              <Send size={15} /> 分享笔记
            </button>
          )}
          <button className="sv-n-folder" aria-label="新建笔记本" onClick={() => bookDialog(false)}>
            <FolderPlus size={16} /> <span>新建笔记本</span>
          </button>
          <button aria-label="导入 Markdown" onClick={() => file.current?.click()}>
            <Import size={15} /> <span>导入 Markdown</span>
          </button>
          <input
            type="file"
            ref={file}
            hidden
            aria-label="导入笔记文件"
            accept=".md,.markdown,.txt"
            onChange={e => {
              const f = e.target.files?.[0]
              e.target.value = ''
              if (f) void upload(f)
            }}
          />
          <label className="sv-n-search">
            <Search size={15} />
            <input
              type="search"
              aria-label="搜索笔记"
              placeholder="搜索标题、正文或 #标签"
              value={query}
              onChange={e => {
                setQuery(e.target.value)
                showList(!!e.target.value)
              }}
            />
          </label>
        </div>
      )}
      {!focus && dialog && (
        <form
          className="sv-card sv-row sv-n-form"
          onSubmit={e => {
            e.preventDefault()
            submitBook()
          }}
        >
          <input
            autoFocus
            aria-label="笔记本名称"
            placeholder="笔记本名称"
            value={title}
            required
            maxLength={60}
            onChange={e => setTitle(e.target.value)}
          />
          <select aria-label="上级笔记本" value={parent} onChange={e => setParent(e.target.value)}>
            <option value="">顶层目录</option>
            {books
              .filter(b => dialog !== 'edit' || !path(books, b.id).some(p => p.id === book))
              .map(b => (
                <option value={b.id} key={b.id}>
                  {path(books, b.id)
                    .map(p => p.title)
                    .join(' / ')}
                </option>
              ))}
          </select>
          <button className="sv-primary" disabled={!title.trim()}>
            {dialog === 'edit' ? '保存笔记本' : '创建笔记本'}
          </button>
          <button type="button" onClick={() => setDialog(null)}>
            取消
          </button>
          {dialog === 'edit' && canRemove && (
            <button
              type="button"
              onClick={() => {
                if (
                  window.confirm('删除空笔记本“' + selected.title + '”？') &&
                  save({ ...state, books: state.books.filter(b => b.id !== book) })
                )
                  reset()
              }}
            >
              删除空笔记本
            </button>
          )}
        </form>
      )}
      <div className="sv-n-grid" data-list-open={compactList}>
        {!focus && (
          <aside className="sv-card sv-n-shelf" aria-label="笔记导航">
            <nav aria-label="笔记范围">
              <button aria-pressed={filter === 'all' && !book} onClick={reset}>
                <Files size={13} /> 全部
              </button>
              <button
                aria-pressed={filter === 'star'}
                onClick={() => {
                  reset()
                  setFilter('star')
                }}
              >
                <Star size={13} />
                收藏夹
              </button>
              <button
                aria-pressed={filter === 'trash'}
                onClick={() => {
                  reset()
                  setFilter('trash')
                }}
              >
                <Trash2 size={13} />
                回收站
              </button>
            </nav>
            <div className="sv-n-label">
              笔记本{selected && <button onClick={() => bookDialog(true)}>管理目录</button>}
            </div>
            <div className="sv-n-scroll" aria-label="笔记本目录">
              {books.map(b => (
                <Tooltip
                  inlineAnchor
                  label={path(books, b.id)
                    .map(b => b.title)
                    .join(' / ')}
                  key={b.id}
                >
                  <button
                    type="button"
                    className="sv-n-item"
                    aria-pressed={book === b.id}

                    style={{ paddingLeft: 8 + Math.min(6, path(books, b.id).length - 1) * 14 }}
                    draggable
                    onDragStart={e => {
                      drag.current = { type: 'book', id: b.id }
                      e.dataTransfer.setData('text/plain', b.id)
                    }}
                    onDragEnd={() => (drag.current = null)}
                    onDragOver={e => e.preventDefault()}
                    onDrop={e => {
                      e.preventDefault()
                      drop(b.id, 'book')
                    }}
                    onClick={() => {
                      reset()
                      setBook(b.id)
                    }}
                  >
                    <BookOpen size={15} />
                    <span>{b.title}</span>
                    <small>{state.pages.filter(p => p.book === b.id && !p.trash).length}</small>
                  </button>
                </Tooltip>
              ))}
            </div>
            <div className="sv-n-label">
              笔记 · {pages.length}
              {page && pages.length > 1 && (
                <span>
                  {[-1, 1].map((diff, i) => {
                    const next = pages[pages.indexOf(page) + diff]
                    return (
                      <button
                        key={diff}
                        aria-label={i ? '下移笔记' : '上移笔记'}
                        disabled={!next || next.pinned !== page.pinned}
                        onClick={() =>
                          save({ ...state, pages: reorder(state.pages, page.id, next.id) })
                        }
                      >
                        {i ? <ArrowDown size={14} /> : <ArrowUp size={14} />}
                      </button>
                    )
                  })}
                </span>
              )}
            </div>
            <div className="sv-n-scroll">
              {pages.map(p => (
                <Tooltip inlineAnchor label={nameOf(p)} key={p.id}>
                  <button
                    type="button"
                    className="sv-n-item"

                    aria-pressed={p.id === page?.id}
                    draggable={!p.trash}
                    onDragStart={e => {
                      drag.current = { type: 'page', id: p.id }
                      e.dataTransfer.setData('text/plain', p.id)
                    }}
                    onDragEnd={() => (drag.current = null)}
                    onDragOver={e => e.preventDefault()}
                    onDrop={e => {
                      e.preventDefault()
                      drop(p.id, 'page')
                    }}
                    onClick={() => {
                      if (save({ ...state, current: p.id })) showList(false)
                    }}
                  >
                    {p.pinned ? <Pin size={15} /> : <FileText size={15} />}
                    <span>{nameOf(p)}</span>
                    {p.star && <Star size={14} fill="currentColor" color="#d99819" />}
                  </button>
                </Tooltip>
              ))}
            </div>
            {!!pages.length && (
              <div className="sv-row sv-n-tags">
                {[...new Set(pages.flatMap(tagsOf))].slice(0, 12).map(tag => (
                  <button key={tag} onClick={() => setQuery('#' + tag)}>
                    #{tag}
                  </button>
                ))}
              </div>
            )}
          </aside>
        )}
        {!page ? (
          <section className="sv-card sv-n-empty">
            <BookOpen size={30} />
            <p>
              {query
                ? '没有找到匹配的笔记'
                : filter === 'trash'
                  ? '回收站为空'
                  : filter === 'star'
                    ? '还没有收藏笔记'
                    : '这个笔记本还没有内容'}
            </p>
            {query || filter !== 'all' ? (
              <button onClick={reset}>查看全部</button>
            ) : (
              <button onClick={() => add()}>写第一篇笔记</button>
            )}
            {focus && <button onClick={() => setFocus(false)}>退出专注</button>}
          </section>
        ) : (
          <Editor
            key={page.id + String(page.trash)}
            page={page}
            state={state}
            books={books}
            focus={focus}
            toggle={() => setFocus(!focus)}
            patch={patch}
            onMove={id => {
              if (patch({ ...page, book: id })) {
                reset()
                setBook(id)
              }
            }}
            onDelete={() => {
              if (
                save(
                  compact({
                    ...state,
                    current: '',
                    pages: state.pages.filter(p => p.id !== page.id),
                  })
                )
              )
                setFocus(false)
            }}
            onTrash={() => {
              if (patch({ ...page, trash: !page.trash })) {
                reset()
                setFocus(false)
                if (!page.trash) setMessage('笔记已移入回收站，可在回收站恢复。')
              }
            }}
            onStar={() => {
              if (patch({ ...page, star: !page.star }) && filter === 'star') reset()
            }}
            openLink={openLink}
            open={open}
          />
        )}
      </div>
    </div>
  )
}
