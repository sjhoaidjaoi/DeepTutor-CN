import { fromMarkdown } from 'mdast-util-from-markdown'

export type Book = { id: string; title: string; parent: string }
export type Draft = { title: string; body: string; tags: string }
export type Version = Draft & { at: number }
export type Card = {
  id: string
  answer: string
  prefix: string
  suffix: string
  attempts: number
  mistakes: number
  last?: 'ok' | 'miss'
}
export type Page = Draft & {
  cards?: Card[]
  id: string
  book: string
  updated: number
  trash: boolean
  pinned: boolean
  star: boolean
  versions: Version[]
}
export type Library = {
  pages: Page[]
  books: Book[]
  images: Record<string, string>
  current: string
}

export function blank(id: string, book: string): Page {
  return {
    id,
    book,
    title: '',
    body: '',
    tags: '',
    updated: 0,
    trash: false,
    star: false,
    pinned: false,
    versions: [],
  }
}
export const INITIAL: Library = {
  books: [{ id: 'home', parent: '', title: '我的笔记' }],
  pages: [blank('first', 'home')],
  current: 'first',
  images: {},
}

export const nameOf = (p: Draft) => p.title.trim() || '未命名笔记'
export const tagsOf = (p: Draft) => p.tags.split(/[,，、\s#]+/).filter(Boolean)
export const wikiLinks = (body: string) =>
  Array.from(body.matchAll(/\[\[([^\]\n]{1,120})\]\]/g), m => m[1].trim())

export function outline(body: string) {
  return fromMarkdown(body).children.flatMap(node => {
    if (node.type !== 'heading' || !node.position) return []
    const start = node.position.start.offset!,
      end = node.position.end.offset!
    return [
      {
        start,
        depth: node.depth,
        text: body
          .slice(start, end)
          .split('\n')[0]
          .replace(/^#{1,6}\s+|#+$/g, '')
          .trim(),
      },
    ]
  })
}

// Iterating ancestry makes drag and drop safe even if the stored tree contains a cycle.
export function path(books: Book[], id: string) {
  const seen = new Set<string>(),
    result: Book[] = []
  let next = books.find(b => b.id === id)
  while (next && !seen.has(next.id)) {
    result.unshift(next)
    seen.add(next.id)
    const parent: string = next.parent
    next = books.find(b => b.id === parent)
  }
  return result
}
export function flatten(books: Book[]) {
  const result: Book[] = [],
    seen = new Set<string>()
  function visit(parent: string) {
    for (const child of books) {
      if (child.parent !== parent || seen.has(child.id)) continue
      seen.add(child.id)
      result.push(child)
      visit(child.id)
    }
  }
  visit('')
  return result
}
export function moveBook(books: Book[], id: string, parent: string) {
  if (
    !books.some(b => b.id === id) ||
    (parent && (!books.some(b => b.id === parent) || path(books, parent).some(b => b.id === id)))
  )
    return books
  return books.map(b => (b.id === id ? { ...b, parent } : b))
}

export function reorder<T extends { id: string }>(items: T[], id: string, target: string) {
  const a = items.findIndex(i => i.id === id),
    b = items.findIndex(i => i.id === target)
  if (a < 0 || b < 0 || a === b) return items
  const copy = [...items]
  copy.splice(b, 0, ...copy.splice(a, 1))
  return copy
}

export function findPages(
  state: Library,
  book: string,
  query: string,
  filter: 'all' | 'star' | 'trash'
) {
  const q = query.trim().toLowerCase()
  return state.pages
    .filter(p => {
      if (p.trash !== (filter === 'trash') || (filter === 'star' && !p.star)) return false
      if (book && !path(state.books, p.book).some(b => b.id === book)) return false
      if (q.startsWith('#')) return tagsOf(p).some(t => t.toLowerCase() === q.slice(1))
      return !q || [nameOf(p), p.tags, p.body].some(s => s.toLowerCase().includes(q))
    })
    .sort((a, b) => Number(b.pinned) - Number(a.pinned))
}

export function snapshot(p: Page, now = Date.now()): Page {
  const { title, body, tags, versions } = p
  const latest = versions[0]
  if (latest && latest.title === title && latest.body === body && latest.tags === tags) return p
  const history = [{ title, body, tags, at: now }, ...versions]
  let used = 0
  return {
    ...p,
    versions: history.slice(0, 20).filter(v => {
      used += v.body.length
      return used <= 480000
    }),
  }
}

// Save the pre-edit state on the first change in a session and at most once per minute.
export function change(p: Page, patch: Partial<Draft>, now = Date.now(), force = false): Page {
  const keep = force || ((p.title || p.body || p.tags) && now - (p.versions[0]?.at ?? 0) >= 60000)
  return { ...(keep ? snapshot(p, now) : p), ...patch, updated: now }
}

export const MAX_CHARS = 120000
export const MAX_TOTAL = 10 * 1024 * 1024
export const imageRef = /!\[([^\]\n]*)\]\(asset\/([a-zA-Z0-9-]+)\)/g
export const safeImage = (s: string) =>
  /^data:image\/(?:png|webp|jpeg|gif);base64,[a-z0-9+/]+=*$/i.test(s)
export function compact(state: Library) {
  const used = new Set<string>()
  for (const page of state.pages)
    for (const v of [page, ...page.versions]) {
      for (const match of v.body.matchAll(imageRef)) used.add(match[2])
    }
  return {
    ...state,
    images: Object.fromEntries(Object.entries(state.images).filter(([key]) => used.has(key))),
  }
}
export function exportMarkdown(body: string, images: Library['images']) {
  let size = new Blob([body]).size
  return body.replace(imageRef, (raw, alt, id) => {
    const data = images[id] || ''
    size += data.length
    if (size > MAX_TOTAL) throw Error('文档内嵌图片超过 10 MB，请减少图片或拆分导出。')
    return safeImage(data) ? '![' + alt + '](' + data + ')' : raw
  })
}
export function importMarkdown(text: string) {
  const images: Library['images'] = {}
  const body = text.replace(
    /!\[([^\]\n]*)\]\((data:image\/[a-z]+;base64,[a-zA-Z0-9+/]+=*)\)/g,
    (raw, alt, data) => {
      if (!safeImage(data)) return raw
      const id = crypto.randomUUID()
      images[id] = data
      return '![' + alt + '](asset/' + id + ')'
    }
  )
  if (body.length > MAX_CHARS) throw Error('正文过长，请拆分为 12 万字以内的笔记。')
  return { body, images }
}

export async function readImage(file: File): Promise<string> {
  if (!/^image\/(jpeg|webp|png)$/i.test(file.type) || file.size > 8 * 1024 * 1024)
    throw Error('请选择 8 MB 以内的 PNG、JPEG 或 WebP 图片。')
  const bitmap = await createImageBitmap(file)
  try {
    const canvas = document.createElement('canvas')
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height))
    canvas.width = Math.max(1, Math.round(bitmap.width * scale))
    canvas.height = Math.max(1, Math.round(bitmap.height * scale))
    const ctx = canvas.getContext('2d')
    if (!ctx) throw Error('浏览器无法读取图片。')
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    const data = canvas.toDataURL('image/jpeg', 0.86)
    if (data.length > 1024 * 1024 || !safeImage(data)) throw Error('图片过大，请先裁剪或压缩。')
    return data
  } finally {
    bitmap.close()
  }
}
