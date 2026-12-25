// From web/: node scripts/build-closebook.mjs && node tests/e2e/closebook.cjs
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const file = path.resolve(process.argv[2] || '../.pytest_tmp/closebook/index.html')
async function run() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    const page = await browser.newPage({ locale: 'zh-CN' })
    const b = name => page.getByRole('button', { name, exact: true }).first()
    const click = async name => b(name).click()
    const body = () => page.locator('body').innerText()
    const txt = text => page.getByText(text).first()
    const pick = async (i, c) => {
      await page.locator('.hj-options label').nth(i).click()
      await page.locator('.hj-confidence label').nth(c).click()
      await click('查看判断')
    }
    const init = () => page.goto(pathToFileURL(file).href)
    const size = async (width, height, tag) => {
      await page.setViewportSize({ width, height })
      await page.locator('.hj').waitFor()
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), tag)
    }
    const external = [],
      errors = []
    page.on('request', r => {
      if (/^https?:/.test(r.url())) external.push(r.url().split('/')[2])
    })
    page.on('pageerror', e => errors.push(e.message))

    await init()
    await size(1440, 900, 'initial')
    await size(1280, 720, 'laptop')
    await size(820, 1030, 'pad')
    await size(320, 680, 'small')
    await size(390, 844, 'mobile')
    await size(1366, 855, 'title')
    assert(await b('查看判断').isDisabled())
    await pick(0, 2)
    await size(1366, 855, 'explain')
    await click('有误')
    assert((await body()).includes('16 / 20'))
    await click('复习单')
    await size(1366, 855, 'rush')
    await click('3 分钟')
    assert((await body()).includes('这次放不下'))
    await click('6 分钟')
    await click('订正再换题')
    await click('换题验证')
    await pick(1, 1)
    await size(1366, 855, 'fix')
    await page.locator('.hj-fix input').fill('50')
    await click('核对')
    assert((await body()).includes('重新观察'))
    await page.locator('.hj-fix input').fill('80')
    await click('核对')
    assert((await body()).includes('原题仍保留'))
    await click('查看复习单')
    assert((await body()).includes('等待复测'))
    const download = page.waitForEvent('download')
    await click('导出进度')
    const path = await (await download).path()
    page.on('dialog', d => d.accept())
    await click('重新自测')
    await page.locator('.hj input[type=file]').setInputFiles(path)
    await txt('已载入本地记录').waitFor()
    await page
      .locator('.hj input[type=file]')
      .setInputFiles({ name: 'bad.json', mimeType: 'application/json', buffer: Buffer.from('{}') })
    await txt('无法读取这份进度').waitFor()
    await click('关闭提示')
    await click('先测一道')
    await pick(0, 0)
    await click('换题验证')
    await pick(3, 2)
    await click('下一知识点')
    await pick(3, 2)
    await click('换题验证')
    await pick(1, 1)
    await click('查看复习单')
    await size(390, 844, 'mplan')
    assert.equal(await page.locator('.hj-log').count(), 3)
    assert.deepEqual(external, [])
    assert.deepEqual(errors, [])
    console.log(
      'three topics, 6 judgments, correction, export restore and malformed import, no external requests, no errors'
    )
  } finally {
    await browser.close()
  }
}
run().catch(err => {
  console.error(err)
  process.exitCode = 1
})
