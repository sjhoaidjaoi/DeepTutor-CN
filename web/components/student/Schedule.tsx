'use client'
import { useEffect, useState } from 'react'
import { Assistant, useFeed, useSection, useStudentTime } from './shared'
import { DeadlineChange, deadlineChange, deadlineName } from './contests/Deadline'
import { INITIAL, type Contest } from './contests/model'
import {
  agendaDay,
  agendaTime,
  isAgendaDate,
  local,
  occurrences,
  emptyAgenda,
  MAX_AGENDA_ROWS,
  propose,
  type EventKind,
  type EventRow,
} from './agenda'
import SchoolImport from './SchoolImport'
import './schedule.css'

function shift(day: string, delta: number) {
  const date = new Date(day + 'T00:00')
  date.setDate(date.getDate() + delta)
  return local(date).slice(0, 10)
}
const mondayOf = (day: string) => shift(day, -((new Date(day + 'T00:00').getDay() + 6) % 7))
export function Today({ compact = false }: { compact?: boolean }) {
  const [agenda, set] = useSection('schedule', emptyAgenda)
  const [time, tick] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => tick(Date.now()), 30000)
    return () => clearInterval(t)
  }, [])
  const upcoming = occurrences(agenda.rows).filter(r => !r.done && r.end >= time)
  const due = upcoming.filter(
    x =>
      x.start - time <= (x.kind === '课程' || x.kind === '复习' ? 15 : 1440) * 60000 &&
      !agenda.seen.includes(x.key)
  )
  useEffect(() => {
    if (
      !agenda.alerts ||
      !due.length ||
      !('Notification' in window) ||
      Notification.permission !== 'granted'
    )
      return
    try {
      new Notification('学生中心 · 日程提醒', {
        body: '你有 ' + due.length + ' 项临近日程，请及时查看',
        tag: 'sv-events',
      })
      set(a => ({ ...a, seen: [...a.seen, ...due.map(x => x.key)].slice(-300) }))
    } catch {
      /* In-page reminders remain. */
    }
  }, [agenda.alerts, due, set])
  const list = compact
    ? due
    : upcoming.filter(x => x.kind === '考试' || x.start - time < 86400000).slice(0, 6)
  if (!list.length) return null
  return (
    <section className="sv-card">
      <div className="sv-row">
        <b>{compact ? '日程提醒' : '近期日程与考试倒计时'}</b>
        {due.length > 0 && (
          <button
            onClick={() =>
              set(a => ({ ...a, seen: [...a.seen, ...due.map(x => x.key)].slice(-300) }))
            }
          >
            知道了
          </button>
        )}
      </div>
      {list.length === 0 && <p className="sv-muted">暂无近期安排。可导入课表或添加考试。</p>}
      {list.map(x => (
        <div key={x.key} className="sv-row">
          <strong>
            {x.contest ? deadlineName(x.contest.scope) : x.kind} · {x.name}
          </strong>
          <span>{agendaTime(x.at)}</span>
          {isAgendaDate(x.at)
            ? x.start > time
              ? '即将截止'
              : '今日截止'
            : x.start > time
              ? '还剩 ' +
                (x.start - time < 3600000
                  ? Math.ceil((x.start - time) / 60000) + ' 分钟'
                  : Math.floor((x.start - time) / 3600000) + ' 小时')
              : x.contest
                ? '今日截止'
                : '进行中'}
        </div>
      ))}
    </section>
  )
}

function initialWeek() {
  const day =
    typeof window !== 'undefined' && new URLSearchParams(location.hash.split('?')[1]).get('day')
  return day && Number.isFinite(Date.parse(day))
    ? agendaDay(day)
    : mondayOf(local(new Date()).slice(0, 10))
}

