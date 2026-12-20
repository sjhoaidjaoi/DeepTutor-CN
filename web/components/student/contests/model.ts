export type Contest = {
  id: string
  title: string
  url: string
  tags: string[]
  majors: string[]
  summary: string
  open?: string
  deadline?: string
  deadlineScope?: 'national' | 'campus'
  registrationStatus?: 'withdrawn' | 'unavailable'
  date?: string
  register?: string
  requirements?: string
  rules?: string
  result?: string
  format?: string
  organizer?: string
  location?: string
  published?: string
  resources?: string
  demo?: boolean
  personal?: boolean
}

export const REMINDERS = [
  ['news', '新竞赛'],
  ['open', '开放报名'],
  ['7', '截止前 7 天'],
  ['3', '截止前 3 天'],
  ['1', '截止前 1 天'],
  ['change', '规则或时间变更'],
  ['result', '结果公示'],
] as const
type Reminder = (typeof REMINDERS)[number][0]

export type Letter = { contest: string; title: string; text: string; time: number; read: boolean }
type Status = {
  facts: string
  result: string
  open?: string
  deadline?: string
  opened: boolean
  level: number
}
export type Preferences = {
  plans?: Record<string, { stage: string; done: string[]; note: string; date?: string; deadline?: string }>
  school: string
  major: string
  grade: string
  degree: string
  interests: string[]
  stars: string[]
  muted?: string[]
  personal: Contest[]
  reminders: Reminder[]
  browser: boolean
  mail: Letter[]
  tracked: Record<string, Status>
}
export const INITIAL: Preferences = {
  school: '',
  major: '',
  grade: '',
  degree: '',
  interests: [],
  stars: [],
  personal: [],
  reminders: REMINDERS.map(r => r[0]),
  browser: false,
  mail: [],
  tracked: {},
}

export function link(s?: string) {
  if (!s) return
  try {
    const url = new URL(s)
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href
  } catch {
    return
  }
}
const dayMs = 86400000
const bj = 8 * 3600000
export const chinaDay = (ms: number) => new Date(ms + bj).toISOString().slice(0, 10)
const dateOnly = (s: string) => /^\d{4}-\d\d-\d\d$/.test(s)

export function timeAt(value?: string, end = false): number | null {
  if (
    !value ||
    !/^\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d))?$/.test(value)
  )
    return null
  const date = value.slice(0, 10)
  const midnight = Date.parse(date + 'T00:00:00Z')
  if (!Number.isFinite(midnight) || new Date(midnight).toISOString().slice(0, 10) !== date)
    return null
  if (dateOnly(value)) return midnight - bj + (end ? dayMs - 1000 : 0)
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : null
}
export function stamp(s?: string) {
  const ms = timeAt(s)
  if (ms === null || !s) return '以当届通知为准'
  return dateOnly(s) ? s : new Date(ms + bj).toISOString().slice(0, 16).replace('T', ' ')
}
export function deadlineLabel(c: Contest, now: number) {
  if (c.registrationStatus === 'withdrawn') return '报名已撤回'
  if (c.registrationStatus === 'unavailable') return '报名入口已失效'
  const end = timeAt(c.deadline, true)
  const starts = timeAt(c.open)
  if (end !== null && now > end) return '已截止'
  if (starts !== null && now < starts) return '尚未开放'
  if (end === null) return '查看公告'
  const days = Math.floor((end + bj) / dayMs) - Math.floor((now + bj) / dayMs)
  if (!days) return '今日截止'
  return days + ' 天后截止'
}
/** A deadline alone cannot establish whether registration is already open. */
export function eventBadge(c: Contest, now: number, stale = false) {
  if (c.registrationStatus) return deadlineLabel(c, now)
  const finish = timeAt(c.date, true)
  if (finish !== null && finish < now) return '已结束'
  const remaining = deadlineLabel(c, now)
  if (remaining === '已截止') return '报名已截止'
  if (remaining === '尚未开放') return '即将报名'
  if (remaining === '查看公告' || remaining === '今日截止') return remaining
  return !stale && timeAt(c.open) !== null ? '报名中' : remaining
}

