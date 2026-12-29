// Run from web with node tests/e2e/training-flow.cjs against the local classroom build.
// Only the local catalog is needed. No answers, plans or timers reach the training service.
const assert = require('node:assert/strict')
const { existsSync } = require('node:fs')
const { chromium } = require('playwright')

const origin = 'http://127.0.0.1:19066'
const home = origin + '/learning/practice?dt_workspace='
const api = origin + '/api/question-notebook/practice/cn/v1/courses'
const prefs = {
  minutes: 20,
  goal: 'stack',
  citation_id: '',
  deadline_ms: null,
  locked: [],
  focus: [],
  exclude: [],
}
const plan = {
  prefs,
  plan: ['pop', 'mixed'],
  preview_id: 'preview',
  budget: 20,
  status: { pop: 'unseen', mixed: 'unseen' },
  goals: { pop: 'stack', mixed: 'stack' },
  minutes: { pop: 3, mixed: 6 },
  blocked: ['mixed'],
  feasible: true,
  gains: { pop: 3, mixed: 6 },
  saved: [],
  history: [],
}
const run = {
  revision: 'saved',
  state: 'ready',
  total: 20,
  remaining_ms: 1200000,
  spent_ms: 0,
  startable: ['pop'],
  completed: [],
  skipped: [],
  blocked: ['mixed'],
  condition: '',
  window_ms: null,
  source_invalid: false,
  deadline_ms: null,
  deadline_remaining_ms: null,
}
const task = {
  id: 'exercise',
  condition: 'pop',
  role: 'transfer',
  status: 'open',
  opened: 1,
  revision: 1,
  reason: 'independent',
  eligible: true,
  reviewed: true,
  item: { ops: 'push(7), pop()' },
}

