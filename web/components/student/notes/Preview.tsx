'use client'
import dynamic from 'next/dynamic'
import { isValidElement, useDeferredValue } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import type { Root, PhrasingContent } from 'mdast'
import { safeImage } from './model'

const Code = dynamic(() => import('@/components/common/RichCodeBlock'), { ssr: false })
const Diagram = dynamic(() => import('@/components/Mermaid'), { ssr: false })

// Transform literal text only. In particular, examples inside code fences stay exact.
function wiki() {
  return (tree: Root) => {
    function visit(node: Root | Root['children'][number] | PhrasingContent) {
      if (!('children' in node) || node.type === 'link' || node.type === 'linkReference') return
      const out: PhrasingContent[] = []
      for (const item of node.children) {
        if (item.type !== 'text') {
          visit(item)
          out.push(item as PhrasingContent)
          continue
        }
        let at = 0
        for (const m of item.value.matchAll(/\[\[([^\]\n]{1,120})\]\]/g)) {
          out.push({ type: 'text', value: item.value.slice(at, m.index!) })
          out.push({
            type: 'link',
            url: '#sv-note',
            children: [{ type: 'text', value: m[1].trim() }],
          })
          at = m.index! + m[0].length
        }
        out.push({ type: 'text', value: item.value.slice(at) })
      }
      node.children = out
    }
    visit(tree)
  }
}

type Props = { body: string; images: Record<string, string>; open: (name: string) => void }
export default function Preview({ body, images, open }: Props) {
  const deferred = useDeferredValue(body)
  return (
    <div className="sv-n-render" aria-label="笔记预览">
      <ReactMarkdown
        skipHtml
        remarkPlugins={[remarkMath, remarkGfm, wiki]}
        rehypePlugins={[[rehypeKatex, { trust: false, maxSize: 20, maxExpand: 300 }]]}
        components={{
          a: ({ href, children }) =>
            href === '#sv-note' ? (
              <button className="sv-n-wiki" onClick={() => open(String(children))}>
                {children}
              </button>
            ) : href && /^https?:\/\//i.test(href) ? (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            ) : (
              <span>{children}</span>
            ),
          img: ({ src, alt }) => {
            const key = typeof src === 'string' && /^asset\/[\w-]+$/.test(src) ? src.slice(6) : ''
            const data = images[key]
            // Never pull remote images or load arbitrary local files from an imported document.
            return key && data && safeImage(data) ? (
              <img src={data} alt={alt || '笔记图片'} />
            ) : (
              <span className="sv-muted">〔{alt || '图片'} · 未载入外部资源〕</span>
            )
          },
          pre: ({ children }) => {
            if (!isValidElement<{ className?: string; children?: string }>(children))
              return <pre>{children}</pre>
            const lang = children.props.className?.match(/language-([\w-]+)/)?.[1] || ''
            const raw = String(children.props.children || '').replace(/\n$/, '')
            if (
              lang === 'mermaid' &&
              raw.length < 16000 &&
              !/%%\{|---|(?:https?|data)\s*:|@\{|url\s*\(|<|\b(?:click|image|href|style|classDef|linkStyle)\b/i.test(
                raw
              )
            )
              return <Diagram chart={raw} />
            return <Code raw={raw} lang={lang} />
          },
        }}
      >
        {deferred}
      </ReactMarkdown>
      {!deferred && <p className="sv-muted">写下内容后，这里会显示排版效果。</p>}
    </div>
  )
}
