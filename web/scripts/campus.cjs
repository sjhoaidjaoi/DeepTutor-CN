// Isolated, temporary browser. Only timetable cells leave the page.
const { chromium } = require('playwright')
const schools = require('../components/student/schools.json')
function readSchedule() {
  if (document.querySelector('input[type=password]')?.getClientRects().length) return
  for (const table of document.querySelectorAll('table')) {
    if (
      !table.getClientRects().length ||
      table.querySelector('table,input[type=password]') ||
      table.rows.length > 300
    )
      continue
    const lines = [],
      busy = []
    let started = false
    for (const row of table.rows) {
      if (!row.getClientRects().length) continue
      const line = []
      let j = 0
      for (const cell of row.cells) {
        if (!cell.getClientRects().length) continue
        while (busy[j] > lines.length) j++
        if (j + cell.colSpan > 48) return
        const text = cell.innerText.trim().slice(0, 1000)
        line[j] = text.replace(/^(星期|周|礼拜)([一二三四五六日天])(?:\s.*)?$/s, '$1$2')
        for (let k = 0; k < cell.colSpan; k++) busy[j + k] = lines.length + cell.rowSpan
        j += cell.colSpan
      }
      if (!started)
        started =
          line.filter(x => /^(星期|周|礼拜)[一二三四五六日天]$/.test(x)).length >= 2 ||
          (line.some(x => /^课程(名称|名)?$/.test(x)) &&
            line.some(x => /星期|周几/.test(x)) &&
            line.some(x => /节次|开始节/.test(x)))
      if (started) lines.push(Array.from(line, x => x || ''))
    }
    if (!lines.length) continue
    const days = lines[0]
      .map((v, i) => (/^(星期|周|礼拜)[一二三四五六日天]$/.test(v) ? i : -1))
      .filter(i => i >= 0)
    if (days.length >= 2) {
      if (
        !lines.slice(1).some(row => days.some(i => row[i] && /[\u4e00-\u9fffA-Za-z]/.test(row[i])))
      )
        continue
    } else {
      const fields = lines[0]
        .map((v, i) =>
          /^(课程名称|课程名|课程|星期|上课星期|周几|节次|开始节|结束节|上课节次|周次|上课周次|教学周|教室|地点|上课地点|场地)$/.test(
            v
          )
            ? i
            : -1
        )
        .filter(i => i >= 0)
      return lines
        .filter((_, i) => i === 0 || fields.some(j => lines[i][j]))
        .map(row => fields.map(i => row[i] || ''))
    }
    if (
      lines.length > 1 &&
      lines
        .slice(1)
        .some(row => row.some(x => /周|节/.test(x) || /^\d{1,2}([-~]\d{1,2})?$/.test(x)))
    )
      return lines
  }
}
async function run(school) {
  if (!school) throw Error()
  let browser
  for (const channel of ['chrome', 'msedge']) {
    try {
      browser = await chromium.launch({
        channel,
        headless: false,
        timeout: 12000,
        chromiumSandbox: true,
      })
      break
    } catch {}
  }
  if (!browser) throw Error()
  let stopped = false
  const close = async () => {
    stopped = true
    await browser.close().catch(() => {})
  }
  const timer = setTimeout(close, 300000)
  process.stdin.resume()
  process.stdin.once('end', close)
  process.stdin.once('data', close)
  try {
    const context = await browser.newContext({
      acceptDownloads: false,
      viewport: null,
      locale: 'zh-CN',
    })
    const page = await context.newPage()
    await page.goto(school.url, { waitUntil: 'commit', timeout: 30000 })
    const previous = new WeakMap()
    let followed = false
    while (!stopped && context.pages().length) {
      for (const tab of context.pages().reverse())
        for (const frame of tab.frames()) {
          if (!frame.url().startsWith('https://')) continue
          const host = new URL(frame.url()).hostname
          if (host !== school.domain && !host.endsWith('.' + school.domain)) continue
          const grid = await frame.evaluate(readSchedule).catch(() => null)
          if (!grid) {
            previous.delete(frame)
            if (!followed && !await frame.locator('input[type=password]:visible').count().catch(()=>1)) {
              const link = frame.locator('a:visible,button:visible,[role=menuitem]:visible')
                .filter({hasText: /^\s*(个人课表|我的课表|学生个人课表|学生课表查询|个人课表查询)\s*$/})
              if (await link.count().catch(()=>0) === 1) {
                followed = true
                await link.click({timeout:2000}).catch(()=>{})
              }
            }
            continue
          }
          const data = JSON.stringify(grid)
          if (data.length > 70000) continue
          if (previous.get(frame) === data) {
            process.stdout.write(data + '\n')
            return
          }
          previous.set(frame, data)
        }
      await new Promise(resolve => setTimeout(resolve, 1200))
    }
  } finally {
    clearTimeout(timer)
    await close()
    process.stdin.pause()
  }
}
module.exports = { readSchedule }
if (require.main === module)
  run(schools.find(s => s.domain === process.argv[2])).catch(() => {
    process.exitCode = 1
  })
