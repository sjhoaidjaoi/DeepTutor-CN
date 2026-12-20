const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const url = process.argv[2]
assert.ok(['http://127.0.0.1:19034/learning/practice', 'http://127.0.0.1:19036/learning/practice', 'http://127.0.0.1:19038/learning/practice', 'http://127.0.0.1:19040/learning/practice'].includes(url))
assert.equal(process.argv[3], 'offline')
assert.equal(process.env.CAMPUS_MODEL_STOP, '1')
async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const page = await browser.newPage({ locale: 'zh-CN', viewport: { width: 1366, height: 900 } })
  await page.route('**/*', route =>
    new URL(route.request().url()).hostname === '127.0.0.1' ? route.continue() : route.abort()
  )
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.setDefaultTimeout(8500)
  const shot = name =>
    page.screenshot({
      path: path.join(process.env.DEEPTUTOR_HOME, name + '.png'),
      animations: 'disabled',
    })
  const btn = name => page.getByRole('button', { name, exact: typeof name === 'string' }).first()
  const click = name => btn(name).click()
  const text = re => page.getByText(re).first()
  const input = name => page.getByRole('textbox', { name, exact: true })
  const fresh = async () => {
    await page.goto(url, { waitUntil: 'domcontentloaded' })
    await input('向课程提问').waitFor()
  }
  const noOverflow = async () =>
    assert.ok(
      await page.evaluate(
        () =>
          document.documentElement.scrollWidth <= innerWidth &&
          [...document.querySelectorAll('main[aria-label="课程学习对话"] textarea')]
            .filter(e => e.getBoundingClientRect().width)
            .every(e => e.getBoundingClientRect().bottom <= innerHeight)
      )
    )
  try {
    await fresh()
    await text('今天想学点什么？').waitFor()
    await noOverflow()
    await shot('home')
    await click('课程资料')
    await page.getByRole('dialog').waitFor()
    assert.doesNotMatch(await page.getByRole('dialog').innerText(), /[a-f0-9]{12}-|CN-Study-/)
    await page.keyboard.press('Escape')
    await click('题库与今日复习')
    await btn('开始今日复习').waitFor()
    await click('关闭面板')
    await click('学习进度')
    await click('课程疑问')
    await btn('记录疑问').waitFor()
    await click('关闭面板')
    console.log('PASS navigation')
    await input('向课程提问').fill('请解释链式法则')
    await input('向课程提问').press('Enter')
    await btn('开放式练习').waitFor()
    await shot('lesson')
    await click('自测')
    await click('开放式练习')
    const answer = input('写下你的解题过程')
    await answer.waitFor()
    assert.equal(await input('向课程提问').count(), 0)
    await answer.fill('我认为需要先确定内层函数。')
    await answer.press('Enter')
    await shot('answer')
    await click('提交批改')
    await text('参考思路').waitFor({ state: 'attached' })
    await text('我认为需要先确定内层函数。').waitFor()
    await shot('feedback')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await text('参考思路').waitFor({ state: 'attached' })
    assert.equal(await text('我认为需要先确定内层函数。').count(), 0)
    console.log('PASS lesson and feedback')
    await click('协作学习')
    await page
      .getByLabel(/程序设计/)
      .first()
      .check()
    await input('学习目标').fill('比较链式法则和二分查找')
    await click('生成学习方案')
    await text(/复习分配 · 共 20 分钟/).waitFor()
    const cards = page.getByRole('region', { name: '逐课原文自测' }).first()
    await cards.scrollIntoViewIfNeeded()
    await shot('plan')
    async function recall(button, state) {
      const pending = page.waitForResponse(
        r => r.url().includes('/team/recall') && r.request().method() === 'POST'
      )
      await click(button)
      const response = await pending
      assert.equal(response.status(), 200)
      const row = await response.json()
      assert.equal(row.state, state)
      return row
    }
    const field = input('填入原文关键词')
    await recall(/大学课程自习.*开始自测/, 'ready')
    await field.fill('暂时不记得')
    const wrong = await recall('提交核对', 'review')
    await btn('合上答案再试').waitFor()
    await page.setViewportSize({ width: 390, height: 844 })
    await fresh()
    await click('协作学习')
    await click('查看协作记录')
    await recall(/大学课程自习.*继续订正/, 'review')
    await field.fill(wrong.answer)
    await noOverflow()
    await shot('mobile')
    await recall('提交核对', 'corrected')
    await recall('继续下一门', 'ready')
    const shown = await recall('先看原文', 'review')
    await recall('合上答案再试', 'review')
    await field.fill(shown.answer)
    await recall('提交核对', 'corrected')
    await cards.getByText('已完成 2/2').waitFor()
    await fresh()
    await click('协作学习')
    await click('查看协作记录')
    await cards.getByText('已完成 2/2').waitFor()
    const item = await recall(/程序设计.*已订正/, 'corrected')
    await click('带入程序设计限时规划')
    await page.getByRole('dialog', { name: '复习规划' }).waitFor()
    await page.waitForFunction(
      ({ ref, minutes }) =>
        Array.from(document.querySelectorAll('dialog select')).some(x => x.value === ref) &&
        Array.from(document.querySelectorAll('dialog input')).some(
          x => Number(x.value) === minutes
        ),
      item
    )
    await noOverflow()
    assert.doesNotMatch(await page.getByRole('dialog').innerText(), /[a-f0-9]{12}-|CN-Study-/)
    assert.match(await page.getByRole('dialog').innerText(), /算法\.md/)
    await shot('transfer')
    console.log('PASS team correction, history, planning, 390px')
    await click('关闭面板')
    await click('教材问答')
    await input('向课程提问').waitFor()
    await page.setViewportSize({ width: 1366, height: 900 })
    const pick = page.locator('main[aria-label="课程学习对话"] header select')
    const options = await pick.locator('option').allTextContents()
    await input('向课程提问').fill('这条草稿仅属于程序设计')
    await pick.selectOption({ label: options.find(x => x.includes('大学课程自习')) })
    await text('参考思路').waitFor({ state: 'attached' })
    assert.equal(await input('向课程提问').inputValue(), '')
    const upload = page.waitForEvent('filechooser')
    await click('上传课程资料')
    const chooser = await upload
    await chooser.setFiles({
      name: '采购课堂案例.md',
      mimeType: 'text/markdown',
      buffer: Buffer.from(
        '# 采购规则\n若库存短缺，则需要补货。\n若需要补货，则启动采购。\n若启动采购，则生成订单。'
      ),
    })
    await text('已解析').waitFor()
    await click('检索范围与时间')
    const material = page.getByLabel('检索范围', { exact: true })
    await material
      .locator('option')
      .filter({ hasText: '采购课堂案例.md' })
      .first()
      .waitFor({ state: 'attached' })
    assert.doesNotMatch(await material.innerText(), /[a-f0-9]{12}-/)
    await click('检索范围与时间')
    await click('协作学习')
    await input('学习目标').fill('已知库存短缺，能否推出生成订单？')
    await click('生成学习方案')
    await text('库存短缺 → 需要补货 → 启动采购 → 生成订单').waitFor()
    await input('学习目标').fill('已知生成订单，能否推出库存短缺？')
    await click('生成学习方案')
    await text('仅凭现有教材不能推出').waitFor()
    await click('教材问答')
    await input('向课程提问').fill('请解释链式法则')
    await click('开始学习')
    await btn('自测').waitFor()
    await input('向课程提问').fill('链式法则怎么用？')
    await click('开始学习')
    await page
      .locator('[data-current-turn]')
      .getByText('链式法则怎么用？', { exact: true })
      .waitFor()
    await btn('自测').waitFor()
    await page.locator('article').getByText('请解释链式法则', { exact: true }).waitFor()
    assert.equal(await input('向课程提问').inputValue(), '')
    await shot('follow')
    await click('自测')
    await click('原文填空')
    await input('填写原文中的词').fill('模拟未匹配答案')
    await click('核对答案')
    await text('建议再看一次原文').waitFor()
    await click('带入独立复测与限时规划')
    await page.waitForFunction(() =>
      Array.from(document.querySelectorAll('dialog select')).some(x => x.value === 'calculus')
    )
    console.log(
      'PASS draft isolation, upload, forward and reverse reasoning, follow-up, cloze and handoff'
    )
    if (process.env.NEXT_PUBLIC_CN_CHAT_HOME === '1') {
      await fresh()
      await click('协作学习')
      await page.getByLabel(/程序设计/).first().check()
      await input('学习目标').fill('比较链式法则和二分查找')
      await click('生成学习方案')
      const plan = page.getByRole('region', { name: '复习分配' })
      await plan.getByText(/共 20 分钟/).waitFor()
      const row = plan.getByRole('listitem').filter({ hasText: '程序设计' })
      await row.getByText(/^检查序列是否有序.*区间/).waitFor()
      await row.getByText(/查看原文.*算法.md/).click()
      assert.match(await row.locator('blockquote').innerText(), /二分查找.*有序/)
      assert.doesNotMatch(await row.locator('blockquote').innerText(), /链式法则|第 1 页/)
      const minutes = Number((await row.innerText()).match(/(\d+) 分钟/)[1])
      await plan.scrollIntoViewIfNeeded()
      await shot('evidence')
      await page.setViewportSize({ width: 390, height: 844 })
      await click('切换至「程序设计」规划')
      await noOverflow()
      assert.equal(await plan.count(), 1)
      assert.match(await row.innerText(), /算法\.md/)
      await shot('confirm-mobile')
      await row.getByText('取消', { exact: true }).click()
      assert.equal(await page.getByRole('dialog').count(), 0)
      await click('切换至「程序设计」规划')
      await row.getByText('确认带入').click()
      await page.waitForFunction(
        n => Array.from(document.querySelectorAll('dialog select')).some(x => x.value === 'binary') &&
          Array.from(document.querySelectorAll('dialog input')).some(x => Number(x.value) === n),
        minutes
      )
      assert.match(await page.getByRole('dialog').innerText(), /算法\.md/)
      console.log('PASS course evidence, cancel and explicit transfer', minutes)

      await page.setViewportSize({ width: 1366, height: 900 })
      await fresh()
      const file = page.waitForEvent('filechooser')
      await click('上传课程资料')
      await (await file).setFiles({
        name: '路径课堂案例.md',
        mimeType: 'text/markdown',
        buffer: Buffer.from([
          'Dijkstra 适用于非负权有向图，每次确定当前距离最小的未确定节点并松弛出边，当目标节点被确定时可以停止。',
          '在温度不变的欧姆导体中，欧姆定律给出电压、电流与电阻的关系 U=IR。',
          '条件概率的定义为 P(A|B)=P(A∩B)/P(B)，前提是 P(B)>0。',
        ].join('\n')),
      })
      await text('已解析').waitFor()
      await click('协作学习')
      await input('学习目标').fill('有向图 S→A=2、S→B=5、A→B=1、A→T=7、B→T=2。用 Dijkstra 从 S 到 T 求最短路，说明何时停止。')
      await click('生成学习方案')
      const pathResult = text(/S → A → B → T，距离为 5/)
      await pathResult.waitFor()
      await text(/确定 A .*T=9/).waitFor()
      await text(/确定 B .*T=5/).waitFor()
      await pathResult.scrollIntoViewIfNeeded()
      await shot('graph-proof')
      await input('学习目标').fill('有向图 S→A=1、A→T=-1。用 Dijkstra 从 S 到 T 求最短路。')
      await click('生成学习方案')
      await text('存在负权边').waitFor()
      console.log('PASS worked graph with independent distance check and negative-edge refusal')
      await input('学习目标').fill('按欧姆定律，U=12V，R=4Ω，求电流？条件概率 P(A∩B)=0.12，P(B)=0.3，求 P(A|B)？什么是地质年代表？')
      await click('生成学习方案')
      await text('已按教材讲解 2/3 问').waitFor()
      await text('I = 3 A').waitFor()
      await text('P(A|B) = 2/5').waitFor()
      await text('没有找到对应材料').waitFor()
      await text('已按教材讲解 2/3 问').scrollIntoViewIfNeeded()
      await shot('seminar')
      await input('第 1 问的思路').fill('电流减半')
      await click('对照答案')
      await text('按 I=U/R，电流减半').waitFor()
      assert.equal(await input('第 2 问的思路').inputValue(), '')
      await click('学习进度')
      const trends = page.getByRole('region', {name:'跨课复习'})
      await trends.getByLabel('可用复习时间').fill('17')
      await click('生成跨课建议')
      await trends.getByText(/近 7 天作答/).first().waitFor()
      await trends.scrollIntoViewIfNeeded()
      await shot('trends')
      const recommendation = trends.getByRole('article').first()
      const allocated = Number((await recommendation.innerText()).match(/(\d+) 分钟/)[1])
      assert.ok(allocated > 0 && allocated <= 17)
      await recommendation.getByRole('button', {name:/去复习/}).click()
      await page.getByRole('dialog').getByText('复习规划',{exact:true}).first().waitFor()
      assert.equal(await page.getByRole('dialog').locator('input[type="number"][max="180"]').first().inputValue(), String(allocated))
      console.log('PASS multi-question tutoring, drills, course history and deliberate transfer', allocated)
    }
    assert.deepEqual(errors, [])
  } catch (err) {
    console.error(errors, String(err).slice(0, 650))
    await shot('failure')
    process.exitCode = 1
  } finally {
    await browser.close()
  }
}
main().catch(e => {
  console.error(e)
  process.exitCode = 1
})
