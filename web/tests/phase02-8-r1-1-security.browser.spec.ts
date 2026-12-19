import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

/**
 * Phase 02.8-R1.1 browser acceptance — one independent scenario per test.
 *
 * The loopback stack is started by
 * `scripts/multimodal/run_phase02_8_r1_1_browser_acceptance.py`:
 *   - built Next.js frontend on 127.0.0.1:13058
 *   - isolated FastAPI backend on 127.0.0.1:18058
 *   - local OpenAI-compatible vision mock on 127.0.0.1:18059
 *
 * No paid model call is made. Each test asserts against the mock's own request
 * log, so "the chip appeared" is never mistaken for "the image reached a
 * provider".
 */

const BASE_URL = process.env.PHASE02_8_R1_1_BASE_URL || 'http://127.0.0.1:13058'
const API_BASE = process.env.PHASE02_8_R1_1_API_BASE || 'http://127.0.0.1:18058'
const MOCK_BASE = process.env.PHASE02_8_R1_1_MOCK_BASE || 'http://127.0.0.1:18059'
const SHOT_DIR =
  process.env.PHASE02_8_R1_1_SCREENSHOT_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1-1', 'screenshots')
const LOG_DIR =
  process.env.PHASE02_8_R1_1_LOG_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1-1', 'logs')
const IMAGES = JSON.parse(process.env.PHASE02_8_R1_1_IMAGES || '{}') as Record<string, string>
const SMALL_SHA12 = process.env.PHASE02_8_R1_1_SMALL_SHA12 || ''

type MockRecord = {
  request_index: number
  model: string
  stream: boolean
  has_tool_schema: boolean
  image_part_count: number
  images: { source: string; mime: string; decoded_bytes: number; sha256_12: string }[]
}

const CHIP = (filename: string) => `button[aria-label*="· ${filename}"]`
const REMOVE = (filename: string) =>
  `button[aria-label="移除 ${filename}"], button[aria-label="Remove ${filename}"]`
const SEND_BUTTON = 'button[aria-label="发送"], button[aria-label="Send"]'
const STOP_BUTTON = 'button[aria-label="停止生成"], button[aria-label="Stop generating"]'
const MODEL_TRIGGER = 'button[aria-label="选择模型"], button[aria-label="Select model"]'

type TurnHandles = {
  page: Page
  records: () => Promise<MockRecord[]>
  imageRecordsSince: (start: number) => Promise<MockRecord[]>
  submitMessage: (text: string) => Promise<{ before: number; beforeCalls: number }>
  sendForRejection: (text: string) => Promise<{ before: number }>
  waitForAnswer: (beforeCalls: number) => Promise<void>
  shot: (name: string) => Promise<void>
}

test.beforeAll(() => {
  fs.mkdirSync(SHOT_DIR, { recursive: true })
  fs.mkdirSync(LOG_DIR, { recursive: true })
})

test.beforeEach(async ({}, testInfo) => {
  testInfo.setTimeout(300_000)
})

