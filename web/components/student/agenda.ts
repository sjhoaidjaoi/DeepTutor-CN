export type EventKind = '课程' | '作业' | '考试' | '复习'
export type EventRow = {
  id: string
  name: string
  kind: EventKind
  at: string
  minutes: number
  weeks: number
  place: string
  done?: boolean
}
export type Agenda = { rows: EventRow[]; seen: string[]; alerts: boolean }
export const emptyAgenda: Agenda = { rows: [], seen: [], alerts: false }
export function local(date: Date) {
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
export function occurrences(rows: EventRow[]) {
  return rows
    .flatMap(row =>
      Array.from({ length: row.weeks }, (_, i) => {
        const date = new Date(row.at)
        date.setDate(date.getDate() + 7 * i)
        return {
          ...row,
          at: local(date),
          key: row.id + '-' + i,
          start: +date,
          end: +date + row.minutes * 60000,
        }
      })
    )
    .sort((a, b) => a.start - b.start)
}
export function parseSchedule(text: string): EventRow[] {
  const lines = text
    .replace(/^\uFEFF/, '')
    .trim()
    .split(/\r?\n/)
  if (lines[0]?.startsWith('课程名,')) lines.shift()
  if (!lines.length || lines.length > 150) throw Error('请一次导入 1 至 150 条记录')
  return lines.map((line, index) => {
    const [name, date, time, m, w, place = '', ...more] = line.split(/[,，]/).map(x => x.trim())
    const at = date + 'T' + time
    if (
      !name ||
      name.length > 100 ||
      more.length ||
      !/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(at) ||
      !Number.isFinite(Date.parse(at)) ||
      local(new Date(at)) !== at ||
      !Number.isInteger(+m) ||
      +m < 1 ||
      +m > 600 ||
      !Number.isInteger(+w) ||
      +w < 1 ||
      +w > 30
    )
      throw Error('第 ' + (index + 1) + ' 条数据有误，请按模板填写')
    return { id: crypto.randomUUID(), name, kind: '课程', at, minutes: +m, weeks: +w, place }
  })
}
export function propose(
  rows: EventRow[],
  exam: EventRow,
  minutes: number,
  from: number,
  to: number,
  now: number
) {
  const busy = occurrences(rows.filter(x => !x.done)),
    limit = Date.parse(exam.at)
  const result: EventRow[] = []
  const day = new Date(now)
  for (let i = 0; i < 120 && minutes > 0; i++, day.setDate(day.getDate() + 1)) {
    day.setHours(from, 0, 0, 0)
    if (+day >= limit) break
    const finish = Math.min(+day + (to - from) * 3600000, limit)
    let cursor = Math.max(+day, Math.ceil(now / 900000) * 900000)
    while (minutes > 0 && cursor + Math.min(45, minutes) * 60000 <= finish) {
      const block = Math.min(45, minutes)
      const conflict = busy.find(x => x.start < cursor + block * 60000 && x.end > cursor)
      if (conflict) {
        cursor = conflict.end
        continue
      }
      result.push({
        id: crypto.randomUUID(),
        name: exam.name + ' · 复习',
        kind: '复习',
        at: local(new Date(cursor)),
        minutes: block,
        weeks: 1,
        place: '',
      })
      minutes -= block
      cursor += (block + 10) * 60000
      if (minutes <= 0 || block < 45) break
    }
  }
  return result
}
