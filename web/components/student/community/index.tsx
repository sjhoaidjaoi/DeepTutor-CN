'use client'

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  ArrowLeft,
  ArrowRight,
  Bell,
  Bookmark,
  CheckCheck,
  CircleHelp,
  Flag,
  LogOut,
  MessagesSquare,
  NotebookPen,
  PenLine,
  RefreshCw,
  Search,
  ShieldBan,
  Users,
} from 'lucide-react'
import { logout } from '@/lib/auth'
import { useStudentRequest } from '../shared'
import { Author, Profile, Post, Thread, type Actions } from './Posts'
import { Editor, Settings } from './Editor'
import { route, link, events, when, feedback, type Submit, type Feed } from './model'
import './community.css'
const sections: Record<string, string> = {
  following: '关注动态',
  saved: '我的收藏',
  blocks: '屏蔽名单',
  notifications: '互动消息',
  moderation: '举报处理',
  answers: '回答过的问题',
  profile: '个人主页',
  waiting: '待回答',
}
function observe(change: () => void) {
  window.addEventListener('hashchange', change)
  return () => window.removeEventListener('hashchange', change)
}
const current = () => location.hash
const defaults = () => '#community'

function Sidebar({ data, view, exit }: { data: Feed; view: string; exit: () => void }) {
  const links = [
    ['following', Users],
    ['saved', Bookmark],
    ['notifications', Bell],
    ['blocks', ShieldBan],
    ...(data.admin ? [['moderation', Flag] as const] : []),
  ] as const
  return (
    <aside className="co-aside">
      <div className="co-me">
        <Author user={data.me} />
        <a href={link('profile')}>
          我的主页 <ArrowRight />
        </a>
        <button className="co-exit" onClick={exit} aria-label="退出登录">
          <LogOut />
        </button>
      </div>
      <nav aria-label="我的社区">
        {links.map(([key, Icon]) => (
          <a key={key} aria-current={view === key ? 'page' : undefined} href={link(key)}>
            <Icon />
            {sections[key]}
            {key === 'notifications' && data.unread > 0 && <b>{data.unread}</b>}
          </a>
        ))}
        <button onClick={exit}>
          <LogOut />
          退出登录
        </button>
      </nav>
    </aside>
  )
}
function Inbox({ data, busy, submit }: Actions) {
  if (data.events)
    return (
      <>
        {data.unread > 0 && (
          <button disabled={busy} onClick={() => submit({ op: 'seen' })}>
            <CheckCheck />
            全部标为已读
          </button>
        )}
        {data.events.map(event => (
          <div className="co-notice" key={event.id}>
            <div className="co-meta">
              {!event.seen && <i aria-label="未读" />}
              <Author user={event.author} />
              {events[event.event]}
              <time>{when(event.created)}</time>
            </div>
            {event.thread && <a href={link('thread', event.thread)}>{event.title}</a>}
          </div>
        ))}
        {!data.events.length && (
          <p className="co-empty">收到回答、关注、采纳或认可后，会在这里通知你。</p>
        )}
      </>
    )
  if (data.blocks)
    return (
      <>
        {data.blocks.map(user => (
          <div className="co-line co-notice" key={user.id}>
            {user.nickname}
            <button
              disabled={busy}
              onClick={() => submit({ op: 'block', target: user.id, enabled: false })}
            >
              解除屏蔽
            </button>
          </div>
        ))}
        {!data.blocks.length && <p className="co-empty">还没有屏蔽任何成员</p>}
      </>
    )
  if (data.flags)
    return (
      <>
        {data.flags.map(flag => (
          <section key={flag.id} className="co-notice">
            <h3>{flag.title || '被举报的回复'}</h3>
            <div className="co-text">{flag.body}</div>
            <p>举报原因 · {flag.reason}</p>
            <div className="co-actions">
              <button
                disabled={busy}
                onClick={() => submit({ op: 'moderate', target: flag.id, enabled: false })}
              >
                保留内容
              </button>
              <button
                disabled={busy}
                onClick={() => {
                  if (confirm('确认移除这条内容？主帖下的讨论也会移除。'))
                    void submit({ op: 'moderate', target: flag.id, enabled: true })
                }}
              >
                移除内容
              </button>
            </div>
          </section>
        ))}
        {!data.flags.length && <p className="co-empty">暂无待处理举报</p>}
      </>
    )
  return null
}
function Toolbar({ kind, q, view }: ReturnType<typeof route>) {
  return (
    <>
      <div className="co-line co-top">
        <form
          key={q}
          className="co-search"
          role="search"
          onSubmit={e => {
            e.preventDefault()
            const term = String(new FormData(e.currentTarget).get('term') ?? '').trim()
            location.hash = link(view, '', kind, term)
          }}
        >
          <Search />
          <input
            type="search"
            name="term"
            aria-label="搜索社区"
            maxLength={80}
            defaultValue={q}
            placeholder="搜索问题、笔记或课程"
          />
          <button>搜索</button>
        </form>
        <div className="co-actions">
          <a className="co-soft" href={link('compose', '', 'question')}>
            <CircleHelp />
            提问
          </a>
          <a className="co-primary" href={link('compose', '', 'experience')}>
            <PenLine />
            写分享
          </a>
        </div>
      </div>
      <nav className="co-tabs" aria-label="社区内容">
        {[
          ['', '最新'],
          ['question', '问答'],
          ['note', '笔记'],
          ['experience', '心得'],
          ['waiting', '待回答'],
        ].map(([key, title]) => (
          <a
            key={key}
            aria-current={
              (view === 'waiting' ? key === 'waiting' : key === kind) ? 'page' : undefined
            }
            href={key === 'waiting' ? link('waiting', '', '', q) : link('all', '', key, q)}
          >
            {title}
          </a>
        ))}
      </nav>
      {q && (
        <a className="co-clear" href={link(view, '', kind)}>
          清除搜索 · {q} ×
        </a>
      )}
    </>
  )
}
function Content({ where, ...actions }: Actions & { where: ReturnType<typeof route> }) {
  const { view, kind, q } = where
  const { data, busy, submit } = actions
  if (view === 'edit' && data.post?.author.id !== data.me.id)
    return <p role="alert">只能编辑自己发布的内容。</p>
  if (view === 'compose' || view === 'edit')
    return <Editor initial={kind} entry={data.post} submit={submit} busy={busy} />
  if (view === 'settings') return <Settings me={data.me} submit={submit} busy={busy} />
  if (data.events || data.flags || data.blocks) return <Inbox {...actions} />
  if (data.post) return <Thread {...actions} />
  const home = view === 'all' || view === 'waiting'
  return (
    <>
      {home && <Toolbar {...where} />}
      {data.profile && <Profile {...actions} />}
      {data.posts.map(item => (
        <Post key={item.id} item={item} {...actions} />
      ))}
      {!data.posts.length && (
        <div className="co-empty">
          <MessagesSquare />
          <h3>
            {q
              ? '没有找到相关内容'
              : view === 'waiting'
                ? '暂时没有待回答的问题'
                : view === 'following'
                  ? '还没有关注动态'
                  : view === 'saved'
                    ? '还没有收藏'
                    : home
                      ? '从一段学习经历开始'
                      : '还没有公开内容'}
          </h3>
          <p>
            {q
              ? '换一个关键词，或清除搜索试试。'
              : view === 'following'
                ? '点开同学的昵称，关注后可在这里阅读新内容。'
                : view === 'saved'
                  ? '收藏的问题和分享仅自己可见。'
                  : home && view !== 'waiting'
                    ? '分享解题方法、整理好的笔记，或把卡住的地方问清楚。'
                    : ''}
          </p>
          {home && !q && view !== 'waiting' && (
            <a className="co-soft" href={link('compose', '', 'note')}>
              <NotebookPen />
              分享一篇笔记
            </a>
          )}
        </div>
      )}
    </>
  )
}
export default function Community() {
  const hash = useSyncExternalStore(observe, current, defaults)
  return <CommunityView key={hash} hash={hash} />
}
function CommunityView({ hash }: { hash: string }) {
  const where = route(hash)
  const { query, view, target, kind, q, page } = where
  const request = useStudentRequest()
  const [data, setData] = useState<Feed>()
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [message, tell] = useState('')
  const seq = useRef(0)
  const top = useRef<HTMLDivElement>(null)
  const load = useCallback(async () => {
    const index = ++seq.current
    try {
      const fresh = await request<Feed>('/community?' + query)
      if (seq.current === index) {
        setData(fresh)
        fail('')
      }
    } catch (e) {
      if (seq.current === index) {
        fail(feedback(e))
        if (e instanceof Error && ['401', '403', '404', '412'].includes(e.message))
          setData(undefined)
      }
    }
  }, [request, query])
  useEffect(() => {
    top.current?.closest('.sv-body')?.scrollTo(0, 0)
    void load()
  }, [load])
  useEffect(() => {
    if (['settings', 'compose', 'edit'].includes(view) || busy) return
    const refresh = () => {
      if (!document.hidden) void load()
    }
    window.addEventListener('focus', refresh)
    const id = setInterval(refresh, 45000)
    return () => {
      window.removeEventListener('focus', refresh)
      clearInterval(id)
    }
  }, [load, busy, view])
  const submit: Submit = async (action, done) => {
    if (busy) return
    setBusy(true)
    fail('')
    tell('')
    seq.current++
    try {
      const result = await request<{ id?: string }>('/community', action)
      done?.(result.id ?? '')
      if (location.hash === hash) {
        await load()
        if (action.op === 'report') tell('已提交给管理员处理')
        if (action.op === 'reply') tell('回复已发布')
      }
    } catch (e) {
      fail(feedback(e))
      top.current?.closest('.sv-body')?.scrollTo(0, 0)
    } finally {
      setBusy(false)
    }
  }
  async function exit() {
    if (await logout()) window.location.replace('/login')
    else fail('退出失败，请重试。')
  }
  const home = ['all', 'waiting'].includes(view)
  return (
    <div className="co" ref={top}>
      <main className="co-main" aria-label="社区内容">
        {!home && (
          <div className="co-line co-back">
            <a href={link()}>
              <ArrowLeft />
              社区动态
            </a>
            <strong>{sections[view]}</strong>
          </div>
        )}
        {error && (
          <div className="co-message" role="alert">
            {error}
            <button onClick={() => load()}>重试</button>
          </div>
        )}
        {message && (
          <div className="co-message" role="status">
            {message}
          </div>
        )}
        {!data && !error && <p role="status">正在打开社区…</p>}
        {data && (
          <>
            <Content where={where} data={data} submit={submit} busy={busy} />
            {(data.more || page > 0) && (
              <footer>
                {page > 0 && <a href={link(view, target, kind, q, page - 1)}>上一页</a>}
                <span>第 {page + 1} 页</span>
                {data.more && <a href={link(view, target, kind, q, page + 1)}>下一页</a>}
              </footer>
            )}
          </>
        )}
      </main>
      {data && (
        <div className="co-side">
          <Sidebar data={data} view={view} exit={exit} />
          {home && (
            <div className="co-guidance">
              <h3>分享前的小提醒</h3>
              <p>只发布自己有权分享的内容。隐去学号与联系方式，引用他人的方法请注明出处。</p>
              <a href={link('compose', '', 'note')}>
                <NotebookPen />
                从我的笔记分享
              </a>
            </div>
          )}
          {!['settings', 'compose', 'edit'].includes(view) && (
            <button
              className="co-refresh"
              onClick={() => {
                tell('')
                void load()
              }}
            >
              <RefreshCw />
              刷新内容
            </button>
          )}
        </div>
      )}
    </div>
  )
}
