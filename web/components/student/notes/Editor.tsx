'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import dynamic from 'next/dynamic'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Bold,
  Italic,
  Heading2,
  List,
  Code,
  Sigma,
  Network,
  Link2,
  Table2,
  ImagePlus,
  Pin,
  Star,
  Trash2,
  Maximize2,
  Minimize2,
  Download,
  History,
  ListTree,
} from 'lucide-react'
import { Assistant, download, word } from '../shared'
import {
  type Page,
  type Library,
  type Book,
  nameOf,
  path,
  change,
  outline,
  snapshot,
  wikiLinks,
  MAX_CHARS,
  readImage,
  exportMarkdown,
} from './model'
import Preview from './Preview'
import Recall from './Recall'
import { printPreview } from './print'

const Rich = dynamic(() => import('./Rich'), { ssr: false, loading: () => <p>正在载入编辑器…</p> })
const modes = ['源码', '双栏', '富文本', '阅读'] as const
const actions = [
  [Heading2, '二级标题', '\n## ', '标题', ''],
  [Bold, '加粗', '**', '重点', '**'],
  [Italic, '斜体', '*', '说明', '*'],
  [List, '列表', '\n- ', '要点', ''],
  [Code, '代码块', '\n```python\n', 'print("Hello")', '\n```\n'],
  [Table2, '插入表格', '\n| 概念 | 说明 |\n| --- | --- |\n| ', '示例', ' | 内容 |\n'],
  [Sigma, '数学公式', '$', 'E=mc^2', '$'],
  [Network, '流程图', '\n```mermaid\nflowchart LR\n  ', '预习 --> 练习 --> 复习', '\n```\n'],
  [Link2, '双向链接', '[[', '笔记标题', ']]'],
] as const
type Props = {
  page: Page
  state: Library
  books: Book[]
  focus: boolean
  toggle: () => void
  patch: (p: Page, images?: Library['images']) => boolean
  onTrash: () => void
  onStar: () => void
  onDelete: () => void
  onMove: (book: string) => void
  open: (id: string) => void
  openLink: (title: string) => void
}

