import type { Draft } from '../notes/model'

export const types = { question: '提问', note: '笔记', experience: '心得' } as const
export type Kind = keyof typeof types
export type Member = {
  id: string
  nickname: string
  bio: string
  major: string
  interests: string
  revision: number
  following: boolean
}
export type Entry = {
  id: string
  kind: Kind | 'answer' | 'comment'
  title: string
  body: string
  course: string
  tags: string
  author: Member
  created: number
  helpful: boolean
  saved: boolean
  votes: number
  revision: number
  accepted?: string
  replies?: number
  parent?: string
  reply_to?: string
}
export const events = {
  helpful: '认为这条内容有帮助',
  reply: '回复了你',
  follow: '关注了你',
  accept: '采纳了你的回答',
}
export type Feed = {
  me: Member
  admin: boolean
  page: number
  more: boolean
  unread: number
  posts: Entry[]
  post?: Entry
  profile?: Member
  stats?: { posts: number; answers: number; followers: number }
  events?: {
    id: number
    event: keyof typeof events
    author: Member
    thread: string
    title: string
    created: number
    seen: boolean
  }[]
  blocks?: Pick<Member, 'id' | 'nickname'>[]
  flags?: { id: string; target: string; reason: string; title: string; body: string }[]
}
export type Submit = (
  action: Record<string, unknown>,
  success?: (id: string) => void
) => Promise<void>
export function isKind(s: string): s is Kind {
  return Object.hasOwn(types, s)
}
export function noteText(note?: Draft) {
  const clean = (s: string) =>
    s
      .replace(/!\[[^\]\n]*\]\([^\n)]*\)/g, '')
      .replace(/\[\[[^\n]*?\]\]/g, '')
      .replace(/\[([^\]\n]+)\]\([^\n)]*\)/g, '$1')
      .replace(/(?:data:[^\s]+|(?:file|asset):\/\/\S+|asset\/[a-z0-9-]+)/gi, '')
      .trim()
  return { title: clean(note?.title ?? ''), body: clean(note?.body ?? '') }
}
export function link(view = 'all', target = '', kind = '', q = '', page = 0) {
  const params = new URLSearchParams()
  if (view !== 'all') params.set('view', view)
  if (target) params.set('target', target)
  if (kind) params.set('kind', kind)
  if (q) params.set('q', q)
  if (page) params.set('page', String(page))
  return '#community' + (params.size ? '?' + params.toString() : '')
}
export function route(hash: string) {
  const params = new URLSearchParams(hash.split('?')[1] ?? '')
  const view = params.get('view') || 'all',
    target = params.get('target') || '',
    kind = params.get('kind') || '',
    q = params.get('q') || ''
  const page = Number(params.get('page')) || 0
  const endpoint = ['compose', 'settings'].includes(view)
    ? 'profile'
    : view === 'edit'
      ? 'thread'
      : view
  const query = new URLSearchParams({
    view: endpoint,
    target,
    kind: endpoint === view ? kind : '',
    page: String(page),
    q,
  })
  return { view, target, kind, q, page, query: query.toString() }
}
export const when = (time: number) =>
  new Date(time).toLocaleString('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
export function feedback(e: unknown) {
  const code = e instanceof Error ? e.message : ''
  return (
    (
      {
        '401': '登录已失效，请重新登录。',
        '403': '当前账号无权执行这项操作。',
        '404': '内容已撤回或不可见。',
        '409': '昵称已被使用或内容有更新，请检查后刷新。',
        '412': '登录身份已变化，请刷新页面。',
        '422': '请检查文字长度和必填项，正文仅支持文字，不支持附件。',
        '429': '操作太频繁，请稍后重试。',
      } as Record<string, string>
    )[code] ?? '暂时无法连接社区，请稍后重试。'
  )
}
