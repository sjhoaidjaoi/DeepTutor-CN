'use client'

import { Tooltip } from '@/shared/ui/Tooltip'
import { useState, useEffect, useMemo, useRef } from 'react'
import {
  ArrowUpRight,
  Bell,
  Bookmark,
  CalendarPlus,
  ChevronDown,
  CalendarDays,
  CircleDot,
  Compass,
  MapPin,
  Newspaper,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  UserRound,
  X,
  Plus,
  SlidersHorizontal,
} from 'lucide-react'
import { useSection, Assistant, download, useFeed } from '../shared'
import { emptyAgenda } from '../agenda'
import {
  advance,
  calendar,
  deadlineLabel,
  eventBadge,
  eventDate,
  INITIAL,
  link,
  matches,
  stamp,
  subscribed,
  timeAt,
  type Contest,
  type Preferences,
} from './model'
import { Personal, Settings, type Save } from './Settings'
import { TeamBoard } from './TeamBoard'
import { Cover } from './Cover'
import { RacePlan, rankContest } from './RacePlan'
import { AddDeadline, deadlineName } from './Deadline'
import styles from './contests.module.css'

function useContestWatch() {
  const [state, set] = useSection<Preferences>('contests', INITIAL)
  const [agenda] = useSection('schedule', emptyAgenda)
  const { items, updated, error, contestSync } = useFeed<Contest>('contests')
  const scheduled = useMemo(
    () => new Set(agenda.rows.flatMap(row => (row.contest ? [row.contest.id] : []))),
    [agenda.rows]
  )
  const [now, tick] = useState(() => Date.now())
  useEffect(() => {
    const refresh = () => tick(Date.now())
    const timer = setInterval(refresh, 30000)
    window.addEventListener('focus', refresh)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [])
  const sent = useRef('')
  useEffect(() => {
    const result = advance(state, [...items, ...state.personal], now, !!updated, scheduled)
    if (result === state) return
    set(p =>
      p === state ? result : advance(p, [...items, ...p.personal], now, !!updated, scheduled)
    )
    if (
      !state.browser ||
      result.mail[0] === state.mail[0] ||
      !('Notification' in window) ||
      Notification.permission !== 'granted'
    )
      return
    const letter = result.mail[0]
    const key = JSON.stringify(letter)
    if (!letter || key === sent.current) return
    sent.current = key
    try {
      // Leave all student-specific information behind the logged-in session.
      const message = new Notification('DeepTutor · 竞赛提醒', {
        body: '有新的竞赛动态，请到学生中心查看。',
        tag: 'student-contests',
      })
      message.onclick = () => {
        window.focus()
        message.close()
      }
    } catch {
      // Mobile browsers without desktop Notifications still receive the inbox entry.
    }
  }, [state, set, items, now, updated, scheduled])
  return {
    state,
    set,
    items,
    now,
    updated,
    error,
    contestSync,
    scheduled,
    unread: state.mail.filter(m => !m.read).length,
  }
}

export function ContestWatch({ open }: { open: () => void }) {
  const { unread } = useContestWatch()
  return (
    <Tooltip inlineAnchor label="竞赛提醒">
      <button
        type="button"
        aria-label={'竞赛提醒，未读 ' + unread + ' 条'}

        onClick={open}
      >
        <Bell className="inline" size={16} />
        {unread > 0 && <span className="ml-1 text-xs">{unread}</span>}
      </button>
    </Tooltip>
  )
}

const filters = ['为我推荐', '全部竞赛', '全专业', '正在跟进'] as const
const categories = [
  ['竞赛动态', Newspaper, '关注各学科竞赛的最新公告和备赛信息。'],
  ['赛事发现', Compass, '查找报名时间、参赛方式与活动地点。'],
  ['我的收藏', Bookmark, '查看关注的竞赛，导出报名和比赛日程。'],
  ['个人竞赛', UserRound, '记录自己的竞赛和校内活动。'],
] as const
type Channel = (typeof categories)[number][0]
type Filter = (typeof filters)[number] | '我的收藏' | '个人竞赛'
function linkedItem() {
  if (typeof window === 'undefined' || !location.hash.startsWith('#contests?')) return ''
  return new URLSearchParams(location.hash.split('?')[1]).get('item') || ''
}

type Panel = 'settings' | 'mail' | 'personal' | null
const far = Number.MAX_SAFE_INTEGER

function filterList(
  list: Contest[],
  filter: Filter,
  state: Preferences,
  query: string,
  current: boolean,
  now: number,
  news = false
) {
  const isStar = (c: Contest) => state.stars.includes(c.id)
  const end = (c: Contest) => timeAt(c.deadline, true) ?? timeAt(c.date, true) ?? far
  const fit = (c: Contest) => matches(c, state).length
  const ranks = (c: Contest) =>
    filter === '为我推荐' ? rankContest(c, state, now) : Number(end(c) < now) * 4
  return list
    .filter(c => {
      if (current && (end(c) < now || c.registrationStatus === 'withdrawn')) return false
      if (
        query &&
        ![c.title, c.summary, c.organizer, c.location, c.format, ...c.tags, ...c.majors]
          .join(' ')
          .toLowerCase()
          .includes(query.trim().toLowerCase())
      )
        return false
      switch (filter) {
        case '全专业':
          return !c.personal && !c.majors.length
        case '我的收藏':
          return isStar(c)
        case '正在跟进':
          return Boolean(state.plans?.['entry:' + c.id])
        case '为我推荐':
          return fit(c) || isStar(c) || c.personal || !!state.plans?.['entry:' + c.id]
        case '个人竞赛':
          return c.personal
        case '全部竞赛':
          return true
      }
    })
    .sort(
      (a, b) =>
        ranks(a) - ranks(b) ||
        (news ? (timeAt(b.published) ?? 0) - (timeAt(a.published) ?? 0) : 0) ||
        end(a) - end(b)
    )
}

function Mail({
  state,
  set,
  open,
  close,
}: {
  state: Preferences
  set: Save
  open: (id: string) => void
  close: () => void
}) {
  return (
    <section className="sv-card space-y-3">
      <div className="sv-row">
        <h3 className="mr-auto">站内消息</h3>
        <button
          disabled={!state.mail.some(m => !m.read)}
          type="button"
          onClick={() => set(p => ({ ...p, mail: p.mail.map(m => ({ ...m, read: true })) }))}
        >
          全部已读
        </button>
        <button type="button" onClick={close}>
          收起
        </button>
      </div>
      <p className="sv-muted">
        {state.mail.length
          ? '保留最近 100 条提醒。'
          : '暂无消息。填写专业或收藏竞赛，可在这里查看变化。'}
      </p>
      <div className="max-h-72 divide-y divide-border overflow-y-auto">
        {state.mail.map((m, i) => (
          <div className="flex flex-wrap items-center gap-2 py-2" key={m.contest + m.time + i}>
            <div className="mr-auto">
              <p>
                {!m.read && <strong className="mr-1 text-primary">未读</strong>}
                {m.title}
              </p>
              <p className="sv-muted">
                {stamp(new Date(m.time).toISOString())} · {m.text}
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                set(p => ({
                  ...p,
                  mail: p.mail.map(row => (row === m ? { ...row, read: true } : row)),
                }))
                open(m.contest)
              }}
            >
              查看竞赛
            </button>
          </div>
        ))}
      </div>
    </section>
  )
}