/** Build the per-test harness inside a fresh browser context. */
async function openChat(browser: import('@playwright/test').Browser): Promise<TurnHandles> {
  const context = await browser.newContext()
  const page = await context.newPage()

  // The sponsor promo card is fixed bottom-right and would swallow composer
  // clicks. Dismiss it through its own storage flag.
  await page.addInitScript(() => {
    try {
      localStorage.setItem('deeptutor.modelgo_sidebar_promo_dismissed_v1', '1')
    } catch {
      /* storage unavailable */
    }
  })

  const textarea = () => page.locator('textarea[dir="auto"]').first()
  const sendButton = () => page.locator(SEND_BUTTON).first()
  const stopButtons = () => page.locator(STOP_BUTTON)
  const userBubbles = () =>
    page.locator('[data-chat-scroll-root="true"] [data-chat-message-role="user"]')

  const records = async (): Promise<MockRecord[]> => {
    const response = await page.request.get(`${MOCK_BASE}/__records`)
    expect(response.ok(), `mock records HTTP ${response.status()}`).toBeTruthy()
    return (await response.json()) as MockRecord[]
  }

  const imageRecordsSince = async (start: number) =>
    (await records()).slice(start).filter((record) => record.image_part_count > 0)

  const chatCalls = async () =>
    (await records()).filter((record) => record.stream && record.has_tool_schema).length

  const ensureIdle = async () => {
    // A failed turn can leave the stop indicator behind; never burn the whole
    // test budget on it. One cancel click is allowed.
    const timeout = 20_000
    try {
      await expect(stopButtons()).toHaveCount(0, { timeout })
    } catch {
      const stop = stopButtons().first()
      if (await stop.count()) await stop.click().catch(() => {})
      await expect(stopButtons()).toHaveCount(0, { timeout: 10_000 }).catch(() => {})
    }
    await expect(textarea()).toBeEditable({ timeout: 10_000 }).catch(() => {})
  }

  /** Submit only from a settled composer; prove acceptance before polling. */
  const submitMessage = async (text: string) => {
    await ensureIdle()
    const bubblesBefore = await userBubbles().count()
    const before = (await records()).length
    const beforeCalls = await chatCalls()

    const fillAndClick = async () => {
      await textarea().click()
      await textarea().fill(text)
      await expect(sendButton()).toBeEnabled({ timeout: 15_000 })
      await sendButton().click()
    }

    const accepted = async () => {
      if ((await textarea().inputValue()) === '') return true
      if ((await userBubbles().count()) > bubblesBefore) return true
      return (await chatCalls()) > beforeCalls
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
    return { before, beforeCalls }
  }

  /**
   * Submit a batch that is expected to be *refused*. The composer keeps the
   * draft on failure, so "accepted" cannot be used here. Instead a turn start
   * is proven by a navigation, a new user bubble or a surfaced error, and a
   * swallowed click is retried.
   */
  const sendForRejection = async (text: string) => {
    await expect(textarea()).toBeEditable({ timeout: 15_000 })
    const before = (await records()).length
    const bubblesBefore = await userBubbles().count()
    const startUrl = page.url()

    await textarea().click()
    await textarea().fill(text)
    // 7 files are read asynchronously; a click before they settle is ignored.
    await page.waitForTimeout(1_500)

    const turnStarted = async () => {
      if (page.url() !== startUrl) return true
      if ((await userBubbles().count()) > bubblesBefore) return true
      if ((await page.getByRole('alert').count()) > 0) return true
      const fresh = (await records()).slice(before)
      return fresh.some((record) => record.stream)
    }

    for (let attempt = 0; attempt < 3; attempt += 1) {
      await expect(sendButton()).toBeEnabled({ timeout: 15_000 })
      await sendButton().click()
      try {
        await expect
          .poll(turnStarted, { timeout: 15_000, intervals: [300, 600, 1200] })
          .toBe(true)
        break
      } catch {
        // swallowed click — try again from the same draft
      }
    }
    return { before }
  }

  const waitForAnswer = async (beforeCalls: number) => {
    // A previous answer stays on screen, so completion must be keyed on a new
    // tool-bearing streaming call rather than on any visible mock text.
    await expect
      .poll(chatCalls, { timeout: 180_000, intervals: [400, 800, 1500] })
      .toBeGreaterThan(beforeCalls)
    await expect(stopButtons()).toHaveCount(0, { timeout: 180_000 })
    await expect(page.getByText(/LOCAL-VISION-MOCK/).last()).toBeVisible({ timeout: 60_000 })
  }

  const shot = async (name: string) => {
    await page.screenshot({ path: path.join(SHOT_DIR, name) })
  }

  await page.goto(`${BASE_URL}/chat`, { waitUntil: 'domcontentloaded' })
  await expect(textarea()).toBeVisible()
  await expect(page.locator(MODEL_TRIGGER).first()).toBeVisible()

  return {
    page,
    records,
    imageRecordsSince,
    submitMessage,
    sendForRejection,
    waitForAnswer,
    shot,
  }
}

const SETTLE_MS = 8_000

test('01 single image turn reaches the local mock', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  await h.shot('01-single-image-composed.png')

  const { before, beforeCalls } = await h.submitMessage('请描述这张图片。')
  await h.waitForAnswer(beforeCalls)

  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length, 'the mock must receive the image turn').toBeGreaterThan(0)
  const image = imageRecords[0].images[0]
  expect(image.source).toBe('data_url')
  expect(image.decoded_bytes).toBeGreaterThan(0)
  expect(image.sha256_12, 'the raw upload must never reach the provider').not.toBe(SMALL_SHA12)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-01-single-image.json'),
    JSON.stringify({ records: imageRecords }, null, 2),
    'utf-8',
  )
  await h.shot('01-single-image-answer.png')
})

