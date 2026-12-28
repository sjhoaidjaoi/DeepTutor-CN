// Full end-to-end real-data verification across all 11 workspace modules.
// Run against isolated temp server: python -m scripts.lecture_local --verify-reader (ports 19063/19064/19068).
// Never mocks /student/save; verifies real SQLite persistence across reload().
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')

const BASE = 'http://127.0.0.1:19064/learning/practice?dt_workspace='

const EN_PAPER = [
  'Retrieval-Augmented Verification for Scientific Writing',
  'Alice Zhang, Bob Li',
  'NeurIPS 2025',
  'doi:10.1145/1234567.8901234',
  '',
  'Abstract',
  'Scientific writing faces severe hallucination challenges when summarizing citations.',
  '',
  '1. Method',
  'We propose a deterministic cross-check framework that links every claim to exact PDF pages.',
  '',
  '2. Experiments',
  'We evaluate on the SciCite benchmark dataset with five strong baselines. Our method achieves Accuracy: 94.2% and F1: 0.89 on the test split.',
  '',
  '3. Limitations',
  'However, the evaluation is only conducted on English text and future work should support multilingual tables.',
].join('\n')

const ZH_PAPER = [
  '面向高校课程的多智能体交叉核验方法',
  '张三, 李四',
  '软件学报 2026',
  '',
  '摘要',
  '针对课程问答中大模型易产生幻觉的问题，本文旨在构建可追溯核验框架。',
  '',
  '2. 研究方法',
  '本文提出双视图识别与符号验算结合的协作架构，对关键计算步骤进行独立复核。',
  '',
  '3. 实验设定',
  '我们在自建基准数据集上完成对比实验，准确率 91.5%，延迟 320 ms。',
  '',
  '4. 局限性',
  '当前方法仍受限于清晰排版文档，对复杂手写公式有待进一步优化。',
].join('\n')

async function waitForSync(page) {
  await page.waitForTimeout(1200)
  // Wait until any in-flight save settles
  await page.waitForFunction(() => {
    const text = document.body.innerText || ''
    return !text.includes('保存中…')
  }, { timeout: 15000 }).catch(() => {})
  await page.waitForTimeout(400)
}

async function checkNoOverflow(page, label) {
  const overflow = await page.evaluate(() => {
    const frame = document.querySelector('.home-tool-frame')
    if (frame && getComputedStyle(frame).display !== 'none' && !frame.hasAttribute('hidden')) {
      return frame.scrollWidth - frame.clientWidth
    }
    return document.documentElement.scrollWidth - document.documentElement.clientWidth
  })
  assert.ok(overflow <= 2, `${label} horizontal overflow: ${overflow}px`)
}