export function eventDate(c: Contest, news: boolean) {
  if (news && timeAt(c.published) !== null) return stamp(c.published) + ' 发布'
  if (c.registrationStatus === 'withdrawn') return '报名已撤回'
  if (timeAt(c.deadline) !== null) {
    const starts = !news && timeAt(c.open) !== null
    return (starts ? '报名 ' + stamp(c.open) + ' 至 ' : '报名截止 ') + stamp(c.deadline)
  }
  if (timeAt(c.date) !== null) return '比赛 ' + stamp(c.date)
  if (timeAt(c.open) !== null) return '开放报名 ' + stamp(c.open)
  return '时间以公告为准'
}

export function matches(c: Contest, p: Preferences): string[] {
  const major = p.major.trim().toLowerCase()
  const has = (a: string, b: string) => a.includes(b) || b.includes(a)
  const fit = c.majors.filter(m => major && m && has(m.toLowerCase(), major))
  const tags = c.tags.filter(t =>
    p.interests.some(i => i && t && has(i.toLowerCase(), t.toLowerCase()))
  )
  return [...new Set([...fit, ...tags, ...(!c.majors.length ? ['不限专业'] : [])])]
}

export function subscribed(c: Contest, p: Preferences) {
  const relevant = matches(c, p).some(reason => p.browser || reason !== '不限专业')
  return !c.demo && (p.stars.includes(c.id) || relevant || !!c.personal)
}

export function advance(
  p: Preferences,
  list: Contest[],
  now: number,
  complete = false,
  scheduled: ReadonlySet<string> = new Set()
): Preferences {
  const tracked = { ...p.tracked }
  const latest: Letter[] = []
  let changes = false
  // Only a refreshed, complete catalogue may retire old snapshots. Empty loading states cannot.
  if (complete) {
    const visible = new Set(list.map(c => 'entry:' + c.id))
    for (const id of Object.keys(tracked))
      if (!visible.has(id)) {
        delete tracked[id]
        changes = true
      }
  }
  const alert = (c: Contest, kind: Reminder, text: string) => {
    if (p.reminders.includes(kind) && !p.muted?.includes(c.id))
      latest.push({ contest: c.id, title: c.title, text, time: now, read: false })
  }
  for (const c of list) {
    // A broad audience alone does not subscribe every new student to all notices.
    if (!subscribed(c, p) && !scheduled.has(c.id)) continue
    const key = 'entry:' + c.id
    const prior = tracked[key]
    const start = c.registrationStatus ? null : timeAt(c.open)
    const end = c.registrationStatus ? null : timeAt(c.deadline, true)
    const current = end === null || end >= now
    const row: Status = {
      facts: JSON.stringify([
        c.title,
        c.open,
        c.deadline,
        c.date,
        c.rules,
        c.requirements,
        c.register,
        ...(c.registrationStatus || c.deadlineScope ? [c.registrationStatus, c.deadlineScope] : []),
        c.format,
        c.url,
        ...(c.location || c.organizer ? [c.location, c.organizer] : []),
      ]),
      result: c.result || '',
      open: c.open,
      deadline: c.deadline,
      opened: start !== null && now >= start,
      level: prior && prior.deadline === c.deadline ? prior.level : 0,
    }
    if (!prior) {
      if (current && !c.personal && !c.registrationStatus) alert(c, 'news', '发现相关竞赛')
    } else {
      if (row.facts !== prior.facts)
        alert(
          c,
          'change',
          c.registrationStatus === 'withdrawn'
            ? '报名已撤回，请查看关联课表'
            : '报名时间、规则或公告有变更，请核对原文'
        )
      if (row.result && prior.result !== row.result) alert(c, 'result', '竞赛结果有新公示')
      if (current && row.opened && (!prior.opened || row.open !== prior.open))
        alert(c, 'open', '公告所列报名时段已开始，请核对入口')
    }
    if (current && end !== null) {
      // A date-only notice expires at the end of the day, but reminders are due
      // at the start of the corresponding calendar day in China.
      const anchor = timeAt(c.deadline) ?? end
      const crossed = ([1, 3, 7] as const).find(n => now >= anchor - n * dayMs)
      if (crossed && (!row.level || row.level > crossed)) {
        row.level = crossed
        // When returning after several days, send only the closest enabled reminder.
        const n = ([1, 3, 7] as const).find(
          n =>
            n >= crossed &&
            (!prior || prior.deadline !== c.deadline || !prior.level || prior.level > n) &&
            p.reminders.includes(String(n) as Reminder)
        )
        if (n) alert(c, String(n) as Reminder, '报名即将截止 · ' + stamp(c.deadline))
      }
    }
    if (JSON.stringify(prior) !== JSON.stringify(row)) {
      tracked[key] = row
      changes = true
    }
  }
  if (!changes) return p
  return { ...p, tracked, mail: [...latest.reverse(), ...p.mail].slice(0, 100) }
}

