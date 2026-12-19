// Offline Chrome check of all released cards against the real round, with no external traffic.
const { chromium } = require('../../../../web/node_modules/playwright')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const proof = JSON.parse(fs.readFileSync(process.env.DEEPTUTOR_CN_PILOT_FILE, 'utf8'))
const out = process.env.DEEPTUTOR_HOME
const url = process.argv[2]
assert.equal(url, 'http://127.0.0.1:18832/learning/practice')
assert.equal(proof.origin, 'bailian')

async function run() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true, args: ['--disable-background-networking'] })
  const ctx = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1360, height: 1700 } })
  await ctx.route('**/*', r => new URL(r.request().url()).hostname === '127.0.0.1' ? r.continue() : r.abort())
  const page = await ctx.newPage()
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.setDefaultTimeout(15000)
  const button = name => page.getByRole('button', { name, exact: true }).first()
  const panel = page.getByRole('region', { name: '多智能体学习' })
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded' })
    await button('课程资料与复习').click()
    for (const row of proof.cases.filter(x=>x.card)) {
      await panel.getByText(/模拟课程自测/).click()
      const menu = panel.locator('li button')
      assert.equal(await menu.count(), 8)
      await menu.nth(row.id).click()
      await button('开始协作').click()
      await button('确认并开始练习').waitFor()
      await panel.getByText(row.card.lesson, { exact:true }).waitFor()
      assert.equal(await panel.locator('blockquote').textContent(),row.card.quote)
      assert.equal(await panel.getByText(row.card.review,{exact:true}).isVisible(),false)
      if (row.card.focus==='mixed') await panel.getByText(/共少一个元素/).waitFor()
      await panel.getByText('查看推演过程').click()
      await panel.getByText(row.card.review,{exact:true}).waitFor()
      if (row.id===6) await panel.screenshot({ path:path.join(out,'semantic.png') })
      console.log('PASS verified lesson, masked review, matching source',row.id,row.card.focus)
      await button('取消任务').click()
      await panel.getByLabel('学习需求').waitFor()
    }
    await panel.getByText(/模拟课程自测/).click()
    await panel.locator('li button').nth(2).click()
    await button('开始协作').click()
    await panel.getByText(/先完成前置练习/).waitFor()
    await button('确认并开始练习').click()
    await page.getByLabel('你的答案').fill('0,EMPTY')
    await button('提交答案').click()
    await panel.getByText('答案有误').waitFor()
    await panel.getByText(/交替操作需要先通过/).waitFor()
    const remaining = await panel.getByText(/剩余.*分钟/).innerText()
    assert.doesNotMatch(remaining,/交替操作/)
    assert.match(remaining,/容量限制/)
    assert.match(remaining,/已更新安排/)
    await panel.screenshot({path:path.join(out,'replan.png')})
    assert.deepEqual(errors,[])
    console.log('PASS failed prerequisite removed dependent practice', remaining)
  } catch(e) {
    console.log(String(e).slice(0,440))
    console.log((await page.locator('body').innerText()).slice(-950))
    await page.screenshot({path:path.join(out,'error.png')})
    process.exitCode=1
  } finally {
    await browser.close()
  }
}
run()