function Details({
  c,
  state,
  set,
  now,
  stale,
  scheduled,
  edit,
  erase,
}: {
  c: Contest
  state: Preferences
  set: Save
  now: number
  stale: boolean
  scheduled: boolean
  edit: () => void
  erase: () => void
}) {
  const [confirm, ask] = useState(false)
  const ics = calendar(c, state.reminders, now, state.muted)
  const muted = state.muted?.includes(c.id)
  const source = link(c.url)
  const signup = !c.registrationStatus && link(c.register)
  const registration = deadlineLabel(c, now)
  const withdrawn = c.registrationStatus === 'withdrawn'
  const fields = [
    ['主办方', c.organizer],
    ['地点', c.location],
    ['参赛方式', c.format],
    ['参赛要求', c.requirements],
    ['通知与规则', c.rules],
    ['备赛资料', c.resources],
    ['赛果', c.result],
  ]
  const study = [
    c.title,
    c.summary,
    c.format,
    c.requirements,
    c.rules,
    c.resources,
    c.deadline && '报名截止 ' + stamp(c.deadline),
    c.date && '比赛日期 ' + stamp(c.date),
  ]
    .filter(Boolean)
    .join('\n')
  return (
    <div className="space-y-3 border-t border-border pt-4">
      <dl className={styles.dates}>
        <div>
          <dt>开放报名</dt>
          <dd>{withdrawn ? '已撤回' : stamp(c.open)}</dd>
        </div>
        <div>
          <dt>{deadlineName(c.deadlineScope)}</dt>
          <dd>{withdrawn ? '已撤回' : stamp(c.deadline)}</dd>
        </div>
        <div>
          <dt>比赛日期</dt>
          <dd>{stamp(c.date)}</dd>
        </div>
      </dl>
      {fields.map(([name, text]) =>
        text ? (
          <div key={name}>
            <strong>{name}</strong>
            <p className="whitespace-pre-line">{text}</p>
          </div>
        ) : null
      )}
      <p className="sv-muted">
        时间为北京时间。报名条件、实际截止时刻和 AI 使用范围请核对当届官方通知。
      </p>
      {!c.personal && (
        <p className="sv-muted">
          {c.registrationStatus || registration === '已截止' || registration === '尚未开放'
            ? registration
            : stale || !signup || timeAt(c.open) === null || timeAt(c.deadline) === null
              ? '当前报名状态未核实，请查看当届公告。'
              : '报名时段见公告，请在官方平台确认入口状态。'}
        </p>
      )}
      <div className="sv-row">
        {source && (
          <a className={styles.link} href={source} target="_blank" rel="noopener noreferrer">
            {c.personal ? '我的公告链接' : '官方通知'} <ArrowUpRight size={14} />
          </a>
        )}
        {signup && (
          <a className={styles.link} href={signup} target="_blank" rel="noopener noreferrer">
            报名入口 <ArrowUpRight size={14} />
          </a>
        )}
        {ics && (
          <button
            type="button"
            onClick={() =>
              download(
                c.title.replace(/[<>:"/\\|?*]/g, '_').slice(0, 80) + '.ics',
                new Blob([ics], { type: 'text/calendar;charset=utf-8' })
              )
            }
          >
            <CalendarPlus size={15} className="mr-1 inline" />
            导出日历
          </button>
        )}
        {(scheduled || subscribed(c, state)) && (
          <button
            type="button"
            onClick={() =>
              set(p => ({
                ...p,
                muted: muted ? p.muted?.filter(id => id !== c.id) : [...(p.muted || []), c.id],
              }))
            }
          >
            <Bell size={15} />
            {muted ? '恢复本赛提醒' : '暂停本赛提醒'}
          </button>
        )}
        {c.personal && (
          <>
            <button type="button" onClick={edit}>
              编辑竞赛
            </button>
            {confirm ? (
              <>
                <button type="button" onClick={erase}>
                  确认删除
                </button>
                <button type="button" onClick={() => ask(false)}>
                  取消
                </button>
              </>
            ) : (
              <button type="button" onClick={() => ask(true)}>
                删除竞赛
              </button>
            )}
          </>
        )}
      </div>
      <AddDeadline contest={c} />
      <RacePlan key={c.id} c={c} state={state} set={set} now={now} calendar stale={stale} />
      {ics && (
        <p className="sv-muted">
          导入日历文件后，报名截止提醒沿用导出时的设置。时间变更后需重新导入。
        </p>
      )}
      {!c.personal && <TeamBoard contest={c} />}
      <Assistant task="contests" context={study} />
    </div>
  )
}

export default function Contests() {
  const { state, set, items, updated, error, contestSync, scheduled, unread, now } =
    useContestWatch()
  const [panel, show] = useState<Panel>(null)
  const [selection, choose] = useState<Filter | undefined>(() =>
    linkedItem() ? '全部竞赛' : undefined
  )
  const filter = selection ?? (contestSync ? '全部竞赛' : '为我推荐')
  const [section, switchTo] = useState<Channel>('竞赛动态')
  const [collapsed, collapse] = useState(false)
  const [draft, typeSearch] = useState('')
  const [query, search] = useState('')
  const [current, limit] = useState(false)
  const [active, expand] = useState(linkedItem)
  const [editing, edit] = useState<Contest>()
  const [notice, inform] = useState('')
  const [count, more] = useState(12)
  const jump = useRef(active)
  const top = useRef<HTMLElement>(null)
  const source = [...state.personal, ...items].filter(c => !c.demo)
  const news = section === '竞赛动态'
  const shown = filterList(source, filter, state, query, current, now, news)
  const visibleCount = Math.max(count, active ? shown.findIndex(c => c.id === active) + 1 : 0)
  useEffect(() => {
    function update() {
      const id = linkedItem()
      show(null)
      typeSearch('')
      search('')
      limit(false)
      switchTo('竞赛动态')
      choose(id ? '全部竞赛' : undefined)
      jump.current = id
      expand(id)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  function returnToList() {
    if (linkedItem()) window.history.replaceState(window.history.state, '', '#contests')
    jump.current = ''
    expand('')
  }
  function navigate(label: Channel) {
    returnToList()
    switchTo(label)
    choose(label === '竞赛动态' ? undefined : label === '赛事发现' ? '全部竞赛' : label)
    show(null)
    inform('')
    edit(undefined)
    typeSearch('')
    search('')
    more(12)
    limit(false)
    top.current?.closest('.sv-body')?.scrollTo?.({ top: 0 })
  }
  const selectedCalendar = () =>
    calendar(
      source.filter(c => state.stars.includes(c.id)),
      state.reminders,
      now,
      state.muted
    )
  const toggle = (key: Panel) => {
    show(panel === key ? null : key)
    inform('')
    edit(undefined)
  }
  const focus = (id: string) => {
    navigate('赛事发现')
    if (!source.some(c => c.id === id)) return inform('此条公告已不在当前列表。')
    jump.current = id
    expand(id)
  }
  function save(c: Contest) {
    navigate('个人竞赛')
    set(p => ({ ...p, personal: [c, ...p.personal.filter(item => item.id !== c.id)] }))
    expand(c.id)
    jump.current = c.id
    inform(c.id === editing?.id ? '已保存修改。' : '竞赛已添加到个人列表。')
  }
  function erase(id: string) {
    set(p => {
      const tracked = { ...p.tracked }
      delete tracked['entry:' + id]
      const plans = { ...p.plans }
      delete plans['entry:' + id]
      return {
        ...p,
        plans,
        personal: p.personal.filter(item => item.id !== id),
        stars: p.stars.filter(k => k !== id),
        muted: p.muted?.filter(k => k !== id),
        mail: p.mail.filter(m => m.contest !== id),
        tracked,
      }
    })
    returnToList()
    inform('已删除个人竞赛。')
  }
  const isPublic = section === '竞赛动态' || section === '赛事发现'
  return (
    <section ref={top} className={styles.root} aria-label="竞赛中心">
      <div className={styles.layout} data-collapsed={collapsed}>
        <aside className={styles.side}>
          <nav aria-label="竞赛栏目">
            <div className={styles.caption}>
              <span>竞赛中心</span>
              <button
                type="button"
                className={styles.icon}
                aria-label={collapsed ? '展开竞赛导航' : '收起竞赛导航'}
                aria-expanded={!collapsed}
                onClick={() => collapse(v => !v)}
              >
                {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
              </button>
            </div>
            {categories.map(([label, Icon]) => (
              <Tooltip inlineAnchor label={label} key={label}>
                <button
                  type="button"
                  className={styles.tab}
                  aria-current={section === label ? 'page' : undefined}
                  aria-label={label}

                  onClick={() => navigate(label)}
                >
                  <Icon size={17} />
                  <span>{label}</span>
                </button>
              </Tooltip>
            ))}
          </nav>
        </aside>
        <div className={styles.main}>
          <header className={styles.heading}>
            <div>
              <h2>{section}</h2>
              <p>{categories.find(([label]) => label === section)?.[2]}</p>
            </div>
            <div className={styles.actions}>
              <button type="button" onClick={() => toggle('mail')} aria-pressed={panel === 'mail'}>
                <Bell size={15} />
                站内消息{unread > 0 ? ' · ' + unread : ''}
              </button>
              <button
                type="button"
                onClick={() => toggle('settings')}
                aria-pressed={panel === 'settings'}
              >
                <SlidersHorizontal size={15} />
                偏好与提醒
              </button>
              <button type="button" onClick={() => toggle('personal')} className="sv-primary">
                <Plus size={15} />
                添加竞赛
              </button>
            </div>
          </header>
          {panel === 'settings' && <Settings value={state} set={set} close={() => show(null)} />}
          {panel === 'personal' && (
            <Personal
              key={editing?.id || 'new'}
              current={editing}
              save={save}
              close={() => show(null)}
            />
          )}
          {panel === 'mail' && (
            <Mail state={state} set={set} open={focus} close={() => show(null)} />
          )}
          {notice && (
            <p role="status" className="sv-muted">
              {notice}
            </p>
          )}
          <form
            className={styles.find}
            role="search"
            aria-label="检索竞赛"
            onSubmit={e => {
              e.preventDefault()
              returnToList()
              search(draft.trim())
              if (draft.trim() && filter === '为我推荐') choose('全部竞赛')
              more(12)
            }}
          >
            <div>
              <Search size={17} />
              <input
                type="search"
                placeholder="搜索标题或摘要"
                aria-label="搜索竞赛"
                value={draft}
                onChange={e => {
                  typeSearch(e.target.value)
                  if (!e.target.value) {
                    search('')
                    more(12)
                  }
                }}
              />
              {(draft || query) && (
                <button
                  type="button"
                  aria-label="清空搜索"
                  className={styles.icon}
                  onClick={() => {
                    typeSearch('')
                    search('')
                    more(12)
                  }}
                >
                  <X size={16} />
                </button>
              )}
            </div>
            <button type="submit" className={styles.submit}>
              搜索
            </button>
          </form>
          <div className={styles.toolbar}>
            <span role="status">
              共 {shown.length} {news ? '条动态' : '项赛事'}
            </span>
            {isPublic && (
              <div role="group" aria-label="筛选竞赛">
                {filters.map(label => (
                  <button
                    type="button"
                    key={label}
                    className={styles.filter}
                    aria-pressed={filter === label}
                    onClick={() => {
                      choose(label)
                      more(12)
                      inform('')
                      returnToList()
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <label>
              <input
                type="checkbox"
                checked={current}
                onChange={e => {
                  limit(e.target.checked)
                  returnToList()
                }}
              />
              隐藏已截止
            </label>
          </div>
          {error && <p role="alert">竞赛源暂时无法刷新，已保留本地内容。请以主办方通知为准。</p>}
          {active && updated && !source.some(c => c.id === active) && (
            <p role="status" className="sv-muted">
              此条公告已不在当前列表。
            </p>
          )}
          {section !== '个人竞赛' && (
            <p className={styles.disclosure}>
              {items.length
                ? contestSync
                  ? (contestSync.state === 'cached'
                      ? '已核验快照 · ' + stamp(updated)
                      : '上次检查 ' +
                        stamp(contestSync.checked) +
                        ' · ' +
                        contestSync.ok +
                        '/' +
                        contestSync.total +
                        ' 个来源更新成功' +
                        (contestSync.state === 'ok' ? '' : '，未更新的来源沿用快照')) +
                    ' · 本机运行时每 6 小时检查'
                  : updated && '最近同步 ' + stamp(updated) + '（北京时间）'
                : '暂无已接入的竞赛公告。'}
            </p>
          )}
          {filter === '我的收藏' && state.stars.length > 0 && (
            <div className="sv-row">
              <button
                type="button"
                onClick={() => {
                  const data = selectedCalendar()
                  if (data)
                    download(
                      '收藏竞赛.ics',
                      new Blob([data], { type: 'text/calendar;charset=utf-8' })
                    )
                  else inform('收藏中暂无可导出的日程。')
                }}
              >
                <CalendarPlus size={15} />
                导出收藏日历
              </button>
              <span className="sv-muted">包含当前可用的全部收藏，不限搜索结果。</span>
            </div>
          )}
          {!shown.length && (
            <div className="sv-card space-y-3">
              <p>
                {filter === '我的收藏'
                  ? '没有符合条件的收藏。点击竞赛旁的收藏即可关注。'
                  : filter === '个人竞赛'
                    ? '可以把校内比赛添加到个人列表，设置报名提醒。'
                    : '当前没有符合条件的竞赛。'}
              </p>
              <button
                type="button"
                onClick={() => {
                  navigate('赛事发现')
                }}
              >
                查看全部竞赛
              </button>
            </div>
          )}
          <div className={styles.feed}>
            {shown.slice(0, visibleCount).map(c => {
              const starred = state.stars.includes(c.id)
              const reasons = matches(c, state).filter(r => r !== '不限专业')
              const opened = active === c.id
              const toggleDetails = () => {
                if (opened) returnToList()
                else {
                  if (linkedItem()) returnToList()
                  jump.current = c.id
                  expand(c.id)
                }
              }
              const badge = c.personal ? '个人' : c.majors.join(' / ') || '全专业'
              const url = link(c.url)
              const sourceName =
                c.organizer ||
                (url && new URL(url).hostname) ||
                (c.personal ? '个人记录' : '赛事公告')
              const phase = deadlineLabel(c, now)
              const stale =
                !c.personal &&
                (!!error || (!!contestSync && !contestSync.refreshed?.includes(c.id)))
              const status = eventBadge(c, now, stale || (!c.personal && !link(c.register)))
              const when = eventDate(c, news)
              return (
                <article
                  key={c.id}
                  aria-label={c.title}
                  data-open={opened}
                  className={styles.entry}
                  ref={el => {
                    if (el && jump.current === c.id) {
                      jump.current = ''
                      el.scrollIntoView?.({ block: 'start' })
                    }
                  }}
                >
                  <div className={styles.line}>
                    <button
                      type="button"
                      className={styles.poster}
                      onClick={toggleDetails}
                      aria-label={'查看' + c.title}
                    >
                      <Cover contest={c} />
                      {!news && <span data-live={status === '报名中'}>{status}</span>}
                    </button>
                    <div className={styles.copy}>
                      <div className={styles.title}>
                        <h3>
                          <button type="button" onClick={toggleDetails} aria-expanded={opened}>
                            {c.title}
                          </button>
                        </h3>
                        <Tooltip inlineAnchor label={starred ? '取消收藏' : '收藏'}>
                          <button
                            type="button"
                            className={styles.icon}
                            aria-label={(starred ? '取消收藏' : '收藏') + c.title}
                            aria-pressed={starred}

                            onClick={() => {
                              if (opened && starred && filter === '我的收藏') returnToList()
                              set(p => ({
                                ...p,
                                stars: p.stars.includes(c.id)
                                  ? p.stars.filter(id => id !== c.id)
                                  : [...p.stars, c.id],
                              }))
                            }}
                          >
                            <Bookmark size={16} fill={starred ? 'currentColor' : 'none'} />
                          </button>
                        </Tooltip>
                      </div>
                      <p className={styles.date}>
                        <CalendarDays size={14} />
                        {when}
                      </p>
                      {news && c.summary && !opened && (
                        <p className={styles.summary}>{c.summary}</p>
                      )}
                      {state.plans?.['entry:' + c.id] && (
                        <p className={styles.reason}>
                          个人进度 · {state.plans['entry:' + c.id].stage} · 清单{' '}
                          {state.plans['entry:' + c.id].done.length}/4
                        </p>
                      )}
                      {filter === '为我推荐' && reasons.length > 0 && !c.personal && (
                        <p className={styles.reason}>推荐理由 · {reasons.join('、')}</p>
                      )}
                      <div className={styles.tail}>
                        <span>
                          {news ? <CircleDot size={13} /> : <MapPin size={14} />}
                          <span>{news ? sourceName : c.location || c.format || '地点见公告'}</span>
                        </span>
                        {!c.registrationStatus && link(c.register) && !opened && (
                          <a
                            className={styles.link}
                            href={link(c.register)}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            {stale || status === '已结束' || status === '报名已截止'
                              ? '报名平台'
                              : '官方报名'}
                            <ArrowUpRight size={14} />
                          </a>
                        )}
                        <button type="button" aria-expanded={opened} onClick={toggleDetails}>
                          {opened ? '收起详情' : '查看详情'}
                          <ChevronDown size={14} className={opened ? 'rotate-180' : ''} />
                        </button>
                      </div>
                    </div>
                  </div>
                  {opened && (
                    <div className={styles.open}>
                      <div className={styles.tags}>
                        <span>{badge}</span>
                        {c.tags.map(t => (
                          <span key={t}>{t}</span>
                        ))}
                        <span>{phase}</span>
                      </div>
                      {c.summary && <p className="whitespace-pre-line">{c.summary}</p>}
                      <Details
                        c={c}
                        state={state}
                        set={set}
                        now={now}
                        stale={stale}
                        scheduled={scheduled.has(c.id)}
                        edit={() => {
                          edit(c)
                          show('personal')
                          top.current?.scrollIntoView?.({ block: 'start' })
                          inform('')
                        }}
                        erase={() => erase(c.id)}
                      />
                    </div>
                  )}
                </article>
              )
            })}
          </div>
          {shown.length > visibleCount && (
            <button type="button" onClick={() => more(visibleCount + 12)}>
              再看 12 条
            </button>
          )}
          <TeamBoard />
        </div>
      </div>
    </section>
  )
}
