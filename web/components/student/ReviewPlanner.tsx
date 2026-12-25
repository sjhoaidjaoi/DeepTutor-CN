import { useState } from 'react'
import { useSection, useStudentTime } from './shared'
import { agendaTime, emptyAgenda, local, MAX_AGENDA_ROWS, propose, type EventRow } from './agenda'

export default function ReviewPlanner() {
  const [agenda, set] = useSection('schedule', emptyAgenda)
  const now = useStudentTime()
  const [plan, preview] = useState<EventRow[]>([])
  const [msg, say] = useState('')
  const pending = agenda.rows
    .filter(r => r.kind === '复习' && !r.done && r.weeks === 1)
    .sort((a, b) => a.at.localeCompare(b.at))
  const exams = agenda.rows.filter(r => r.kind === '考试' && !r.done && Date.parse(r.at) > now)
  const [exam, choose] = useState('')
  const current = exams.find(x => x.id === exam)
  return (
    <section className="sv-card">
      <div className="sv-row">
        <h2>安排复习时间</h2>
        <a href="#schedule">查看课表 →</a>
      </div>
      <p className="sv-muted">自动避开已有日程，每段最多 45 分钟。预览后再加入课表。</p>
      {exams.length > 0 && (
        <select
          aria-label="已有考试"
          value={exam}
          onChange={e => {
            choose(e.target.value)
            preview([])
            say('')
          }}
        >
          <option value="">自定目标</option>
          {exams.map(x => (
            <option key={x.id} value={x.id}>
              {x.name} · {agendaTime(x.at)}
            </option>
          ))}
        </select>
      )}
      <form
        key={exam}
        className="sv-row"
        onChange={() => {
          preview([])
          say('')
        }}
        onSubmit={e => {
          e.preventDefault()
          const d = new FormData(e.currentTarget)
          const name = String(d.get('goal')).trim(),
            at = String(d.get('end')),
            minutes = Number(d.get('minutes')),
            from = Number(d.get('from')),
            to = Number(d.get('to'))
          preview([])
          if (!name || Date.parse(at) <= now || from >= to) {
            say('请填写目标、未来的截止时间和有效的每日空闲时段')
            return
          }
          const rows = propose(
            agenda.rows,
            { id: '', name, kind: '考试', at, minutes: 1, weeks: 1, place: '' },
            minutes,
            from,
            to,
            now
          )
          preview(rows)
          const total = rows.reduce((n, r) => n + r.minutes, 0)
          say(
            '可安排 ' +
              total +
              ' / ' +
              minutes +
              ' 分钟' +
              (total < minutes ? '，空闲不足，请调整时段或延后截止时间。' : '')
          )
        }}
      >
        <label>
          复习目标
          <input
            name="goal"
            defaultValue={current?.name}
            placeholder="如 高数期末"
            maxLength={85}
            required
          />
        </label>
        <label>
          截止时间
          <input
            type="datetime-local"
            name="end"
            defaultValue={
              current
                ? local(new Date(current.at))
                : local(new Date(now + 7 * 86400000)).slice(0, 10) + 'T22:00'
            }
            required
          />
        </label>
        <label>
          总分钟
          <input name="minutes" type="number" min={10} max={1200} defaultValue={90} required />
        </label>
        {['from', 'to'].map((v, i) => (
          <label key={v}>
            {i ? '结束时' : '开始时'}
            <input name={v} type="number" min={0} max={24} defaultValue={i ? 22 : 18} required />
          </label>
        ))}
        <button className="sv-primary">预览计划</button>
      </form>
      <p role="status">{msg}</p>
      {plan.map(r => (
        <div className="sv-item" key={r.id}>
          {agendaTime(r.at)} · {r.name} · {r.minutes} 分钟
        </div>
      ))}
      {!!plan.length && (
        <button
          className="sv-primary"
          onClick={() => {
            if (agenda.rows.length + plan.length > MAX_AGENDA_ROWS) {
              say('课表容量不足')
              return
            }
            if (Date.parse(plan[0].at) < Date.now()) {
              say('开始时间已过，请重新预览')
              preview([])
              return
            }
            set({ ...agenda, rows: [...agenda.rows, ...plan] })
            preview([])
            say('已加入课表')
          }}
        >
          加入课表
        </button>
      )}
      {!!pending.length && <h3>待复习 · {pending.length}</h3>}
      {pending.slice(0, 6).map(r => (
        <div className="sv-item" key={r.id}>
          <strong>{r.name}</strong>
          {agendaTime(r.at)} · {r.minutes} 分钟
          <button
            onClick={() => {
              set({
                ...agenda,
                rows: agenda.rows.map(x => (x.id === r.id ? { ...x, done: true } : x)),
              })
              preview([])
            }}
          >
            完成
          </button>
        </div>
      ))}
    </section>
  )
}
