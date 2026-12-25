import { local, parseSchedule, type EventRow } from './agenda'

export const bells = '08:00 08:55 10:00 10:55 14:00 14:55 16:00 16:55 19:00 19:55 20:50'
type Grid = string[][]
export function tableText(raw: string): Grid {
  if (raw.length > 2000000) throw Error('请只复制课表区域')
  if (/<table[\s>]/i.test(raw)) {
    const template = document.createElement('template')
    template.innerHTML = raw
    const grid: Grid = [],
      occupied = new Map<number, number>()
    for (const row of Array.from(template.content.querySelectorAll('tr'))) {
      const i = grid.length
      if (i >= 600) throw Error('表格过长')
      // Insert placeholders for columns occupied by a previous merged cell.
      const line: string[] = []
      let col = 0
      for (const cell of Array.from(row.cells)) {
        while ((occupied.get(col) ?? 0) > i) col++
        const width = cell.colSpan
        if (col + width > 100) throw Error('表格过宽')
        cell.querySelectorAll('br,div,p').forEach(el => el.after('\n'))
        line[col] = (cell.textContent || '').trim()
        for (let j = 0; j < width; j++) occupied.set(col + j, i + cell.rowSpan)
        col += width
      }
      grid.push(line)
    }
    return grid
  }
  const sep = raw.includes('\t') ? '\t' : raw.includes(',') ? ',' : '，'
  const grid: Grid = [[]]
  let field = '',
    quoted = false
  const text = raw.replace(/\r\n?/g, '\n').trim()
  for (let i = 0; i <= text.length; i++) {
    const c = text[i]
    if (c === '"' && (quoted || !field)) {
      if (quoted && text[i + 1] === '"') {
        field += '"'
        i++
      } else quoted = !quoted
    } else if (!quoted && (c === sep || c === '\n' || !c)) {
      const line = grid[grid.length - 1]
      if (line.length >= 100 || grid.length > 600) throw Error('请只选择课表区域')
      line.push(field.trim())
      field = ''
      if (c === '\n') grid.push([])
    } else field += c
  }
  if (quoted) throw Error('表格引号不完整')
  return grid
}

export async function readTable(file: File) {
  if (file.size > 2000000) throw Error('文件超过 2 MB，请复制课表区域')
  if (/\.xlsx$/i.test(file.name)) {
    const { Workbook } = await import('exceljs')
    const book = new Workbook()
    await book.xlsx.load(await file.arrayBuffer())
    const sheet = book.worksheets[0]
    if (!sheet || sheet.rowCount > 600 || sheet.columnCount > 100)
      throw Error('请将课表单独放在第一张工作表')
    const grid: Grid = []
    sheet.eachRow(row => {
      const line: string[] = []
      row.eachCell((cell, col) => {
        if (!cell.isMerged || cell.master === cell) line[col - 1] = cell.text.trim()
      })
      grid.push(line)
    })
    return grid
  }
  const bytes = await file.arrayBuffer()
  let text = new TextDecoder().decode(bytes)
  if (text.includes('\uFFFD')) text = new TextDecoder('gb18030').decode(bytes)
  return tableText(text)
}