export default function Editor({
  page: p,
  state,
  books,
  focus,
  toggle,
  patch,
  onTrash,
  onStar,
  onDelete,
  onMove,
  open,
  openLink,
}: Props) {
  const richSafe = !/!\[|<\/?[a-zA-Z]|\$|\[\[|```mermaid|asset\//.test(p.body)
  const [mode, modeTo] = useState<(typeof modes)[number]>(
    p.trash ? '阅读' : richSafe ? '富文本' : '源码'
  )
  const [panel, setPanel] = useState('')
  const [selection, setSelection] = useState('')
  const [error, warn] = useState('')
  const [loading, setLoading] = useState(false)
  const text = useRef<HTMLTextAreaElement>(null)
  const preview = useRef<HTMLDivElement>(null)
  const upload = useRef<HTMLInputElement>(null)
  const first = useRef(true)
  const latest = useRef(p)
  const active = useRef(true)
  useEffect(() => {
    latest.current = p
  }, [p])
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const source = mode === '源码' || mode === '双栏'
  const printing = panel === 'export' && mode === '阅读'
  const headings = useMemo(() => (panel === 'toc' ? outline(p.body) : []), [p.body, panel])
  const linked = useMemo(
    () =>
      p.title.trim()
        ? state.pages.filter(
            q => !q.trash && q.id !== p.id && wikiLinks(q.body).includes(p.title.trim())
          )
        : [],
    [state.pages, p.title, p.id]
  )
  const name = nameOf(p).replace(/[\\/:*?"<>|]/g, '_')
  function switchMode(value: (typeof modes)[number]) {
    if (value === '富文本' && !richSafe) {
      warn('双链、图片、公式、HTML 和流程图请在源码或双栏编辑，以免富文本转换破坏原文。')
      return
    }
    setSelection('')
    warn('')
    modeTo(value)
  }
  function edit(body: string, force = false, images = state.images) {
    if (body.length > MAX_CHARS) {
      warn('每篇笔记最多 12 万字，请拆分内容。')
      return false
    }
    const ok = patch(change(p, { body }, Date.now(), (first.current && !!p.body) || force), images)
    if (ok) {
      first.current = false
      warn('')
      setSelection('')
    }
    return ok
  }
  function place(start: number, end: number) {
    requestAnimationFrame(() => {
      text.current?.focus()
      text.current?.setSelectionRange(start, end)
    })
  }
  function insert(before: string, placeholder: string, after: string, images = state.images) {
    const area = text.current
    const a = area?.selectionStart ?? p.body.length
    const b = area?.selectionEnd ?? a
    const middle = p.body.slice(a, b) || placeholder
    if (edit(p.body.slice(0, a) + before + middle + after + p.body.slice(b), false, images)) {
      place(a + before.length, a + before.length + middle.length)
    }
  }
  async function image(file: File) {
    setLoading(true)
    try {
      const data = await readImage(file)
      if (!active.current) return
      if (latest.current !== p) {
        warn('正文已修改，请重新插入图片。')
        return
      }
      const id = crypto.randomUUID()
      insert('![', '图片', '](asset/' + id + ')', { ...state.images, [id]: data })
    } catch (e) {
      warn(e instanceof Error ? e.message : '图片读取失败。')
    } finally {
      setLoading(false)
    }
  }
  function tools(key: string) {
    setPanel(panel === key ? '' : key)
    warn('')
  }
  async function run(operation: () => Promise<void>) {
    setLoading(true)
    warn('')
    try {
      await operation()
    } catch (e) {
      warn(e instanceof Error ? e.message : '操作失败，请稍后重试。')
    } finally {
      setLoading(false)
    }
  }
  const linkedTitle = wikiLinks(p.body)
  return (
    <section className="sv-card sv-n-paper" aria-label="笔记编辑区">
      <div className="sv-row sv-n-top">
        <select
          aria-label="所属笔记本"
          value={p.book}
          disabled={p.trash}
          onChange={e => onMove(e.target.value)}
        >
          {books.map(b => (
            <option value={b.id} key={b.id}>
              {path(books, b.id)
                .map(p => p.title)
                .join(' / ')}
            </option>
          ))}
        </select>
        {!p.trash && (
          <nav aria-label="写作模式">
            {modes.map(m => (
              <button key={m} aria-pressed={m === mode} onClick={() => switchMode(m)}>
                {m}
              </button>
            ))}
          </nav>
        )}
        <Tooltip inlineAnchor label={focus ? '退出专注' : '专注写作'}>
          <button aria-label={focus ? '退出专注' : '专注写作'} onClick={toggle}>
            {focus ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
          </button>
        </Tooltip>
        <details className="note-options">
          <summary>更多</summary>
          <div className="sv-row">
            {!p.trash && (
              <>
                <Tooltip inlineAnchor label="置顶">
                  <button
                    aria-label="置顶"
                    aria-pressed={p.pinned}
                    onClick={() => patch({ ...p, pinned: !p.pinned })}
                  >
                    <Pin size={15} />
                  </button>
                </Tooltip>
                <Tooltip inlineAnchor label="收藏">
                  <button aria-label="收藏" aria-pressed={p.star} onClick={onStar}>
                    <Star size={16} fill={p.star ? 'currentColor' : 'none'} />
                  </button>
                </Tooltip>
                <Tooltip inlineAnchor label="历史版本">
                  <button
                    aria-label="历史版本"
                    aria-expanded={panel === 'versions'}
                    onClick={() => tools('versions')}
                  >
                    <History size={16} />
                  </button>
                </Tooltip>
                <Tooltip inlineAnchor label="目录与双链">
                  <button
                    aria-label="目录与双链"
                    aria-expanded={panel === 'toc'}
                    onClick={() => tools('toc')}
                  >
                    <ListTree size={17} />
                  </button>
                </Tooltip>
              </>
            )}
            <Tooltip inlineAnchor label="导出与打印">
              <button
                aria-label="导出与打印"
                aria-expanded={panel === 'export'}
                onClick={() => tools('export')}
              >
                <Download size={16} />
              </button>
            </Tooltip>
            {!p.trash ? (
              <Tooltip inlineAnchor label="移入回收站">
                <button aria-label="移入回收站" onClick={onTrash}>
                  <Trash2 size={15} />
                </button>
              </Tooltip>
            ) : (
              <>
                <button onClick={onTrash}>恢复笔记</button>
                <button
                  onClick={() => {
                    if (window.confirm('永久删除这篇笔记、历史版本和关联图片？此操作无法撤销。'))
                      onDelete()
                  }}
                >
                  永久删除
                </button>
              </>
            )}
          </div>
        </details>
      </div>
      {error && (
        <p className="sv-n-message" role="alert">
          {error}
        </p>
      )}
      {panel === 'versions' && (
        <div className="sv-n-panel">
          <div className="sv-row">
            <b>历史版本</b>
            <button onClick={() => patch(snapshot(p))}>保存当前版本</button>
            {p.versions.length > 0 && (
              <button
                onClick={() => {
                  if (window.confirm('清空这篇笔记的历史版本？')) patch({ ...p, versions: [] })
                }}
              >
                清空历史
              </button>
            )}
          </div>
          <small>修改前自动留存，最多保留 20 个版本及 48 万字。恢复时将先备份当前内容。</small>
          {p.versions.map((v, i) => (
            <details key={v.at + '-' + i}>
              <summary>
                {new Date(v.at).toLocaleString('zh-CN')} · {nameOf(v)} · {v.body.length} 字
              </summary>
              <pre>{v.body}</pre>
              <button
                onClick={() => {
                  if (
                    patch(
                      change(p, { title: v.title, body: v.body, tags: v.tags }, Date.now(), true)
                    )
                  ) {
                    switchMode('双栏')
                    setPanel('')
                  }
                }}
              >
                恢复此版本
              </button>
            </details>
          ))}
        </div>
      )}
      {panel === 'toc' && (
        <div className="sv-n-panel">
          <b>目录</b> {!headings.length && <small>输入 # 和空格创建标题。</small>}
          {headings.map(h => (
            <button
              key={h.start}
              style={{ display: 'block', marginLeft: (h.depth - 1) * 10 }}
              onClick={() => {
                switchMode('双栏')
                place(h.start, h.start)
                requestAnimationFrame(() => text.current?.scrollIntoView({ block: 'nearest' }))
              }}
            >
              {h.text}
            </button>
          ))}
          <div className="sv-row">
            链接到{' '}
            {linkedTitle.length ? (
              [...new Set(linkedTitle)].map(title => (
                <button key={title} onClick={() => openLink(title)}>
                  {title}
                </button>
              ))
            ) : (
              <small>输入 [[笔记标题]] 建立关联。</small>
            )}
          </div>
          <div className="sv-row">
            提到本文{' '}
            {linked.length ? (
              linked.map(item => (
                <button key={item.id} onClick={() => open(item.id)}>
                  {nameOf(item)}
                </button>
              ))
            ) : (
              <small>暂无反向链接</small>
            )}
          </div>
        </div>
      )}
      {panel === 'export' && (
        <div className="sv-n-panel sv-row">
          <button
            onClick={() => {
              try {
                warn('')
                download(
                  name + '.md',
                  new Blob([exportMarkdown(p.body, state.images)], {
                    type: 'text/markdown;charset=utf-8',
                  })
                )
              } catch (e) {
                warn(e instanceof Error ? e.message : '导出失败，请稍后重试。')
              }
            }}
          >
            下载 Markdown
          </button>
          <button
            disabled={loading}
            onClick={() =>
              void run(() =>
                word(name, '# ' + nameOf(p) + '\n\n' + exportMarkdown(p.body, state.images))
              )
            }
          >
            下载 Word
          </button>
          {printing ? (
            <button
              disabled={loading}
              onClick={() =>
                void run(() =>
                  printPreview(name, preview.current!.querySelector<HTMLElement>('.sv-n-render')!)
                )
              }
            >
              打印 / 另存为 PDF
            </button>
          ) : (
            <button onClick={() => switchMode('阅读')}>打印预览</button>
          )}
          {printing && <small>请在图表与代码载入后打印。可在浏览器打印窗口选择保存为 PDF。</small>}
        </div>
      )}
      <input
        aria-label="笔记标题"
        className="sv-n-title"
        value={p.title}
        placeholder="未命名笔记"
        disabled={p.trash}
        maxLength={120}
        onChange={e => patch(change(p, { title: e.target.value }))}
      />
      <div className="sv-row sv-n-meta">
        <input
          aria-label="笔记标签"
          value={p.tags}
          placeholder="添加标签，以空格分隔"
          disabled={p.trash}
          maxLength={160}
          onChange={e => patch(change(p, { tags: e.target.value }))}
        />
      </div>
      {source && !p.trash && (
        <details>
          <summary>格式与插入</summary>
          <div className="sv-row sv-n-format">
            {actions.map(([Icon, label, a, b, c]) => (
              <Tooltip inlineAnchor label={label} key={label}>
                <button
                  aria-label={label}

                  onMouseDown={e => e.preventDefault()}
                  onClick={() => insert(a, b, c)}
                >
                  <Icon size={16} />
                </button>
              </Tooltip>
            ))}
            <Tooltip inlineAnchor label="插入图片">
              <button
                aria-label="插入图片"
                disabled={loading}
                onClick={() => upload.current?.click()}
              >
                <ImagePlus size={16} />
              </button>
            </Tooltip>
            <input
              ref={upload}
              type="file"
              hidden
              aria-label="选择图片"
              accept="image/png,image/jpeg,image/webp"
              onChange={e => {
                const f = e.target.files?.[0]
                e.target.value = ''
                if (f) void image(f)
              }}
            />
          </div>
        </details>
      )}
      <div className={mode === '双栏' ? 'sv-n-split' : 'sv-n-single'}>
        {source && !p.trash && (
          <textarea
            ref={text}
            spellCheck={false}
            className="sv-n-draft"
            value={p.body}
            aria-label="Markdown 正文"
            placeholder={
              '# 课堂笔记\n\n写下一个问题，或粘贴一张图片。\n用 [[笔记标题]] 串起相关知识。'
            }
            onChange={e => edit(e.target.value)}
            onSelect={e =>
              setSelection(
                e.currentTarget.value.slice(
                  e.currentTarget.selectionStart,
                  e.currentTarget.selectionEnd
                )
              )
            }
            onPaste={e => {
              const f = Array.from(e.clipboardData.files).find(f => f.type.startsWith('image/'))
              if (f) {
                e.preventDefault()
                void image(f)
              }
            }}
            onKeyDown={e => {
              if (e.nativeEvent.isComposing || (!e.ctrlKey && !e.metaKey)) return
              if (e.key === 'b' || e.key === 'i') {
                e.preventDefault()
                const wrap = e.key === 'b' ? '**' : '*'
                insert(wrap, '重点', wrap)
              }
              if (e.key === 's') {
                e.preventDefault()
                patch(snapshot(p))
                setPanel('versions')
              }
            }}
          />
        )}
        {(mode === '阅读' || mode === '双栏' || p.trash) && (
          <div
            ref={preview}
            onMouseUp={() => setSelection(window.getSelection()?.toString() || '')}
          >
            <Preview body={p.body} images={state.images} open={openLink} />
          </div>
        )}
        {mode === '富文本' && !p.trash && (
          <Rich body={p.body} change={edit} select={setSelection} exit={() => switchMode('源码')} />
        )}
      </div>
      <div className="sv-n-foot sv-muted">
        {p.body.length.toLocaleString()} 字{' '}
        {p.updated ? ' · 编辑于 ' + new Date(p.updated).toLocaleString('zh-CN') : ''}
        {selection && ' · 已选 ' + selection.length + ' 字'}
      </div>
      {!p.trash && (p.body.trim() || !!p.cards?.length) && (
        <div className="sv-row sv-n-recall">
          <Recall
            page={p}
            selection={selection}
            offset={() => text.current?.selectionStart}
            save={patch}
            locate={(a, b) => {
              switchMode('双栏')
              place(a, b)
            }}
          />
          {p.body.trim() && <Assistant task="notes" context={selection || p.body} />}
        </div>
      )}
    </section>
  )
}
