const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs/promises')
const { spawnSync } = require('node:child_process')
const chat = process.argv[2] === 'http://127.0.0.1:19040/'
const home = chat || process.argv[2] === 'http://127.0.0.1:19038/'
const url = home ? process.argv[2] + 'learning/student' : process.argv[2]
if (!home) assert.equal(url, 'http://127.0.0.1:19036/learning/student')
assert.equal(process.argv[3], 'offline')
assert.equal(process.env.CAMPUS_MODEL_STOP, '1')
async function main() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const page = await browser.newPage({
    locale: 'zh-CN',
    acceptDownloads: true,
    viewport: { width: 1440, height: 975 },
  })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.on('response', r => {
    if (r.status() >= 400 && r.url().includes('/cn/v1/student/'))
      console.log('status', r.status(), new URL(r.url()).pathname)
  })
  await page.route('**/*', r =>
    new URL(r.request().url()).hostname === '127.0.0.1' ? r.continue() : r.abort()
  )
  page.setDefaultTimeout(10000)
  const shot = name =>
    page.screenshot({
      path: path.join(process.env.DEEPTUTOR_HOME, name + '.png'),
      animations: 'disabled',
    })
  const btn = name => page.getByRole('button', { name, exact: true })
  const sync = () => page.locator('.sv-sync').getByText('已同步', { exact: true }).waitFor()
  const go = async key => {
    await page.goto(url + '#' + key, { waitUntil: 'domcontentloaded' })
    await page.locator('.sv-head [aria-current]').waitFor()
  }
  const failures = []
  async function run(name, fn) {
    try {
      await fn()
      console.log('PASS ' + name)
    } catch (e) {
      console.error('FAIL ' + name, e.stack?.slice(0, 920))
      failures.push(name)
      await shot('failure-' + name).catch(() => {})
      await page.goto('about:blank')
    }
  }
  try {
    await run('home', async () => {
      if (chat) {
        await page.goto(process.argv[2])
        assert.equal(new URL(page.url()).pathname, '/learning/practice')
        await page.getByText('今天想学点什么？').first().waitFor()
        await shot('chat-home')
        const nav = page.getByRole('navigation', { name: '常用学习工具' })
        await nav.getByText('竞赛发现').waitFor()
        await nav.getByText('四六级真题').click()
        await page.locator('.cet-gallery').waitFor()
        await page.getByRole('link', { name: '返回课程对话' }).click()
        await page.getByLabel('向课程提问', { exact: true }).waitFor()
        await page.getByRole('button', { name: '学习工具', exact: true }).click()
        await page.getByRole('navigation', { name: '全部学习工具' }).getByText('竞赛发现').click()
        await page.getByRole('region', { name: '竞赛中心' }).waitFor()
        await go('home')
      } else if (home) {
        await page.goto(process.argv[2], { waitUntil: 'domcontentloaded' })
        assert.equal(new URL(page.url()).pathname, '/learning/student')
        await page
          .locator('.sh-level-0')
          .getByText(/公开原卷/)
          .waitFor()
        assert.equal(await page.locator('[data-desktop-sidebar]').count(), 0)
        const bounds = await page.locator('.sv-body').boundingBox()
        console.log('CHECK desktop layout', JSON.stringify(bounds))
        assert.ok(bounds && bounds.width >= 1400)
      } else await go('home')
      await page.locator('.sv-welcome').waitFor()
      await shot('home')
    })
    if (home) {
      await run('direct', () => require('./student-home.cjs')(page, shot, sync))
      for (const [name, area] of [
        ['cet', 'exams'],
        ['news', 'contests'],
      ]) {
        await run(name, async () => {
          await go(area)
          await require('./student-' + name + '.cjs')(page, shot)
          await sync()
        })
      }
    }
    for (const name of ['notes', 'exams', 'contests'])
      await run(name, async () => {
        await go(name)
        await require('./student-' + name + '.cjs')(page, shot)
        await sync()
      })
    await run('schedule', async () => {
      await go('schedule')
      const at = new Date(Date.now() + 86400000 * 5)
      const date = new Date(+at - at.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
      await page.getByLabel('导入课表').setInputFiles({
        name: 'course.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from('离散数学,' + date + ',09:00,90,16,教学楼'),
      })
      await page.getByText(/已加入 1 项/).waitFor()
      await page.getByRole('combobox', { name: '类别' }).selectOption('考试')
      await page.locator('input[name="name"]').fill('英语期末')
      await page.locator('input[name="at"]').fill(date + 'T15:00')
      await btn('添加日程').click()
      await btn('预览安排').click()
      await btn('加入课表').click()
      await sync()
      await page.reload()
      await page.getByText('考试 · 英语期末').first().waitFor()
      await btn('全部日程').click()
      assert.equal(
        await page.locator('.sv-item').getByText('复习 · 英语期末 · 复习', { exact: true }).count(),
        2
      )
      await shot('schedule')
      if (chat) {
        const api = new URL('/api/question-notebook/practice/cn/v1/student', url).href
        const desk = await (await page.request.get(api + '/desk')).json()
        const { revision, data } = desk.sections.schedule
        const deadline = {
          id: 'campus-deadline', name: '校园算法赛', kind: '报名截止', at: date,
          weeks: 1, minutes: 1, place: '', contest: { id: 'campus', deadline: date, scope: 'campus' },
        }
        const saved = await page.request.post(api + '/save', {
          headers: { 'X-Student-Identity': desk.identity },
          data: { area: 'schedule', revision, data: { ...data, rows: [...data.rows, deadline] } },
        })
        assert.equal(saved.status(), 200)
        await page.goto(process.argv[2])
        await page.getByText('今天想学点什么？').first().waitFor()
        const jump = page.getByRole('navigation', { name: '继续学习' }).getByRole('link', { name: /校园算法赛/ })
        await jump.waitFor()
        assert.ok((await jump.innerText()).includes(date + '（仅日期）'))
        await shot('next-deadline')
        await jump.click()
        const start = page.getByLabel('课表起始日')
        await start.waitFor()
        assert.equal(await start.inputValue(), date)
        await page.locator('.sv-item').getByText(/校园算法赛/).first().waitFor()
        console.log('CHECK course homepage to date-only registration deadline in timetable')
      }
    })
    await run('growth', async () => {
      await go('growth')
      await page.locator('input[name="title"]').fill('线性代数')
      await page.locator('input[name="score"]').fill('87')
      await page.locator('input[name="credits"]').fill('4')
      await btn('保存记录').click()
      await page.getByText('3.70', { exact: true }).waitFor()
      await sync()
      await shot('growth')
    })
    await run('resources', async () => {
      await go('resources')
      await page.locator('input[name="course"]').fill('大学英语')
      await page
        .locator('input[name="file"]')
        .setInputFiles({ name: 'study.md', mimeType: 'text/plain', buffer: Buffer.from('hello') })
      await btn('保存资源').click()
      await btn('下载 study.md').waitFor()
      await sync()
      const [file] = await Promise.all([page.waitForEvent('download'), btn('下载 study.md').click()])
      assert.equal(file.suggestedFilename(), 'study.md')
      await shot('resources')
    })
    await run('tools', async () => {
      await go('tools')
      const [deck] = await Promise.all([page.waitForEvent('download'), btn('项目答辩 PPT').click()])
      assert.match(deck.suggestedFilename(), /pptx$/)
      await page.getByLabel('选择文档').setInputFiles({
        name: 'test.png',
        mimeType: 'image/png',
        buffer: await fs.readFile(path.join(process.env.DEEPTUTOR_HOME, 'ocr.png')),
      })
      await btn('提取文字 / OCR').click()
      await page.waitForFunction(() =>
        document.querySelector('.sv textarea')?.value.includes('2026')
      )
      await btn('显示释义').click()
      await btn('记住了').click()
      await sync()
      await shot('tools')
    })
    await run('mobile', async () => {
      await page.setViewportSize({ width: 390, height: 844 })
      for (const key of [
        'home',
        'notes',
        'exams',
        'contests',
        'schedule',
        'resources',
        'tools',
        'growth',
      ]) {
        await go(key)
        await page.waitForFunction(
          ([k, isChat]) => {
            const active = document.querySelector('.sv-head [aria-current]')
            return isChat && k === 'home'
              ? active?.pathname === '/learning/practice' && !!document.querySelector('.sv-welcome')
              : active?.hash === '#' + k
          },
          [key, chat]
        )
        await page.waitForTimeout(350)
        const overflow = await page.evaluate(() => {
          const node = document.querySelector('.sv-body')
          return node.scrollWidth - node.clientWidth
        })
        await shot('phone-' + key)
        if (overflow > 1) {
          console.log('overflow', key, overflow)
          failures.push('width-' + key)
        }
      }
    })
    await run('feed', async () => {
      const root = process.env.DEEPTUTOR_HOME
      assert.match(path.basename(root), /^cn06[vwx]-check-/)
      const dir = path.join(root, 'data', 'student_feeds')
      await fs.mkdir(dir, { recursive: true })
      const title = '模拟专业联赛 · 本机资料源'
      const notice = {
        id: 'fixture-01',
        title,
        majors: ['计算机'],
        tags: ['程序设计'],
        summary: '合成验收样例',
        url: 'https://example.org/fixture',
      }
      const publish = async rules => {
        await fs.writeFile(
          path.join(dir, 'contests.json'),
          JSON.stringify({ updated: new Date().toISOString(), items: [{ ...notice, rules }] })
        )
      }
      await publish('模拟初版')
      await go('contests')
      const hub = page.getByRole('region', { name: '竞赛中心' })
      await hub.getByRole('article', { name: title }).waitFor()
      await btn('站内消息 · 1').click()
      const notices = hub.locator('div.mr-auto').filter({ hasText: title })
      await notices.getByText(/发现相关竞赛/).waitFor()
      await sync()
      await publish('模拟修订')
      await page.evaluate(() => window.dispatchEvent(new Event('focus')))
      await notices.getByText(/规则或公告有变更/).waitFor()
      await sync()
      await shot('feed')
    })
    await run('conflict', async () => {
      await go('growth')
      await page.locator('input[name="title"]').waitFor()
      await sync()
      const path = '/api/question-notebook/practice/cn/v1/student'
      const desk = await (await page.request.get(new URL(path + '/desk', url).href)).json()
      const growth = desk.sections.growth
      assert.ok(growth)
      const res = await page.request.post(new URL(path + '/save', url).href, {
        headers: { 'X-Student-Identity': desk.identity },
        data: { area: 'growth', revision: growth.revision, data: { ...growth.data, target: 3.8 } },
      })
      assert.equal(res.status(), 200)
      await page.getByLabel('目标绩点').fill('3.9')
      await page.getByText(/其他窗口已修改/).waitFor()
      await go('resources')
      await page.locator('input[name="course"]').fill('独立保存')
      await page.locator('input[name="name"]').fill('样例')
      await page.locator('input[name="link"]').fill('https://example.org/')
      await btn('保存资源').click()
      await page.waitForFunction(async p => {
        const next = await (await fetch(p + '/desk')).json()
        return next.sections.resources.data.list.some(x => x.course === '独立保存')
      }, path)
      const next = await (await page.request.get(new URL(path + '/desk', url).href)).json()
      assert.equal(next.sections.growth.data.target, 3.8)
      await shot('conflict')
    })
    assert.deepEqual(errors, [])
    assert.deepEqual(failures, [])
  } finally {
    await browser.close()
  }
  const prev = spawnSync(
    process.execPath,
    [path.join(__dirname, 'study-chat.cjs'), url.replace('/student', '/practice'), 'offline'],
    { stdio: 'inherit' }
  )
  assert.equal(prev.status, 0)
  if (chat) {
    const calendar = spawnSync(process.execPath, [path.join(__dirname, 'student-contest-calendar.cjs')], {
      stdio: 'inherit',
      env: {
        ...process.env,
        WEB_BASE_URL: new URL(url).origin,
        CONTEST_CALENDAR_EVIDENCE: process.env.DEEPTUTOR_HOME,
      },
    })
    assert.equal(calendar.status, 0)
  }
}
main().catch(e => {
  console.error(e)
  process.exitCode = 1
})
