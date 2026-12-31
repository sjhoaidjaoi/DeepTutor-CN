import type { ReactNode } from 'react'
import { BookOpen, Presentation } from 'lucide-react'
import type { Course } from '@/lib/course-library'
import { courseBooks } from '../practice/TextbookMenu'
import { referencePages } from './references'

export type Engine = 'ready' | 'offline' | 'practice'
type Source = { book: string; page: number; digest: string }
const empty = { book: '', page: 0, digest: '' }
export const initialDraft = { practice: false, topic: '', reference: empty, exercise: empty }
type Draft = typeof initialDraft

type Props = {
  course: Course
  draft: Draft
  change: (draft: Draft) => void
  engine?: Engine
  busy: boolean
  pending: boolean
  result?: ReactNode
  submit: (
    action: 'practice' | 'start',
    data: { book: string; page: number; topic?: string }
  ) => void
}

export default function Composer({
  course,
  draft,
  change,
  engine,
  busy,
  pending,
  result,
  submit,
}: Props) {
  const { practice, topic } = draft
  const { book, page, digest } = practice ? draft.exercise : draft.reference
  const books = courseBooks(course)
  const pages = referencePages(course, book).filter(link => link.digest === digest)
  const title = books.find(item => item.id === book)?.name
  const valid = !!title && pages.some(link => link.page === page)
  function select(value: Source) {
    change({ ...draft, [practice ? 'exercise' : 'reference']: value })
  }
  function choose(id: string) {
    const link = course.links.find(link => link.id === id && !link.unavailable)
    select(link ? { book: id, digest: link.digest, page: practice ? 0 : link.page } : empty)
  }
  function reason() {
    if (!engine) return '正在检查课堂服务…'
    if (engine === 'offline') return '课堂服务离线，请启动 OpenMAIC 后刷新记录。'
    if (!practice && engine === 'practice') return '本机模型未就绪，仍可使用教材随堂练习。'
    if (!practice && pending) return '当前课堂仍在生成，完成后可再创建。'
    if (book && !pages.length) return '原教材已变更，请重新选择教材。'
    if (practice && !book) return books.length ? '请选择教材和页码。' : '请先在课程资料中关联教材。'
    if (book && !valid) return '请选择有效的教材页。'
    if (!practice && !topic.trim()) return '请输入想学习的主题。'
    return ''
  }
  const hint = reason()
  const fields = (
    <div className="maic-fields">
      <label>
        教材
        <select
          aria-label="参考教材"
          value={pages.length ? book : ''}
          onChange={e => choose(e.target.value)}
        >
          <option value="">{practice ? '选择教材' : '仅使用主题'}</option>
          {books.map(item => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
      {book && !!pages.length && (
        <label>
          页码
          <select
            aria-label="参考页"
            value={valid ? page : ''}
            onChange={e => select({ book, digest, page: Number(e.target.value) })}
          >
            <option value="" disabled>
              选择页码
            </option>
            {Array.from(new Set(pages.map(link => link.page))).map(n => (
              <option key={n} value={n}>
                第 {n} 页
              </option>
            ))}
          </select>
        </label>
      )}
      {book && (
        <button type="button" onClick={() => select(empty)}>
          移除教材
        </button>
      )}
    </div>
  )
  return (
    <form
      aria-label="创建课堂"
      onSubmit={e => {
        e.preventDefault()
        if (busy || hint || result) return
        if (practice) submit('practice', { book, page })
        else submit('start', { topic: topic.trim(), book, page })
      }}
    >
      <div className="maic-modes" role="group" aria-label="课堂模式">
        <button
          type="button"
          aria-pressed={!practice}
          onClick={() => change({ ...draft, practice: false })}
        >
          <Presentation size={17} />
          按主题生成课堂
        </button>
        <button
          type="button"
          aria-pressed={practice}
          onClick={() => change({ ...draft, practice: true })}
        >
          <BookOpen size={17} />
          教材随堂练习
        </button>
      </div>
      {practice ? (
        <>
          <h2>想练习哪一页？</h2>
          <p>从教材原文提取知识点，生成单选题。无需本机模型。</p>
          {fields}
        </>
      ) : (
        <>
          <h2>今天想学什么？</h2>
          <textarea
            aria-label="课堂主题"
            value={topic}
            maxLength={180}
            required
            onChange={e => change({ ...draft, topic: e.target.value })}
            placeholder="例如：用生活中的例子讲解机会成本，最后出一道选择题。"
          />
          <details className="maic-reference">
            <summary>参考教材（可选）{valid && ' · ' + title + ' · 第 ' + page + ' 页'}</summary>
            {fields}
          </details>
        </>
      )}
      {result || (
        <div className="maic-footer">
          <div>
            {hint && <p id="maic-reason">{hint}</p>}
            {!practice && (
              <small>
                {engine === 'ready' && '本机 OpenMAIC · Qwen2.5 1.5B。'}
                {valid && '仅引用所选页前 3000 字。'}生成内容请与教材核对。
              </small>
            )}
          </div>
          <button
            className="maic-create"
            disabled={busy || !!hint}
            aria-describedby={hint ? 'maic-reason' : undefined}
          >
            {practice ? '生成随堂练习' : '生成课堂'}
          </button>
        </div>
      )}
    </form>
  )
}
