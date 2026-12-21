'use client'
import { useState } from 'react'
import { Assistant, convert, download, extract, word, useSection, useStudentTime } from './shared'
import { citation, tex } from './growth-data'
import { Gpa } from './Growth'
import StudyTemplates from './StudyTemplates'
type Card = { term: string; meaning: string; due: number; level: number }
const vocab = [
  'assess 评估',
  'reserve 预订，保留',
  'sustain 维持',
  'reliable 可靠的',
  'contrast 对比',
  'evidence 证据',
  'estimate 估算',
  'relevant 相关的',
].map(pair => {
  const [term, meaning] = pair.split(' ')
  return { term, meaning, due: 0, level: 0 }
})
function Words() {
  const [data, set] = useSection('tools', { cards: vocab })
  const [show, reveal] = useState(false),
    [msg, say] = useState('')
  const now = useStudentTime()
  const due = data.cards.filter(c => c.due <= now).sort((a, b) => a.due - b.due)
  const card = due[0]
  function grade(item: Card, good: boolean) {
    const level = good ? Math.min(5, item.level + 1) : 0
    const next = Date.now() + (good ? [0, 1, 3, 7, 14, 30][level] * 86400000 : 60000)
    set({ cards: data.cards.map(c => (c.term === item.term ? { ...item, level, due: next } : c)) })
    reveal(false)
    say(good ? '已加入间隔复习' : '一分钟后可再练')
  }
  return (
    <section className="sv-card">
      <h2>英语单词 · 待练 {due.length}</h2>
      {card ? (
        <>
          <div className="sv-row">
            <b className="text-xl">{card.term}</b>
            {show ? (
              <>
                <span>{card.meaning}</span>
                <button onClick={() => grade(card, false)}>忘记了</button>
                <button onClick={() => grade(card, true)}>记住了</button>
              </>
            ) : (
              <button onClick={() => reveal(true)}>显示释义</button>
            )}
          </div>
          <Assistant task="tools" context={card.term} />
        </>
      ) : (
        <p>本轮已完成，稍后回来复习。</p>
      )}
      <form
        className="sv-row"
        onSubmit={e => {
          e.preventDefault()
          const form = e.currentTarget,
            d = new FormData(form)
          const term = String(d.get('term')).trim(),
            meaning = String(d.get('meaning')).trim()
          if (
            !term ||
            !meaning ||
            data.cards.some(c => c.term.toLowerCase() === term.toLowerCase())
          )
            return say('请补全信息，重复单词无需添加')
          set({ cards: [{ term, meaning, due: 0, level: 0 }, ...data.cards] })
          reveal(false)
          form.reset()
          say('已加入单词本')
        }}
      >
        <input name="term" required placeholder="英文单词" maxLength={60} />
        <input name="meaning" required placeholder="中文释义" maxLength={120} />
        <button>加入单词本</button>
      </form>
      <p role="status">{msg}</p>
      <details>
        <summary>单词本 · {data.cards.length}</summary>
        {data.cards.map(c => (
          <div className="sv-item" key={c.term}>
            <b>{c.term}</b>
            {c.meaning} · {c.due ? new Date(c.due).toLocaleString() : '待练'}
            <button
              onClick={() => {
                set({ cards: data.cards.filter(v => v.term !== c.term) })
                reveal(false)
              }}
            >
              移除
            </button>
          </div>
        ))}
      </details>
    </section>
  )
}

export default function Tools() {
  const [text, edit] = useState(''),
    [ref, cite] = useState(''),
    [files, choose] = useState<File[]>([]),
    [ranges, range] = useState('')
  const [busy, wait] = useState(false),
    [msg, tell] = useState('')
  async function run(mode: string) {
    wait(true)
    tell('正在本机处理…')
    try {
      if (mode === 'pdf')
        download('整理后的资料.pdf', await (await convert('pdf', files, ranges)).blob())
      else if (mode === 'docx') await word('学习资料', text)
      else {
        const result = await extract(files[0])
        if (!result.trim()) throw Error('没有识别到文字')
        edit(result)
      }
      tell('处理完成')
    } catch (e) {
      tell(String(e))
    } finally {
      wait(false)
    }
  }
  return (
    <div className="sv-stack">
      <StudyTemplates />
      <section className="sv-card">
        <h2>文档工具</h2>
        <p className="sv-muted">
          每次最多 15 个文件，合计 16 MB。PDF
          按选择顺序合并，指定页码可拆分。文字提取读取首个文件，支持 PDF、UTF-8 文本及本机图片
          OCR。扫描页最多 4 页。
        </p>
        <div className="sv-row">
          <input
            aria-label="选择文档"
            type="file"
            multiple
            accept=".pdf,.md,.txt,.png,.jpeg,.jpg,.webp"
            onChange={e => choose(Array.from(e.target.files || []))}
          />
          <input
            aria-label="PDF 页码"
            placeholder="1-3,5（留空取全部）"
            value={ranges}
            onChange={e => range(e.target.value)}
          />
          <button disabled={!files.length || busy} onClick={() => run('pdf')}>
            合并或提取 PDF
          </button>
          <button disabled={!files.length || busy} onClick={() => run('text')}>
            提取文字 / OCR
          </button>
        </div>
        {files.map((x, i) => (
          <span key={i}>
            {i + 1}. {x.name}　
          </span>
        ))}
        <textarea
          rows={6}
          placeholder="粘贴 Markdown，或在这里校对识别结果"
          value={text}
          onChange={e => edit(e.target.value)}
        />
        <div className="sv-row">
          <button disabled={!text || busy} onClick={() => run('docx')}>
            转 Word
          </button>
          <button disabled={!text} onClick={() => download('学习资料.md', new Blob([text]))}>
            下载 Markdown
          </button>
          <button disabled={!text} onClick={() => edit(tex(text))}>
            转 LaTeX 符号
          </button>
        </div>
        <p className="sv-muted">本地仅转换常见运算符。分式、上下标和手写公式需要自行核对。</p>
        <p role="status">{msg}</p>
        <Assistant task="tools" context={text} />
      </section>
      <Gpa />
      <section className="sv-card">
        <h2>期刊文献引用</h2>
        <form
          className="sv-row"
          onSubmit={e => {
            e.preventDefault()
            const d = new FormData(e.currentTarget),
              v = (key: string) => String(d.get(key)).trim()
            cite(citation(v('style'), v('author'), v('title'), v('pub'), v('year'), v('link')))
          }}
        >
          <select name="style">
            <option>GB/T 7714 简式</option>
            <option>APA</option>
          </select>
          <input required placeholder="作者" name="author" />
          <input required placeholder="文献标题" name="title" />
          <input required placeholder="期刊、卷期及页码" name="pub" />
          <input required pattern="[0-9]{4}" placeholder="年份" name="year" />
          <input name="link" placeholder="DOI 或链接" />
          <button>生成引用</button>
        </form>
        {ref && (
          <p>
            {ref} <button onClick={() => download('引用.txt', new Blob([ref]))}>下载</button>
          </p>
        )}
      </section>
      <Words />
    </div>
  )
}