test('02 drag and drop upload sends a real image request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  await page.evaluate(
    ({ b64, name }: { b64: string; name: string }) => {
      const target = document.querySelector('textarea[dir="auto"]')
      if (!target) throw new Error('composer textarea not found')
      const binary = atob(b64)
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
      const transfer = new DataTransfer()
      transfer.items.add(new File([bytes], name, { type: 'image/png' }))
      target.dispatchEvent(
        new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }),
      )
    },
    { b64: fs.readFileSync(IMAGES.a, 'base64'), name: 'synth-a.png' },
  )

  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  await h.shot('02-drag-drop-chip.png')

  const { before, beforeCalls } = await h.submitMessage('请描述拖拽上传的图片。')
  await h.waitForAnswer(beforeCalls)
  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length, 'drag-and-drop must produce a provider image request').toBeGreaterThan(0)
  expect(imageRecords[0].images[0].sha256_12).not.toBe(SMALL_SHA12)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-02-drag-drop.json'),
    JSON.stringify({ records: imageRecords }, null, 2),
    'utf-8',
  )
})

test('03 clipboard paste upload sends a real image request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  const paste = async () => {
    await page.evaluate(
      ({ b64, name }: { b64: string; name: string }) => {
        const target = document.querySelector('textarea[dir="auto"]')
        if (!target) throw new Error('composer textarea not found')
        const binary = atob(b64)
        const bytes = new Uint8Array(binary.length)
        for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
        const transfer = new DataTransfer()
        transfer.items.add(new File([bytes], name, { type: 'image/png' }))
        target.dispatchEvent(
          new ClipboardEvent('paste', {
            clipboardData: transfer,
            bubbles: true,
            cancelable: true,
          }),
        )
      },
      { b64: fs.readFileSync(IMAGES.a, 'base64'), name: 'synth-a.png' },
    )
    await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  }

  // Attachment lifecycle: paste, preview chip, remove, paste again.
  await paste()
  await h.shot('03-paste-chip.png')
  await page.locator(REMOVE('synth-a.png')).first().click()
  await expect(page.locator(CHIP('synth-a.png'))).toHaveCount(0)
  await paste()

  const { before, beforeCalls } = await h.submitMessage('请描述粘贴的图片。')
  await h.waitForAnswer(beforeCalls)
  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length, 'clipboard paste must produce a provider image request').toBeGreaterThan(0)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-03-paste.json'),
    JSON.stringify({ records: imageRecords }, null, 2),
    'utf-8',
  )
})

test('04 seven images are rejected as a whole', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  const recordsBefore = (await h.records()).length
  await page.evaluate(
    ({ b64 }: { b64: string }) => {
      const target = document.querySelector('textarea[dir="auto"]')
      if (!target) throw new Error('composer textarea not found')
      const binary = atob(b64)
      const bytes = new Uint8Array(binary.length)
      for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
      const transfer = new DataTransfer()
      for (let index = 0; index < 7; index += 1) {
        transfer.items.add(new File([bytes], `batch-${index}.png`, { type: 'image/png' }))
      }
      target.dispatchEvent(
        new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }),
      )
    },
    { b64: fs.readFileSync(IMAGES.a, 'base64') },
  )

  await expect(page.locator('button[aria-label*="· batch-0.png"]').first()).toBeVisible()
  await h.sendForRejection('请描述这些图片。')

  const errorText = page.getByRole('alert').filter({ hasText: /TOO_MANY_IMAGES|batch limit/ })
  await expect(errorText.last()).toBeVisible({ timeout: 120_000 })
  const errorMessage = await errorText.last().innerText().catch(() => '')
  await h.shot('04-seven-images-rejected.png')

  expect(errorMessage).toMatch(/TOO_MANY_IMAGES|batch limit/)

  await page.waitForTimeout(SETTLE_MS)
  const imageRecords = (await h.records())
    .slice(recordsBefore)
    .filter((r) => r.image_part_count > 0)
  expect(imageRecords.length, 'an over-count batch must never reach the provider').toBe(0)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-04-seven-images.json'),
    JSON.stringify({ error: errorMessage, provider_image_requests: imageRecords.length }, null, 2),
    'utf-8',
  )
})

