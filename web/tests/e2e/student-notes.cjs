const assert = require('node:assert/strict')
const { readFile } = require('node:fs/promises')
const JSZip = require('jszip')

// The parent runner opens a fresh local workspace at /learning/student#notes.
module.exports = async function (page, shot) {
  const desk = page.getByRole('main', { name: '学生中心', exact: true })
  const input = name => desk.getByRole('textbox', { name, exact: true })
  const button = name => desk.getByRole('button', { name, exact: true })
  const click = name => button(name).click()
  const synced = () => desk.getByText('已同步', { exact: true }).waitFor({ timeout: 15000 })
  const body = input('Markdown 正文')
  const title = '复合函数求导'
  const markdown = [
    '链式法则用于求复合函数的导数。',
    '',
    '## 由外向内',
    '',
    '先对**外层函数**求导，再乘以内层导数。',
    '',
    '$y = (2x+1)^3$',
    '',
    '| 步骤 | 结果 |',
    '| --- | --- |',
    '| 外层 | $3(2x+1)^2$ |',
    '| 内层 | $2$ |',
    '',
    '> 自查：是否忘了乘以内层导数？',
  ].join('\n')

  for (const label of ['大一上学期', '高等数学']) {
    await click('新建笔记本')
    await input('笔记本名称').fill(label)
    await click('创建笔记本')
  }
  await click('新建笔记')
  await input('笔记标题').fill(title)
  await input('笔记标签').fill('微积分 期末复习')
  await body.fill(markdown)
  await click('收藏')
  const preview = desk.getByLabel('笔记预览', { exact: true })
  await preview.getByRole('heading', { name: '由外向内' }).waitFor()
  await preview.getByRole('table').waitFor()
  await preview.locator('.katex').first().waitFor()
  assert.equal(await preview.locator('.katex').count(), 3)
  await synced()
  await page.reload({ waitUntil: 'domcontentloaded' })
  await body.waitFor()
  assert.equal(await body.inputValue(), markdown)
  assert.equal(await input('笔记标题').inputValue(), title)
  assert.equal(await input('笔记标签').inputValue(), '微积分 期末复习')
  assert.equal(await button('收藏').getAttribute('aria-pressed'), 'true')
  assert.equal(
    await desk
      .getByRole('combobox', { name: '所属笔记本' })
      .locator('option:checked')
      .textContent(),
    '大一上学期 / 高等数学'
  )
  await preview.getByRole('table').waitFor()
  await shot('notes')

  await body.press('Control+Home')
  for (let i = 0; i < 4; i++) await body.press('Shift+ArrowRight')
  await desk.getByText(/已选 4 字/).waitFor()
  await click('选文制卡')
  await input('填入笔记原文').fill('不记得')
  await click('核对原文')
  await desk.getByText('原文为“链式法则”', { exact: true }).waitFor()
  await click('错卡重练')
  await click('第 1 题 · 待订正')
  await input('填入笔记原文').fill('链式法则')
  await click('核对原文')
  await desk.getByText('与原文一致', { exact: true }).waitFor()
  await click('收起自测')

  async function download(action, extension) {
    const waiting = page.waitForEvent('download', { timeout: 20000 })
    await click(action)
    const file = await waiting
    assert.equal(file.suggestedFilename(), title + extension)
    assert.equal(await file.failure(), null)
    return readFile(await file.path())
  }
  await click('导出与打印')
  const raw = await download('下载 Markdown', '.md')
  assert.equal(raw.toString('utf8'), markdown)
  const doc = await JSZip.loadAsync(await download('下载 Word', '.docx'))
  const xml = await doc.file('word/document.xml').async('string')
  assert.match(xml, /复合函数求导/)
  assert.match(xml, /链式法则用于求复合函数的导数/)
  assert.match(xml, /<w:tbl>/)
  await click('打印预览')
  await button('打印 / 另存为 PDF').waitFor()
  await click('移入回收站')
  await click('回收站')
  assert.equal(await input('笔记标题').isDisabled(), true)
  await click('恢复笔记')
  assert.equal(await body.inputValue(), markdown)
  await synced()
  console.log(
    'PASS notes: nested books, Markdown/KaTeX, autosave reload, cloze correction, MD + DOCX downloads, print preview and restore'
  )
}
