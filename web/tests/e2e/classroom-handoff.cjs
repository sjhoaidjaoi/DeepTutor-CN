// Run from web with "node tests/e2e/classroom-handoff.cjs" after starting the local
// classroom build. Requires one active course. Fixtures live in this browser only.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { existsSync } = require('node:fs')

const origin = 'http://127.0.0.1:19066'
const home = origin + '/learning/practice?dt_workspace='
const api = origin + '/api/question-notebook/practice/cn/v1'
const digest = 'd'.repeat(64)
const links = [1, 2, 3].map(page => ({
  id: String(page).repeat(32),
  kb: 'classroom-test',
  filename: '离线走查.pdf',
  page,
  digest,
  doubt_id: '',
}))

async function run(page) {
  const errors = []
  const commands = []
  const jobs = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', error => errors.push(error.message))
  // Keep the local course, permissions and training view. Override only the
  // references, page preview and classroom service. Never send a quiz or answer.
  await page.route(
    url => url.origin + url.pathname === api + '/courses',
    async route => {
      const response = await route.fetch()
      const catalog = await response.json()
      for (const course of catalog.courses) {
        course.links = links.map(link => ({ ...link, course_id: course.id }))
      }
      await route.fulfill({ response, json: catalog })
    }
  )
  await page.route(
    url => url.origin + url.pathname === api + '/page',
    route =>
      route.fulfill({
        json: { digest, count: 3, image: null, text: '课堂联调测试材料' },
      })
  )
  await page.route(api + '/courses/*/classroom**', async route => {
    const command = route.request().postDataJSON()
    if (command.action === 'resume') return route.fulfill({json:{last:null}})
    commands.push(command)
    if (command.action === 'opened') {
      assert.equal(command.request, jobs[0].request)
      assert.equal(command.stage, 'offline-quiz')
      return route.fulfill({ json: { opened_ms: Date.now() } })
    }
    if (command.action === 'practice') {
      jobs.push({
        ...command,
        topic: '第三页随堂练习',
        status: 'succeeded',
        progress: 100,
        stage: 'offline-quiz',
        created: Math.floor(Date.now() / 1000),
      })
    }
    await route.fulfill({ json: { jobs, engine: 'ready', added: 0 } })
  })
  await page.route('http://127.0.0.1:19069/**', route =>
    route.fulfill({
      contentType: 'text/html',
      body: '<main>Fixture</main>',
    })
  )
  const button = name => page.getByRole('button', { name, exact: true })
  const dialog = page.locator('dialog[open]')
  await page.goto(home)
  await button('更多操作').click()
  await button('课程资料').click()
  await dialog.getByRole('button', { name: /离线走查\.pdf.*页码 3/ }).click()
  await button('用本页练习').click()
  const book = page.getByLabel('参考教材')
  const number = page.getByLabel('参考页')
  assert.equal(await book.inputValue(), links[0].id)
  assert.equal(await number.inputValue(), '3')
  assert.equal(await dialog.count(), 0)
  assert.equal(await page.getByLabel('课堂主题').count(), 0)
  for (const width of [360, 390, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    const form = page.getByRole('form', { name: '创建课堂' })
    assert(
      await form.evaluate(
        el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth
      )
    )
    const bounds = await button('生成随堂练习').boundingBox()
    assert(bounds && bounds.y + bounds.height <= 844)
  }
  assert.deepEqual(
    commands.map(c => c.action),
    ['list']
  )
  await button('生成随堂练习').click()
  const recorded = page.waitForResponse(
    r =>
      r.request().method() === 'POST' &&
      r.url().includes('/classroom') &&
      r.request().postDataJSON().action === 'opened'
  )
  await page
    .getByRole('region', { name: '本次课堂' })
    .getByRole('button', { name: '进入课堂' })
    .click()
  assert.equal(
    await page.locator('iframe[title="OpenMAIC 互动课堂"]').getAttribute('src'),
    'http://127.0.0.1:19069/classroom/offline-quiz'
  )
  await recorded
  await button('独立复测与复习').click()
  const source = dialog
    .locator('select')
    .filter({ has: page.locator('option', { hasText: '不关联资料' }) })
  assert.equal(await source.inputValue(), links[2].id)
  assert.match(await source.locator('option:checked').innerText(), /页码 3/)
  assert.equal(await dialog.locator('input[type=number]').inputValue(), '10')
  assert(await button('生成复习安排').isDisabled())
  assert.deepEqual(
    commands.map(c => c.action),
    ['list', 'practice', 'opened']
  )
  assert.equal(commands[1].book, links[0].id)
  assert.equal(commands[1].page, 3)
  assert.equal(commands[1].topic, undefined)
  console.log('PASS: page 3 → exercise → classroom → review citation 3, 10 minutes, no auto-start')

  await page.goto(home)
  await page.getByLabel('向课程提问').fill('课堂草稿走查')
  await button('用此问题生成课堂').click()
  assert.equal(await page.getByLabel('课堂主题').inputValue(), '课堂草稿走查')
  assert.equal(page.url(), home + '#classroom')
  await button('生成课堂').waitFor()
  await page.waitForFunction(() => !document.querySelector('.maic-create')?.disabled)
  await page.goto(home + '#closebook?book=' + links[0].id)
  await button('选页做随堂练习').click()
  assert.equal(await book.inputValue(), links[0].id)
  assert.equal(await number.inputValue(), '')
  assert(await button('生成随堂练习').isDisabled())
  await page.getByText('请选择有效的教材页。').waitFor()
  assert.deepEqual(
    commands.map(c => c.action),
    ['list', 'practice', 'opened', 'list', 'list']
  )
  assert.deepEqual(errors, [])
  console.log('PASS: question and lecture handoffs only prefill, never submit')
}

;(async () => {
  const browser = await chromium.launch(
    existsSync(chromium.executablePath()) ? {} : { channel: 'msedge' }
  )
  try {
    await run(
      await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' })
    )
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exitCode = 1
})
