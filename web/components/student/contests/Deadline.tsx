'use client'

import { useState, type Dispatch, type SetStateAction } from 'react'
import {
  agendaTime,
  deadlineConflicts,
  emptyAgenda,
  isAgendaDate,
  MAX_AGENDA_ROWS,
  type Agenda,
  type EventRow,
} from '../agenda'
import { useSection } from '../shared'
import { link, timeAt, type Contest } from './model'

type SaveAgenda = Dispatch<SetStateAction<Agenda>>

export function deadlineName(scope?: Contest['deadlineScope']) {
  if (scope === 'national') return '全国报名截止'
  if (scope === 'campus') return '校内报名截止'
  return '报名截止'
}

function sameTime(a: string, b: string) {
  return a === b || (!isAgendaDate(a) && !isAgendaDate(b) && Date.parse(a) === Date.parse(b))
}

export function deadlineChange(row: EventRow, contest?: Contest) {
  if (!row.contest || !contest || row.contest.id !== contest.id || contest.demo) return
  if (contest.registrationStatus === 'withdrawn') {
    if (row.contest.dismissed !== 'withdrawn')
      return { kind: 'withdrawn' as const, key: 'withdrawn' }
    return
  }
  const { deadline: at, deadlineScope: scope } = contest
  const restored = row.contest.dismissed === 'withdrawn'
  if (
    !at ||
    timeAt(at) === null ||
    (!restored && sameTime(at, row.contest.deadline) && scope === row.contest.scope)
  )
    return
  const key = JSON.stringify([isAgendaDate(at) ? at : Date.parse(at), scope])
  if (key !== row.contest.dismissed)
    return { kind: 'rescheduled' as const, key, at, scope, restored }
}

function Conflicts({ rows, at, excluding }: { rows: EventRow[]; at: string; excluding?: string }) {
  const conflicts = deadlineConflicts(rows, at, excluding)
  if (!conflicts.length) return <p className="sv-muted">当前课表未发现冲突。</p>
  return (
    <div>
      <p>{isAgendaDate(at) ? '当天已有安排，请预留报名时间。' : '此时课表已有安排。'}</p>
      <ul className="list-inside list-disc">
        {conflicts.map(row => (
          <li key={row.key}>
            {agendaTime(row.at)} · {row.name}
          </li>
        ))}
      </ul>
    </div>
  )
}

export function DeadlineChange({
  row,
  contest,
  agenda,
  set,
}: {
  row: EventRow
  contest: Contest
  agenda: Agenda
  set: SaveAgenda
}) {
  const change = deadlineChange(row, contest)
  if (!change || !row.contest) return null
  const association = row.contest
  const at = change.kind === 'rescheduled' ? change.at : undefined
  const old = association.deadline
  const manuallyEdited = !sameTime(row.at, old)
  const resolve = (keep: boolean) => {
    const next = keep
      ? { ...row, contest: { ...association, dismissed: change.key } }
      : change.kind === 'rescheduled'
        ? {
            ...row,
            at: change.at,
            contest: { id: association.id, deadline: change.at, scope: change.scope },
          }
        : undefined
    set(current => {
      if (!current.rows.includes(row)) return current
      return {
        ...current,
        rows: next
          ? current.rows.map(item => (item === row ? next : item))
          : current.rows.filter(item => item !== row),
        seen: keep ? current.seen : current.seen.filter(key => key !== row.id + '-0'),
      }
    })
  }
  const source = link(contest.url)
  return (
    <section className="sv-card" aria-label={row.name + ' · 报名变更'}>
      <h3>
        {row.name} ·{' '}
        {change.kind === 'withdrawn'
          ? '报名已撤回'
          : change.restored
            ? '报名已恢复'
            : '报名截止变更'}
      </h3>
      <p>
        原公告 · {deadlineName(association.scope)} {agendaTime(old)}
      </p>
      {manuallyEdited && <p>你已手动修改这项日程，当前课表时间为 {agendaTime(row.at)}。</p>}
      <p>
        最新公告 ·{' '}
        {change.kind === 'rescheduled'
          ? deadlineName(change.scope) + ' ' + agendaTime(change.at)
          : '报名已撤回'}
      </p>
      {at && <Conflicts rows={agenda.rows} at={at} excluding={row.id} />}
      <div className="sv-row">
        <button type="button" onClick={() => resolve(false)}>
          {at ? '更新课表' : '移除撤回日程'}
        </button>
        <button type="button" onClick={() => resolve(true)}>
          保留当前日程
        </button>
        {source && (
          <a href={source} target="_blank" rel="noopener noreferrer">
            核对最新公告
          </a>
        )}
      </div>
    </section>
  )
}

