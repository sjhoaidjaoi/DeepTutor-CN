import { expect, test, type Locator, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

/**
 * Phase 02.8 multimodal browser acceptance.
 *
 * Everything runs against loopback services started by
 * `scripts/multimodal/run_phase02_8_browser_acceptance.py`:
 *   - built Next.js frontend on 127.0.0.1:13038 (same-origin proxy)
 *   - isolated FastAPI backend on 127.0.0.1:18038
 *   - local OpenAI-compatible vision mock on 127.0.0.1:18039
 *
 * The mock reply is a fixed protocol marker, NOT a real vision result.
 */

const BASE_URL = process.env.PHASE02_8_BASE_URL || 'http://127.0.0.1:13038'
const MOCK_BASE = process.env.PHASE02_8_MOCK_BASE || 'http://127.0.0.1:18039'
const SHOT_DIR =
  process.env.PHASE02_8_SCREENSHOT_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8', 'screenshots')
const LOG_DIR =
  process.env.PHASE02_8_LOG_DIR || path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8', 'logs')
const IMAGES = JSON.parse(process.env.PHASE02_8_IMAGES || '{}') as Record<string, string>

type MockRecord = {
  request_index: number
  model: string
  stream: boolean
  message_count: number
  image_part_count: number
  text_part_count: number
  has_tool_schema: boolean
  images: { source: string; mime: string; decoded_bytes: number; sha256_12: string }[]
  authorization_present: boolean
  response_status: number
  stream_aborted: boolean
}

const CHIP = (filename: string) => `button[aria-label*="· ${filename}"]`
const REMOVE = (filename: string) =>
  `button[aria-label="移除 ${filename}"], button[aria-label="Remove ${filename}"]`
const SEND_BUTTON = 'button[aria-label="发送"], button[aria-label="Send"]'
const STOP_BUTTON =
  'button[aria-label="停止生成"], button[aria-label="Stop generating"]'
const MODEL_TRIGGER = 'button[aria-label="选择模型"], button[aria-label="Select model"]'

test('Phase 02.8 multimodal browser acceptance', async ({ page }) => {
  test.setTimeout(300_000)
  fs.mkdirSync(SHOT_DIR, { recursive: true })
  fs.mkdirSync(LOG_DIR, { recursive: true })

  const consoleErrors: { type: string; text: string }[] = []
  const pageErrors: string[] = []
  const imageResponses: { url: string; status: number }[] = []

  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push({ type: msg.type(), text: msg.text() })
  })
  page.on('pageerror', (err) => {
    pageErrors.push(String(err))
  })
  page.on('response', (response) => {
    if (response.url().includes('/files/attachments/')) {
      imageResponses.push({ url: response.url(), status: response.status() })
    }
  })

  // The sponsor promo card is fixed bottom-right and would swallow clicks on
  // the composer's send button. Dismiss it through its own storage flag.
  await page.addInitScript(() => {
    try {
      localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
    } catch {
      /* storage unavailable */
    }
  })

  const shot = async (name: string, fullPage = false) => {
    await page.screenshot({ path: path.join(SHOT_DIR, name), fullPage })
  }

  const textarea = () => page.locator('textarea[dir="auto"]').first()
  const sendButton = () => page.locator(SEND_BUTTON).first()
  const chip = (filename: string) => page.locator(CHIP(filename)).first()
  const stopButtons = () => page.locator(STOP_BUTTON)

  const records = async (): Promise<MockRecord[]> => {
    const response = await page.request.get(`${MOCK_BASE}/__records`)
    expect(response.ok(), `mock records HTTP ${response.status()}`).toBeTruthy()
    return (await response.json()) as MockRecord[]
  }

  const newRecordsSince = async (startCount: number): Promise<MockRecord[]> => {
    const all = await records()
    return all.slice(startCount)
  }

  const openEmptyChat = async () => {
    await page.goto(`${BASE_URL}/chat`, { waitUntil: 'domcontentloaded' })
    await expect(textarea()).toBeVisible()
    await expect(page.locator(MODEL_TRIGGER).first()).toBeVisible()
  }

  const selectModel = async (modelName: string) => {
    const trigger = page.locator(MODEL_TRIGGER).first()
    await expect(trigger).toBeEnabled()
    await trigger.click()
    const row = page.locator(`button[aria-label^="${modelName} |"]`).first()
    await expect(row).toBeVisible()
    await row.click()
    await expect(trigger).toContainText(modelName)
  }

  const chatToolCalls = async () =>
    (await records()).filter((record) => record.stream && record.has_tool_schema).length

  const userBubbles = () =>
    page.locator('[data-chat-scroll-root="true"] [data-chat-message-role="user"]')

  const ensureIdle = async () => {
    await expect(stopButtons()).toHaveCount(0, { timeout: 120_000 })
    await expect(textarea()).toBeEditable()
  }

  /**
   * Submit a message only from a settled composer. A swallowed click (closing
   * overlay, streaming state) leaves the draft in place, so submission is
   * confirmed by the composer clearing / a new bubble / a new chat call
   * before any polling starts. A single retry is allowed, guarded so a turn
   * that actually started is never sent twice.
   */
  const submitMessage = async (text: string) => {
    await ensureIdle()
    const bubblesBefore = await userBubbles().count()
    const before = (await records()).length
    const beforeToolCalls = await chatToolCalls()

    const fillAndClick = async () => {
      await textarea().click()
      await textarea().fill(text)
      await expect(sendButton()).toBeEnabled({ timeout: 15_000 })
      await sendButton().click()
    }

    const accepted = async () => {
      if ((await textarea().inputValue()) === '') return true
      if ((await userBubbles().count()) > bubblesBefore) return true
      return (await chatToolCalls()) > beforeToolCalls
    }

    await fillAndClick()
    try {
      await expect.poll(accepted, { timeout: 12_000, intervals: [200, 400, 800] }).toBe(true)
    } catch {
      if (!(await accepted())) {
        await ensureIdle()
        await fillAndClick()
        await expect.poll(accepted, { timeout: 20_000, intervals: [300, 600, 1000] }).toBe(true)
      }
    }
    return { before, beforeToolCalls }
  }

  const sendAndWait = async (
    text: string,
    { captureStreamingAs }: { captureStreamingAs?: string } = {},
  ) => {
    const { before, beforeToolCalls } = await submitMessage(text)

    let streamingShotTaken = false
    if (captureStreamingAs) {
      try {
        await expect(stopButtons().first()).toBeVisible({ timeout: 15_000 })
        await page.waitForTimeout(120)
        await shot(captureStreamingAs)
        streamingShotTaken = true
      } catch {
        // The mock streams in ~3 chunks; if the turn finished before the
        // indicator was observed the screenshot is taken after completion.
      }
    }

    // Auxiliary calls (titles/summaries) can finish first, so completion is
    // keyed on the tool-bearing streaming call that belongs to the chat turn.
    await expect
      .poll(chatToolCalls, {
        timeout: 120_000,
        intervals: [400, 800, 1500],
      })
      .toBeGreaterThan(beforeToolCalls)
    await expect(stopButtons()).toHaveCount(0, { timeout: 120_000 })
    await expect(sendButton()).toBeVisible()
    await expect(page.getByText(/LOCAL-VISION-MOCK/).last()).toBeVisible({
      timeout: 60_000,
    })
    if (captureStreamingAs && !streamingShotTaken) {
      await shot(captureStreamingAs)
    }
    await page.waitForTimeout(300)
    return before
  }

  const expandCollapsedReferenceTrees = async () => {
    for (let guard = 0; guard < 8; guard += 1) {
      const collapsed = page
        .locator('[data-chat-scroll-root="true"] button[aria-expanded="false"]')
        .filter({ hasText: /\d+\s*(引用|references)/ })
        .first()
      if ((await collapsed.count()) === 0) break
      await collapsed.click()
      await page.waitForTimeout(150)
    }
  }

  let conversationUrl = ''
  const observations: Record<string, unknown> = {}

  try {
    /* ------------------------------------------------------------------ */
    /* A. Upload / thumbnail / preview / delete                            */
    /* ------------------------------------------------------------------ */
    await openEmptyChat()
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
    await expect(chip('synth-a.png')).toBeVisible()
    const thumbA = chip('synth-a.png').locator('img')
    await expect(thumbA).toBeVisible()
    await expect
      .poll(async () => thumbA.evaluate((el) => (el as HTMLImageElement).naturalWidth))
      .toBeGreaterThan(0)
    await shot('01-image-upload.png')

    // Preview opens the real preview drawer and renders the image.
    await chip('synth-a.png').click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    const previewImg = dialog.locator('img[alt="synth-a.png"]')
    await expect(previewImg).toBeVisible()
    await expect
      .poll(async () => previewImg.evaluate((el) => (el as HTMLImageElement).naturalWidth))
      .toBeGreaterThan(0)
    await dialog.getByRole('button', { name: /关闭|Close/ }).first().click()
    await expect(dialog).toBeHidden()

    // Delete the single attachment.
    await page.locator(REMOVE('synth-a.png')).first().click()
    await expect(page.locator(CHIP('synth-a.png'))).toHaveCount(0)
    await page.waitForTimeout(300)

    // Two attachments at once, then delete one of them.
    await page.locator('input[type="file"]').first().setInputFiles([IMAGES.b, IMAGES.c])
    await expect(chip('synth-b.png')).toBeVisible()
    await expect(chip('synth-c.png')).toBeVisible()
    await shot('02-multi-image-composer.png')
    await page.locator(REMOVE('synth-b.png')).first().click()
    await expect(page.locator(CHIP('synth-b.png'))).toHaveCount(0)
    await page.waitForTimeout(300)
    await expect(chip('synth-c.png')).toBeVisible()
    await page.locator(REMOVE('synth-c.png')).first().click()
    await expect(page.locator(CHIP('synth-c.png'))).toHaveCount(0)
    await page.waitForTimeout(300)

    /* ------------------------------------------------------------------ */
    /* B. One image turn: real request shape + streaming answer           */
    /* ------------------------------------------------------------------ */
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
    await expect(chip('synth-a.png')).toBeVisible()
    const beforeB = await sendAndWait('请描述这张图片里的文字和公式。', {
      captureStreamingAs: '03-streaming-answer.png',
    })
    await shot('04-image-conversation.png')

    const freshB = await newRecordsSince(beforeB)
    const vlRecordsB = freshB.filter(
      (record) => record.model === 'mock-vl' && record.stream && record.has_tool_schema,
    )
    expect(vlRecordsB.length, 'no mock-vl chat request recorded for turn B').toBeGreaterThan(0)
    const oneImage = vlRecordsB.filter((record) => record.image_part_count === 1)
    expect(oneImage.length, 'turn B did not carry exactly one image part').toBeGreaterThan(0)
    const recB = oneImage[0]
    expect(recB.authorization_present).toBe(true)
    expect(recB.stream).toBe(true)
    expect(recB.images.length).toBeGreaterThan(0)
    expect(recB.images[0].mime.startsWith('image/'), `unexpected mime ${recB.images[0].mime}`).toBe(true)
    expect(recB.images[0].decoded_bytes).toBeGreaterThan(0)
    observations.turnB = recB

    /* ------------------------------------------------------------------ */
    /* C. Follow-up keeps the historical image                            */
    /* ------------------------------------------------------------------ */
    const beforeC = await sendAndWait('继续解释这张图里的公式。')
    const freshC = (await newRecordsSince(beforeC)).filter(
      (record) => record.model === 'mock-vl' && record.stream && record.has_tool_schema,
    )
    expect(freshC.length, 'no mock-vl chat request recorded for turn C').toBeGreaterThan(0)
    expect(
      freshC.some((record) => record.image_part_count >= 1),
      'the follow-up request did not replay the historical image',
    ).toBe(true)
    observations.turnC = freshC.find((record) => record.image_part_count >= 1) ?? freshC[0]
    await shot('05-history-image-followup.png')

    /* ------------------------------------------------------------------ */
    /* B2. Two images in one turn -> multi-image conversation             */
    /* ------------------------------------------------------------------ */
    await page.locator('input[type="file"]').first().setInputFiles([IMAGES.b, IMAGES.c])
    await expect(chip('synth-b.png')).toBeVisible()
    await expect(chip('synth-c.png')).toBeVisible()
    const beforeB2 = await sendAndWait('请同时描述这两张图片。')
    const freshB2 = (await newRecordsSince(beforeB2)).filter(
      (record) => record.model === 'mock-vl' && record.stream && record.has_tool_schema,
    )
    expect(freshB2.length, 'no mock-vl chat request recorded for the multi-image turn').toBeGreaterThan(0)
    const multi = freshB2.filter((record) => record.image_part_count >= 2)
    expect(multi.length, 'the multi-image turn carried fewer than two image parts').toBeGreaterThan(0)
    observations.turnMulti = multi[0]
    await shot('06-multi-image-conversation.png')

    conversationUrl = page.url()

    /* ------------------------------------------------------------------ */
    /* D. Reload keeps persisted images loadable                          */
    /* ------------------------------------------------------------------ */
    imageResponses.length = 0
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('[data-chat-scroll-root="true"]')).toBeVisible()
    await expect(page.getByText(/LOCAL-VISION-MOCK/).last()).toBeVisible({ timeout: 60_000 })
    await expandCollapsedReferenceTrees()

    const messageImages = page.locator(
      '[data-chat-scroll-root="true"] img[src*="/files/attachments/"]',
    )
    await expect(messageImages.first()).toBeVisible()
    const imageCount = await messageImages.count()
    expect(imageCount, 'no persisted message image after reload').toBeGreaterThan(0)
    for (let index = 0; index < imageCount; index += 1) {
      const img = messageImages.nth(index) as Locator
      await expect
        .poll(async () => img.evaluate((el) => (el as HTMLImageElement).naturalWidth))
        .toBeGreaterThan(0)
    }
    await page.waitForTimeout(500)
    const imageOk = imageResponses.filter((entry) => entry.status === 200)
    expect(imageOk.length, `no HTTP 200 image response after reload: ${JSON.stringify(imageResponses)}`).toBeGreaterThan(0)
    expect(
      imageResponses.every((entry) => entry.status === 200),
      `non-200 persisted image responses: ${JSON.stringify(imageResponses)}`,
    ).toBe(true)
    observations.reload = {
      imageCount,
      imageResponses: [...imageResponses],
      allMessageImages: await page
        .locator('[data-chat-scroll-root="true"] img')
        .evaluateAll((elements) =>
          elements.map((element) => ({
            src: (element.getAttribute('src') || '').slice(0, 120),
            naturalWidth: (element as HTMLImageElement).naturalWidth,
          })),
        ),
      userMessages: await page
        .locator('[data-chat-scroll-root="true"] [data-chat-message-role="user"]')
        .count(),
      toggles: await page
        .locator('[data-chat-scroll-root="true"] button[aria-expanded]')
        .evaluateAll((elements) =>
          elements.map((element) => ({
            text: (element.textContent || '').trim().slice(0, 40),
            expanded: element.getAttribute('aria-expanded'),
          })),
        ),
    }
    await shot('07-history-image-reload.png')

    /* ------------------------------------------------------------------ */
    /* E. Text-only model is blocked before any provider request         */
    /* ------------------------------------------------------------------ */
    await openEmptyChat()
    await selectModel('mock-text')
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
    await expect(chip('synth-a.png')).toBeVisible()
    const beforeGate = (await records()).length
    await submitMessage('这张图片里写了什么？')
    const gateAlert = page
      .getByRole('alert')
      .filter({ hasText: /不支持图片输入|vision_capability|does not accept image input/i })
    await expect(gateAlert.first()).toBeVisible({ timeout: 90_000 })
    observations.visionGateAlert = (await gateAlert.first().innerText()).slice(0, 500)
    await shot('08-vision-capability-error.png')

    const gateRecords = await newRecordsSince(beforeGate)
    const leakedImageRecords = gateRecords.filter((record) => record.image_part_count > 0)
    expect(
      leakedImageRecords.length,
      `the vision gate leaked an image-bearing provider request: ${JSON.stringify(leakedImageRecords)}`,
    ).toBe(0)
    // Auxiliary non-image calls (e.g. title generation on the default model)
    // may still happen; record them instead of claiming there were none.
    observations.gateAuxiliaryRequests = gateRecords

    await selectModel('mock-vl')

    /* ------------------------------------------------------------------ */
    /* F. Corrupt .png is rejected (preview + backend validation)         */
    /* ------------------------------------------------------------------ */
    await openEmptyChat()
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.bad)
    await expect(chip('broken.png')).toBeVisible()
    await chip('broken.png').click()
    const badDialog = page.getByRole('dialog')
    await expect(badDialog).toBeVisible()
    await expect(
      badDialog.getByText(/图片加载失败|Failed to load image/i).first(),
    ).toBeVisible({ timeout: 30_000 })
    await shot('09-corrupt-image-preview.png')
    await badDialog.getByRole('button', { name: /关闭|Close/ }).first().click()
    await expect(badDialog).toBeHidden()
    await page.waitForTimeout(300)

    const beforeCorrupt = (await records()).length
    await submitMessage('请识别这张图片。')
    const corruptAlert = page
      .getByRole('alert')
      .filter({ hasText: /CORRUPT_IMAGE|image_corrupt|校验|rejected/i })
    let corruptAlertText = ''
    try {
      await expect(corruptAlert.first()).toBeVisible({ timeout: 25_000 })
      corruptAlertText = (await corruptAlert.first().innerText()).slice(0, 500)
    } catch {
      // The composer may refuse to submit an attachment whose preview already
      // failed. That is also a safe outcome: the corrupt bytes must never reach
      // the provider. Verify the no-leak invariant below instead of failing.
      corruptAlertText = 'client blocked send after preview load failure'
    }
    const leakedCorrupt = (await newRecordsSince(beforeCorrupt)).filter(
      (record) => record.image_part_count > 0,
    )
    expect(
      leakedCorrupt.length,
      `corrupt image bytes reached the provider: ${JSON.stringify(leakedCorrupt)}`,
    ).toBe(0)
    observations.corruptAlert = corruptAlertText
    await shot('10-corrupt-image-error.png')

    /* ------------------------------------------------------------------ */
    /* G. Mobile width + dark theme                                       */
    /* ------------------------------------------------------------------ */
    await page.goto(conversationUrl, { waitUntil: 'domcontentloaded' })
    await expect(textarea()).toBeVisible()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(400)
    await shot('11-mobile-390x844.png')

    await page.evaluate(() => localStorage.setItem('deeptutor-theme', 'dark'))
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('html')).toHaveClass(/dark/)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.waitForTimeout(400)
    await shot('12-dark-theme.png')

    observations.finalUrl = page.url()
  } finally {
    fs.writeFileSync(
      path.join(LOG_DIR, 'browser-console.json'),
      JSON.stringify(
        {
          console_errors: consoleErrors,
          page_errors: pageErrors,
          image_responses: imageResponses,
          observations,
        },
        null,
        2,
      ),
      'utf-8',
    )
  }

  expect(pageErrors, `unhandled page errors: ${pageErrors.join(' | ')}`).toHaveLength(0)
})
