// Local 06-X visual regression. Never submits a prompt, an exam or a form.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs/promises')

const origin = new URL(process.argv[2] || 'http://127.0.0.1:19048/')
assert.equal(origin.hostname, '127.0.0.1')
assert.equal(origin.protocol, 'http:')
const screenshots = process.argv[3]
const sizes = [
  [1440, 945],
  [1280, 720],
  [820, 1024],
  [390, 844],
  [320, 640],
]
const pages = {
  exams: '.cet-cover, .cet-reader, .pub',
  contests: 'h2',
  schedule: '.sv-stack form',
  resources: '.sv-stack form',
  tools: '.sv-stack textarea',
  notes: '.sv-n-grid',
  growth: '.sv-metrics',
}

async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const errors = []
  if (screenshots) await fs.mkdir(screenshots, { recursive: true })
  try {
    for (const [width, height] of sizes) {
      const page = await browser.newPage({
        locale: 'zh-CN',
        reducedMotion: 'reduce',
        viewport: { width, height },
      })
      page.setDefaultTimeout(18000)
      page.on('pageerror', error => errors.push(error.message.slice(0, 120)))
      page.on('console', log => {
        if (log.type() === 'error') errors.push(log.text().slice(0, 120))
      })
      const button = name => page.getByRole('button', { name, exact: true }).first()
      const capture = async label => {
        await page.evaluate(() => document.fonts.ready)
        const overflow = await page.evaluate(() => {
          const checks = [
            document.documentElement,
            ...document.querySelectorAll(
              '.sv-body, .sv-head, .sv-stack, .study-pane, .study-toolbar, .study-quick, .sv-n-grid'
            ),
          ]
          return checks
            .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
            .map(el => el.className || el.nodeName)
        })
        assert.deepEqual(overflow, [], label + ' at ' + width + ': ' + overflow.join(', '))
        if (screenshots)
          await page.screenshot({
            path: path.join(screenshots, width + '-' + label + '.png'),
            animations: 'disabled',
          })
      }
      await page.goto(origin.href)
      const mode = button('智能模式')
      await mode.waitFor()
      await page.locator('.campus-welcome').waitFor()
      await capture('practice')
      await mode.focus()
      await page.keyboard.press('Enter')
      await page.getByText('绑定教材', { exact: true }).first().waitFor()
      await capture('textbooks')
      await page.keyboard.press('Escape')
      await page.locator('[aria-label="智能模式"][aria-expanded="false"]').waitFor()
      assert.ok(await mode.evaluate(el => document.activeElement === el))
      await button('学习工具').click()
      await page.locator('[data-study-tools]').waitFor()
      await page.keyboard.press('Escape')
      await button('学习进度').click()
      await page.locator('dialog[open]').waitFor()
      await capture('progress')
      await page.keyboard.press('Escape')
      await page.locator('dialog[open]').waitFor({ state: 'hidden' })
      await page.goto(new URL('/learning/student#exams', origin).href)
      await page.locator('.sv-head nav a[aria-current="page"]').first().waitFor()
      for (const [id, selector] of Object.entries(pages)) {
        await page.locator('.sv-head nav a[href="#' + id + '"]').click()
        await page
          .locator('[data-area="' + id + '"]')
          .locator(selector)
          .first()
          .waitFor()
        await capture(id)
      }
      console.log('Passed', width, height)
      await page.close()
    }
    assert.deepEqual(errors, [])
  } finally {
    await browser.close()
  }
}
main().catch(error => {
  console.error(error)
  process.exitCode = 1
})