async function verify(page) {
  const errors = []
  const actions = []
  const writes = () => actions.filter(action => action !== 'resume')
  let session = plan
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(9000)
  await page.route(
    url => url.origin + url.pathname === api,
    async route => {
      const response = await route.fetch()
      const catalog = await response.json()
      for (const course of catalog.courses)
        course.timed_attempt = ['running', 'paused'].includes(session.execution?.state)
      await route.fulfill({ response, json: catalog })
    }
  )
  await page.route(api + '/*/progress**', route =>
    route.fulfill({
      json: {
        open_questions: 0,
        references: 0,
        invalid: 0,
        answered: 0,
        verified: 0,
        pending: 0,
        needs_retest: 0,
        needs_review: 0,
        queue: session.execution && {
          state: session.execution.state,
          remaining: 2,
          completed: 0,
          skipped: 0,
        },
      },
    })
  )
  await page.route(api + '/*/training**', async route => {
    const cmd = route.request().postDataJSON()
    actions.push(cmd.action)
    switch (cmd.action) {
      case 'plan':
        assert.equal(cmd.minutes, 20)
        assert.equal(cmd.goal, 'stack')
        session = plan
        break
      case 'start':
        session = { ...plan, active: task }
        break
      case 'save':
        assert.equal(cmd.preview_id, plan.preview_id)
        session = { ...plan, saved: plan.plan, execution: run }
        break
      case 'begin':
        assert.equal(cmd.plan_revision, 'saved')
        assert.equal(cmd.condition, 'pop')
        session = {
          ...session,
          active: { ...task, id: 'timed' },
          execution: {
            ...run,
            revision: 'active',
            condition: 'pop',
            state: 'running',
            window_ms: 1200000,
            startable: [],
          },
        }
        break
      case 'pause':
        session = {
          ...session,
          active: { ...session.active, item: undefined },
          execution: {
            ...session.execution,
            state: 'paused',
            revision: 'paused',
            spent_ms: 30000,
            remaining_ms: 1170000,
            window_ms: 1770000,
          },
        }
        break
      case 'continue':
        session = {
          ...session,
          active: { ...session.active, item: task.item },
          execution: {
            ...session.execution,
            state: 'running',
            revision: 'resumed',
            window_ms: 1170000,
          },
        }
        break
      case 'submit': {
        assert.equal(cmd.answer, '8')
        const row = {
          ...session.active,
          status: 'closed',
          reason: 'incorrect',
          grade: 'incorrect',
          answer: '8',
          revision: 2,
        }
        const timed = !!session.execution
        session = {
          ...plan,
          history: [row],
          last: row,
          active: null,
          saved: timed ? ['mixed'] : [],
          execution: timed
            ? { ...run, revision: 'completed', completed: ['pop'], startable: [] }
            : null,
        }
        break
      }
      case 'resume':
        break
      default:
        throw Error('Unexpected training action ' + cmd.action)
    }
    await route.fulfill({ json: session })
  })

  const dialog = page.locator('dialog[open]')
  const button = name => dialog.getByRole('button', { name, exact: true })
  const answer = dialog.getByRole('textbox', { name: '你的答案', exact: true })
  const inspect = async () => {
    for (const width of [360, 390, 1440]) {
      await page.setViewportSize({ width, height: width === 360 ? 800 : width === 390 ? 844 : 900 })
      const fits = await dialog
        .locator('fieldset')
        .first()
        .evaluate(el => {
          const area = el.parentElement
          return (
            el.scrollWidth <= el.clientWidth + 1 &&
            area.scrollWidth <= area.clientWidth + 1 &&
            document.documentElement.scrollWidth <= window.innerWidth
          )
        })
      assert(fits, 'Training overflow at ' + width)
      for (const group of [
        ['10 分钟', '45 分钟'],
        ['提交答案', '跳过'],
      ]) {
        if (await button(group[0]).isVisible()) {
          const [first, last] = await Promise.all(group.map(name => button(name).boundingBox()))
          assert(Math.abs(first.y - last.y) < 3, group.join(' / ') + ' wrapped at ' + width)
        }
      }
    }
  }
  await page.goto(home)
  await page.getByRole('button', { name: '独立复测', exact: true }).first().click()
  await button('生成复习安排').waitFor()
  await inspect()
  await dialog.getByRole('combobox', { name: '训练目标', exact: true }).selectOption('stack')
  await button('20 分钟').click()
  assert.deepEqual(actions, [])
  await button('生成复习安排').click()
  await button('保存安排').waitFor()
  await dialog.getByText('为什么这样安排', { exact: true }).click()
  await inspect()
  assert.deepEqual(actions, ['plan'])
  await button('1. 栈 · 空栈弹出').click()
  await answer.fill('8')
  assert.equal(await dialog.getByRole('timer').count(), 0)
  await answer.press('Enter')
  await dialog.getByText('未匹配标准答案', { exact: true }).waitFor()
  await dialog.locator('summary').filter({ hasText: '详情' }).first().click()
  await inspect()
  assert.deepEqual(actions, ['plan', 'start', 'submit'])
  await button('保存安排').click()
  const begin = button('按计划开始 · 栈 · 空栈弹出')
  await begin.waitFor()
  assert(await button('按计划开始 · 栈 · 交错操作').isDisabled())
  assert.deepEqual(actions, ['plan', 'start', 'submit', 'save'])
  await begin.click()
  await answer.fill('8')
  await dialog.getByText(/查看提示后，本题只计练习/).waitFor()
  await answer.dispatchEvent('compositionstart')
  await answer.press('Enter')
  await answer.dispatchEvent('compositionend')
  await inspect()
  assert.equal(actions.at(-1), 'begin')
  await button('暂停计时').click()
  await button('继续计时').waitFor()
  assert.equal(await answer.count(), 0)
  assert.doesNotMatch(await dialog.innerText(), /push\(7\)/)
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: '返回当前训练', exact: true }).first().click()
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await button('继续计时').click()
  await answer.waitFor()
  assert.equal(await answer.inputValue(), '8')
  const beforeRefresh = actions.length
  await page.reload()
  await page.getByRole('button', { name: '返回当前训练', exact: true }).first().click()
  await answer.waitFor()
  assert.deepEqual(actions.slice(beforeRefresh), ['resume'])
  await answer.fill('8')
  await button('提交答案').click()
  await dialog.getByText('未匹配标准答案', { exact: true }).waitFor()
  assert.deepEqual(writes(), [
    'plan',
    'start',
    'submit',
    'save',
    'begin',
    'pause',
    'continue',
    'submit',
  ])
  assert.deepEqual(errors, [])
  console.log(
    'PASS 360/390/1440px, preview, single practice, explicit timed start, IME, pause, return, submit'
  )
}

;(async () => {
  const browser = await chromium.launch({
    headless: true,
    ...(existsSync(chromium.executablePath()) ? {} : { channel: 'msedge' }),
  })
  try {
    await verify(await browser.newPage({ locale: 'zh-CN' }))
  } finally {
    await browser.close()
  }
})().catch(error => {
  console.error(error)
  process.exitCode = 1
})
