'use client'
import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft,
  Bookmark,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileUp,
  Headphones,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import {
  loadPdfjs,
  outputScale,
  pdfjsCMapUrl,
  pdfjsWasmUrl,
  type PdfDocument,
} from '@/lib/pdfjs-loader'
import { type PublicPaper, useSection } from '../shared'
import { sheetKey } from './catalog'
import './public-sheet.css'

const fileBase = 'https://raw.githubusercontent.com/0609x/CET46-Resources/main/'
const webBase = 'https://github.com/0609x/CET46-Resources/'
function Reader({ paper }: { paper: PublicPaper }) {
  const [file, select] = useState<File>()
  const [reload, retry] = useState(0)
  const [error, fail] = useState('')
  const [doc, show] = useState<PdfDocument>()
  const [page, goto] = useState(1)
  const [zoom, resize] = useState(100)
  const canvas = useRef<HTMLCanvasElement>(null)
  const viewportRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let disposed = false
    const abort = new AbortController()
    let dispose: (() => void) | undefined
    const timer = setTimeout(() => abort.abort(), 20000)
    async function read() {
      show(undefined)
      fail('')
      goto(1)
      const limit = 48 * 1024 * 1024
      let blob: Blob
      if (file) blob = file
      else {
        if (!paper.url.startsWith(webBase + 'blob/main/')) throw Error()
        const res = await fetch(fileBase + paper.url.slice((webBase + 'blob/main/').length), {
          signal: abort.signal,
          credentials: 'omit',
          referrerPolicy: 'no-referrer',
          redirect: 'error',
        })
        if (!res.ok || Number(res.headers.get('content-length')) > limit) throw Error()
        blob = await res.blob()
      }
      if (blob.size > limit || !(await blob.slice(0, 1024).text()).includes('%PDF-')) throw Error()
      const engine = await loadPdfjs()
      const data = await blob.arrayBuffer()
      if (disposed) return
      const task = engine.getDocument({
        data,
        wasmUrl: pdfjsWasmUrl(),
        cMapUrl: pdfjsCMapUrl(),
        cMapPacked: true,
      })
      dispose = () => {
        void task.destroy().catch(() => {})
      }
      const pdf = await task.promise
      if (!disposed) show(pdf)
    }
    void read()
      .catch(() => {
        if (!disposed)
          fail(
            file
              ? '请换用无密码、48 MB 以内的 PDF。'
              : '暂时打不开来源站。可重试、查看来源或用本机 PDF 对照作答。'
          )
      })
      .finally(() => clearTimeout(timer))
    return () => {
      disposed = true
      clearTimeout(timer)
      abort.abort()
      dispose?.()
    }
  }, [file, paper.url, reload])
  useEffect(() => {
    const node = canvas.current
    if (!doc || !node) return
    let stopped = false
    let cancel: (() => void) | undefined
    viewportRef.current?.scrollTo(0, 0)
    async function render() {
      const p = await doc!.getPage(page)
      if (stopped) return
      const base = p.getViewport({ scale: 1 })
      const scale = Math.min(
        (980 * outputScale()) / base.width,
        3500 / Math.max(base.height, base.width)
      )
      const viewport = p.getViewport({ scale })
      node!.width = Math.floor(viewport.width)
      node!.height = Math.floor(viewport.height)
      const task = p.render({ canvas: node!, viewport })
      cancel = () => task.cancel()
      await task.promise
    }
    void render().catch(() => {
      if (!stopped) fail('本页渲染失败，请打开原卷查看。')
    })
    return () => {
      stopped = true
      cancel?.()
    }
  }, [doc, page])
  return (
    <div>
      <div className="sv-row pub-toolbar">
        <button aria-label="上一页" disabled={!doc || page === 1} onClick={() => goto(page - 1)}>
          <ChevronLeft size={16} />
        </button>
        <span>{doc ? page + ' / ' + doc.numPages : '—'}</span>
        <button
          aria-label="下一页"
          disabled={!doc || page >= doc.numPages}
          onClick={() => goto(page + 1)}
        >
          <ChevronRight size={16} />
        </button>
        <button aria-label="放大" disabled={zoom >= 240} onClick={() => resize(zoom + 20)}>
          <ZoomIn size={16} />
        </button>
        <button aria-label="缩小" disabled={zoom <= 100} onClick={() => resize(zoom - 20)}>
          <ZoomOut size={16} />
        </button>
        <label className="sv-btn">
          <FileUp size={16} />
          本机 PDF
          <input
            aria-label="本机 PDF"
            type="file"
            className="sr-only"
            accept=".pdf"
            onChange={e => {
              select(e.target.files?.[0])
              e.target.value = ''
            }}
          />
        </label>
        <a href={paper.url} target="_blank" rel="noreferrer">
          查看来源 <ExternalLink size={13} />
        </a>
      </div>
      {file && (
        <p className="sv-muted">
          本机对照 · {file.name} <button onClick={() => select(undefined)}>切回原卷</button>
        </p>
      )}
      <div className="pub-viewport" ref={viewportRef}>
        {error ? (
          <div role="alert">
            {error} <button onClick={() => retry(reload + 1)}>重新加载</button>
          </div>
        ) : doc ? (
          <canvas
            aria-label={'原卷第 ' + page + ' 页'}
            ref={canvas}
            style={{ width: zoom + '%', maxWidth: 'none' }}
          />
        ) : (
          <p role="status">正在加载原卷…</p>
        )}
      </div>
    </div>
  )
}

