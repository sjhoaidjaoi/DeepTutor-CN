const assert = require('node:assert/strict')

// Read-only checks on the isolated public metadata snapshot. Leave the page ready for student-contests.cjs.
module.exports = async function news(page, shot) {
  assert.equal(new URL(page.url()).hostname, '127.0.0.1')
  const hub = page.getByRole('region', { name: '竞赛中心' })
  const button = (name, root = hub) => root.getByRole('button', { name, exact: true })
  const article = name => hub.getByRole('article', { name, exact: true })
  const visual = article('第二十届全国大学生软件创新大赛')
  const cards = hub.getByRole('article')
  const view = page.viewportSize()
  try {
    if (view && view.width < 1280) await page.setViewportSize({ width: 1440, height: 900 })
    await button('竞赛动态').click()
    await hub.getByText(/已核验快照/).waitFor()
    await button('全部竞赛').click()
    await visual.getByText('示范性软件学院联盟').waitFor()
    await visual.getByText(/跨专业、跨校/).waitFor()
    await visual.getByText(/发布/).waitFor()
    assert.equal(await hub.getByText(/教学示例|演示/).count(), 0)
    assert.equal(
      await visual.getByRole('link', { name: /官方报名|报名平台/ }).getAttribute('href'),
      'https://www.swcontest.com.cn/'
    )
    if (view) {
      const first = await cards.nth(0).boundingBox()
      const second = await cards.nth(1).boundingBox()
      assert(
        first && second && second.x > first.x && Math.abs(first.y - second.y) < 2,
        'desktop shows two columns'
      )
    }
    await shot('news')
    await button('收起竞赛导航').click()
    await button('展开竞赛导航').click()
    const search = hub.getByRole('searchbox', { name: '搜索竞赛' })
    await search.fill('跨专业、跨校')
    await button('搜索').click()
    await hub.getByText('共 1 条动态').waitFor()
    assert.equal(await hub.getByRole('article').count(), 1)
    await button('查看详情', visual).click()
    assert.equal(
      await visual.getByRole('link', { name: '官方通知' }).getAttribute('href'),
      'https://se.xjtu.edu.cn/info/1102/4079.htm'
    )
    assert.equal(
      await visual.getByRole('link', { name: '报名入口' }).getAttribute('href'),
      'https://www.swcontest.com.cn/'
    )
    await button('收起详情', visual).click()
    await button('清空搜索').click()
    await button('赛事发现').click()
    const open = Date.now() <= Date.parse('2027-01-15T18:00:00+08:00')
    await visual.getByText(open ? /天后截止|今日截止/ : /报名已截止|已结束/).waitFor()
    await visual.getByText('线上报名与作品提交').waitFor()
    await hub.getByText('共 10 项赛事').waitFor()
    const ended = article('2027 机甲大师超级对抗赛 RoboMaster')
    await ended.getByText('报名已截止').waitFor()
    await shot('events')
    await hub.getByLabel('隐藏已截止').check()
    await ended.waitFor({ state: 'detached' })
    await hub.getByLabel('隐藏已截止').uncheck()
    if (view) {
      await page.setViewportSize({ width: 390, height: 844 })
      await button('竞赛动态').click()
      await button('全部竞赛').click()
      await visual.getByText('示范性软件学院联盟').waitFor()
      await shot('mobile-news')
      assert(
        await hub.evaluate(el => el.scrollWidth <= el.clientWidth + 1),
        'mobile contest page fits'
      )
      const first = await cards.nth(0).boundingBox()
      const second = await cards.nth(1).boundingBox()
      assert(
        first && second && second.y > first.y && Math.abs(first.x - second.x) < 2,
        'mobile shows one column'
      )
    }
  } finally {
    if (view) await page.setViewportSize(view)
    await button('竞赛动态').click()
  }
}
