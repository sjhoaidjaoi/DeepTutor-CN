// Run only with python -m scripts.lecture_local --verify-reader (temporary library).
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
;(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const p = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const errors = []
  const snap = async name =>
    p.screenshot({ path: path.join(process.env.READER_OUTPUT || '.', name + '.png') })
  p.setDefaultTimeout(12000)
  p.on('pageerror', e => {
    errors.push(e.message)
    console.log('error', e.message.slice(0, 240))
  })
  p.on('response', r => {
    if (r.status() >= 400) errors.push('http ' + r.status() + ' ' + new URL(r.url()).pathname)
  })
  p.on('console', m => {
    if (m.type() === 'error') console.log(m.text().slice(0, 160))
  })
  const base = 'http://127.0.0.1:19064/learning/practice?dt_workspace='
  const child = p.frameLocator('iframe[title="ForkLearn"]')
  const frame = p.locator('.home-tool-frame[data-tool="closebook"] iframe[title="ForkLearn"]')
  const shortcut = name =>
    p
      .locator('.study-nav:visible, .study-rail:visible')
      .getByRole('link', { name, exact: true })
      .first()
  const layout = async () => {
    await frame.waitFor()
    const rail = await shortcut('课件精讲').boundingBox()
    const panel = await frame.boundingBox()
    assert.ok(rail && panel && panel.x >= rail.x + rail.width && panel.y >= 40)
    assert.ok(panel.height >= p.viewportSize().height - 120)
    assert.ok(panel.x + panel.width <= p.viewportSize().width + 1)
    assert.equal(await shortcut('课件精讲').getAttribute('aria-current'), 'page')
    console.log('inline', p.viewportSize().width, rail.x, panel)
  }
  const inspect = async () => console.log((await child.locator('body').innerText()).slice(0, 450))
  const check = async () =>
    assert.doesNotMatch(await p.locator('body').innerText(), /智能自测|合卷研读|自测复习计划/)
  try {
    const app = 'http://127.0.0.1:19068'
    const post = (name, body, headers = {}) =>
      p.request.post(app + '/api/' + name, {
        headers: { Origin: app, 'X-ForkLearn-Agent': 'api', ...headers },
        data: body,
      })
    for (const name of ['keys', 'config', 'login']) {
      assert.equal((await post(name, '{}')).status(), 403)
    }
    assert.equal((await post('ask', 'test')).status(), 403)
    const probe = require('../../../third_party/forklearn/providers').VISION_PROBE_PNG_B64
    const staged = await post('figure', Buffer.from(probe, 'base64'), {
      'Content-Type': 'image/png',
      'X-ForkLearn-Tree': 'test-course',
    })
    const { name } = await staged.json()
    assert.ok(name)
    const batch = await post(
      'batch',
      {
        items: [
          { id: 'one', agent: 'codex', tree: 'test-course', prompt: '练习题', images: [name] },
          { id: 'two', agent: 'codex', prompt: '大纲' },
        ],
      },
      { 'X-DeepTutor-Lecture': 'confirmed' }
    )
    const frames = (await batch.text())
      .trim()
      .split('\n')
      .map(line => JSON.parse(line))
    assert.equal(frames.filter(f => f.type === 'done' && f.answer === '离线验证完成').length, 2)
    console.log('PASS managed model controls and batch')
    await p.goto(base + '#closebook')
    const chapter = child.locator('#tree').getByText(/Cache/i).first()
    const showTree = async () => {
      const tree = child.locator('#tree')
      await tree.waitFor({ state: 'attached' })
      if (!(await tree.isVisible())) await child.locator('#toggle').click()
      await tree.waitFor()
    }
    await chapter.waitFor({ state: 'attached' })
    await showTree()
    await chapter.waitFor()
    await p.getByText('正在打开 ForkLearn…').waitFor({ state: 'hidden' })
    await p.waitForTimeout(1400)
    await inspect()
    await layout()
    await snap('course')
    const initial = await frame.elementHandle()
    await shortcut('笔记').click()
    await p.locator('.home-tool-frame[data-tool="notes"] h1').waitFor()
    await frame.waitFor({ state: 'hidden' })
    await shortcut('课件精讲').click()
    await layout()
    assert.ok(await initial.evaluate(node => node.isConnected))
    for (const width of [1280, 1366, 1440]) {
      await p.setViewportSize({ width, height: width === 1440 ? 900 : 768 })
      await p.waitForTimeout(400)
      await layout()
      await snap('inline-' + width)
    }
    await child.getByRole('button', { name: '设置', exact: true }).first().click()
    await child.locator('dialog [data-tab="teach"].selected').waitFor()
    assert.equal(
      await child.locator('dialog [data-tab="keys"],dialog [data-tab="agents"]').count(),
      0
    )
    await child.locator('dialog [data-tab="platform"]').click()
    await snap('settings')
    assert.doesNotMatch(await child.locator('dialog').innerText(), /API Key|订阅登录/)
    await child.locator('dialog [data-act="cancel"]').first().click()
    assert.match(await child.locator('.composer .picker').first().innerText(), /平台助教/)
    await child.locator('.composer .picker').first().click()
    await child.locator('.platformPicker').waitFor()
    assert.doesNotMatch(await child.locator('.platformPicker').innerText(), /API Key|Codex|Claude/)
    await child.locator('.platformPicker .option').first().click()
    await child.locator('.composer textarea').first().fill('这个例子如何理解？')
    p.once('dialog', d => d.accept())
    await child.locator('.composer .sendBtn').first().click()
    await child.getByText('离线验证完成', { exact: true }).first().waitFor()
    await snap('reply')
    await child.getByRole('button', { name: '对话树', exact: true }).first().click()
    await p.waitForTimeout(400)
    await snap('branches')
    await p.reload()
    await child.getByRole('button', { name: /^真题/ }).first().click()
    await p.waitForTimeout(700)
    await snap('paper')
    await child.getByText('查看答案与解析', { exact: true }).first().click()
    await child
      .getByRole('button', { name: /没掌握/ })
      .first()
      .waitFor()
    await snap('solution')
    await child
      .getByRole('button', { name: /没掌握/ })
      .first()
      .click()
    await child.getByText('已加入错题本', { exact: true }).first().waitFor()
    await shortcut('笔记').click()
    await p.locator('.home-tool-frame[data-tool="notes"] h1').waitFor()
    await shortcut('课件精讲').click()
    await child
      .getByRole('button', { name: /★ 没掌握/ })
      .first()
      .waitFor()
    console.log('paper:', (await child.locator('body').innerText()).slice(-220))
    // Removing an item in the notebook must also refresh the adjacent question, without a reload.
    await child.getByRole('button', { name: '笔记本', exact: true }).first().click()
    const savedQuestion = child.getByRole('button', { name: '题目 · 1', exact: true })
    await savedQuestion.click()
    await child.locator('.noteCard').getByRole('button', { name: '会了', exact: true }).click()
    await child.getByRole('button', { name: '题目 · 0', exact: true }).waitFor()
    assert.equal(await child.getByRole('button', { name: /★ 没掌握/ }).count(), 0)
    await child.getByText('撤销', { exact: true }).click()
    await savedQuestion.waitFor()
    await child.getByRole('button', { name: /★ 没掌握/ }).first().waitFor()
    console.log('PASS synchronized notebook removal and undo')
    await check()
    await p.getByRole('link', { name: '返回课程对话', exact: true }).click()
    await p.getByLabel('向课程提问').first().waitFor()
    await check()
    await p.getByRole('link', { name: '课件精讲', exact: true }).first().click()
    await showTree()
    assert.equal(await p.locator('iframe[title="ForkLearn"]').count(), 1)
    await p.getByRole('link', { name: '返回课程对话', exact: true }).click()
    for (const hash of ['notes', 'growth', 'planning', 'resources']) {
      await p.goto(base + '#' + hash)
      await p.waitForTimeout(550)
      await check()
    }
    await snap('materials')
    await p.getByRole('button', { name: '课件精讲', exact: true }).first().click()
    await p.getByRole('button', { name: /导入「成本与选择/ }).click()
    await p.getByText('已打开课程资料').waitFor()
    await showTree()
    await child.locator('#tree').getByText('成本与选择', { exact: true }).first().waitFor()
    await p.waitForTimeout(700)
    await snap('imported')
    await p.reload()
    await showTree()
    await child.locator('#tree').getByText('成本与选择', { exact: true }).first().waitFor()
    await p.getByRole('button', { name: /导入「成本与选择/ }).click()
    await p.getByText('已打开课程资料').waitFor()
    assert.equal(await child.locator('#tree').getByText('成本与选择', { exact: true }).count(), 1)
    await p.setViewportSize({ width: 390, height: 844 })
    await p.waitForTimeout(400)
    await snap('phone')
    await p.getByRole('link', { name: '返回课程对话', exact: true }).click()
    assert.deepEqual(errors, [])
    console.log('PASS ForkLearn')
  } catch (e) {
    await snap('failure')
    console.log((await p.locator('body').innerText()).slice(0, 300))
    throw e
  } finally {
    await browser.close()
  }
})().catch(e => {
  console.error(e)
  process.exitCode = 1
})
