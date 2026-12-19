import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

/**
 * Phase 02.8-R1 browser security acceptance.
 *
 * Runs against the loopback stack started by
 * `scripts/multimodal/run_phase02_8_r1_browser_acceptance.py`:
 *   - built Next.js frontend on 127.0.0.1:13048
 *   - isolated FastAPI backend on 127.0.0.1:18048
 *   - local OpenAI-compatible vision mock on 127.0.0.1:18049
 *
 * No paid model call is made; the mock returns a fixed protocol marker.
 */

const BASE_URL = process.env.PHASE02_8_R1_BASE_URL || 'http://127.0.0.1:13048'
const API_BASE = process.env.PHASE02_8_R1_API_BASE || 'http://127.0.0.1:18048'
const MOCK_BASE = process.env.PHASE02_8_R1_MOCK_BASE || 'http://127.0.0.1:18049'
const SHOT_DIR =
  process.env.PHASE02_8_R1_SCREENSHOT_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1', 'screenshots')
const LOG_DIR =
  process.env.PHASE02_8_R1_LOG_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1', 'logs')
const IMAGES = JSON.parse(process.env.PHASE02_8_R1_IMAGES || '{}') as Record<string, string>
const ORIGINAL_A_SHA12 = process.env.PHASE02_8_R1_A_SHA12 || ''

type MockRecord = {
  request_index: number
  model: string
  image_part_count: number
  images: { source: string; mime: string; decoded_bytes: number; sha256_12: string }[]
}

const SEND_BUTTON = 'button[aria-label="发送"], button[aria-label="Send"]'

