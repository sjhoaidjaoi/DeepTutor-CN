// Local browser regression. Never submits a question, edits a note or answers an exam.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs/promises')

const origin = new URL(process.argv[2] || 'http://127.0.0.1:19048/')
assert.equal(origin.hostname, '127.0.0.1')
assert.equal(origin.protocol, 'http:')
const screenshots = process.argv[3]
const cases = [
  ['notes', '笔记', '.sv-n-grid'],
  ['schedule', '课表', '.sv-stack form'],
  ['resources', '我的资料', '.course-shelf'],
  ['tools', '工具箱', '[data-area="tools"] .sv-stack h2'],
  ['growth', '成绩与复盘', '.sv-metrics'],
  ['planning', '学习规划', '.route-list'],
  ['contests', '竞赛发现', '[data-area="contests"] h2'],
  ['exams', '四六级真题', '.cet-reader,.cet-gallery,.pub'],
]

async function main() {
  if (screenshots) await fs.mkdir(screenshots, { recursive: true })
  const browser = await chromium.launch({ channel: 'chrome' })
  try {
    for (const [width, height] of [
      [1440, 945],
      [1280, 720],
      [820, 1024],
      [390, 844],
      [360, 800],
      [320, 640],
    ]) {
      const page = await browser.newPage({ viewport: { width, height }, locale: 'zh-CN' })
      const errors = []
      page.on('pageerror', err => errors.push(err.message))
      page.on('console', msg => {
        if (msg.type() === 'error') errors.push(msg.text().slice(0, 110))
      })
      page.setDefaultTimeout(14000)
      const btn = name => page.getByRole('button', { name, exact: true }).first()
      const draft = page.getByRole('textbox', { name: '向课程提问' })
      const screenshot = async id => {
        await page.evaluate(() => document.fonts.ready)
        const overflow = await page.evaluate(() =>
          [
            document.documentElement,
            ...document.querySelectorAll(
              '.home-tool-frame, .sv-body, .sv-n-grid, .sv-n-head, .sv-n-paper, .home-tool-bar'
            ),
          ]
            .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 2)
            .map(el => el.className || el.nodeName)
        )
        assert.deepEqual(overflow, [], id + ' ' + width + ' ' + overflow.join(', '))
        if (screenshots)
          await page.screenshot({
            path: path.join(screenshots, width + '-' + id + '.png'),
            animations: 'disabled',
          })
      }
      await page.goto(new URL('/learning/practice?dt_workspace=', origin).href)
      await draft.fill('浏览器检查草稿，不发送')
      const initial = new URL(page.url())
      const handle = await draft.elementHandle()
      const sidemenu = page.locator(width < 768 ? '.zl-dock' : '[data-desktop-sidebar] .zl-nav')
      const groups = { resources: '课程', exams: '练习', growth: '成长', planning: '成长' }
      assert.equal(await sidemenu.getByRole('link').count(), 5)
      for (const [id, title, ready] of cases) {
        await btn('学习工具').click()
        const menu = page.locator('[data-study-tools]:visible')
        await menu.getByRole('link', { name: title, exact: true }).click()
        await page.locator('.home-tool-frame[data-tool="' + id + '"]').waitFor()
        if (id === 'schedule') await btn('＋ 添加日程').click()
        await page.locator(ready).first().waitFor()
        await page.mouse.move(width - 8, height - 8)
        await page.waitForTimeout(280)
        assert.equal(new URL(page.url()).pathname, initial.pathname)
        assert.equal(new URL(page.url()).search, initial.search)
        assert.equal(await handle.evaluate(el => el.isConnected), true)
        assert.equal(await page.locator('.sv-head:visible').count(), 0)
        assert.equal(await page.locator('[data-study-tools]:visible').count(), 0)
        assert.equal(
          await sidemenu.locator('[aria-current="page"]').getAttribute('aria-label'),
          groups[id] || '更多'
        )
        await screenshot(id)
        if (id === 'resources') {
          const tabs = page.getByRole('navigation', { name: '我的资料' })
          await tabs.getByRole('link', { name: '知识库' }).click()
          await page.locator('.home-knowledge #knowledge-bases-panel').waitFor()
          await screenshot('knowledge')
          const updated = page.waitForResponse(
            r => new URL(r.url()).pathname.endsWith('/cn/v1/courses') && r.ok()
          )
          await tabs.getByRole('link', { name: '收藏' }).click()
          await updated
          await page.locator('.saved-materials form').waitFor()
          await screenshot('saved')
          assert.equal(
            await sidemenu.locator('[aria-current="page"]').getAttribute('aria-label'),
            groups[id] || '更多'
          )
          assert.equal(new URL(page.url()).pathname, initial.pathname)
          assert.equal(await handle.evaluate(el => el.isConnected), true)
        }
        if (id === 'tools') {
          await page.getByRole('heading', { name: '常用模板' }).waitFor()
          await page.getByRole('heading', { name: '网站导航' }).waitFor()
        }
        if (id === 'growth') {
          const filters = page.getByRole('group', { name: '按掌握状态筛选' })
          const rows = await filters.getByRole('button').evaluateAll(buttons =>
            new Set(buttons.map(b => b.getBoundingClientRect().top)).size)
          assert.equal(rows, width >= 940 ? 1 : 2)
        }
        if (id === 'notes') {
          const toggle = btn('目录')
          if (await toggle.isVisible()) {
            await toggle.click()
            await page.locator('.sv-n-shelf').waitFor()
            await screenshot('shelf')
            await toggle.click()
          }
          if (await btn('专注写作').isVisible()) {
            await btn('专注写作').click()
            await btn('退出专注').click()
          }
          await page.goBack()
          assert.equal(await draft.inputValue(), '浏览器检查草稿，不发送')
          await page.goForward()
          await page.locator('.sv-n-grid').waitFor()
        }
        console.log('ok', width, title)
      }
      await page.getByRole('link', { name: '返回课程对话' }).click()
      assert.equal(await draft.inputValue(), '浏览器检查草稿，不发送')
      assert.equal(await handle.evaluate(el => el.isConnected), true)
      await btn('学习工具').click()
      await page
        .locator('[data-study-tools]:visible')
        .getByRole('link', { name: '笔记', exact: true })
        .click()
      await page.locator('.sv-n-grid').waitFor()
      await page.reload()
      await page.locator('.home-tool-frame .sv-n-grid').waitFor()
      assert.deepEqual(errors, [])
      await page.close()
    }
  } finally {
    await browser.close()
  }
}
main().catch(err => {
  console.error(err)
  process.exitCode = 1
})
