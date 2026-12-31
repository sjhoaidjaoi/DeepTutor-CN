// Run in web against the local personal edition. Training writes, player, classroom
// generation and visit history are isolated to this browser context.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const { existsSync } = require('node:fs')
const origin = 'http://127.0.0.1:19066'
const home = origin + '/learning/practice?dt_workspace='
const courses = origin + '/api/question-notebook/practice/cn/v1/courses'
const created = Math.floor(Date.now() / 1000)
const longName = '课程与教材的长名称'.repeat(15)
const last = {
  request: 'old',
  topic: '上次实际打开的课堂',
  stage: 'visit',
  status: 'succeeded',
  created: created - 100,
  opened_ms: Date.now() - 1000,
  progress: 100,
  book: '',
  page: 0,
}
const recent = {
  ...last,
  request: 'recent',
  topic: '最近创建的课堂',
  stage: 'recent',
  created,
  opened_ms: null,
}

async function check(page) {
  const commands = []
  const errors = []
  const timers = []
  page.setDefaultTimeout(10000)
  page.on('pageerror', e => errors.push(e.message))
  const jobs = [recent, last]
  await page.route(
    url => url.origin + url.pathname === courses,
    async route => {
      const response = await route.fetch()
      const catalog = await response.json()
      for (const course of catalog.courses) {
        course.timed_attempt = false
        course.course = longName
        course.links = [
          {
            id: 'a'.repeat(32),
            kb: 'nav',
            page: 3,
            filename: longName + '.pdf',
            digest: 'b'.repeat(64),
            doubt_id: '',
          },
        ]
      }
      await route.fulfill({ response, json: catalog })
    }
  )
  await page.route(courses + '/*/progress**', route =>
    route.fulfill({
      json: {
        answered: 0,
        verified: 0,
        pending: 0,
        needs_review: 0,
        needs_retest: 0,
        queue: null,
        open_questions: 0,
        references: 1,
        invalid: 0,
      },
    })
  )
  await page.route(courses + '/*/training**', route => {
    timers.push(route.request().postDataJSON().action)
    return route.fulfill({ status: 409, json: {} })
  })
  await page.route(courses + '/*/classroom**', async route => {
    const cmd = route.request().postDataJSON()
    if (cmd.action === 'resume') {
      return route.fulfill({ json: { last: jobs.find(job => job.opened_ms) ?? null } })
    }
    commands.push(cmd)
    if (cmd.action === 'opened') {
      if (cmd.request === 'old')
        return route.fulfill({ status: 404, json: { detail: 'NOT_FOUND' } })
      const opened_ms = Date.now()
      for (const job of jobs) job.opened_ms = job.request === cmd.request ? opened_ms : null
      return route.fulfill({ json: { opened_ms } })
    }
    if (cmd.action === 'start') {
      jobs.unshift({
        ...recent,
        topic: cmd.topic,
        request: cmd.request,
        stage: 'created',
        created: created + 1,
      })
    }
    await route.fulfill({ json: { jobs, added: 0, engine: 'ready' } })
  })
  await page.route('http://127.0.0.1:19069/**', route =>
    route.fulfill({ contentType: 'text/html', body: '<main>模拟课堂</main>' })
  )
  const button = name => page.getByRole('button', { name, exact: true }).first()
  const topic = page.getByRole('textbox', { name: '课堂主题' })
  const draft = page.getByRole('textbox', { name: '向课程提问' })
  const search = async (query, title) => {
    await page.keyboard.press('Control+k')
    const input = page.locator('.dt-palette input')
    await input.fill(query)
    const first = page.locator('.dt-palette [role=option][aria-selected=true]')
    await first.filter({ hasText: title }).waitFor()
    await input.press('Enter')
    await input.waitFor({ state: 'hidden' })
  }
  async function fits() {
    const overflow = await page.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll(
          '.home-tool-frame, .sv-body,.maic-shell,[data-study-tools],dialog[open],.dt-palette'
        ),
      ]
        .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
        .map(el => [el.className, el.clientWidth, el.scrollWidth])
    )
    assert.deepEqual(overflow, [])
  }

  await page.goto(home)
  await draft.fill('未发送的课程提问')
  const handle = await draft.elementHandle()
  await button('学习工具').click()
  const menu = page.locator('[data-study-tools]:popover-open')
  await menu.getByText('更多工具', { exact: true }).click()
  const targets = await menu
    .getByRole('link')
    .evaluateAll(nodes => nodes.map(a => [a.getAttribute('aria-label'), a.getAttribute('href')]))
  assert.equal(targets.length, new Set(targets.map(([label]) => label)).size)
  assert(targets.some(([label, path]) => label === 'AI 互动课堂' && path === '#classroom'))
  await page.keyboard.press('Escape')
  await page.keyboard.press('Control+k')
  const field = page.locator('.dt-palette input')
  for (const [label] of targets) {
    await field.fill(label)
    await page.locator('.dt-palette [aria-selected=true]').filter({ hasText: label }).waitFor()
  }
  await page.keyboard.press('Escape')
  console.log('PASS searchable tool labels', targets.length)
  await search('OpenMAIC', 'AI 互动课堂')
  await topic.fill('保留的课堂草稿')
  await button('继续上次课堂').waitFor()
  assert.equal(new URL(page.url()).hash, '#classroom')
  await page.goBack()
  assert.equal(await draft.inputValue(), '未发送的课程提问')
  await page.goForward()
  assert.equal(await topic.inputValue(), '保留的课堂草稿')
  await search('排程沙盘', '学习规划')
  await page.locator('.home-tool-frame[data-tool=planning]').waitFor()
  await search('复习规划', '独立复测与复习')
  await button('生成复习安排').waitFor()
  await page.goBack()
  await page.locator('dialog[open]').waitFor({ state: 'hidden' })
  await page.goForward()
  await button('生成复习安排').waitFor()
  await page.keyboard.press('Escape')
  assert.equal(await draft.inputValue(), '未发送的课程提问')
  assert(await handle.evaluate(el => el.isConnected))
  assert.deepEqual(timers, [])
  console.log('PASS back/forward, classroom and chat drafts, no timer or training command')

  await page
    .locator('.zl-tiles')
    .getByRole('link', { name: 'AI 互动课堂', exact: true })
    .click()
  await button('继续上次课堂').click()
  await page.getByText(/这节课堂已失效/).waitFor()
  assert.equal(await page.locator('iframe[title="OpenMAIC 互动课堂"]').count(), 0)
  assert.equal(await button('继续上次课堂').count(), 0)
  assert.equal(await topic.inputValue(), '保留的课堂草稿')
  for (const [width, height] of [
    [360, 800],
    [390, 844],
    [1440, 900],
  ]) {
    await page.setViewportSize({ width, height })
    await button('学习工具').click()
    await menu.waitFor()
    await fits()
    await page.keyboard.press('Escape')
    await button('教材随堂练习').click()
    await page.getByLabel('参考教材').selectOption('a'.repeat(32))
    await fits()
    await button('按主题生成课堂').click()
    await topic.focus()
    await page.setViewportSize({ width, height: 420 })
    await fits()
    await page.setViewportSize({ width, height })
  }
  assert.equal(commands.filter(c => c.action === 'start').length, 0)
  // Count a fresh home → create → player path separately from the checks above.
  await page.goto(home)
  await page
    .locator('.zl-tiles')
    .getByRole('link', { name: 'AI 互动课堂', exact: true })
    .click()
  await topic.fill('保留的课堂草稿')
  await button('生成课堂').click()
  const generation = page.getByRole('region', { name: '本次课堂' })
  const verified = page.waitForResponse(
    r =>
      r.url().includes('/classroom') &&
      r.request().method() === 'POST' &&
      r.request().postDataJSON().action === 'opened'
  )
  await generation.getByRole('button', { name: '进入课堂' }).click()
  await page.waitForFunction(() => !!document.querySelector('iframe[title="OpenMAIC 互动课堂"]'))
  await verified
  await button('← 我的课堂').click()
  await page.reload()
  const resume = page.getByRole('region', { name: '继续学习' })
  await resume.getByText('保留的课堂草稿').waitFor()
  assert.equal(commands.filter(c => c.action === 'start').length, 1)
  assert.equal(commands.filter(c => c.action === 'opened').length, 2)
  await page.getByRole('link',{ name:'返回课程对话' }).click()
  const openedAgain = page.waitForResponse(
    r =>
      r.url().includes('/classroom') &&
      r.request().method() === 'POST' &&
      r.request().postDataJSON().action === 'opened'
  )
  await page.getByRole('button', {name:/继续课堂/}).click()
  await openedAgain
  await button('同步错题到课程疑问').click()
  await page.getByText('没有新的已批改错题。').waitFor()
  await button('独立复测与复习').click()
  await button('生成复习安排').waitFor()
  assert.equal(commands.filter(c => c.action === 'mistakes').length, 1)
  assert.deepEqual(timers, [])
  await page.goto(origin + '/learning/student?dt_workspace=#planning')
  await page.locator('.route-list').waitFor()
  const nav = page.locator('.sv-head nav')
  const standalone = await nav
    .locator('a')
    .evaluateAll(links => links.map(a => [a.innerText.trim(), a.getAttribute('href')]))
  for (const [label, href] of standalone) {
    if (href.startsWith('#'))
      assert(
        targets.some(([name, path]) => name === label && path === href),
        label + ' ' + href
      )
  }
  await nav.getByRole('link', { name: '笔记', exact: true }).click()
  await page.locator('.sv-n-grid').waitFor()
  assert.equal(new URL(page.url()).hash, '#notes')
  console.log('PASS optional sync + retest, standalone student routes', standalone.length)
  assert.deepEqual(errors, [])
  console.log(
    'PASS 360/390/1440 widths, long names, stale record fallback, 3-step topic entry and confirmed visit'
  )
}

;(async () => {
  const browser = await chromium.launch({
    headless: true,
    ...(existsSync(chromium.executablePath()) ? {} : { channel: 'msedge' }),
  })
  try {
    await check(
      await browser.newPage({
        viewport: { width: 1440, height: 900 },
        locale: 'zh-CN',
        serviceWorkers: 'block',
      })
    )
  } finally {
    await browser.close()
  }
})().catch(e => {
  console.error(e)
  process.exitCode = 1
})