test('05 batch over 25 MiB is refused without a provider request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  const before = (await h.records()).length
  // 6 x 4.5 MiB = 27 MiB: each file is under the 10 MiB image cap and over the
  // 25 MiB batch cap. Generated in-page so no 36 MB string crosses the bridge.
  const attached = await page.evaluate(async () => {
    const target = document.querySelector('textarea[dir="auto"]')
    if (!target) throw new Error('composer textarea not found')
    const size = Math.round(4.5 * 1024 * 1024)
    const transfer = new DataTransfer()
    for (let index = 0; index < 6; index += 1) {
      const bytes = new Uint8Array(size)
      for (let offset = 0; offset < size; offset += 65536) {
        crypto.getRandomValues(bytes.subarray(offset, Math.min(offset + 65536, size)))
      }
      transfer.items.add(new File([bytes], `big-${index}.png`, { type: 'image/png' }))
    }
    target.dispatchEvent(
      new DragEvent('drop', { dataTransfer: transfer, bubbles: true, cancelable: true }),
    )
    await new Promise((resolve) => setTimeout(resolve, 4000))
    return document.querySelectorAll('button[aria-label*="· big-"]').length
  })

  // The composer mirrors the server's 25 MiB cap, so the block happens before
  // the upload. That real blocking location is recorded, not worked around.
  const quotaToast = page.getByText(/Too many files, skipped some|文件过多|已跳过/).last()
  const toastVisible = await quotaToast.isVisible().catch(() => false)
  await h.shot('05-batch-bytes-blocked.png')

  const imageRecords = (await h.records()).slice(before).filter((r) => r.image_part_count > 0)
  expect(imageRecords.length, 'an over-byte batch must never reach the provider').toBe(0)
  expect(attached, 'the composer must not accept all 27 MiB').toBeLessThan(6)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-05-batch-bytes.json'),
    JSON.stringify(
      {
        attached_chips: attached,
        client_quota_toast_visible: toastVisible,
        provider_image_requests: imageRecords.length,
        blocking_location:
          'client composer quota (mirrors the server 25 MiB batch cap); server-side rejection is covered by pytest production-path tests',
      },
      null,
      2,
    ),
    'utf-8',
  )
})

test('06 history image follow-up reuses the sanitized copy', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  const { before, beforeCalls } = await h.submitMessage('请描述这张图片，并记住它。')
  await h.waitForAnswer(beforeCalls)

  const firstTurn = await h.imageRecordsSince(before)
  expect(firstTurn.length).toBeGreaterThan(0)
  expect(firstTurn[0].images[0].sha256_12).not.toBe(SMALL_SHA12)
  const conversationUrl = page.url()

  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('textarea[dir="auto"]').first()).toBeVisible()
  await h.shot('06-history-restored.png')

  const beforeFollowUp = (await h.records()).length
  const beforeFollowUpCalls = (await h.records()).filter(
    (r) => r.stream && r.has_tool_schema,
  ).length
  await h.submitMessage('继续解释这张图。')
  await h.waitForAnswer(beforeFollowUpCalls)

  const followUp = await h.imageRecordsSince(beforeFollowUp)
  expect(followUp.length, 'the follow-up must re-inject the historical image').toBeGreaterThan(0)
  for (const record of followUp) {
    for (const image of record.images) {
      expect(image.sha256_12, 'history replay sent the raw original').not.toBe(SMALL_SHA12)
      expect(image.decoded_bytes).toBeGreaterThan(0)
    }
  }
  await h.shot('06-history-followup.png')

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-06-history.json'),
    JSON.stringify({ conversation_url: conversationUrl, follow_up: followUp }, null, 2),
    'utf-8',
  )
})

test('07 zero vision budget blocks the request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h

  const budgetResponse = await page.request.put(`${API_BASE}/api/settings/model-budget`, {
    data: { enabled: true, llm_max_calls: 0, precision: 'exact_network' },
  })
  expect(budgetResponse.ok(), `budget update HTTP ${budgetResponse.status()}`).toBeTruthy()

  try {
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('textarea[dir="auto"]').first()).toBeVisible()

    const before = (await h.records()).length
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
    await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
    await h.sendForRejection('请描述这张图片。')

    const budgetText = page
      .getByRole('alert')
      .filter({ hasText: /budget|预算|exhausted/i })
      .last()
    await expect(budgetText).toBeVisible({ timeout: 120_000 })
    const budgetMessage = await budgetText.innerText().catch(() => '')
    await h.shot('07-budget-blocked.png')

    expect(budgetMessage).toMatch(/budget|预算|exhausted/i)

    await page.waitForTimeout(SETTLE_MS)
    const imageRecords = (await h.records()).slice(before).filter((r) => r.image_part_count > 0)
    expect(imageRecords.length, 'a zero budget must block every provider request').toBe(0)

    fs.writeFileSync(
      path.join(LOG_DIR, 'browser-07-budget.json'),
      JSON.stringify({ budget: budgetMessage, provider_image_requests: imageRecords.length }, null, 2),
      'utf-8',
    )
  } finally {
    await page.request.put(`${API_BASE}/api/settings/model-budget`, {
      data: { enabled: false, llm_max_calls: null, precision: 'exact_network' },
    })
  }
})
