'use client'

import { useLayoutEffect, useRef, useState } from 'react'
import { BlockNoteViewRaw, useCreateBlockNote } from '@blocknote/react'
import { zh } from '@blocknote/core/locales'
import '@blocknote/core/style.css'

type Props = {
  body: string
  change: (text: string, first: boolean) => boolean
  select: (text: string) => void
  exit: () => void
}

// This is an opt-in conversion. Opening the editor alone never rewrites a document.
export default function Rich({ body, change, select, exit }: Props) {
  const editor = useCreateBlockNote({
    dictionary: zh,
    animations: false,
    tables: { headers: true },
    links: { onClick: () => {} },
  })
  const first = useRef(true)
  const before = useRef(body)
  const ready = useRef(false)
  const initialRendered = useRef('')
  const [error, setError] = useState(false)
  useLayoutEffect(() => {
    ready.current = false
    try {
      const blocks = editor.tryParseMarkdownToBlocks(before.current)
      if (blocks.length) editor.replaceBlocks(editor.document, blocks)
      initialRendered.current = editor.blocksToMarkdownLossy()
      ready.current = true
    } catch {
      queueMicrotask(() => setError(true))
    }
  }, [editor])
  if (error)
    return (
      <p role="alert">
        这篇文档无法无损编辑，请切换到源码或双栏模式。<button onClick={exit}>回到源码</button>
      </p>
    )
  return (
    <section
      className="sv-n-rich"
      onDropCapture={e => {
        e.preventDefault()
        e.stopPropagation()
      }}
      onPasteCapture={e => {
        e.stopPropagation()
        e.preventDefault()
        const text = e.clipboardData.getData('text/plain')
        if (text) editor.insertInlineContent(text)
      }}
    >
      <details>
        <summary>格式</summary>
        <div className="sv-row" onMouseDown={e => e.preventDefault()}>
          <button
            onClick={() =>
              editor.updateBlock(editor.getTextCursorPosition().block, { type: 'paragraph' })
            }
          >
            正文
          </button>
          {([1, 2, 3] as const).map(level => (
            <button
              key={level}
              onClick={() =>
                editor.updateBlock(editor.getTextCursorPosition().block, {
                  type: 'heading',
                  props: { level },
                })
              }
            >
              H{level}
            </button>
          ))}
          <button onClick={() => editor.toggleStyles({ bold: true })}>
            <b>加粗</b>
          </button>
          <button onClick={() => editor.toggleStyles({ italic: true })}>
            <i>斜体</i>
          </button>
          <button
            onClick={() =>
              editor.updateBlock(editor.getTextCursorPosition().block, { type: 'bulletListItem' })
            }
          >
            列表
          </button>
          <button
            onClick={() =>
              editor.insertBlocks(
                [
                  {
                    type: 'table',
                    content: {
                      type: 'tableContent',
                      headerRows: 1,
                      rows: [{ cells: ['概念', '说明'] }, { cells: ['', ''] }, { cells: ['', ''] }],
                    },
                  },
                ],
                editor.getTextCursorPosition().block,
                'after'
              )
            }
          >
            表格
          </button>
        </div>
        <p className="sv-muted">
          富文本会规范化 Markdown 格式，首次修改前自动留存原稿。粘贴仅保留文字。
        </p>
      </details>
      <BlockNoteViewRaw
        editor={editor}
        formattingToolbar={false}
        linkToolbar={false}
        slashMenu={false}
        sideMenu={false}
        filePanel={false}
        tableHandles={false}
        emojiPicker={false}
        comments={false}
        onSelectionChange={() => select(editor.getSelectedText())}
        onChange={() => {
          if (!ready.current) return
          const text = editor.blocksToMarkdownLossy()
          if (first.current && text === initialRendered.current) return
          if (change(text, first.current)) first.current = false
          else setError(true)
        }}
      />
    </section>
  )
}
