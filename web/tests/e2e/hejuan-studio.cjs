const { chromium } = require('playwright')
const { resolve } = require('node:path')
const { pathToFileURL } = require('node:url')
const assert = require('node:assert/strict')
const dir = resolve('../../output/playwright')
const url = pathToFileURL(resolve('../../09-hejuan/index.html')).href
;(async () => {
  const b = await chromium.launch({ channel: 'chrome' })
  try {
    for (const width of [1366, 390, 320, 820]) {
      const p = await b.newPage({ viewport: { width, height: 900 } })
      p.setDefaultTimeout(3000)
      const errors = []
      p.on('pageerror', e => errors.push(e.message))
      p.on('request', r => {
        if (/^https?:/.test(r.url())) errors.push(r.url())
      })
      await p.goto(url)
      const check = async () =>
        assert(
          await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
          String(width)
        )
      const shot = async s => {
        await check()
        if (width === 1366 || width === 390)
          await p.screenshot({
            path: resolve(dir, 'hj9-' + width + '-' + s + '.png'),
            fullPage: true,
          })
      }
      await shot('a')
      for (const [k, c] of [
        [0, 2],
        [1, 0],
        [3, 2],
      ]) {
        await check()
        assert(await p.locator('.primary').isDisabled())
        await p.locator('.four button').nth(k).click()
        assert(await p.locator('.primary').isDisabled())
        await p.locator('.three button').nth(c).click()
        await p.locator('.primary').click()
      }
      await check()
      await p.locator('.entries button').first().click()
      await p.locator('.experiment button').nth(1).click()
      assert.match(await p.locator('.compare').innerText(), /实际首项\s*条件概率/)
      await p.locator('.experiment button').first().click()
      await p.locator('.receipt button').first().click()
      assert.match(
        await p.locator('.compare').innerText(),
        /实际首项\s*不放回抽样\s*模拟首项\s*条件概率/
      )
      await shot('b')
      await p.locator('.receipt button').nth(1).click()
      assert.match(await p.locator('.task').first().innerText(), /条件概率/)
      await shot('c')
      if (width === 1366) await p.pdf({ path: resolve(dir, 'hj9.pdf'), format: 'A4' })
      await p.locator('.primary').click()
      await p.locator('.hj-plan').waitFor()
      await check()
      assert.match(await p.locator('.hj-plan').innerText(), /1 个出现过高把握误判/)
      const d = p.waitForEvent('download')
      await p.getByText('导出进度', { exact: true }).click()
      const rows = JSON.parse(require('node:fs').readFileSync(await (await d).path(), 'utf8')).rows
      assert.deepEqual(
        rows.map(([a]) => [a.choice, a.confidence]),
        [
          [0, 2],
          [1, 0],
          [3, 2],
        ]
      )
      await p.getByRole('button', { name: '订正再换题' }).click()
      await p.getByRole('button', { name: '换题验证', exact: true }).last().click()
      await p
        .getByText(/100 班校车/)
        .first()
        .waitFor()
      await check()
      if (width === 1366) {
        for (const answers of [
          [2, 0, 3],
          [0, 1, 0],
        ]) {
          await p.reload()
          for (const choice of answers) {
            await p.locator('.four button').nth(choice).click()
            await p.locator('.three button').last().click()
            await p.locator('.primary').click()
          }
          await p.locator('.entries button').last().click()
          await p.locator('.receipt button').first().click()
          if (answers[0] === 2) {
            assert.equal(await p.locator('.ok').count(), 3)
            assert.equal(await p.locator('.task').count(), 1)
          } else {
            assert.equal(await p.locator('.task').count(), 0)
            assert.match(await p.locator('.receipt').innerText(), /三分钟排不下/)
          }
          await p.locator('.receipt .four button').last().click()
          assert.equal(await p.locator('.task').count(), 3)
        }
      }
      assert.deepEqual(errors, [])
      console.log(width, 'pass')
      await p.close()
    }
  } finally {
    await b.close()
  }
})()
