'use client'

import { useState } from 'react'
import { chinaDay, matches, timeAt, type Contest, type Preferences } from './model'
import type { Save } from './Settings'
import { useSection } from '../shared'
import { emptyAgenda, MAX_AGENDA_ROWS, propose, agendaTime, type EventRow } from '../agenda'

export function rankContest(c: Contest, p: Preferences, now: number) {
  const expired = [c.deadline,c.date].some(at => (timeAt(at,true) ?? Infinity) < now)
  const penalty = c.registrationStatus ? 100 : expired ? 60 : 0
  const affinity = matches(c,p).filter(x => x !== '不限专业').length
  const tracking = p.plans?.['entry:'+c.id]
  return penalty + (tracking ? 0 : p.stars.includes(c.id) ? 4 : 8) +
    (affinity ? 4 - Math.min(4,affinity) : 5) + Number(!c.deadline)
}

export function prepDates(c: Contest, now: number) {
  const milestones = [
    ['rules','核对资格与校内通知',c.deadline,7],
    ['files','检查报名材料和回执',c.deadline,1],
    ['mock','分工联练与模拟提交',c.date,7],
    ['final','检查作品与参赛设备',c.date,1],
  ] as const
  const today = chinaDay(now)
  return milestones.map(([id,label,target,days]) => {
    const t = timeAt(target, true)
    const due = t === null ? '' : chinaDay(t - days * 86400000)
    return { id, label, day: t === null || t < now ? '' : due < today ? today : due }
  })
}

type Task = ReturnType<typeof prepDates>[number]

export type RoadmapStage = {
  id: string
  label: string
  minutes: number
  ratio: number
}

const ROADMAP_STAGES: RoadmapStage[] = [
  { id: 'lit', label: '文献调研与选题定稿', minutes: 60, ratio: 0.2 },
  { id: 'exp', label: '方法设计与实验复现', minutes: 90, ratio: 0.5 },
  { id: 'write', label: '论文写作与图表排版', minutes: 90, ratio: 0.8 },
  { id: 'mock', label: '模拟提交与答辩冲刺', minutes: 60, ratio: 0.95 },
]

export function buildContestRoadmap(
  c: Contest,
  existingRows: EventRow[],
  fromHour = 18,
  toHour = 22,
  now = Date.now()
): EventRow[] {
  const endTs = timeAt(c.date, true) ?? timeAt(c.deadline, true)
  if (endTs === null || endTs <= now || fromHour >= toHour) return []
  const occupied = [...existingRows]
  const out: EventRow[] = []
  const span = Math.max(86400000, endTs - now)

  for (const stage of ROADMAP_STAGES) {
    const stageTarget = Math.min(endTs, now + Math.max(86400000, Math.round(span * stage.ratio)))
    const deadlineAt = new Date(stageTarget)
    const examProxy: EventRow = {
      id: '',
      name: c.title + ' · ' + stage.label,
      kind: '考试',
      at: new Date(+deadlineAt - deadlineAt.getTimezoneOffset() * 60000).toISOString().slice(0, 16),
      minutes: 1,
      weeks: 1,
      place: '',
    }
    const slots = propose(occupied, examProxy, stage.minutes, fromHour, toHour, now)
    slots.forEach((slot, idx) => {
      const row: EventRow = {
        ...slot,
        id: `roadmap:${c.id}:${stage.id}:${idx}`,
        name: `${c.title} · ${stage.label}`,
      }
      out.push(row)
      occupied.push(row)
    })
  }
  return out
}

