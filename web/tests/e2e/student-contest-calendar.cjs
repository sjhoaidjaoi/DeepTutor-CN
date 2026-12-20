const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { chromium, expect } = require('@playwright/test')
const snapshot = require('../../../deeptutor/services/cn_study/contest_seed.json')

async function run() {
  const base = new URL(process.env.WEB_BASE_URL || 'http://127.0.0.1:19140')
  assert.equal(base.hostname, '127.0.0.1', 'Use the local student-centre development server')
  const browser = await chromium.launch({ channel: 'chrome' })
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
      timezoneId: 'Asia/Shanghai',
    })
    await page.clock.setFixedTime(new Date('2027-01-17T17:00:00+08:00'))
    const title = '合成赛事甲赛道 · 全国报名与校内选拔信息校对演练'.repeat(4)
    const first = {
      id: 'replay-a',
      title,
      url: 'https://notice.example.edu/track-a',
      register: 'https://signup.example.edu/track-a',
      open: '2027-01-01',
      deadline: '2027-01-18T18:00:00+08:00',
      deadlineScope: 'national',
      date: '2027-02-05',
      tags: [],
      majors: [],
      summary: '合成公告',
    }
    const second = {
      ...first,
      id: 'replay-b',
      title: '合成赛事乙赛道',
      deadline: '2027-01-18',
      deadlineScope: 'campus',
    }
    const original = {
      id: 'old',
      name: '旧版课表课程',
      kind: '课程',
      at: '2027-01-18T17:30',
      minutes: 90,
      weeks: 1,
      place: '教室',
    }
    const workspaces = new Map([
      ['d-a', { schedule: { revision: 1, data: { rows: [original], seen: [], alerts: false } } }],
      ['d-b', {}],
    ])
    const rows = () => workspaces.get('d-a').schedule.data.rows
    let feed = [first, second, snapshot.items[0]]
    let revision = 1
    let state = 'cached'
    let writesInB = 0
    await page.route('**/*', async route => {
      const req = route.request()
      const url = new URL(req.url())
      if (url.origin !== base.origin) return route.abort()
      if (!url.pathname.startsWith('/api/')) return route.continue()
      if (url.pathname === '/api/modules') return route.fulfill({ json: { modules: [] } })
      const endpoint = url.pathname.split('/student/')[1]
      const scope = url.searchParams.get('dt_workspace')
      const sections = workspaces.get(scope)
      const json = value => route.fulfill({ json: value })
      if (!endpoint || !sections) return route.fulfill({ status: 404 })
      if (endpoint === 'desk')
        return json({ identity: scope, sections, quota: { enabled: false, tasks: [] } })
      if (endpoint === 'feed/exams') return json({ items: [], updated: '' })
      if (endpoint === 'feed/contests')
        return json({
          items: feed,
          updated: '2027-01-17T09:00:00Z',
          contestSync: {
            state,
            checked: `2027-01-17T09:00:0${revision}Z`,
            total: 2,
            ok: state === 'ok' ? 2 : 0,
            refreshed: state === 'ok' ? [first.id, second.id] : [],
          },
        })
      if (endpoint === 'teams' && req.method() === 'GET') return json([])
      assert.equal(endpoint, 'save')
      assert.equal(req.headers()['x-student-identity'], scope)
      const body = req.postDataJSON()
      assert.equal(body.revision, sections[body.area]?.revision ?? 0)
      if (scope === 'd-b') writesInB++
      sections[body.area] = { revision: body.revision + 1, data: body.data }
      return json({ revision: body.revision + 1 })
    })

    const visit = (workspace, area) =>
      page.goto(new URL(`/learning/student?dt_workspace=${workspace}#${area}`, base).href, {
        waitUntil: 'domcontentloaded',
      })
    const article = name => page.getByRole('article', { name, exact: true })
    const button = (name, root = page) => root.getByRole('button', { name, exact: true })
    const sync = () =>
      expect(page.locator('.sv-sync').getByText('已同步', { exact: true })).toBeVisible()
    const focus = () => page.evaluate(() => window.dispatchEvent(new Event('focus')))
    const noOverflow = () =>
      expect
        .poll(() =>
          page
            .locator('.sv-body')
            .evaluate(element =>
              Math.max(
                document.documentElement.scrollWidth - window.innerWidth,
                element.scrollWidth - element.clientWidth
              )
            )
        )
        .toBeLessThanOrEqual(0)
    const shot = async name => {
      const dir = process.env.CONTEST_CALENDAR_EVIDENCE
      if (!dir) return
      await fs.mkdir(dir, { recursive: true })
      await page.screenshot({ path: path.join(dir, name + '.png'), fullPage: true })
    }

    await visit('d-a', 'contests')
    const real = article(snapshot.items[0].title)
    await button('查看详情', real).click()
    await expect(real.getByRole('link', { name: '官方通知', exact: true })).toHaveAttribute(
      'href',
      'https://se.xjtu.edu.cn/info/1102/4079.htm'
    )
    await expect(real.getByRole('link', { name: '报名入口', exact: true })).toHaveAttribute(
      'href',
      'https://www.swcontest.com.cn/'
    )
    await expect(real.getByText('已截止', { exact: true }).first()).toBeVisible()

    const trackA = article(first.title)
    await button('收藏' + first.title, trackA).click()
    await button('查看详情', trackA).click()
    await expect(trackA.getByText(/报名状态未核实/)).toBeVisible()
    await button('加入课表', trackA).click()
    const preview = trackA.getByRole('region', { name: '预览报名截止' })
    await expect(preview.getByText(/全国报名截止.*2027-01-18 18:00/)).toBeVisible()
    await expect(preview.getByText(/旧版课表课程/)).toBeVisible()
    await expect(preview.getByRole('link', { name: '查看原公告' })).toHaveAttribute(
      'href',
      first.url
    )
    await expect(preview.getByRole('link', { name: '官方报名平台' })).toHaveAttribute(
      'href',
      first.register
    )
    assert.equal(rows().length, 1)
    await noOverflow()
    await preview.scrollIntoViewIfNeeded()
    await shot('contest-preview-390')
    await button('确认加入课表', preview).evaluate(element => {
      element.click()
      element.click()
    })
    await expect(trackA.getByRole('link', { name: /已加入课表/ })).toBeVisible()
    await sync()
    assert.deepEqual(
      rows().map(row => row.at),
      [original.at, first.deadline]
    )

    const trackB = article(second.title)
    await button('查看详情', trackB).click()
    await button('加入课表', trackB).click()
    await expect(trackB.getByText(/校内报名截止.*2027-01-18.*仅日期/)).toBeVisible()
    await button('确认加入课表', trackB).click()
    const downloaded = page.waitForEvent('download')
    await button('导出日历', trackB).click()
    assert.match(
      await fs.readFile(await (await downloaded).path(), 'utf8'),
      /DTSTART;VALUE=DATE:20270118/
    )
    await sync()
    assert.deepEqual(
      rows().map(row => row.at),
      [original.at, first.deadline, second.deadline]
    )
    await trackB.getByRole('link', { name: /已加入课表/ }).click()
    await expect(page.getByLabel('课表起始日')).toHaveValue('2027-01-18')
    await expect(page.locator('.sv-item')).toHaveCount(3)
    const rowA = page.locator('.sv-item').filter({ hasText: title })
    await noOverflow()
    await rowA.scrollIntoViewIfNeeded()
    await shot('contest-schedule-before-390')

    await button('编辑课表时间', rowA).click()
    await rowA.getByLabel('课表截止时间').fill('2027-01-19T17:00')
    await button('保存课表时间', rowA).click()
    await sync()
    const manual = rows().find(row => row.contest?.id === first.id).at
    feed = [{ ...first, deadline: '2027-01-20T18:00:00+08:00' }, second, snapshot.items[0]]
    revision++
    state = 'ok'
    await focus()
    const change = page.getByRole('region', { name: title + ' · 报名变更', exact: true })
    await expect(change.getByText(/你已手动修改.*2027-01-19 17:00/)).toBeVisible()
    await expect(change.getByText(/最新公告.*2027-01-20 18:00/)).toBeVisible()
    await noOverflow()
    await change.scrollIntoViewIfNeeded()
    await shot('contest-schedule-change-390')
    await button('保留当前日程', change).click()
    await sync()
    assert.equal(rows().find(row => row.contest?.id === first.id).at, manual)
    await page.reload()
    await expect(page.getByLabel('课表起始日')).toBeVisible()
    await expect(change).toHaveCount(0)

    feed = [{ ...first, deadline: '2027-01-21T18:00:00+08:00' }, second, snapshot.items[0]]
    revision++
    await focus()
    await button('更新课表', change).click()
    await sync()
    assert.deepEqual(
      rows().map(row => row.at),
      [original.at, feed[0].deadline, second.deadline]
    )
    await expect(rowA).toContainText('2027-01-21 18:00')
    await noOverflow()
    await rowA.scrollIntoViewIfNeeded()
    await shot('contest-schedule-after-390')

    state = 'offline'
    revision++
    await focus()
    await expect(page.getByText(/来源暂无法刷新/)).toBeVisible()
    await expect(rowA).toContainText('2027-01-21 18:00')
    feed = [feed[0], { ...second, registrationStatus: 'unavailable' }, snapshot.items[0]]
    state = 'ok'
    revision++
    await visit('d-a', 'contests?item=' + second.id)
    await expect(trackB.getByText('报名入口已失效', { exact: true }).first()).toBeVisible()
    await expect(trackB.getByRole('link', { name: '报名入口', exact: true })).toHaveCount(0)
    await trackB.getByRole('link', { name: /已加入课表/ }).click()
    await expect(page.locator('.sv-item').filter({ hasText: second.title })).toBeVisible()
    feed = [
      feed[0],
      { ...second, registrationStatus: 'withdrawn', open: undefined, deadline: undefined },
      snapshot.items[0],
    ]
    state = 'ok'
    revision++
    await focus()
    const withdrawn = page.getByRole('region', { name: second.title + ' · 报名变更', exact: true })
    await button('移除撤回日程', withdrawn).click()
    await sync()
    assert.equal(rows().length, 2)

    await visit('d-a', 'contests?item=' + second.id)
    await expect(trackB.getByText('报名已撤回', { exact: true }).first()).toBeVisible()
    await expect(trackB.getByRole('link', { name: '报名入口', exact: true })).toHaveCount(0)
    await page.getByRole('button', { name: /^站内消息/ }).click()
    await expect(page.getByText(/报名时间、规则或公告有变更/).first()).toBeVisible()
    await noOverflow()

    await visit('d-a', 'contests?item=' + first.id)
    await button('开始跟进',trackA).click()
    await trackA.getByLabel('个人报名进度').selectOption('准备材料')
    await trackA.getByRole('checkbox',{name:/核对资格/}).check()
    await trackA.getByLabel('分工与备忘').fill('队内准备展示材料')
    await sync()
    await visit('d-a','contests')
    await button('正在跟进').click()
    await expect(trackB).toHaveCount(0)
    await button('查看详情', trackA).click()
    await expect(trackA.getByLabel('个人报名进度')).toHaveValue('准备材料')
    await expect(trackA.getByLabel('分工与备忘')).toHaveValue('队内准备展示材料')
    const tasks = trackA.getByRole('region',{name:'我的备赛清单'})
    await tasks.scrollIntoViewIfNeeded()
    await noOverflow()
    await shot('race-plan')
    const addTasks = tasks.getByRole('button',{name:/写入 .*项备赛日程/})
    await addTasks.evaluate(el => { el.click(); el.click() })
    await sync()
    const prep = rows().filter(r=>r.id.startsWith('prep:'))
    assert.equal(prep.length,3)
    assert.equal(new Set(prep.map(x=>x.id)).size,3)
    console.log('CHECK race planning, progress and duplicate-free calendar')
    await visit('d-b', 'schedule')
    await button('全部日程').click()
    await expect(page.getByText('当前范围内暂无日程')).toBeVisible()
    assert.equal(writesInB, 0)
    console.log(
      'PASS: 390px legacy schedule, preview, deduplication, date-only ICS, keep, update, offline, withdrawal and workspace isolation'
    )
  } finally {
    await browser.close()
  }
}

run().catch(error => {
  console.error(error)
  process.exitCode = 1
})