function Listening({ paper }: { paper: PublicPaper }) {
  const [url, setUrl] = useState('')
  const [speed, change] = useState(1)
  const [failed, fail] = useState(false)
  const player = useRef<HTMLAudioElement>(null)
  useEffect(
    () => () => {
      if (url.startsWith('blob:')) URL.revokeObjectURL(url)
    },
    [url]
  )
  return (
    <div className="sv-row pub-listen">
      <Headphones size={17} />
      {paper.tracks?.length ? (
        <select
          aria-label="选择听力"
          value={url.startsWith(fileBase) ? url : ''}
          onChange={e => {
            setUrl(e.target.value)
            fail(false)
          }}
        >
          <option value="">选择对应听力</option>
          {paper.tracks
            .filter(t => t.url.startsWith(fileBase))
            .map(t => (
              <option key={t.url} value={t.url}>
                {t.name}
              </option>
            ))}
        </select>
      ) : (
        <span className="sv-muted">来源未附听力</span>
      )}
      <label className="sv-btn">
        本机音频
        <input
          aria-label="本机音频"
          className="sr-only"
          type="file"
          accept="audio/*"
          onChange={e => {
            const f = e.target.files?.[0]
            if (f) {
              setUrl(URL.createObjectURL(f))
              fail(false)
            }
            e.target.value = ''
          }}
        />
      </label>
      {url && (
        <>
          <audio
            aria-label="听力播放"
            ref={player}
            key={url}
            controls
            preload="none"
            src={url}
            onError={() => fail(true)}
            onLoadedMetadata={e => {
              e.currentTarget.playbackRate = speed
            }}
          />
          <select
            aria-label="听力倍速"
            value={speed}
            onChange={e => {
              change(+e.target.value)
              if (player.current) player.current.playbackRate = +e.target.value
            }}
          >
            {[0.75, 1, 1.25, 1.5, 2].map(v => (
              <option key={v} value={v}>
                {v}×
              </option>
            ))}
          </select>
        </>
      )}
      {failed && <span role="alert">音频暂不可用，可改用本机文件</span>}
    </div>
  )
}

