// Use only with the disposable 07 --check server. No saved credentials or storage state.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const dir = path.resolve(__dirname, '../../../../output/playwright')
const base = 'http://127.0.0.1:19054'
const api = base + '/api/question-notebook/practice/cn/v1/student/'
const btn = (p, name) => p.getByRole('button', { name, exact: true }).first()
const go = (p, name) => p.locator('.co').getByRole('link', { name, exact: true }).first().click()
const fill = (p, name, value) => p.getByRole('textbox', { name, exact: true }).first().fill(value)
const has = (p, name) => p.locator('.co').getByText(name, { exact: true }).first().waitFor()
async function picture(p, name) {
  await p.waitForTimeout(260)
  const width = await p.evaluate(() => [
    document.documentElement.scrollWidth - innerWidth,
    ...Array.from(
      document.querySelectorAll('.co,.sv-body,.co-main,.co-post,.co-aside,.co-editor')
    ).map(e => e.scrollWidth - e.clientWidth),
  ])
  console.log(name, 'overflow', Math.max(...width))
  await p.screenshot({ path: path.join(dir, 'co-' + name + '.png'), animations: 'disabled' })
  assert.ok(Math.max(...width) <= 2)
}
async function main() {
  fs.mkdirSync(dir, { recursive: true })
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const a = await browser.newPage({ viewport: { width: 1440, height: 930 }, locale: 'zh-CN' })
  const context = await browser.newContext({
    viewport: { width: 1220, height: 860 },
    locale: 'zh-CN',
  })
  const b = await context.newPage()
  const errors = []
  for (const p of [a, b]) {
    p.on('pageerror', e => errors.push(e.message.slice(0, 90)))
    p.on('console', msg => {
      if (msg.type() === 'error') errors.push(msg.text().slice(0, 110))
    })
    p.on('response', res => {
      if (res.status() >= 400) console.log(res.status(), new URL(res.url()).pathname)
    })
    p.on('dialog', d => d.accept())
  }
  try {
    const first = await a.request.get(base + '/api/auth/is_first_user')
    assert.equal(first.status(), 200)
    const fresh = (await first.json()).is_first_user
    if (process.env.REQUIRE_FRESH === '1') assert.equal(fresh, true)
    const anonymous = await a.request.get(api + 'community', { maxRedirects: 0 })
    assert.ok([401, 403, 307].includes(anonymous.status()))
    const id = require('node:crypto').randomBytes(5).toString('hex'),
      pw = require('node:crypto').randomUUID()
    const who = async (p, name) => {
      p.setDefaultTimeout(12500)
      await p.goto(base + '/register', { waitUntil: 'domcontentloaded' })
      await p.locator('#username').waitFor()
      await p.waitForTimeout(850)
      await p.locator('#username').fill(name + id)
      await p.locator('#password').fill(pw)
      await p.locator('#confirmPassword').fill(pw)
      const reply = p.waitForResponse(
        r => r.url().includes('/auth/register') && r.request().method() === 'POST'
      )
      await p.locator('button[type=submit]').click()
      const registered = await reply
      console.log('registration', registered.status(), (await registered.json()).role)
      assert.equal(registered.status(), 201)
      await p.waitForURL('**/login?registered=1')
      await p.locator('#username').fill(name + id)
      await p.locator('#password').fill(pw)
      await p.locator('button[type=submit]').click()
      await p.locator('.co-me').waitFor({ timeout: 16000 })
      console.log('login', new URL(p.url()).pathname, new URL(p.url()).hash)
    }

    await who(a, 'tester')
    await who(b, 'helper')
    const one = await (await a.request.get(api + 'community')).json()
    const two = await (await b.request.get(api + 'community')).json()
    assert.equal(one.admin, fresh)
    assert.equal(two.admin, false)
    assert.notEqual(one.me.id, two.me.id)
    const identity = async p => (await (await p.request.get(api + 'desk')).json()).identity
    const ia = await identity(a),
      ib = await identity(b)
    assert.notEqual(ia, ib)
    const write = (p, identity, data) =>
      p.request.post(api + 'community', {
        data,
        headers: { Origin: base, 'X-Student-Identity': identity },
      })
    assert.equal((await write(b, ia, { op: 'seen' })).status(), 412)
    assert.equal((await b.request.get(api + 'community?view=moderation')).status(), 403)
    await picture(a, 'welcome')
    async function profile(p, nick) {
      await go(p, '我的主页')
      await go(p, '编辑主页')
      await fill(p, '社区昵称', nick)
      await fill(p, '专业', '计算机科学')
      await fill(p, '个人简介', '喜欢用例子拆解难懂的概念。')
      await btn(p, '保存资料').click()
      await p.locator('.co-profile').getByText('喜欢用例子拆解难懂的概念。').waitFor()
      await go(p, '社区动态')
    }
    const nick = '远山' + id.slice(0, 4),
      peer = '清禾' + id.slice(0, 4)
    await profile(a, nick)
    await profile(b, peer)
    console.log('profiles and access checks passed')
    const ask = '求导时，为什么要先写出定义再取极限？'
    const note = '微积分课堂笔记 · 导数的定义'
    const article = '我是如何复盘高数错题的'
    async function publish(p, title, text) {
      await fill(p, '标题', title)
      await fill(p, '正文', text)
      await fill(p, '课程', '高等数学')
      await fill(p, '标签', '微积分 期末复习')
      await btn(p, '预览发布').click()
      assert.ok(await btn(p, '确认发布').isDisabled())
      await p.locator('.co-check input').check()
      const pending = p.waitForRequest(
        r => r.method() === 'POST' && r.url().includes('student/community')
      )
      await btn(p, '确认发布').click()
      const payload = (await pending).postDataJSON()
      assert.equal(payload.body, text)
      assert.ok(!JSON.stringify(payload).includes('保密'))
      await p.locator('.co-post h3').getByText(title, { exact: true }).first().waitFor()
      assert.equal(new URL(p.url()).pathname, '/learning/practice')
      return new URLSearchParams(p.url().split('?').at(-1)).get('target')
    }
    await go(a, '写分享')
    await publish(a, article, '每周先合上答案重做一次，再用自己的话写清第一处出错的原因。')
    await a.locator('.study-nav').getByRole('link', { name: '笔记', exact: true }).first().click()
    await fill(a, '笔记标题', note)
    await fill(a, 'Markdown 正文', '变化率的极限。 [[保密标题]] 仅自己可见')
    await a.waitForTimeout(1400)
    await btn(a, '分享笔记').click()
    assert.equal(await a.getByLabel('标题', { exact: true }).inputValue(), note)
    assert.ok(!(await a.locator('.co-editor textarea').inputValue()).includes('保密'))
    await publish(a, note, '变化率的极限。')
    assert.ok(!JSON.stringify(await (await b.request.get(api + 'desk')).json()).includes('保密'))
    assert.ok(JSON.stringify(await (await a.request.get(api + 'desk')).json()).includes('保密'))
    const feed = await (await b.request.get(api + 'community')).text()
    assert.ok(feed.includes(note) && feed.includes('变化率的极限。'))
    assert.ok(
      !feed.includes('保密') && !feed.includes('仅自己可见') && !feed.includes('tester' + id)
    )
    console.log('personal notes isolated')
    await go(a, '社区动态')
    await go(a, '提问')
    const key = await publish(a, ask, '知道公式能直接用，但对差商为什么要取极限还不太清楚。')
    assert.ok(key && key.length === 32)
    assert.equal((await write(b, ib, { op: 'remove', target: key, revision: 1 })).status(), 403)
    await b.reload()
    await b.locator('.co-tabs').getByText('待回答').click()
    await b.locator('.co-post h3').getByText(ask, { exact: true }).first().click()
    await btn(b, '收藏').click()
    await has(b, '已收藏')
    await btn(b, '有帮助').click()
    await has(b, '有帮助 1')
    const answer =
      '差商表示区间平均变化率。让区间长度趋向零，若极限存在，就得到这一点的瞬时变化率。'
    await fill(b, '回复内容', answer)
    await btn(b, '发布回答').click()
    await b.locator('article').getByText(answer).waitFor()
    await b.locator('.co-post .co-author').first().click()
    await btn(b, '关注').click()
    await has(b, '取消关注')
    await picture(b, 'profile')
    await go(b, '我的收藏')
    await has(b, ask)
    await a.reload()
    await has(a, answer)
    await btn(a, '采纳回答').click()
    await has(a, '取消采纳')
    await btn(a, '回复').click()
    await fill(a, '回复内容', '明白了，我再试着画图理解一下。')
    await btn(a, '发布回复').click()
    await has(a, '回复已发布')
    await picture(a, 'discussion')
    await b.locator('a[href*="view=notifications"]').first().click()
    await b.locator('.co-notice').filter({ hasText: '采纳了你的回答' }).waitFor()
    await btn(b, '全部标为已读').click()
    await btn(b, '全部标为已读').waitFor({ state: 'detached' })
    await go(b, '关注动态')
    await has(b, note)
    await go(b, '社区动态')
    await b.locator('.co-search').waitFor()
    await picture(b, 'feed')
    await b.locator('.co-search input').fill('微积分课堂笔记')
    await b.locator('.co-search button').click()
    await b.locator('.co-clear').waitFor()
    await has(b, note)
    assert.equal(await b.locator('.co-post').count(), 1)
    await b.locator('.co-post h3 a').click()
    await fill(b, '回复内容', '<script>window.badInput=true</script>')
    await btn(b, '发布评论').click()
    await b.locator('article').getByText('<script>window.badInput=true</script>').waitFor()
    assert.equal(await b.evaluate(() => window.badInput), undefined)
    console.log('questions, acceptance, follow, saved, notification and plain text passed')
    await btn(b, '举报').click()
    await fill(b, '举报原因', '测试管理员复核')
    await btn(b, '提交举报').click()
    await has(b, '已提交给管理员处理')
    if (fresh) {
      await go(a, '举报处理')
      await has(a, '举报原因 · 测试管理员复核')
      await btn(a, '保留内容').click()
      await has(a, '暂无待处理举报')
    }
    await go(b, '社区动态')
    await b.locator('.co-search').waitFor()
    await b.setViewportSize({ width: 820, height: 1024 })
    await picture(b, 'tablet')
    await b.setViewportSize({ width: 390, height: 844 })
    await picture(b, 'mobile')
    await b.locator('.co-post h3 a').first().click()
    await b.locator('.co-answer').waitFor()
    await picture(b, 'mobile-detail')
    await b.locator('.co-post .co-author').first().click()
    await btn(b, '屏蔽').click()
    await b.locator('.co-search').waitFor()
    assert.equal(await b.locator('.co-post').count(), 0)
    await go(b, '屏蔽名单')
    await btn(b, '解除屏蔽').click()
    await has(b, '还没有屏蔽任何成员')
    await go(b, '社区动态')
    await has(b, note)
    await b.reload()
    await has(b, ask)
    const oldTab = await b.context().newPage()
    await oldTab.goto(
      base + '/learning/practice?dt_workspace=#community?view=compose&kind=experience'
    )
    await fill(oldTab, '正文', '仅此窗口的未发草稿')
    await btn(b, '退出登录').click()
    await b.waitForURL('**/login**')
    assert.ok(
      [401, 403, 307].includes(
        (await b.request.get(api + 'community', { maxRedirects: 0 })).status()
      )
    )
    assert.equal((await a.request.get(api + 'community')).status(), 200)
    await oldTab.locator('.co-editor').waitFor({ state: 'detached', timeout: 7000 })
    await b.locator('#username').fill('tester' + id)
    await b.locator('#password').fill(pw)
    await b.locator('button[type=submit]').click()
    await b.locator('.co-me').getByText(nick).waitFor()
    assert.equal(await identity(b), ia)
    assert.equal(await oldTab.locator('.co-editor textarea').count(), 0)
    await oldTab.close()
    console.log('old tab retired and user switched')
    await a.getByRole('link', { name: '学习社区', exact: true }).first().click()
    await a.locator('.co-search').waitFor()
    await a.locator('.co-post h3').getByText(article).click()
    await go(a, '编辑')
    await fill(a, '标题', article + '（修订）')
    await btn(a, '预览发布').click()
    await a.locator('.co-check input').check()
    await btn(a, '确认更新').click()
    await a
      .locator('article h3')
      .getByText(article + '（修订）')
      .waitFor()
    await btn(a, '撤回').click()
    await a.locator('.co-search').waitFor()
    assert.equal(
      await a
        .locator('.co-main')
        .getByText(article + '（修订）')
        .count(),
      0
    )
    console.log(
      'PASS browser: roles, member isolation, publishing, Q&A, privacy, moderation=' +
        fresh +
        ', mobile, logout, revisions'
    )
    assert.deepEqual(errors, [])
  } catch (e) {
    for (const [name, p] of [
      ['a', a],
      ['b', b],
    ]) {
      console.log(
        name,
        new URL(p.url()).hash,
        (await p.locator('body').innerText()).replace(/\s+/g, ' ').slice(-240)
      )
      await p.screenshot({ path: path.join(dir, 'co-debug-' + name + '.png') })
    }
    console.log('console', errors.slice(0, 6))
    throw e
  } finally {
    await browser.close()
  }
}
main().catch(err => {
  console.error(err.message.slice(0, 490))
  process.exitCode = 1
})