test('Phase 02.8-R1 image security browser acceptance', async ({ browser }) => {
  test.setTimeout(900_000)
  fs.mkdirSync(SHOT_DIR, { recursive: true })
  fs.mkdirSync(LOG_DIR, { recursive: true })

  const consoleErrors: { type: string; text: string }[] = []
  const pageErrors: string[] = []
  const observations: Record<string, unknown> = {}

  const records = async (page: any): Promise<MockRecord[]> => {
    const response = await page.request.get(`${MOCK_BASE}/__records`)
    expect(response.ok()).toBeTruthy()
    return (await response.json()) as MockRecord[]
  }

  /** A brand-new context per scenario: the composer keeps attachments across
   *  navigation, so every scenario must start from a clean storage state. */
  const freshPage = async () => {
    const context = await browser.newContext()
    const page = await context.newPage()
    page.on('console', (msg: any) => {
      if (msg.type() === 'error') consoleErrors.push({ type: msg.type(), text: msg.text() })
    })
    page.on('pageerror', (err: any) => pageErrors.push(String(err)))
    await page.addInitScript(() => {
      try {
        localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
      } catch {
        /* storage unavailable */
      }
    })
    await page.goto(`${BASE_URL}/chat`, { waitUntil: 'domcontentloaded' })
    await expect(page.locator('textarea[dir="auto"]').first()).toBeVisible()
    return page
  }

  const shot = async (page: any, name: string) => {
    await page.screenshot({ path: path.join(SHOT_DIR, name) })
  }

  const dispatchFiles = async (
    page: any,
    type: 'drop' | 'paste',
    files: { b64: string; name: string; mime: string }[],
  ) => {
    await page.evaluate(
      ({ eventType, payload }: { eventType: string; payload: any[] }) => {
        const target = document.querySelector('textarea[dir="auto"]')
        if (!target) throw new Error('composer textarea not found')
        const transfer = new DataTransfer()
        for (const item of payload) {
          const binary = atob(item.b64)
          const bytes = new Uint8Array(binary.length)
          for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
          transfer.items.add(new File([bytes], item.name, { type: item.mime }))
        }
        const event =
          eventType === 'paste'
            ? new ClipboardEvent('paste', {
                clipboardData: transfer,
                bubbles: true,
                cancelable: true,
              })
            : new DragEvent(eventType, {
                dataTransfer: transfer,
                bubbles: true,
                cancelable: true,
              })
        target.dispatchEvent(event)
      },
      { eventType: type, payload: files },
    )
  }

  const send = async (page: any, text: string) => {
    await page.locator('textarea[dir="auto"]').first().fill(text)
    await page.locator(SEND_BUTTON).first().click()
  }

  const visibleText = async (page: any) =>
    (await page.evaluate(() => document.body.innerText || '')).slice(0, 1200)

  try {
    /* A. Real drag & drop upload ------------------------------------------ */
    {
      const page = await freshPage()
      await dispatchFiles(page, 'drop', [
        { b64: fs.readFileSync(IMAGES.a, 'base64'), name: 'synth-a.png', mime: 'image/png' },
      ])
      await expect(page.locator('button[aria-label*="· synth-a.png"]').first()).toBeVisible({
        timeout: 30_000,
      })
      observations.dragDrop = true
      await shot(page, '01-drag-drop-upload.png')
      await page.context().close()
    }

    /* B. Clipboard paste upload ------------------------------------------- */
    {
      const page = await freshPage()
      await dispatchFiles(page, 'paste', [
        { b64: fs.readFileSync(IMAGES.b, 'base64'), name: 'synth-b.png', mime: 'image/png' },
      ])
      await expect(page.locator('button[aria-label*="· synth-b.png"]').first()).toBeVisible({
        timeout: 30_000,
      })
      observations.clipboardPaste = true
      await shot(page, '02-clipboard-paste.png')
      await page.context().close()
    }

    /* C. More than six images in one batch -------------------------------- */
    {
      const page = await freshPage()
      const before = (await records(page)).length
      await dispatchFiles(
        page,
        'drop',
        Array.from({ length: 7 }, (_, index) => ({
          b64: fs.readFileSync(IMAGES.a, 'base64'),
          name: `batch-${index}.png`,
          mime: 'image/png',
        })),
      )
      await page.waitForTimeout(3_000)
      observations.batchCountChips = await page
        .locator('button[aria-label*="· batch-"]')
        .count()
      await send(page, '请描述这些图片。')
      await page.waitForTimeout(20_000)
      observations.batchCountText = await visibleText(page)
      const leaked = (await records(page))
        .slice(before)
        .filter((record) => record.image_part_count > 0)
      expect(leaked.length, 'an over-count batch reached the provider').toBe(0)
      observations.batchCountProviderRequests = (await records(page)).length - before
      await shot(page, '03-batch-count-limit.png')
      await page.context().close()
    }

    /* D. Batch total bytes over 25 MiB ------------------------------------ */
    {
      const page = await freshPage()
      const before = (await records(page)).length
      await dispatchFiles(
        page,
        'drop',
        Array.from({ length: 3 }, (_, index) => ({
          b64: fs.readFileSync(IMAGES.big, 'base64'),
          name: `big-${index}.png`,
          mime: 'image/png',
        })),
      )
      await page.waitForTimeout(8_000)
      observations.batchBytesChips = await page.locator('button[aria-label*="· big-"]').count()
      await send(page, '请描述这些大图。')
      await page.waitForTimeout(30_000)
      observations.batchBytesText = await visibleText(page)
      const leaked = (await records(page))
        .slice(before)
        .filter((record) => record.image_part_count > 0)
      expect(leaked.length, 'an over-byte batch reached the provider').toBe(0)
      observations.batchBytesProviderRequests = (await records(page)).length - before
      await shot(page, '04-batch-bytes-limit.png')
      await page.context().close()
    }

    /* E. Sanitized turn + refresh keeps the processed copy ----------------- */
    {
      const page = await freshPage()
      await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
      await expect(page.locator('button[aria-label*="· synth-a.png"]').first()).toBeVisible()
      const before = (await records(page)).length
      await send(page, '请描述这张图片。')
      await expect
        .poll(
          async () =>
            (await records(page))
              .slice(before)
              .filter((record) => record.image_part_count > 0).length,
          { timeout: 240_000, intervals: [500, 1000, 2000] },
        )
        .toBeGreaterThan(0)

      const turn = (await records(page))
        .slice(before)
        .filter((record) => record.image_part_count > 0)
      for (const record of turn) {
        for (const image of record.images) {
          expect(image.sha256_12, 'the raw upload must never reach the provider').not.toBe(
            ORIGINAL_A_SHA12,
          )
        }
      }
      observations.sanitizedTurn = turn[0]
      await shot(page, '05-sanitized-turn.png')

      const conversationUrl = page.url()
      await page.reload({ waitUntil: 'domcontentloaded' })
      await expect(page.locator('textarea[dir="auto"]').first()).toBeVisible()
      const beforeFollowUp = (await records(page)).length
      await send(page, '继续解释这张图。')
      await expect
        .poll(
          async () =>
            (await records(page))
              .slice(beforeFollowUp)
              .filter((record) => record.image_part_count > 0).length,
          { timeout: 240_000, intervals: [500, 1000, 2000] },
        )
        .toBeGreaterThan(0)
      const followUp = (await records(page))
        .slice(beforeFollowUp)
        .filter((record) => record.image_part_count > 0)
      for (const record of followUp) {
        for (const image of record.images) {
          expect(image.sha256_12, 'history replay sent the raw original').not.toBe(
            ORIGINAL_A_SHA12,
          )
        }
      }
      observations.refreshHistory = { url: conversationUrl, records: followUp.length }
      await shot(page, '06-refresh-history-sanitized.png')
      await page.context().close()
    }

    /* F. Budget cap blocks a vision image request ------------------------- */
    {
      const page = await freshPage()
      const budgetResponse = await page.request.put(`${API_BASE}/api/settings/model-budget`, {
        data: { enabled: true, llm_max_calls: 0, precision: 'exact_network' },
      })
      observations.budgetUpdateStatus = budgetResponse.status()

      await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
      await expect(page.locator('button[aria-label*="· synth-a.png"]').first()).toBeVisible()
      const before = (await records(page)).length
      await send(page, '请描述这张图片。')
      await page.waitForTimeout(30_000)
      observations.budgetText = await visibleText(page)
      const leaked = (await records(page))
        .slice(before)
        .filter((record) => record.image_part_count > 0)
      expect(leaked.length, 'a budget-blocked turn still reached the provider').toBe(0)
      await shot(page, '07-budget-cap.png')
      await page.request.put(`${API_BASE}/api/settings/model-budget`, {
        data: { enabled: false, llm_max_calls: null, precision: 'exact_network' },
      })
      await page.context().close()
    }
  } finally {
    fs.writeFileSync(
      path.join(LOG_DIR, 'browser-r1-observations.json'),
      JSON.stringify(
        { console_errors: consoleErrors, page_errors: pageErrors, observations },
        null,
        2,
      ),
      'utf-8',
    )
  }

  expect(pageErrors, `unhandled page errors: ${pageErrors.join(' | ')}`).toHaveLength(0)
})