function RoadmapCalendar({ c, now }: { c: Contest; now: number }) {
  const [agenda, save] = useSection('schedule', emptyAgenda)
  const [fromHour, setFromHour] = useState(18)
  const [toHour, setToHour] = useState(22)
  const [preview, setPreview] = useState<EventRow[]>([])
  const [msg, setMsg] = useState('')

  const already = agenda.rows.some(r => r.id.startsWith(`roadmap:${c.id}:`))
  return (
    <details className="sv-card" style={{ padding: 12 }}>
      <summary style={{ cursor: 'pointer', fontWeight: 500 }}>
        科研 / 学科智能备赛路线（避开课表空闲落表）
      </summary>
      <div className="sv-stack" style={{ gap: 8, marginTop: 10 }}>
        <p className="sv-muted">
          按「文献调研 → 实验复现 → 论文排版 → 模拟冲刺」倒排阶段，自动读取并避开已导入的课表与考试时段。
        </p>
        <div className="sv-row">
          <label>
            每日空闲开始时
            <input
              type="number"
              min={6}
              max={23}
              value={fromHour}
              onChange={e => setFromHour(Number(e.target.value))}
              style={{ width: 68 }}
            />
          </label>
          <label>
            结束时
            <input
              type="number"
              min={7}
              max={24}
              value={toHour}
              onChange={e => setToHour(Number(e.target.value))}
              style={{ width: 68 }}
            />
          </label>
          <button
            type="button"
            onClick={() => {
              const rows = buildContestRoadmap(c, agenda.rows, fromHour, toHour, now)
              setPreview(rows)
              setMsg(rows.length ? `已避开已有日程，生成 ${rows.length} 个备赛时段。` : '当前空闲时段不足或比赛已截止。')
            }}
          >
            预览备赛时段
          </button>
          <button
            type="button"
            className="sv-primary"
            disabled={!preview.length || already}
            onClick={() => {
              save(prev => {
                const add = preview.filter(row => !prev.rows.some(x => x.id === row.id))
                if (!add.length || prev.rows.length + add.length > MAX_AGENDA_ROWS) return prev
                return { ...prev, rows: [...prev.rows, ...add] }
              })
              setMsg('已写入课表备赛路线。')
            }}
          >
            {already ? '备赛路线已落表' : '一键写入课表'}
          </button>
        </div>
        {msg && <p role="status" className="sv-muted">{msg}</p>}
        {preview.length > 0 && (
          <ul style={{ paddingLeft: 18, fontSize: 12, display: 'grid', gap: 4 }}>
            {preview.slice(0, 12).map(row => (
              <li key={row.id}>
                {agendaTime(row.at)} · {row.name}（{row.minutes} 分钟）
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  )
}

function PlanCalendar({ c, tasks }: { c: Contest; tasks: Task[] }) {
  const [agenda, save] = useSection('schedule', emptyAgenda)
  const rows: EventRow[] = tasks.filter(t => !!t.day).map(t => ({
    id:'prep:' + c.id + ':' + t.id, kind:'复习', name:c.title + ' · ' + t.label,
    at:t.day, minutes:0, weeks:1, place:'',
  }))
  const todo = rows.filter(t => !agenda.rows.some(r=>r.id===t.id))
  const full = agenda.rows.length + todo.length > MAX_AGENDA_ROWS
  if (!rows.length) return null
  return (
    <div className="sv-row">
      <button type="button" disabled={full || !todo.length} onClick={() => save(prev => {
        const add = todo.filter(t => !prev.rows.some(r=>r.id===t.id))
        if (!add.length || prev.rows.length + add.length > MAX_AGENDA_ROWS) return prev
        return { ...prev, rows: [...prev.rows,...add] }
      })}>{full ? '课表空间不足' : todo.length ? '写入 '+todo.length+' 项备赛日程' : '备赛日程已加入'}</button>
      <a href="#schedule">查看课表</a>
      <small>仅添加缺少的日期提醒，后续变更请在课表单独调整。</small>
    </div>
  )
}

export function RacePlan({ c, state, set, now, calendar=false, stale=false }: {
  c: Contest; state: Preferences; set: Save; now: number; calendar?: boolean; stale?: boolean
}) {
  const key = 'entry:'+c.id
  const row = state.plans?.[key]
  const [confirm, ask] = useState(false)
  const unavailable = !!c.registrationStatus || stale
  const ended = (timeAt(c.date,true) ?? Infinity) < now
  const changed = row && (row.deadline !== c.deadline || row.date !== c.date)
  if (!row)
    return (
      <button type="button" onClick={() => set(prev => {
        if (prev.plans?.[key]) return prev
        return { ...prev, plans:{ ...prev.plans, [key]:{
          stage:'关注中', done:[], date:c.date, deadline:c.deadline, note:'',
        } } }
      })}>开始跟进</button>
    )
  const tasks = prepDates(c, now)
  function update(patch: Partial<NonNullable<Preferences['plans']>[string]>) {
    set(prev => {
      const current = prev.plans?.[key]
      return current ? {...prev, plans:{...prev.plans,[key]:{...current,...patch}}} : prev
    })
  }
  return (
    <section className="sv-card space-y-2" aria-label="我的备赛清单">
      <h3>我的备赛清单 · {row.done.length} / {tasks.length}</h3>
      <p className="sv-muted">报名进度由自己记录。勾选任务不会向主办方提交任何内容。</p>
      {unavailable && <p role="status">报名信息已变化或需要重新确认，请先核对公告。</p>}
      {changed && (
        <div className="sv-row">
          <p>官方时间有变化，请核对上面的日期。原有日程保留。</p>
          <button type="button" disabled={unavailable} onClick={() => update({ deadline:c.deadline,date:c.date })}>按新日期调整清单</button>
        </div>
      )}
      <label>个人报名进度
        <select value={row.stage} onChange={e => update({stage:e.target.value})}>
          {['关注中','准备材料','已报名','已参赛','已结束','暂缓'].map(s => <option key={s}>{s}</option>)}
        </select>
      </label>
      {tasks.map(t => (
        <label key={t.id} className="flex flex-wrap items-center gap-2">
          <input type="checkbox" checked={row.done.includes(t.id)} onChange={e =>
            update({done:e.target.checked ? [...row.done,t.id] : row.done.filter(id=>id!==t.id)})} />
          {t.label}
          {!changed && !unavailable && !ended && t.day && <small>建议 {t.day}</small>}
        </label>
      ))}
      <label className="block">分工与备忘
        <textarea maxLength={400} rows={2} className="w-full" value={row.note} onChange={e => update({note:e.target.value})} />
      </label>
      {!changed && !unavailable && !ended && calendar && (
        <>
          <PlanCalendar c={c} tasks={tasks.filter(t=>!row.done.includes(t.id))} />
          <RoadmapCalendar c={c} now={now} />
        </>
      )}
      {confirm ? (
        <div className="sv-row">
          <span>清除个人进度和备忘，保留课表及收藏。</span>
          <button type="button" onClick={() => {
            ask(false)
            set(prev => {
              const plans = {...prev.plans}
              delete plans[key]
              return {...prev,plans}
            })
          }}>确认停止跟进</button>
          <button type="button" onClick={()=>ask(false)}>取消</button>
        </div>
      ) : <button type="button" onClick={()=>ask(true)}>停止跟进</button>}
    </section>
  )
}
