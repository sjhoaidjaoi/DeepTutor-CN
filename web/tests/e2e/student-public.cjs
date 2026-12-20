// Opt-in, public documents only. Refuse to write to a real student profile.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright')
const { execFileSync } = require('node:child_process')
const root = process.env.DEEPTUTOR_HOME
const url = process.argv[2]
assert.match(path.basename(root), /^cn06x-check-/)
assert.equal(url, 'http://127.0.0.1:19040/')
assert.equal(process.env.CAMPUS_MODEL_STOP, '1')
assert.equal(process.env.DEEPTUTOR_CN_EXTRACT, '1')
async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const page = await browser.newPage({ locale: 'zh-CN', viewport: { width: 1430, height: 945 } })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.on('response', r => {
    if (r.status() >= 400) console.log('HTTP', r.status(), new URL(r.url()).pathname.slice(0, 96))
  })
  await page.route('**/*', r => {
    const u = new URL(r.request().url())
    if (
      u.hostname === '127.0.0.1' ||
      (['eol.nju.edu.cn', 'rsbenglish.com'].includes(u.hostname) &&
        u.pathname.endsWith('.mp3') &&
        r.request().method() === 'GET')
    )
      return r.continue()
    return r.abort()
  })
  page.setDefaultTimeout(18000)
  const btn = name => page.getByRole('button', { name, exact: true })
  const shot = name =>
    page.screenshot({ path: path.join(root, name + '.png'), animations: 'disabled' })
  const sync = () => page.locator('.sv-sync').getByText('已同步', { exact: true }).waitFor()
  const noOverflow = async () =>
    assert.equal(
      await page.evaluate(() =>
        Array.from(document.querySelectorAll('.sv-body,body')).some(
          e => e.scrollWidth > e.clientWidth + 1
        )
      ),
      false
    )
  try {
    await page.goto(url)
    await page.getByText('今天想学点什么？').first().waitFor()
    const nav = page.getByRole('navigation', { name: '常用学习工具' })
    await nav.getByText('四六级真题').waitFor()
    await shot('home')
    await nav.getByText('四六级真题').click()
    await page.locator('.cet-cover').first().waitFor()
    await shot('shelf')
    for (const [level, suite, first] of [
      ['四', '一', 'C'],
      ['六', '一', null],
      ['四', '二', null],
      ['六', '二', null],
    ]) {
      const title = '2026年6月大学英语' + level + '级真题卷（' + suite + '）'
      const load = page.waitForResponse(r => r.url().includes('/student/cet/'), { timeout: 60000 })
      await btn(title).click()
      const res = await load
      assert.equal(res.status(), 200)
      const doc = await res.json()
      assert.equal(doc.questions.length, 57)
      assert.equal(doc.graded, 55)
      assert.ok(doc.compared >= 50)
      assert.equal(doc.conflicts.length, 0)
      assert.ok(doc.questions.every(q => q.explanation))
      if (first) assert.equal(doc.questions[0].answer, first)
      await page.locator('.cet-question').last().waitFor()
      assert.equal(await page.locator('.cet-question').count(), 57)
      assert.equal(await page.locator('.ex-analysis').count(), 0)
      await btn('播放原音').click()
      await page.waitForFunction(
        () => document.querySelector('.cet-audio audio')?.currentTime > 0.45,
        null,
        { timeout: 30000 }
      )
      await page.getByLabel('听力倍速').selectOption('1.25')
      const audio = await page
        .locator('.cet-audio audio')
        .evaluate(a => [a.currentTime, a.playbackRate, a.duration])
      assert.equal(audio[1], 1.25)
      await btn('暂停听力').click()
      const options = page.locator('#cet-q-0 .ex-answers button')
      await options.nth(doc.questions[0].answer.charCodeAt(0) - 65).click()
      await page
        .locator('#cet-q-1 .ex-answers button')
        .nth(doc.questions[1].answer === 'A' ? 1 : 0)
        .click()
      await sync()
      await page.locator('.sv-body').evaluate(el => (el.scrollTop = 0))
      await shot(level + suite + '-paper')
      await page.reload()
      await page.locator('#cet-q-0 .ex-answers button[aria-pressed=true]').waitFor()
      await page.locator('#cet-q-55 textarea').fill('Campus learning helps students.')
      await btn('提交试卷').click()
      await btn('确认交卷').click()
      await page.getByText('客观题答对 1 / 55', { exact: true }).waitFor()
      assert.equal(await page.locator('.ex-analysis').count(), 57)
      await page.locator('#cet-q-0 .ex-analysis').getByText('正确', { exact: true }).waitFor()
      await page.locator('#cet-q-1 .ex-analysis').getByText('错误', { exact: true }).waitFor()
      await page.getByText(/4 个英文单词/).waitFor()
      await sync()
      await shot(level + suite + '-graded')
      await page.setViewportSize({ width: 390, height: 844 })
      await noOverflow()
      await shot(level + suite + '-mobile')
      await page.setViewportSize({ width: 1430, height: 945 })
      console.log(
        'PASS',
        level + suite,
        doc.questions.length,
        doc.graded,
        doc.compared,
        'audio',
        audio
      )
      await btn('完成回顾').click()
      await sync()
    }
    await page.locator('.sv-head nav').getByText('竞赛', { exact: true }).click()
    await page.locator('article').first().waitFor()
    assert.equal(await page.getByText('演示', { exact: true }).count(), 0)
    await page.getByText('赛事发现', { exact: true }).first().click()
    const signup = page.locator('article a[href^="https://"]').first()
    await signup.waitFor()
    console.log(
      'PASS contest entries',
      await page.locator('article').count(),
      new URL(await signup.getAttribute('href')).hostname
    )
    await shot('contests')
    await page.setViewportSize({ width: 390, height: 844 })
    await noOverflow()
    await page.locator('.sv-brand').click()
    await btn('学习工具').click()
    await page.getByRole('navigation', { name: '全部学习工具' }).getByText('四六级真题').waitFor()
    await noOverflow()
    await shot('home-mobile')
    assert.deepEqual(errors, [])
    console.log('PASS mobile, no uncaught browser errors')
  } catch (e) {
    await shot('failed')
    console.error('DETAIL', errors, (await page.locator('body').innerText()).slice(0, 170))
    throw e
  } finally {
    await browser.close()
  }
  execFileSync(
    process.execPath,
    [path.join(__dirname, 'study-chat.cjs'), url + 'learning/practice', 'offline'],
    { stdio: 'inherit' }
  )
}
main().catch(e => {
  console.error(e)
  process.exitCode = 1
})
