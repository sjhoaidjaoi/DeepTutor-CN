// Run from web with "node tests/e2e/daily-review.cjs" against the local classroom build.
// Review data and all answer writes are intercepted in the isolated browser context.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { existsSync } = require('node:fs')

const origin = 'http://127.0.0.1:19066'
const home = origin + '/learning/practice?dt_workspace='
const root = '/api/question-notebook/practice/'
const fixture = {
  entry: {
    id: 701,
    question: '机会成本指的是什么？',
    question_type: 'single_choice',
    options: { A: '放弃的最佳替代方案的价值', B: '已经发生的支出' },
    correct_answer: 'A',
    explanation: '这是参考解析',
  },
  state: { version: 1, review_count: 0, is_mistake: true, due_at: 100 },
  content_workspace_id: 'review-source',
}
async function run(page) {
  const errors = []
  const requests = []
  let due = 26
  let fail = false
  let empty = false
  page.setDefaultTimeout(9000)
  page.on('pageerror', e => errors.push(e.message))
  await page.route(origin + root + '**', async route => {
    const url = new URL(route.request().url())
    const path = url.pathname.slice(root.length)
    if (path === 'cn/v1/student/next')
      return route.fulfill({
        json: { drafts: 2, revisions: 1, deadline: { at: '2027-04-01', name: '课程作业' } },
      })
    if (path.startsWith('cn/')) return route.continue()
    if (path === 'summary')
      return route.fulfill({
        json: {
          due,
          total: 52,
          reviewed_today: 26 - due,
          overdue: 0,
          mistakes: 4,
          next_due_at: null,
          timezone: 'UTC',
          day_end: 1,
        },
      })
    if (path === 'analytics')
      return route.fulfill({
        json: {
          timezone: 'UTC',
          days: 30,
          totals: { questions: 1, mistakes: 0, reviews: 1 },
          start_date: '2026-12-01',
          end_date: '2026-12-30',
          updated_at: 1798588800,
          daily: Array.from({ length: 30 }, (_, i) => ({
            date: '2026-12-' + String(i + 1).padStart(2, '0'),
            questions: Number(i === 0),
            mistakes: 0,
            reviews: Number(i === 2),
          })),
          sources: [],
        },
      })
    requests.push(path)
    if (path === 'queue') {
      if (fail) return route.fulfill({ status: 503, json: { detail: 'offline' } })
      if (empty) due = 0
      return route.fulfill({ json: empty ? [] : [fixture] })
    }
    if (url.searchParams.get('dt_workspace') !== 'review-source')
      errors.push('Incorrect source workspace: ' + path)
    if (path === 'questions/701') return route.fulfill({ json: fixture })
    if (path === 'questions/701/review') {
      due--
      await new Promise(resolve => setTimeout(resolve, 300))
      return route.fulfill({
        json: { due_at: 200, correct: true, rating: 'good', is_mistake: false },
      })
    }
    errors.push('Unexpected request: ' + path)
    await route.abort()
  })
  await page.goto(home)
  const nav = page.getByRole('navigation', { name: '接下来做什么' })
  const start = nav.getByRole('button', { name: '开始今日复习' })
  const button = name => page.getByRole('button', { name, exact: true })
  const panel = page.locator('dialog[open]')
  const focused = locator => locator.evaluate(el => document.activeElement === el)
  const noOverflow = async locator =>
    assert(
      await locator.evaluate(
        el =>
          el.scrollWidth <= el.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth
      )
    )
  await nav.getByText(/到期 26 题，本组最多 20 题/).waitFor()
  await nav.getByText('课程作业').waitFor()
  for (const width of [1440, 390, 360]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 800 })
    await noOverflow(nav)
    const bounds = await start.boundingBox()
    assert(bounds && bounds.y + bounds.height <= 800)
  }
  assert.deepEqual(requests, [])
  await start.press('Enter')
  const prompt = panel.getByRole('heading', { name: fixture.entry.question })
  await prompt.waitFor()
  assert(await focused(prompt))
  assert.equal(await panel.getByText('这是参考解析').count(), 0)
  assert.deepEqual(requests, ['queue', 'questions/701'])
  await noOverflow(panel)
  await button('我已掌握').click()
  await page.keyboard.press('Escape')
  await panel.getByRole('heading', { name: '本组练习已完成' }).waitFor()
  await panel.getByRole('button', { name: '返回练习' }).last().click()
  await nav.getByText(/到期 25 题/).waitFor()
  assert(await focused(start))
  assert.equal(requests.filter(r => r.endsWith('/review')).length, 1)
  console.log(
    'PASS: one action, three viewport widths, source workspace, save guard, focus and refreshed count'
  )
  const trigger = button('题库与今日复习')
  await trigger.click()
  await panel.getByRole('link', { name: /管理题库/ }).waitFor()
  assert.equal(await panel.locator('h1').count(), 0)
  await noOverflow(panel)
  const bankStart = panel.getByRole('button', { name: '开始今日复习' })
  await bankStart.click()
  await prompt.waitFor()
  assert.equal(requests.filter(r => r === 'questions/701').length, 2)
  await page.keyboard.press('Escape')
  await bankStart.waitFor()
  assert(await focused(bankStart))
  await page.keyboard.press('Escape')
  await panel.waitFor({ state: 'hidden' })
  assert(await focused(trigger))
  console.log(
    'PASS: compact question bank, one session per launch, Escape returns to the original control'
  )
  fail = true
  await start.click()
  await nav.getByText('复习题目加载失败').waitFor()
  fail = false
  empty = true
  await nav.getByRole('button', { name: '重试' }).click()
  await nav.getByText(/今天的复习已完成/).waitFor()
  assert.equal(await panel.count(), 0)
  assert.equal(requests.filter(r => r === 'questions/701').length, 2)
  assert.deepEqual(errors, [])
  console.log('PASS: offline retry and stale queue do not open a blank question')
}
;(async () => {
  const browser = await chromium.launch(
    existsSync(chromium.executablePath()) ? {} : { channel: 'msedge' }
  )
  try {
    await run(await browser.newPage({ serviceWorkers: 'block' }))
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exitCode = 1
})
