// Only against scripts.reader_local --verify-reader (temporary offline library).
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
;(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const p = await browser.newPage({ viewport: { width: 1400, height: 850 } })
  const errors = []
  p.setDefaultTimeout(14000)
  p.on('pageerror', e => errors.push(e.message))
  p.on('response', r => {
    if (r.status() >= 400) console.log('http', r.status(), new URL(r.url()).pathname)
  })
  const d = p.locator('.hj-reader')
  const btn = name => d.getByRole('button', { name, exact: true })
  const snap = async tag => {
    if (process.env.READER_OUTPUT)
      await p.screenshot({ path: path.join(process.env.READER_OUTPUT, tag + '.png') })
  }
  try {
    await p.goto('http://127.0.0.1:19064/learning/practice?dt_workspace=#closebook?reader=1')
    await btn('框选').waitFor()
    await d.locator('.hj-sheet img').evaluate(e => e.decode())
    await snap('reader')
    const choose = d.getByLabel('切换研读课件')
    const pdf = await choose.inputValue()
    p.once('dialog', message => message.accept())
    await d.getByLabel('导入研读课件').setInputFiles(
      ['甲', '乙'].map(title => ({
        name: '测试' + title + '.md',
        mimeType: 'text/markdown',
        buffer: Buffer.from(
          '# 讲义' + title + '\n固定成本是指一定范围内不随产量变化而变化的成本。'
        ),
      }))
    )
    await d.locator('.hj-copy h2').filter({ hasText: '讲义乙' }).waitFor()
    console.log(
      'reader mounts',
      await d.evaluateAll(els =>
        els.map(e => [e.open, e.querySelector('select')?.options.length, e.style.display])
      )
    )
    await p.waitForFunction(() => document.querySelectorAll('.hj-reader').length === 1)
    assert.equal(await choose.locator('option').count(), 3)
    await choose.selectOption(pdf)
    await btn('定位追问').first().click()
    await d.locator('.hj-sheet i').waitFor()
    await btn('取消引用').click()
    await d.locator('.hj-sheet img').evaluate(e => e.decode())
    await btn('重点页').click()
    await btn('框选').click()
    const r = await d.locator('.hj-sheet').boundingBox()
    await p.mouse.move(r.x + r.width * 0.03, r.y + r.height * 0.22)
    await p.mouse.down()
    await p.mouse.move(r.x + r.width * 0.94, r.y + r.height * 0.34, { steps: 8 })
    await p.mouse.up()
    const excerpt = await d.locator('.hj-selection span').innerText()
    assert.match(excerpt, /机会成本/)
    await btn('收题').click()
    const ask = async question => {
      await d.getByLabel('分支问题').fill(question)
      await btn('本页检索').click()
      await d.getByRole('heading', { name: question, exact: true }).waitFor()
    }
    await ask('怎样理解机会成本？')
    await ask('可以说清楚些吗？')
    await btn('上一问').click()
    await snap('branch')
    await btn('返回主线').click()
    await btn('笔记').click()
    await d.getByLabel('页边笔记').fill('复习机会成本')
    await btn('下一页').click()
    await d.locator('.hj-guide h2').filter({ hasText: '多生产一件' }).waitFor()
    await p.reload()
    await d.locator('.hj-guide h2').filter({ hasText: '多生产一件' }).waitFor()
    await btn('对话树 2').click()
    await d.locator('.hj-branch button').first().click()
    await d.locator('.hj-sheet i').waitFor()
    await btn('笔记').click()
    assert.equal(await d.getByLabel('页边笔记').inputValue(), '复习机会成本')
    await btn('习题').click()
    await d.getByLabel('随练答案').fill('机会成本')
    await btn('核对原文').click()
    await d.getByText('与原文一致', { exact: true }).waitFor()
    await snap('exercise')
    assert.ok((await d.locator('.hj-point').count()) >= 3)
    await btn('复习本').click()
    await d.locator('.hj-point').first().waitFor()
    const [file] = await Promise.all([p.waitForEvent('download'), btn('导出笔记').click()])
    assert.match(require('fs').readFileSync(await file.path(), 'utf8'), /复习机会成本/)
    await btn('同步精讲').click()
    await btn('速记卡').first().click()
    await btn('复习本').click()
    await btn('核对答案').first().click()
    await d.locator('blockquote').first().waitFor()
    await btn('同步精讲').click()
    await btn('展开或收起目录').click()
    for (const width of [820, 390, 320]) {
      await p.setViewportSize({ width, height: 795 })
      await snap('mobile' + width)
      assert.ok(
        await d.evaluate(e =>
          [e, ...e.querySelectorAll('.hj-head,.hj-body,.hj-guide,.hj-tabs')].every(
            n => n.scrollWidth <= n.clientWidth + 1
          )
        )
      )
    }
    await btn('返回自测').click()
    await p.locator('.qt-controls select').last().selectOption(pdf)
    await p.getByText('生成并开始', { exact: true }).click()
    await p.locator('.qt-question').waitFor()
    await p.locator('.qt-options label').first().click()
    await p.getByText('很确定', { exact: true }).first().click()
    await p.getByText('合卷研读', { exact: true }).click()
    await d.getByRole('alert').waitFor()
    await btn('返回自测').click()
    await p.locator('.qt-options input:checked').first().waitFor()
    await p.locator('.qt-confidence input:checked').first().waitFor()
    await p.getByText('概率论专项', { exact: true }).first().click()
    await snap('legacy')
    assert.deepEqual(errors, [])
    console.log('Reader checks passed')
  } catch (e) {
    await snap('failure')
    console.log((await p.locator('body').innerText()).slice(-650), errors)
    throw e
  } finally {
    await browser.close()
  }
})()