function EditDeadline({
  row,
  save,
  close,
}: {
  row: EventRow
  save: (at: string) => void
  close: () => void
}) {
  const [onlyDate, toggle] = useState(isAgendaDate(row.at))
  return (
    <form
      className="sv-row"
      onSubmit={event => {
        event.preventDefault()
        const at = String(new FormData(event.currentTarget).get('at'))
        save(onlyDate ? at : new Date(at).toISOString())
      }}
    >
      <label>
        时间精度
        <select
          value={onlyDate ? 'date' : 'time'}
          onChange={event => toggle(event.target.value === 'date')}
        >
          <option value="date">仅日期</option>
          <option value="time">本地时间</option>
        </select>
      </label>
      <label>
        课表截止时间
        <input
          key={String(onlyDate)}
          name="at"
          required
          type={onlyDate ? 'date' : 'datetime-local'}
          defaultValue={
            onlyDate ? agendaDay(row.at) : isAgendaDate(row.at) ? '' : local(new Date(row.at))
          }
        />
      </label>
      <button>保存课表时间</button>
      <button type="button" onClick={close}>
        取消编辑
      </button>
    </form>
  )
}

export default function Schedule() {
  const [agenda, set] = useSection('schedule', emptyAgenda)
  const [preferences] = useSection('contests', INITIAL)
  const { items, error, contestSync } = useFeed<Contest>('contests')
  const [kind, select] = useState<EventKind>('课程'),
    [msg, say] = useState('')
  const [plan, preview] = useState<EventRow[]>([])
  const [week, pick] = useState(initialWeek)
  const [panel, open] = useState('')
  const [all, toggle] = useState(false)
  const [editing, edit] = useState('')
  const rows = agenda.rows,
    weekStart = new Date(week + 'T00:00')
  const weekEnd = new Date(weekStart)
  weekEnd.setDate(weekStart.getDate() + 7)
  const contests = new Map([...items, ...preferences.personal].map(item => [item.id, item]))
  const changes = rows.flatMap(row => {
    const contest = row.contest && contests.get(row.contest.id)
    return contest && deadlineChange(row, contest) ? [{ row, contest }] : []
  })
  const linked = rows.some(row => row.contest)
  const partial =
    contestSync?.state === 'partial' &&
    rows.some(
      row =>
        row.contest &&
        items.some(item => item.id === row.contest?.id && !contestSync.refreshed?.includes(item.id))
    )
  function add(batch: EventRow[]) {
    const fresh = batch.filter(
      (r, i) =>
        ![...rows, ...batch.slice(0, i)].some(
          x => x.name === r.name && x.at === r.at && x.kind === r.kind
        )
    )
    if (rows.length + fresh.length > MAX_AGENDA_ROWS) {
      say('日程已满，请先清理旧记录')
      return
    }
    set({ ...agenda, rows: [...rows, ...fresh] })
    say('已加入 ' + fresh.length + ' 项，跳过 ' + (batch.length - fresh.length) + ' 个重复项')
    preview([])
    open('')
    if (fresh.length) {
      pick(mondayOf(agendaDay(fresh.map(x => x.at).sort()[0])))
      toggle(false)
    }
  }
  const visible = occurrences(rows).filter(x => x.start >= +weekStart && x.start < +weekEnd)
  const now = useStudentTime()
  const exams = rows.filter(x => x.kind === '考试' && !x.done && Date.parse(x.at) > now)
  return (
    <div className="sv-stack">
      {linked && (error || partial || contestSync?.state === 'offline') && (
        <p role="status" className="sv-muted">
          竞赛来源暂无法刷新，课表沿用已保存的截止时间。
        </p>
      )}
      {changes.map(({ row, contest }) => (
        <DeadlineChange key={row.id} row={row} contest={contest} agenda={agenda} set={set} />
      ))}
      <header className="sv-row">
        <h2 style={{ marginRight: 'auto' }}>我的课表</h2>
        <button
          aria-expanded={panel === 'manual'}
          onClick={() => open(panel === 'manual' ? '' : 'manual')}
        >
          ＋ 添加日程
        </button>
        <button
          onClick={async () => {
            if (agenda.alerts) {
              set({ ...agenda, alerts: false })
              return
            }
            if ('Notification' in window && (await Notification.requestPermission()) === 'granted')
              set({ ...agenda, alerts: true })
            else say('未获得通知权限，保留站内提醒')
          }}
        >
          {agenda.alerts ? '关闭' : '开启'}浏览器提醒
        </button>
        <button
          className="sv-primary"
          aria-expanded={panel === 'import'}
          onClick={() => open(panel === 'import' ? '' : 'import')}
        >
          {panel === 'import' ? '收起导入' : '导入教务课表'}
        </button>
      </header>
      {panel === 'import' && (
        <section className="sv-card">
          <SchoolImport save={add} week={week} />
        </section>
      )}
      {panel === 'manual' && (
        <section className="sv-card">
          <p className="sv-muted">
            按本地时间显示。学生中心打开时，课程与复习提前 15
            分钟提醒，考试、作业与报名截止提前一天提醒。
          </p>
          <form
            className="sv-row"
            onSubmit={e => {
              e.preventDefault()
              const form = e.currentTarget,
                data = new FormData(form)
              const name = String(data.get('name')).trim()
              if (!name) return
              const at = String(data.get('at'))
              pick(at.slice(0, 10))
              add([
                {
                  id: crypto.randomUUID(),
                  name,
                  kind,
                  at,
                  place: String(data.get('place')),
                  weeks: Number(data.get('weeks') || 1),
                  minutes: Number(data.get('minutes')),
                },
              ])
              form.reset()
            }}
          >
            <label>
              类别
              <select
                aria-label="类别"
                value={kind}
                onChange={e => select(e.target.value as EventKind)}
              >
                {['课程', '作业', '考试', '复习'].map(k => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            </label>
            <label>
              名称
              <input name="name" required maxLength={100} placeholder="如 高等数学" />
            </label>
            <label>
              {kind === '作业' ? '截止时间' : '开始时间'}
              <input type="datetime-local" name="at" required />
            </label>
            <label>
              分钟
              <input name="minutes" defaultValue={90} type="number" min={1} max={600} required />
            </label>
            {kind === '课程' && (
              <label>
                连续周数
                <input name="weeks" type="number" defaultValue={16} min={1} max={30} required />
              </label>
            )}
            <label>
              地点
              <input name="place" maxLength={60} />
            </label>
            <button className="sv-primary">添加日程</button>
          </form>
        </section>
      )}
      {msg && <p role="status">{msg}</p>}
      <section className="sv-card">
        <div className="sv-row">
          <h2>{all ? '全部日程' : '七日课表'}</h2>
          {!all && (
            <>
              <button onClick={() => pick(shift(week, -7))}>上一周</button>
              <button onClick={() => pick(mondayOf(local(new Date(now)).slice(0, 10)))}>
                本周
              </button>
              <button onClick={() => pick(shift(week, 7))}>下一周</button>
              <input
                aria-label="课表起始日"
                type="date"
                value={week}
                onChange={e => e.target.value && pick(e.target.value)}
              />
            </>
          )}
          <button onClick={() => toggle(!all)}>{all ? '七日课表' : '全部日程'}</button>
        </div>
        {!all && (
          <div className="school-week">
            {Array.from({ length: 7 }, (_, i) => {
              const date = shift(week, i)
              const events = visible.filter(x => agendaDay(x.at) === date)
              return (
                <section key={date} data-today={date === local(new Date(now)).slice(0, 10)}>
                  <h3>
                    周{'日一二三四五六'[new Date(date + 'T00:00').getDay()]}{' '}
                    <small>{date.slice(5).replace('-', '/')}</small>
                  </h3>
                  {!events.length && <span>—</span>}
                  {events.map(x => (
                    <article
                      key={x.key}
                      data-kind={x.kind}
                      className={x.done ? 'line-through' : ''}
                    >
                      <small>
                        {isAgendaDate(x.at)
                          ? '全天'
                          : x.at.slice(11) + ' – ' + local(new Date(x.end)).slice(11)}
                      </small>
                      <strong>{x.name}</strong>
                      <small>{x.place || x.kind}</small>
                    </article>
                  ))}
                </section>
              )
            })}
          </div>
        )}
        {!all && !!visible.length && <h3>本周日程管理</h3>}
        {(all ? rows : visible).map(x => (
          <div key={x.id + x.at} className="sv-item">
            <span className="sv-muted">
              {agendaTime(x.at)}
              {!x.contest && ' · ' + x.minutes + ' 分钟'}
            </span>
            <strong className={x.done ? 'line-through' : ''}>
              {x.contest ? deadlineName(x.contest.scope) : x.kind} · {x.name}
            </strong>
            {x.place}
            {x.contest && (
              <>
                <a href={'#contests?item=' + encodeURIComponent(x.contest.id)}>查看赛事</a>
                {x.contest.dismissed === 'withdrawn' && !contests.get(x.contest.id)?.deadline && (
                  <span className="sv-muted">报名已撤回 · 已保留日程</span>
                )}
                {editing === x.id ? (
                  <EditDeadline
                    row={x}
                    close={() => edit('')}
                    save={at => {
                      set(current => ({
                        ...current,
                        rows: current.rows.map(row => (row.id === x.id ? { ...row, at } : row)),
                        seen: current.seen.filter(key => key !== x.id + '-0'),
                      }))
                      pick(agendaDay(at))
                      edit('')
                    }}
                  />
                ) : (
                  <button type="button" onClick={() => edit(x.id)}>
                    编辑课表时间
                  </button>
                )}
              </>
            )}
            {x.weeks === 1 && (
              <button
                onClick={() =>
                  set(current => ({
                    ...current,
                    rows: current.rows.map(r => (r.id === x.id ? { ...r, done: !r.done } : r)),
                  }))
                }
              >
                {x.done ? '撤销完成' : '完成'}
              </button>
            )}
            <button
              onClick={() => {
                if (confirm('删除这项日程及其所有重复安排？')) {
                  set(current => ({
                    ...current,
                    rows: current.rows.filter(r => r.id !== x.id),
                    seen: current.seen.filter(key => key !== x.id + '-0'),
                  }))
                  preview([])
                }
              }}
            >
              删除{x.weeks > 1 ? '整组' : ''}
            </button>
          </div>
        ))}
        {!(all ? rows : visible).length && (
          <p className="sv-blank">暂无日程 · 可导入教务课表或手动添加</p>
        )}
      </section>
      <Today />
      {!!exams.length && (
        <section className="sv-card">
          <h2>在空闲时间安排复习</h2>
          <form
            className="sv-row"
            onChange={() => preview([])}
            onSubmit={e => {
              e.preventDefault()
              const data = new FormData(e.currentTarget),
                exam = exams.find(x => x.id === data.get('exam'))!
              const list = propose(
                rows,
                exam,
                Number(data.get('total')),
                Number(data.get('from')),
                Number(data.get('to')),
                now
              )
              preview(list)
              say(
                '可安排 ' +
                  list.reduce((n, x) => n + x.minutes, 0) +
                  ' / ' +
                  data.get('total') +
                  ' 分钟，最多查找未来 120 天'
              )
            }}
          >
            <label>
              考试
              <select name="exam">
                {exams.map(x => (
                  <option value={x.id} key={x.id}>
                    {x.name}
                  </option>
                ))}
              </select>
            </label>
            {(['from', 'to', 'total'] as const).map((key, i) => (
              <label key={key}>
                {['起始小时', '结束小时', '总分钟'][i]}
                <input
                  name={key}
                  type="number"
                  required
                  min={i === 2 ? 10 : 0}
                  max={i === 2 ? 1200 : 24}
                  defaultValue={[18, 22, 90][i]}
                />
              </label>
            ))}
            <button>预览安排</button>
          </form>
          {plan.map(x => (
            <p key={x.id}>
              {x.at.replace('T', ' ')} · {x.minutes} 分钟
            </p>
          ))}
          {!!plan.length && <button onClick={() => add(plan)}>加入课表</button>}
          <Assistant task="schedule" context={exams.map(x => x.name + ' ' + x.at).join('\n')} />
        </section>
      )}
      <a href="/learning/practice">前往课程学习与限时规划 →</a>
    </div>
  )
}
