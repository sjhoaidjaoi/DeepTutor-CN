import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const SHOTS_DIR = path.resolve(__dirname, '..', '..', '..', 'docs-cn', 'phase-02-7', 'screenshots')
const DEMO_SESSION_ID = process.env.PHASE02_7_DEMO_SESSION_ID || 'sess_browser_demo'
const EDGE_PATH = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
const CHROME_PATH = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
const BROWSER_EXECUTABLE = fs.existsSync(EDGE_PATH) ? EDGE_PATH : CHROME_PATH

test.use({
  headless: true,
  launchOptions: { executablePath: BROWSER_EXECUTABLE },
})

test.describe('Phase 02.7 Real Browser Acceptance', () => {
  test('verifies usage center, filters, pagination, CSV export, budget alerts, chat footer, dark & mobile', async ({
    browser,
    baseURL,
  }) => {
    test.setTimeout(120_000)
    fs.mkdirSync(SHOTS_DIR, { recursive: true })
    const errors: string[] = []

    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      acceptDownloads: true,
    })
    const page = await context.newPage()
    page.on('pageerror', err => errors.push(`pageerror: ${err.message}`))
    page.on('console', msg => {
      if (msg.type() === 'error') {
        errors.push(`console.error: ${msg.text()}`)
      }
    })

    // 1. Navigate to /settings/usage in Chinese locale
    await page.addInitScript(() => {
      window.localStorage.setItem('deeptutor-language', 'zh')
      window.localStorage.setItem('deeptutor-response-language', 'zh')
      window.localStorage.setItem('i18nextLng', 'zh')
    })
    await page.goto(`${baseURL}/settings/usage`, { waitUntil: 'networkidle' })
    await expect(page.getByTestId('overview-estimated-cost')).toBeVisible({ timeout: 20000 })

    // Verify separated currencies CNY & USD + incomplete coverage notice
    const costText = await page.getByTestId('overview-estimated-cost').innerText()
    expect(costText).toContain('CNY')
    expect(costText).toContain('USD')

    // Screenshot 01: Overview & Trends + 05: Unknown Cost Warning Banner visible
    await page.screenshot({ path: path.join(SHOTS_DIR, '01-usage-overview.png'), fullPage: false })
    await expect(page.locator('[role="note"]').first()).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS_DIR, '05-unknown-cost-state.png'), fullPage: false })

    // 2. Date range preset switching ('today' vs 'last_30d')
    await page.locator('[data-preset="today"]').click()
    await page.waitForTimeout(400)
    await page.locator('[data-preset="last_30d"]').click()
    await page.waitForTimeout(400)

    // 3. Switch to Model stats tab -> Screenshot 02
    await page.locator('[data-usage-tab="models"]').click()
    await expect(page.getByText('qwen-plus').first()).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS_DIR, '02-model-breakdown.png'), fullPage: false })

    // 4. Switch to Task stats tab and verify task rows
    await page.locator('[data-usage-tab="tasks"]').click()
    await expect(page.getByText('course_qa').first()).toBeVisible()

    // 5. Switch to Call details tab -> test pagination & detail dialog -> Screenshot 03
    await page.locator('[data-usage-tab="calls"]').click()
    await expect(page.getByText('custom-unpriced').first()).toBeVisible()
    await page.getByText('custom-unpriced').first().click()
    await expect(page.getByTestId('call-detail-panel')).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS_DIR, '03-call-details.png'), fullPage: false })

    // Close detail & test pagination Next -> Previous
    await page.getByRole('button', { name: /关闭详情|Close details/ }).click()
    const nextBtn = page.getByRole('button', { name: /下一页|Next page/ })
    await expect(nextBtn).toBeEnabled()
    await nextBtn.click()
    await page.waitForTimeout(300)
    await page.getByRole('button', { name: /上一页|Previous page/ }).click()

    // 6. Test Model filter
    const modelInput = page.locator('input[placeholder*="模型"], input[placeholder*="All models"]').first()
    await modelInput.fill('qwen-plus')
    await page.waitForTimeout(400)
    await expect(page.getByText('qwen-plus').first()).toBeVisible()
    await modelInput.fill('')
    await page.waitForTimeout(400)

    // 7. Real CSV Download
    const downloadPromise = page.waitForEvent('download')
    await page.getByTestId('export-usage-csv-btn').click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toContain('.csv')
    const downloadedPath = await download.path()
    expect(downloadedPath).toBeTruthy()
    const csvContent = fs.readFileSync(downloadedPath!, 'utf8')
    expect(csvContent).toContain('qwen-plus')
    expect(csvContent).not.toContain('br_test_sim')

    // 8. Budget & Alerts tab -> Screenshot 04
    await page.locator('[data-usage-tab="budget"]').click()
    await expect(page.getByText(/请求次数硬预算状态|Request-count hard budget/)).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS_DIR, '04-budget-alerts.png'), fullPage: false })

    // 9. Pricing tab check
    await page.locator('[data-usage-tab="pricing"]').click()
    await expect(page.getByText(/官方价格核查|Official & local compute/).first()).toBeVisible()

    // 10. Dark mode screenshot -> Screenshot 07
    await page.locator('[data-usage-tab="overview"]').click()
    await page.evaluate(() => {
      window.localStorage.setItem('deeptutor-theme', 'dark')
      window.dispatchEvent(new CustomEvent('deeptutor:theme', { detail: { theme: 'dark' } }))
      document.documentElement.classList.add('dark')
      document.documentElement.setAttribute('data-theme', 'dark')
    })
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(SHOTS_DIR, '07-dark-mode.png'), fullPage: false })

    // 11. Chat turn single-turn UsageFooter -> Screenshot 06
    await page.evaluate(() => {
      window.localStorage.setItem('deeptutor-theme', 'light')
      window.dispatchEvent(new CustomEvent('deeptutor:theme', { detail: { theme: 'light' } }))
      document.documentElement.classList.remove('dark')
      document.documentElement.removeAttribute('data-theme')
    })
    await page.goto(`${baseURL}/chat/${DEMO_SESSION_ID}`, { waitUntil: 'domcontentloaded' })
    const usagePill = page.locator('button[aria-haspopup="dialog"]').filter({ hasText: /2K|2,000|2000/ }).first()
    await expect(usagePill).toBeVisible({ timeout: 25000 })
    await usagePill.click()
    const footerDialog = page.locator('[role="dialog"]').first()
    await expect(footerDialog).toBeVisible()
    await expect(footerDialog).toContainText('CNY 0.00552')
    const breakdownSummary = footerDialog.locator('summary').first()
    if (await breakdownSummary.isVisible()) {
      await breakdownSummary.click()
    }
    await page.screenshot({ path: path.join(SHOTS_DIR, '06-chat-turn-usage.png'), fullPage: false })

    // 12. Mobile layout check (390x844) -> Screenshot 08
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto(`${baseURL}/settings/usage`, { waitUntil: 'domcontentloaded' })
    await expect(page.getByTestId('overview-estimated-cost')).toBeVisible({ timeout: 15000 })
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
    expect(scrollWidth).toBeLessThanOrEqual(410)
    await page.screenshot({ path: path.join(SHOTS_DIR, '08-mobile-layout.png'), fullPage: false })

    expect(errors).toEqual([])
    await context.close()
  })
})