const utc = (ms: number) => new Date(ms).toISOString().replace(/[-:]/g, '').slice(0, 15) + 'Z'
const clean = (s: string) =>
  s
    .replace(/\\/g, '\\\\')
    .replace(/\r\n?|\n/g, '\\n')
    .replace(/([;,])/g, '\\$1')
function fold(line: string) {
  let size = 0,
    out = ''
  const encoder = new TextEncoder()
  for (const char of line) {
    const length = encoder.encode(char).length
    if (size + length > 75) {
      out += '\r\n '
      size = 1
    }
    out += char
    size += length
  }
  return out
}

export function calendar(
  selection: Contest | Contest[],
  reminders: Reminder[],
  now: number,
  muted: string[] = []
) {
  const rows = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//DeepTutor-CN//Contests//ZH',
    'CALSCALE:GREGORIAN',
  ]
  for (const c of Array.isArray(selection) ? selection : [selection]) {
    for (const [field, label] of [
      ['open', '开放报名'],
      ['deadline', '报名截止'],
      ['date', '比赛'],
    ] as const) {
      if (field !== 'date' && c.registrationStatus === 'withdrawn') continue
      const s = c[field],
        ms = timeAt(s)
      if (!s || ms === null) continue
      const scope =
        field === 'deadline' && c.deadlineScope
          ? c.deadlineScope === 'national'
            ? '全国'
            : '校内'
          : ''
      const title = clean(c.title + ' · ' + scope + label)
      rows.push(
        'BEGIN:VEVENT',
        'UID:' + encodeURIComponent(c.id) + '-' + field + '@deeptutor.local',
        'DTSTAMP:' + utc(now),
        'SUMMARY:' + title
      )
      if (dateOnly(s)) {
        rows.push(
          'DTSTART;VALUE=DATE:' + s.replace(/-/g, ''),
          'DTEND;VALUE=DATE:' + chinaDay(ms + dayMs).replace(/-/g, '')
        )
      } else rows.push('DTSTART:' + utc(ms))
      if (link(c.url)) rows.push('URL:' + link(c.url))
      if (field === 'deadline' && !muted.includes(c.id)) {
        for (const n of ['7', '3', '1'] as const)
          if (reminders.includes(n))
            rows.push(
              'BEGIN:VALARM',
              'TRIGGER:-P' + n + 'D',
              'ACTION:DISPLAY',
              'DESCRIPTION:' + title,
              'END:VALARM'
            )
      }
      rows.push('END:VEVENT')
    }
  }
  if (!rows.includes('BEGIN:VEVENT')) return ''
  return [...rows, 'END:VCALENDAR', ''].map(fold).join('\r\n')
}
