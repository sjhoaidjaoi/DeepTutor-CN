// Local personal build, one existing course. Browser-only fixtures intercept model and bank writes.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const home = 'http://127.0.0.1:19066/learning/practice?dt_workspace='
const base = 'http://127.0.0.1:19066/api/question-notebook/practice/'
const question = '求函数在原点的导数'
const answer = '专用验收答案 42'
const sizes = [
  [320, 640],
  [360, 800],
  [390, 844],
  [820, 1024],
  [915, 670],
  [1280, 720],
  [1440, 900],
]

async function run(page) {
  const errors = [],
    requests = [],
    saved = []
  page.setDefaultTimeout(12000)
  page.on('pageerror', e => errors.push(e.message))
  await page.route(base + '**', async route => {
    const req = route.request()
    const path = new URL(req.url()).pathname.split('/practice/')[1]
    if (path.endsWith('/photo-question')) {
      const body = req.postDataJSON()
      requests.push(body)
      const result = body.transcribe
        ? { mode: 'transcript', recognized: '题干待核对', answer: '', refs: [] }
        : { mode: 'general', recognized: body.checked, hint: '先考虑切线', answer, refs: [] }
      return route.fulfill({
        contentType: 'application/x-ndjson',
        body:
          JSON.stringify({ delta: '不应显示的推理' }) + '\n' + JSON.stringify({ result }) + '\n',
      })
    }
    if (path === 'study-answer') {
      saved.push(req.postDataJSON())
      return route.fulfill({ json: { entry_id: 708 } })
    }
    if (path === 'questions/708')
      return route.fulfill({
        json: {
          entry: {
            id: 708,
            question,
            question_type: 'short_answer',
            options: {},
            correct_answer: answer,
            explanation: '',
          },
          state: { version: 1, review_count: 0, is_mistake: false, due_at: null },
        },
      })
    if (path.endsWith('/classroom')) {
      const cmd = req.postDataJSON()
      if (!['resume', 'list'].includes(cmd.action)) errors.push(cmd.action)
      return route.fulfill({
        json: cmd.action === 'resume' ? { last: null } : { jobs: [], engine: 'ready' },
      })
    }
    if (path === 'cn/v1/courses') {
      const response = await route.fetch()
      const catalog = await response.json()
      for (const c of catalog.courses) {
        c.photo_available = true
        c.dialog_model = false
      }
      return route.fulfill({ response, json: catalog })
    }
    return route.continue()
  })
  await page.goto(home)
  const button = name => page.getByRole('button', { name, exact: true }).first()
  const nav = name => page.locator('.zl-dock').getByRole('link', { name, exact: true })
  await page.locator('.zl-tiles a').waitFor()
  for (const [width, height] of sizes) {
    await page.setViewportSize({ width, height })
    await page.waitForTimeout(220)
    const box = await button('拍照答题').boundingBox()
    assert(box.width >= 90 && box.height >= 44, JSON.stringify({ width, box }))
    assert.equal(
      await page
        .locator(width < 768 ? '.zl-dock:visible a' : '[data-desktop-sidebar] .zl-nav:visible a')
        .count(),
      5
    )
    const overflow = await page.evaluate(() =>
      [
        'html',
        '.zl-landing',
        '.zl-tiles',
        '.dt-composer-surface',
        '.zl-tools',
        '.zl-continue',
      ].filter(sel => {
        const el = document.querySelector(sel)
        return el && el.scrollWidth > el.clientWidth + 2
      })
    )
    assert.deepEqual(overflow, [], width + 'px: ' + overflow.join(' '))
    const tile = await page.locator('.zl-classroom').boundingBox()
    assert(tile.y + tile.height <= height, width + 'px classroom out of view')
  }
  console.log('PASS seven widths, photo tap target and visible classroom')
  await page.setViewportSize({ width: 390, height: 844 })
  const field = page.getByLabel('向课程提问')
  await field.fill('未发送')
  await nav('课程').click()
  await page.getByRole('heading', { name: '我的课程' }).waitFor()
  await page.locator('.zl-subject').filter({ hasText: '当前课程' }).first().click()
  assert.equal(await field.inputValue(), '未发送')
  await nav('更多').click()
  await page.getByRole('textbox', { name: '搜索学习工具' }).fill('OpenMAIC')
  await button('固定到首页AI 互动课堂').click()
  await nav('首页').click()
  await page.locator('.zl-pinned').getByText('AI 互动课堂').waitFor()
  await nav('练习').click()
  await page.getByRole('link', { name: /我的错题/ }).waitFor()
  await nav('成长').click()
  await page.getByRole('heading', { name: '题库复习进度' }).waitFor()
  await nav('首页').click()
  assert.equal(await field.inputValue(), '未发送')
  await field.fill('')
  console.log('PASS courses, draft, pin by alias, mistakes and growth')
  await page.getByLabel('解答方式').selectOption('hint')
  const png = await page.evaluate(() => document.createElement('canvas').toDataURL().split(',')[1])
  const file = page.waitForEvent('filechooser')
  await button('拍照答题').click()
  const chooser = await file
  assert.equal(await chooser.element().getAttribute('capture'), 'environment')
  await chooser.setFiles({
    name: 'question.png',
    mimeType: 'image/png',
    buffer: Buffer.from(png, 'base64'),
  })
  await button('先识别并核对题目').waitFor()
  assert.deepEqual(requests, [])
  await button('先识别并核对题目').click()
  await page.getByLabel('核对题目', { exact: true }).fill(question)
  assert.equal(requests.length, 1)
  await button('确认并解答').click()
  await page.getByText('先考虑切线').waitFor()
  assert.equal(requests[1].checked, question)
  assert.equal(requests[1].guidance, 'hint')
  assert.equal(await page.getByText(answer).count(), 0)
  await button('查看完整解答').click()
  await page.locator('article p').filter({ hasText: answer }).waitFor()
  await button('自己试试').click()
  assert.deepEqual(saved, [])
  await button('存入题库并作答').click()
  const dialog = page.locator('dialog[open]')
  await dialog.getByRole('heading', { name: question }).waitFor()
  assert(!(await dialog.innerText()).includes(answer))
  await dialog.locator('textarea').fill('暂存')
  await button('暂时离开').click()
  await button('继续作答').click()
  assert.equal(await dialog.locator('textarea').inputValue(), '暂存')
  await button('暂时离开').click()
  await button('加入错题本').click()
  await button('确认加入错题本').click()
  await page.getByText(/已加入错题本/).waitFor()
  assert.deepEqual(
    saved.map(v => v.target),
    ['bank', 'mistakes']
  )
  for (const item of saved) {
    assert.equal(item.question, question)
    assert.equal(item.image, undefined)
  }
  await button('生成互动课堂').click()
  assert.equal(await page.getByLabel('课堂主题').inputValue(), question)
  assert.deepEqual(errors, [])
  console.log(
    'PASS photo → correction → hint → self practice → pause/resume → mistakes → classroom draft'
  )
}

;(async () => {
  const browser = await chromium.launch({ channel: 'msedge' })
  try {
    const page = await browser.newPage({ hasTouch: true, locale: 'zh-CN', serviceWorkers: 'block' })
    await run(page)
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exitCode = 1
})
