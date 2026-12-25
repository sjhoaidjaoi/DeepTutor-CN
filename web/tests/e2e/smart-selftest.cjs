// Run against a fresh, isolated local check server only. Never touch a live student library.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const url = 'http://127.0.0.1:19060/learning/practice?dt_workspace='
const notes =
  '# 微观经济学\n机会成本是指选择一个方案时放弃的其他方案中的最高收益。\n边际成本是指多生产一单位产品所引起的总成本增量。\n固定成本是指在一定范围内不随产量变化而变化的成本。'
;(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const page = await browser.newPage({ viewport: { width: 1366, height: 860 } })
  const errors = []
  const out = process.env.SELFTEST_OUTPUT
  const image = async name => {
    if (out) await page.screenshot({ path: path.join(out, name + '.png') })
  }
  page.setDefaultTimeout(12000)
  page.on('pageerror', err => errors.push(err.message))
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(msg.text().slice(0, 150))
  })
  page.on('response', r => {
    if (r.status() >= 400) console.log('status', r.status(), new URL(r.url()).pathname)
  })
  const button = name => page.getByRole('button', { name, exact: true })
  const text = name => page.getByText(name, { exact: true }).first()
  const change = async hash =>
    page.evaluate(value => {
      location.hash = value
    }, hash)
  const width = async () => {
    const excess = await page.evaluate(() =>
      [
        document.documentElement,
        ...document.querySelectorAll('.home-knowledge:not([hidden]), .qt-shell'),
      ].map(node => node.scrollWidth - node.clientWidth)
    )
    assert.ok(
      excess.every(n => n <= 1),
      String(excess)
    )
  }
  try {
    await page.goto(url + '#resources', { waitUntil: 'domcontentloaded' })
    const name = '经济学讲义' + Date.now() + '.md'
    const input = page.getByLabel('上传学习资料', { exact: true })
    await input.waitFor({ state: 'attached' })
    await input.setInputFiles({ name, mimeType: 'text/markdown', buffer: Buffer.from(notes) })
    const entry = page.locator('.shelf-actions').locator('..').filter({ hasText: name }).first()
    await entry.getByRole('button', { name: '智能自测', exact: true }).click()
    await button('生成并开始').waitFor()
    await image('start')
    await button('生成并开始').click()
    await page.locator('.qt-exam').waitFor()
    await width()
    await image('quiz')
    for (let i = 0; i < 3; i++) {
      const question = await page.locator('.qt-question').innerText()
      const right = ['机会成本', '边际成本', '固定成本'].find(x =>
        notes.includes(question.replace('____', x))
      )
      assert.ok(right, question)
      if (i === 0)
        await page.locator('.qt-options label').filter({ hasNotText: right }).first().click()
      else if (i === 1) await page.getByLabel('填空答案').fill(right)
      else await page.locator('.qt-options label').filter({ hasText: right }).click()
      await text(i === 1 ? '没把握' : '很确定').click()
      await button(i === 2 ? '交卷并批改' : '下一题').click()
    }
    await text('答对 2 / 3 题').waitFor()
    await text('很确定却答错').waitFor()
    await page.locator('.qt-contrast').waitFor()
    await page.getByLabel('复习时长').selectOption('3')
    await text('本次未排入 1 项').waitFor()
    await text('把握度与结果').waitFor()
    assert.deepEqual(await page.locator('.qr-cells b').allTextContents(), ['1','1','0','1'])
    await text('确定却错').click()
    assert.equal(await page.locator('.qt-feedback article').count(),1)
    const answer=await page.locator('.qt-feedback article strong').innerText()
    await button('合卷回想').click()
    const card=page.getByRole('dialog',{name:'合卷回想'})
    await card.waitFor()
    assert.ok(!(await card.innerText()).includes(answer))
    await image('card')
    await button('核对原文').click()
    assert.ok((await card.innerText()).includes(answer))
    await button('再想一次').click()
    await page.keyboard.press('Escape')
    await card.waitFor({state:'hidden'})
    await button('全部 3 题').click()
    await button('合卷回想').click()
    await button('核对原文').click()
    await button('下一张').click()
    assert.match(await card.innerText(),/____/)
    await button('关闭回想').click()
    const file=page.waitForEvent('download')
    await button('下载复习清单').click()
    const content=require('node:fs').readFileSync(await (await file).path(),'utf8')
    assert.match(content,/概念订正/)
    assert.doesNotMatch(content,/固定成本|机会成本|边际成本|讲义|\.md/)
    await width()
    await image('feedback')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await text('答对 2 / 3 题').waitFor()
    await page.locator('.qt-plan a[href="#growth"]').click()
    await page
      .locator('.qt-summary')
      .getByText(/待订正 1 项/)
      .waitFor()
    await image('growth')
    await change('planning')
    await page
      .locator('.qt-summary')
      .getByText(/3 分钟内安排 1 项/)
      .waitFor()
    await page.locator('.qt-summary a').click()
    await button('带入课程对话').first().click()
    const field = page.getByPlaceholder('直接提问，或继续刚才的话题…')
    await field.waitFor()
    assert.match(await field.inputValue(), /教材原文/)
    await page.locator('.study-thread-bar a[href^="#closebook"]').click()
    await text('答对 2 / 3 题').waitFor()
    await button('开始订正').click()
    await text('薄弱点订正').waitFor()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(520)
    await width()
    await image('mobile')
    const retry = await page.locator('.qt-question').innerText()
    await page
      .getByLabel('填空答案')
      .fill(
        ['机会成本', '边际成本', '固定成本'].find(x => notes.includes(retry.replace('____', x)))
      )
    await text('很确定').click()
    await button('交卷并批改').click()
    await text('答对 1 / 1 题').waitFor()
    await button('合卷回想').click()
    await width()
    await button('核对原文').click()
    await button('回到复习单').click()
    await width()
    await image('mobile-result')
    await button('概率论专项').click()
    await page.locator('.hj-stage').waitFor()
    await button('课程教材').click()
    await text('答对 1 / 1 题').waitFor()
    await page.setViewportSize({ width: 1280, height: 830 })
    await change('resources')
    const math = '微积分讲义' + Date.now() + '.txt'
    await input.setInputFiles({
      name: math,
      mimeType: 'text/plain',
      buffer: Buffer.from('链式法则是求复合函数导数时使用的微分法则。'),
    })
    await page
      .locator('.shelf-actions')
      .locator('..')
      .filter({ hasText: math })
      .first()
      .getByRole('button', { name: '智能自测', exact: true })
      .click()
    await button('生成并开始').click()
    await page.getByLabel('填空答案').fill('乘积法则')
    await text('很确定').click()
    await button('交卷并批改').click()
    await button('微积分 · 题库复测与规划').click()
    await page.waitForFunction(
      name => {
        const values = Array.from(document.querySelectorAll('select')).filter(
          el => el.getClientRects().length > 0
        )
        return (
          values.some(el => el.value === 'calculus') &&
          values.some(el => el.selectedOptions[0]?.textContent.includes(name))
        )
      },
      math,
      { timeout: 8000 }
    )
    await image('training')
    assert.deepEqual(errors, [])
    console.log(
      'PASS upload, book, answer, confidence, grade, C2, refresh, growth, plan, dialog draft, correction, mobile, specialist'
    )
  } catch (e) {
    console.log(
      'last state',
      page.url(),
      (await page.locator('body').innerText()).slice(-620),
      errors
    )
    await image('failure')
    throw e
  } finally {
    await browser.close()
  }
})().catch(e => {
  console.error(e.message)
  process.exitCode = 1
})