export function AddDeadline({ contest }: { contest: Contest }) {
  const [agenda, set] = useSection('schedule', emptyAgenda)
  const [draft, preview] = useState<EventRow>()
  const added = agenda.rows.find(row => row.contest?.id === contest.id)
  if (added)
    return (
      <>
        <p>
          <a href={'#schedule?day=' + encodeURIComponent(added.at)}>
            已加入课表 · {agendaTime(added.at)}
          </a>
        </p>
        <DeadlineChange row={added} contest={contest} agenda={agenda} set={set} />
      </>
    )
  const { deadline, deadlineScope: scope } = contest
  if (!deadline || timeAt(deadline) === null || contest.registrationStatus === 'withdrawn')
    return <p className="sv-muted">暂无可加入课表的报名截止时间。</p>
  const candidate: EventRow = {
    id: 'contest-deadline:' + contest.id,
    name: contest.title,
    kind: '报名截止',
    at: deadline,
    minutes: 0,
    weeks: 1,
    place: '',
    contest: { id: contest.id, deadline, scope },
  }
  if (!draft)
    return (
      <button type="button" onClick={() => preview(candidate)}>
        加入课表
      </button>
    )
  const changed = !sameTime(draft.at, deadline) || draft.contest?.scope !== scope
  const source = link(contest.url)
  const signup = !contest.registrationStatus && link(contest.register)
  const full = agenda.rows.length >= MAX_AGENDA_ROWS
  return (
    <section className="sv-card" aria-label="预览报名截止">
      <h3>预览报名截止</h3>
      <p>
        {deadlineName(draft.contest?.scope)} · {agendaTime(draft.at)}
        {!isAgendaDate(draft.at) && '（本地时间）'}
      </p>
      {!scope && !contest.personal && <p className="sv-muted">截止范围请核对原公告。</p>}
      <Conflicts rows={agenda.rows} at={draft.at} />
      <div className="sv-row">
        {source && (
          <a href={source} target="_blank" rel="noopener noreferrer">
            查看原公告
          </a>
        )}
        {signup ? (
          <a href={signup} target="_blank" rel="noopener noreferrer">
            官方报名平台
          </a>
        ) : (
          <span className="sv-muted">
            {contest.registrationStatus ? '报名入口已失效' : '暂无官方报名入口'}
          </span>
        )}
      </div>
      {changed && <p role="status">公告已更新，请重新预览。</p>}
      {full && <p role="status">日程已满，请先清理旧记录。</p>}
      <div className="sv-row">
        {changed ? (
          <button type="button" onClick={() => preview(candidate)}>
            重新预览
          </button>
        ) : (
          <button
            type="button"
            className="sv-primary"
            disabled={full}
            onClick={() => {
              set(current =>
                current.rows.length >= MAX_AGENDA_ROWS ||
                current.rows.some(row => row.contest?.id === contest.id)
                  ? current
                  : { ...current, rows: [...current.rows, draft] }
              )
              preview(undefined)
            }}
          >
            确认加入课表
          </button>
        )}
        <button type="button" onClick={() => preview(undefined)}>
          取消加入
        </button>
      </div>
    </section>
  )
}