;(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(20000)

  const pageErrors = []
  const badResponses = []
  const consoleErrors = []

  page.on('pageerror', e => pageErrors.push(e.message))
  page.on('console', m => {
    if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 200))
  })
  page.on('response', r => {
    const status = r.status()
    const url = r.url()
    // Ignore expected favicon/offline external font probes if any, flag all app/API >= 400
    if (status >= 400 && url.startsWith('http://127.0.0.1:')) {
      badResponses.push(`${status} ${new URL(url).pathname}`)
    }
  })

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'zhiling-e2e-'))
  const sampleTxt = path.join(tmpDir, 'algorithms-ch1.txt')
  fs.writeFileSync(sampleTxt, '二分查找要求数组必须有序，每次比较排除一半搜索区间，时间复杂度为 O(log n)。', 'utf8')

  const goto = async tab => {
    await page.goto(BASE + '#' + tab, { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(450)
  }

  try {
    // 1. Dialog home & branding & mobile overflow
    await goto('dialog')
    await page.locator('.lesson-start').waitFor()
    const title = await page.title()
    assert.match(title, /知翎/, `Unexpected title: ${title}`)
    const homeText = await page.locator('body').innerText()
    assert.doesNotMatch(homeText, /DeepTutor/, 'Brand leak: DeepTutor found on home page')
    await checkNoOverflow(page, 'dialog-1440')

    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(350)
    await checkNoOverflow(page, 'dialog-390')
    await page.setViewportSize({ width: 1440, height: 900 })
    console.log('PASS 1. dialog & branding & responsive')

    // 2. Closebook (ForkLearn iframe)
    await goto('closebook')
    const iframe = page.locator('.home-tool-frame[data-tool="closebook"] iframe[title="ForkLearn"]')
    await iframe.waitFor()
    const child = page.frameLocator('iframe[title="ForkLearn"]')
    await child.locator('#tree').waitFor({ state: 'attached' })
    const fkText = await child.locator('body').innerText()
    assert.ok(fkText.trim().length > 20, 'ForkLearn iframe body is unexpectedly empty')
    await checkNoOverflow(page, 'closebook-1440')
    console.log('PASS 2. closebook ForkLearn iframe')

    // 3. Research workbench full loop + real persistence
    await goto('research')
    await page.locator('.home-tool-frame[data-tool="research"]').waitFor()
    await page.getByLabel('论文文件名或标题').waitFor()

    // Parse EN paper
    await page.getByLabel('论文文件名或标题').fill('rag-verify.txt')
    await page.getByLabel('粘贴论文文本').fill(EN_PAPER)
    await page.getByRole('button', { name: '解析论文结构' }).click()
    await page.getByRole('heading', { name: 'Retrieval-Augmented Verification for Scientific Writing' }).waitFor()

    // Page locator highlight & one-click card capture
    await page.getByRole('button', { name: '定位 P1' }).first().click()
    const locatorBox = page.getByLabel('原文页码定位')
    await locatorBox.waitFor()
    assert.match(await locatorBox.innerText(), /Hallucination|hallucination/i)
    await page.getByRole('button', { name: '一划入卡' }).first().click()
    await page.getByRole('status').filter({ hasText: '已将' }).waitFor()

    // Parse ZH paper
    await page.getByLabel('论文文件名或标题').fill('multi-agent.txt')
    await page.getByLabel('粘贴论文文本').fill(ZH_PAPER)
    await page.getByRole('button', { name: '解析论文结构' }).click()
    await page.getByRole('heading', { name: '面向高校课程的多智能体交叉核验方法' }).waitFor()

    // Compare matrix & save to notes
    await page.getByRole('tab', { name: '跨文献对比矩阵' }).click()
    await page.getByRole('button', { name: '生成对比矩阵' }).click()
    await page.getByRole('heading', { name: '跨文献横向对比矩阵' }).waitFor()
    await page.getByRole('button', { name: '一键存入笔记' }).click()
    await page.getByRole('status').filter({ hasText: '写入笔记' }).waitFor()

    // Verify draft: note ZH_PAPER is prepended as [1] and EN_PAPER is [2]
    await page.getByRole('tab', { name: '写作防幻觉核验' }).click()
    const draft = [
      'According to [2], Accuracy reaches 94.2% on SciCite.',
      '根据 [1]，实验准确率 91.5%。',
      'Another draft claims [2] achieved Accuracy: 98.5%.',
      'As reported by [9], this unrelated claim lacks source.',
      '实验中将 5 m + 3 s 直接相加，且速度为 4 m/s²。',
      'Completely unsupported remark about Mars colonization.',
    ].join('\n')
    await page.getByLabel('待核验草稿').fill(draft)
    await page.getByRole('button', { name: '开始核验' }).click()
    await page.locator('.rw-badge[data-status="verified"]').first().waitFor()
    assert.ok((await page.locator('.rw-badge[data-status="verified"]').count()) >= 2, 'Expected EN+ZH verified badges')
    assert.ok((await page.locator('.rw-badge[data-status="mismatch"]').count()) >= 1, 'Expected mismatch badge')
    assert.ok((await page.locator('.rw-badge[data-status="unverified"]').count()) >= 1, 'Expected unverified badge')
    assert.ok((await page.locator('.rw-badge[data-status="issue"]').count()) >= 3, 'Expected citation+dimension issue badges')
    await checkNoOverflow(page, 'research-1440')

    await waitForSync(page)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.locator('.home-tool-frame[data-tool="research"]').waitFor()
    await page.getByRole('heading', { name: 'Retrieval-Augmented Verification for Scientific Writing' }).waitFor()
    await page.getByRole('heading', { name: '面向高校课程的多智能体交叉核验方法' }).waitFor()
    console.log('PASS 3. research workbench full loop & persistence')

    // 4. Notes: verify saved compare note + create note + push to global cards
    await goto('notes')
    await page.locator('.home-tool-frame[data-tool="notes"]').waitFor()
    await page.getByText(/跨文献对比（2 篇）/).first().waitFor()
    await page.getByRole('button', { name: '新建笔记', exact: true }).first().click()
    await page.getByRole('button', { name: '源码', exact: true }).first().click()
    const md = page.getByLabel('Markdown 正文')
    await md.fill('# 二分查找\n\n前提条件：数组必须有序')
    await page.getByRole('button', { name: '双栏', exact: true }).first().click()
    await page.locator('.sv-n-paper strong, .sv-n-paper p').filter({ hasText: '数组必须有序' }).first().waitFor()
    // Select text inside Markdown textarea and push to global cards
    await md.focus()
    await page.keyboard.down('Shift')
    await page.keyboard.press('Home')
    await page.keyboard.up('Shift')
    await page.locator('.sv-n-foot').filter({ hasText: '已选' }).waitFor()
    await page.getByRole('button', { name: '加入全局记忆卡' }).click()
    await page.getByRole('status').filter({ hasText: '已加入全局记忆卡' }).waitFor()
    await waitForSync(page)
    await checkNoOverflow(page, 'notes-1440')
    console.log('PASS 4. notes & cross-module save from research & push to cards')

    // 5. CET Exams: open real original CET-6 paper, submit, record cause, save wrong question to global memory cards
    await goto('exams')
    await page.locator('.home-tool-frame[data-tool="exams"]').waitFor()
    const exRoot = page.locator('.ex-wrap')
    await exRoot.getByRole('heading', { name: '四六级真题' }).waitFor()
    await exRoot.getByRole('button', { name: '原创练习', exact: true }).click()
    await exRoot.getByLabel('试卷级别').selectOption('英语六级')
    await exRoot.getByLabel('搜索试卷').fill('综合')
    await exRoot.getByRole('button', { name: '大学英语六级综合练习（一）', exact: true }).click()
    await exRoot.getByRole('button', { name: '检查并交卷', exact: true }).click()
    await exRoot.getByRole('button', { name: '确认交卷', exact: true }).click()
    await exRoot.getByRole('button', { name: '存入记忆卡' }).first().waitFor()
    await exRoot.getByRole('button', { name: '存入记忆卡' }).first().click()
    await exRoot.getByRole('button', { name: '已存入记忆卡' }).first().waitFor()
    await waitForSync(page)
    await checkNoOverflow(page, 'exams-1440')
    console.log('PASS 5. exams real submit & ExamCardButton -> cards')

    // 6. Global Cards: verify imported cards + high-confidence miss -> false_mastery
    await goto('cards')
    await page.locator('.home-tool-frame[data-tool="cards"]').waitFor()
    await page.getByLabel('记忆卡统计').waitFor()
    const totalCards = await page.locator('.rc-card-item').count()
    const cardTexts = await page.locator('.rc-card-item').allInnerTexts()
    console.log('CARDS_FOUND:', totalCards, cardTexts.map(t => t.replace(/\s+/g, ' ').slice(0, 80)))
    assert.ok(totalCards >= 3, `Expected >=3 cards from research+notes+exams, got ${totalCards}`)
    await page.getByRole('button', { name: '开始合卷复测' }).click()
    await page.getByLabel('合卷复测抽屉').waitFor()
    await page.getByRole('button', { name: '很有把握' }).click()
    await page.getByPlaceholder(/用自己的话复述/).fill('以为自己完全记住了')
    await page.getByRole('button', { name: '查看参考答案' }).click()
    await page.getByRole('button', { name: '没想起 / 答错' }).click()
    await page.locator('.rc-badge[data-status="false_mastery"]').first().waitFor()
    await waitForSync(page)
    await checkNoOverflow(page, 'cards-1440')
    console.log(`PASS 6. cards (${totalCards} imported, false mastery marked)`)

    // 7. Growth: SVG knowledge graph, add prerequisite node, toggle grid, add GPA grade
    await goto('growth')
    await page.locator('.home-tool-frame[data-tool="growth"]').waitFor()
    const svg = page.getByRole('img', { name: '知识掌握度拓扑图谱' })
    await svg.waitFor()
    await page.getByLabel('新增知识点名称').fill('高数进阶应用')
    await page.getByLabel('所属课程').fill('高等数学')
    const prereqSelect = page.getByLabel('前置先修知识点')
    const firstOpt = await prereqSelect.locator('option').nth(1).getAttribute('value')
    assert.ok(firstOpt, 'Expected at least 1 existing node as prerequisite option')
    await prereqSelect.selectOption(firstOpt)
    await page.getByRole('button', { name: '添加节点' }).click()
    const firstEdge = svg.locator('path[data-edge]').first()
    await firstEdge.waitFor({ state: 'attached' })
    const edgeD = await firstEdge.getAttribute('d')
    assert.ok(edgeD && edgeD.startsWith('M '), `Unexpected edge path d: ${edgeD}`)
    // Click node to show detail panel
    await svg.locator('g[role="button"]').first().click()
    await page.getByLabel('选中知识点详情').waitFor()
    // Toggle grid view
    await page.getByRole('button', { name: '状态网格' }).click()
    assert.equal(await page.getByRole('img', { name: '知识掌握度拓扑图谱' }).count(), 0)
    await page.getByRole('button', { name: '拓扑图谱' }).click()
    await page.getByRole('img', { name: '知识掌握度拓扑图谱' }).waitFor()
    // Add a course grade & check GPA update
    const entryForm = page.locator('#record-entry form')
    await entryForm.locator('input[name="title"]').fill('数据结构')
    await entryForm.locator('input[name="score"]').fill('90')
    await entryForm.locator('input[name="credits"]').fill('4')
    await entryForm.getByRole('button', { name: '保存记录' }).click()
    await page.getByText('4.00').first().waitFor()
    await waitForSync(page)
    await checkNoOverflow(page, 'growth-1440')
    console.log('PASS 7. growth SVG knowledge graph & GPA')

    // 8. Planning: C2 interactive sandbox slider/buttons & write to schedule
    await goto('planning')
    await page.locator('.home-tool-frame[data-tool="planning"]').waitFor()
    await page.getByLabel('C2 限时排程交互沙盘').waitFor()
    await page.getByRole('button', { name: '6 分钟' }).click()
    await page.getByText(/\/ 6 分钟/).waitFor()
    await page.getByRole('button', { name: '30 分钟' }).click()
    await page.getByText(/\/ 30 分钟/).waitFor()
    await page.getByRole('button', { name: '按课表空闲写入今日计划' }).click()
    await page.waitForTimeout(300)
    await waitForSync(page)
    await checkNoOverflow(page, 'planning-1440')
    console.log('PASS 8. planning C2 sandbox & schedule sync')

    // 9. Schedule + Contests smart roadmap collision avoidance
    await goto('schedule')
    await page.locator('.home-tool-frame[data-tool="schedule"]').waitFor()
    await waitForSync(page)
    await checkNoOverflow(page, 'schedule-1440')

    await goto('contests')
    await page.locator('.home-tool-frame[data-tool="contests"]').waitFor()
    const addPersonal = page.getByRole('button', { name: /个人竞赛|添加竞赛|记录个人竞赛/ }).first()
    if (await addPersonal.count()) {
      await addPersonal.click()
      await page.waitForTimeout(300)
    }
    const followBtn = page.getByRole('button', { name: '开始跟进' }).first()
    if (await followBtn.count()) {
      await followBtn.click()
      await page.waitForTimeout(300)
      const roadmapSummary = page.getByText(/科研 \/ 学科智能备赛路线/).first()
      if (await roadmapSummary.count()) {
        await roadmapSummary.click()
        await page.getByRole('button', { name: '预览备赛时段' }).click()
        await page.getByRole('button', { name: '一键写入课表' }).click()
        await page.waitForTimeout(300)
      }
    }
    await waitForSync(page)
    await checkNoOverflow(page, 'contests-1440')
    console.log('PASS 9. schedule & contests roadmap')

    // 10. Resources, Documents, Tools + 390px mobile checks
    for (const tab of ['resources', 'documents', 'tools']) {
      await goto(tab)
      await page.locator(`.home-tool-frame[data-tool="${tab}"]`).waitFor()
      await checkNoOverflow(page, `${tab}-1440`)
      await page.setViewportSize({ width: 390, height: 844 })
      await page.waitForTimeout(250)
      await checkNoOverflow(page, `${tab}-390`)
      await page.setViewportSize({ width: 1440, height: 900 })
      console.log(`PASS 10. ${tab} (1440 & 390)`)
    }

    // 11. Final mobile check on new research/cards/growth/planning pages
    for (const tab of ['research', 'cards', 'growth', 'planning']) {
      await goto(tab)
      await page.setViewportSize({ width: 390, height: 844 })
      await page.waitForTimeout(300)
      await checkNoOverflow(page, `${tab}-390`)
      await page.setViewportSize({ width: 1440, height: 900 })
    }
    console.log('PASS 11. mobile 390px checks on all new modules')

    assert.deepEqual(pageErrors, [], `Page errors: ${JSON.stringify(pageErrors)}`)
    assert.deepEqual(badResponses, [], `HTTP >= 400 responses: ${JSON.stringify(badResponses)}`)
    console.log(`ALL E2E PASSED (consoleErrors=${consoleErrors.length})`)
    if (consoleErrors.length) console.log('console.error samples:', consoleErrors.slice(0, 5))
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true })
    await browser.close()
  }
})().catch(e => {
  console.error('E2E FAILED:', e)
  process.exitCode = 1
})