function weekday(s = '') {
  const v = s.replace(/^(?:星期|周|礼拜)/, '').replace('天', '日')
  return /^[1-7]$/.test(v) ? +v : /^[一二三四五六日]$/.test(v) ? '一二三四五六日'.indexOf(v) + 1 : 0
}
function weeksOf(s: string) {
  const values = new Set<number>()
  const clean = s.replace(/[第周()（）\s]/g, '').replace(/[-~～至—]/g, '-')
  for (const item of clean.split(/[,，、]/)) {
    const m = item.match(/^(\d+)(?:-(\d+))?([单双]?)$/)
    if (!m || +m[1] < 1 || +(m[2] || m[1]) > 30 || +(m[2] || m[1]) < +m[1])
      throw Error('周次应为 1–30 周内的范围')
    for (let n = +m[1]; n <= +(m[2] || m[1]); n++)
      if (!m[3] || n % 2 === (m[3] === '单' ? 1 : 0)) values.add(n)
  }
  if (!values.size) throw Error('周次为空')
  return [...values].sort((a, b) => a - b)
}
export function recognize(
  grid: Grid,
  monday: string,
  times = bells,
  duration = 45,
  defaultWeeks = '1-16'
) {
  const rows: EventRow[] = [],
    warnings: string[] = []
  const first = grid.find(line => line.some(Boolean)) || []
  if (first[1] === '首次日期' || /^\d{4}-\d\d-\d\d$/.test(first[1])) {
    return {
      rows: parseSchedule(
        grid
          .filter(line => line.some(Boolean))
          .map(line => line.join(','))
          .join('\n')
      ),
      warnings,
    }
  }
  const base = new Date(monday + 'T00:00')
  if (base.getDay() !== 1) throw Error('请选择开学第一周的周一')
  const starts = times
    .trim()
    .split(/[，,\s]+/)
    .map(x => {
      if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(x)) throw Error('节次时间请用 08:00 格式')
      return +x.slice(0, 2) * 60 + +x.slice(3)
    })
  if (
    !Number.isInteger(duration) ||
    duration < 1 ||
    duration > 180 ||
    starts.some((t, i) => i && t < starts[i - 1] + duration)
  )
    throw Error('请检查每节时长及上课时间的先后顺序')
  const h = grid.findIndex(
    line =>
      (line.some(x => /^课程(名称|名)?$/.test(x)) && line.some(x => /星期|周几|上课日/.test(x))) ||
      line.filter(x => /^(星期|周|礼拜)/.test(x) && weekday(x)).length >= 2
  )
  if (h < 0) throw Error('未找到星期表头。请复制含星期、节次的周课表，或使用下方模板。')
  const head = grid[h],
    col = (r: RegExp) => head.findIndex(x => r.test(x))
  const title = col(/^课程(名称|名)?$/),
    dayCol = col(/^(上课)?(星期|周几|日)$/),
    period = col(/节次|上课节|开始节/),
    end = col(/结束节/),
    week = col(/周次|上课周|教学周/),
    place = col(/教室|地点|场地/)
  const list = title >= 0 && dayCol >= 0
  if (list && period < 0) throw Error('缺少节次列')
  let lastPeriod = ''
  for (let i = h + 1; i < grid.length; i++) {
    const line = grid[i]
    if (!line.some(Boolean)) continue
    const slots = list ? [title] : head.map((x, j) => (weekday(x) ? j : -1)).filter(j => j >= 0)
    if (!list)
      lastPeriod = line.slice(0, slots[0]).find(x => /^(第)?\d{1,2}([节\-~至、,]|$)/.test(x)) || ''
    for (const j of slots) {
      const cell = line[j]
      if (!cell || /^(无|休息|[-—]+)$/.test(cell)) continue
      try {
        const day = weekday(list ? line[dayCol] : head[j])
        const inline = cell.match(/(?:第|\[|\()?\s*(\d{1,2}[-~至,，、]\d{1,2})\s*节[\])]?/)
        const section = list
          ? line[period] + (line[end] ? '-' + line[end] : '')
          : inline?.[1] || lastPeriod
        const match = section.match(/^第?\s*(\d{1,2})(?:\s*[-~至,，、]\s*(\d{1,2}))?\s*节?$/)
        if (!day || !match) throw Error('星期或节次不明确')
        const a = +match[1],
          b = +(match[2] || a)
        const minutes = starts[b - 1] - starts[a - 1] + duration
        if (!Number.isFinite(minutes) || minutes <= 0 || minutes > 600)
          throw Error('请检查节次时间')
        const clean = cell
          .replace(inline?.[0] || '', ' ')
          .replace(/[（(]\s*[）)]/g, '')
          .replace(/\s*【[^】]+】/g, '\n')
        const ranges = [
          ...clean.matchAll(
            /(?:第)?\d+(?:[-~至～—]\d+)?(?:[,，、]\d+(?:[-~至～—]\d+)?)*周(?:[（(]?[单双]周?[)）]?)?/g
          ),
        ]
        if (!list && ranges.length > 1) throw Error('同格有多个周次，请拆分为多行')
        const parts = clean
          .replace(ranges[0]?.[0] || '', '\n')
          .split(/[\n/;；]+/)
          .map(x => x.trim())
          .filter(Boolean)
        const name = list ? cell : parts[0]
        const labeled = parts.find(x => /^(上课地点|地点|教室|场地)[：:]/.test(x))
        const room = list
          ? line[place] || ''
          : labeled
            ? labeled.replace(/^[^：:]+[：:]\s*/, '')
            : parts.length > 1
              ? parts.find(
                  x => /楼|室|馆|\d{3}/.test(x) && x !== name && !/学号|课程号|教师/.test(x)
                ) || ''
              : ''
        if (!name || name.length > 100 || room.length > 60) throw Error('请核对课程名和地点')
        const range = list ? line[week] : ranges[0]?.[0]
        if (!range) warnings.push('第 ' + (i + 1) + ' 行 ' + name + ' 使用默认周次')
        const dates = weeksOf(range || defaultWeeks)
        let prev = 0
        for (const n of dates) {
          if (n === prev + 1 && prev) rows[rows.length - 1].weeks++
          else {
            const date = new Date(base)
            date.setDate(date.getDate() + (n - 1) * 7 + day - 1)
            date.setMinutes(starts[a - 1])
            rows.push({
              name,
              place: room,
              at: local(date),
              kind: '课程',
              id: crypto.randomUUID(),
              minutes,
              weeks: 1,
            })
          }
          prev = n
        }
      } catch (e) {
        warnings.push(
          '已跳过第 ' + (i + 1) + ' 行「' + cell.slice(0, 20) + '」' + (e as Error).message
        )
      }
      if (rows.length > 500) throw Error('课程过多，请分批导入')
    }
  }
  if (!rows.length && !warnings.length) throw Error('表格中没有找到课程')
  return { rows, warnings }
}