export type Draft = {
  modified?: number
  answers: Record<number, string>
  flags: number[]
  writing: string
  translation: string
  memo: string
  checked: boolean
}
const blank: Draft = {
  answers: {},
  flags: [],
  writing: '',
  translation: '',
  memo: '',
  checked: false,
}
const parts = ['听力', '阅读', '写作', '翻译', '草稿']
export default function PublicSheet({ paper, back }: { paper: PublicPaper; back: () => void }) {
  const [sheets, set] = useSection<Record<string, Draft>>('sheets', {})
  const [part, choose] = useState(0)
  const id = sheetKey(paper)
  const d = sheets[id] || blank
  const patch = (data: Partial<Draft>) =>
    set(all => ({ ...all, [id]: { ...(all[id] || blank), ...data, modified: Date.now() } }))
  const field = part === 2 ? 'writing' : part === 3 ? 'translation' : 'memo'
  return (
    <section className="pub" aria-label="真题对照作答">
      <div className="sv-row">
        <button onClick={back}>
          <ArrowLeft size={16} />
          返回试卷
        </button>
        <h2>
          {paper.year} 年 {paper.month} 月大学{paper.subject}真题（第 {paper.paper} 套）
        </h2>
        {paper.combined && <span>合卷 · 第 {paper.combined} 套，请翻至对应部分</span>}
      </div>
      <p className="sv-muted">
        公开资料由 {paper.source}{' '}
        民间整理。原卷从来源站读取，作答自动暂存在本机。答题卡按现行题型排列，旧版题号请以原卷为准。
      </p>
      <Listening paper={paper} />
      <div className="pub-columns">
        <Reader paper={paper} />
        <div className="pub-sheet">
          <div className="sv-row">
            <b>答题卡</b>
            <span>{Object.values(d.answers).filter(Boolean).length} / 55 道选择题</span>
            <button onClick={() => patch({ checked: !d.checked })} className="sv-primary">
              {d.checked ? '继续修改' : '完成并核对'}
            </button>
          </div>
          {d.checked && (
            <p className="pub-review">
              请对照参考答案自行核对，本卷不自动计分。
              {paper.answers && (
                <a href={paper.answers} target="_blank" rel="noreferrer">
                  查看本期答案 ↗
                </a>
              )}
            </p>
          )}
          <div className="sv-row pub-tabs">
            {parts.map((p, i) => (
              <button key={p} aria-pressed={part === i} onClick={() => choose(i)}>
                {p}
              </button>
            ))}
          </div>
          {part < 2 ? (
            <div className="pub-options" key={part}>
              {Array.from({ length: part ? 30 : 25 }, (_, i) => i + (part ? 26 : 1)).map(n => (
                <div className="sv-row" key={n}>
                  <strong>{n}</strong>
                  {n >= 26 && n <= 45 ? (
                    <select
                      aria-label={'第 ' + n + ' 题'}
                      value={d.answers[n] || ''}
                      disabled={d.checked}
                      onChange={e => patch({ answers: { ...d.answers, [n]: e.target.value } })}
                    >
                      <option value="">选择答案</option>
                      {Array.from('ABCDEFGHIJKLMNO', s => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  ) : (
                    Array.from('ABCD', s => (
                      <button
                        key={s}
                        disabled={d.checked}
                        aria-label={'第 ' + n + ' 题 ' + s}
                        aria-pressed={d.answers[n] === s}
                        onClick={() =>
                          patch({ answers: { ...d.answers, [n]: d.answers[n] === s ? '' : s } })
                        }
                      >
                        {s}
                      </button>
                    ))
                  )}
                  <button
                    aria-label={'标记第 ' + n + ' 题'}
                    aria-pressed={d.flags.includes(n)}
                    onClick={() =>
                      patch({
                        flags: d.flags.includes(n)
                          ? d.flags.filter(x => x !== n)
                          : d.flags.concat(n),
                      })
                    }
                  >
                    <Bookmark size={15} />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <textarea
              aria-label={parts[part]}
              value={d[field]}
              maxLength={12000}
              rows={14}
              readOnly={part !== 4 && d.checked}
              placeholder={'在此输入' + parts[part] + '…'}
              onChange={e => patch({ [field]: e.target.value })}
            />
          )}
        </div>
      </div>
    </section>
  )
}
