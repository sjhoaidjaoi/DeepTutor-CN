import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

/**
 * Phase 02.8-R1.1a browser acceptance.
 *
 * Every scenario gets a fresh browser context and its own JSON log. The
 * six-big-image scenario reads actual File.size values from the browser input
 * before the React handler clears it.
 */

const BASE_URL = process.env.PHASE02_8_R1_1A_BASE_URL || 'http://127.0.0.1:13058'
const API_BASE = process.env.PHASE02_8_R1_1A_API_BASE || 'http://127.0.0.1:18058'
const MOCK_BASE = process.env.PHASE02_8_R1_1A_MOCK_BASE || 'http://127.0.0.1:18059'
const SHOT_DIR =
  process.env.PHASE02_8_R1_1A_SCREENSHOT_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1-1a', 'screenshots')
const LOG_DIR =
  process.env.PHASE02_8_R1_1A_LOG_DIR ||
  path.join(process.cwd(), '..', 'docs-cn', 'phase-02-8-r1-1a', 'logs')
const IMAGES = JSON.parse(process.env.PHASE02_8_R1_1A_IMAGES || '{}') as {
  a: string
  b: string
  seven: string[]
  big: string[]
  existing: string
}
const SMALL_SHA12 = process.env.PHASE02_8_R1_1A_SMALL_SHA12 || ''
const MIB = 1024 * 1024
const SETTLE_MS = 8_000

type MockRecord = {
  request_index: number
  model: string
  stream: boolean
  has_tool_schema: boolean
  image_part_count: number
  images: { source: string; mime: string; decoded_bytes: number; sha256_12: string }[]
}

type FileSelectionCapture = {
  count: number
  totalBytes: number
  files: { name: string; size: number; type: string }[]
}

type TurnHandles = {
  page: Page
  records: () => Promise<MockRecord[]>
  imageRecordsSince: (start: number) => Promise<MockRecord[]>
  submitMessage: (text: string) => Promise<{ before: number; beforeCalls: number }>
  sendForRejection: (text: string) => Promise<{ before: number }>
  waitForAnswer: (beforeCalls: number) => Promise<void>
  shot: (name: string) => Promise<void>
}

const CHIP = (filename: string) => `button[aria-label*="${filename}"]`
const REMOVE = (filename: string) =>
  `button[aria-label="Remove ${filename}"], button[aria-label*="移除 ${filename}"]`
const SEND_BUTTON = 'button[aria-label="Send"], button[aria-label*="发送"]'
const STOP_BUTTON = 'button[aria-label="Stop generating"], button[aria-label*="停止生成"]'
const MODEL_TRIGGER = 'button[aria-label="Select model"], button[aria-label*="选择模型"]'
const ATTACHED_CHIP = (prefix: string) => `button[aria-label*="\u00b7 ${prefix}"]`

async function installFileSelectionCapture(page: Page): Promise<void> {
  await page.evaluate(() => {
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')
    if (!input) throw new Error('composer file input not found')
    const target = window as typeof window & {
      __r11aFileSelections?: FileSelectionCapture[]
    }
    target.__r11aFileSelections = []
    const markedInput = input as HTMLInputElement & {
      __r11aCaptureInstalled?: boolean
    }
    if (markedInput.__r11aCaptureInstalled) return
    markedInput.__r11aCaptureInstalled = true
    input.addEventListener(
      'change',
      () => {
        const files = Array.from(input.files ?? [])
        target.__r11aFileSelections?.push({
          count: files.length,
          totalBytes: files.reduce((total, file) => total + file.size, 0),
          files: files.map((file) => ({
            name: file.name,
            size: file.size,
            type: file.type,
          })),
        })
      },
      { capture: true },
    )
  })
}

async function readFileSelectionCaptures(page: Page): Promise<FileSelectionCapture[]> {
  return page.evaluate(() => {
    const target = window as typeof window & {
      __r11aFileSelections?: FileSelectionCapture[]
    }
    return target.__r11aFileSelections ?? []
  })
}

function trackImageUploadFrames(page: Page): () => number {
  let imageUploadFrames = 0
  page.on('websocket', (socket) => {
    socket.on('framesent', (event) => {
      const text =
        typeof event.payload === 'string'
          ? event.payload
          : Buffer.from(event.payload).toString('utf8')
      if (text.includes('"type":"image"') && text.includes('"base64"')) {
        imageUploadFrames += 1
      }
    })
  })
  return () => imageUploadFrames
}

async function dispatchFiles(
  page: Page,
  eventName: 'drop' | 'paste',
  files: { name: string; b64: string }[],
): Promise<void> {
  await page.evaluate(
    ({
      eventName,
      files,
    }: {
      eventName: 'drop' | 'paste'
      files: { name: string; b64: string }[]
    }) => {
      const target = document.querySelector('textarea[dir="auto"]')
      if (!target) throw new Error('composer textarea not found')
      const transfer = new DataTransfer()
      for (const item of files) {
        const binary = atob(item.b64)
        const bytes = new Uint8Array(binary.length)
        for (let index = 0; index < binary.length; index += 1) {
          bytes[index] = binary.charCodeAt(index)
        }
        transfer.items.add(new File([bytes], item.name, { type: 'image/png' }))
      }
      if (eventName === 'drop') {
        target.dispatchEvent(
          new DragEvent('drop', {
            dataTransfer: transfer,
            bubbles: true,
            cancelable: true,
          }),
        )
      } else {
        target.dispatchEvent(
          new ClipboardEvent('paste', {
            clipboardData: transfer,
            bubbles: true,
            cancelable: true,
          }),
        )
      }
    },
    { eventName, files },
  )
}

test.beforeAll(() => {
  fs.mkdirSync(SHOT_DIR, { recursive: true })
  fs.mkdirSync(LOG_DIR, { recursive: true })
})

test.beforeEach(async ({}, testInfo) => {
  testInfo.setTimeout(300_000)
})

async function openChat(browser: import('@playwright/test').Browser): Promise<TurnHandles> {
  const context = await browser.newContext()
  const page = await context.newPage()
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
    try {
      await expect(stopButtons()).toHaveCount(0, { timeout: 20_000 })
    } catch {
      const stop = stopButtons().first()
      if (await stop.count()) await stop.click().catch(() => {})
      await expect(stopButtons()).toHaveCount(0, { timeout: 10_000 }).catch(() => {})
    }
    await expect(textarea()).toBeEditable({ timeout: 10_000 }).catch(() => {})
  }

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
      await expect
        .poll(accepted, { timeout: 12_000, intervals: [200, 400, 800] })
        .toBe(true)
    } catch {
      if (!(await accepted())) {
        await ensureIdle()
        await fillAndClick()
        await expect
          .poll(accepted, { timeout: 20_000, intervals: [300, 600, 1000] })
          .toBe(true)
      }
    }
    return { before, beforeCalls }
  }

  const sendForRejection = async (text: string) => {
    await expect(textarea()).toBeEditable({ timeout: 15_000 })
    const before = (await records()).length
    const bubblesBefore = await userBubbles().count()
    const startUrl = page.url()
    await textarea().click()
    await textarea().fill(text)
    await page.waitForTimeout(1_500)

    const turnStarted = async () => {
      if (page.url() !== startUrl) return true
      if ((await userBubbles().count()) > bubblesBefore) return true
      if ((await page.getByRole('alert').count()) > 0) return true
      return (await records()).slice(before).some((record) => record.stream)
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
        /* retry a swallowed click */
      }
    }
    return { before }
  }

  const waitForAnswer = async (beforeCalls: number) => {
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

test('01 single image turn reaches the local mock', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  const imageUploadRequests = trackImageUploadFrames(page)
  const inputBytes = fs.statSync(IMAGES.a).size
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  const attachedCount = await page.locator(ATTACHED_CHIP('synth-a.png')).count()
  await h.shot('01-single-image-composed.png')

  const { before, beforeCalls } = await h.submitMessage('Please describe this image.')
  await h.waitForAnswer(beforeCalls)
  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length).toBeGreaterThan(0)
  expect(imageRecords[0].images[0].source).toBe('data_url')
  expect(imageRecords[0].images[0].decoded_bytes).toBeGreaterThan(0)
  expect(imageRecords[0].images[0].sha256_12).not.toBe(SMALL_SHA12)

  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-01-single-image.json'),
    JSON.stringify(
      {
        test_name: '01 single image turn reaches the local mock',
        input_count: 1,
        input_bytes: inputBytes,
        attached_count: attachedCount,
        error: null,
        image_upload_requests: imageUploadRequests(),
        provider_image_requests: imageRecords.length,
        screenshot: '01-single-image-answer.png',
        records: imageRecords,
      },
      null,
      2,
    ),
    'utf-8',
  )
  await h.shot('01-single-image-answer.png')
})

test('02 drag and drop upload sends a real image request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  const imageUploadRequests = trackImageUploadFrames(page)
  const inputBytes = fs.statSync(IMAGES.a).size
  await dispatchFiles(page, 'drop', [
    { name: 'synth-a.png', b64: fs.readFileSync(IMAGES.a, 'base64') },
  ])
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  const attachedCount = await page.locator(ATTACHED_CHIP('synth-a.png')).count()
  await h.shot('02-drag-drop-chip.png')

  const { before, beforeCalls } = await h.submitMessage('Describe the dropped image.')
  await h.waitForAnswer(beforeCalls)
  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length).toBeGreaterThan(0)
  expect(imageRecords[0].images[0].sha256_12).not.toBe(SMALL_SHA12)
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-02-drag-drop.json'),
    JSON.stringify(
      {
        test_name: '02 drag and drop upload sends a real image request',
        input_count: 1,
        input_bytes: inputBytes,
        attached_count: attachedCount,
        error: null,
        image_upload_requests: imageUploadRequests(),
        provider_image_requests: imageRecords.length,
        screenshot: '02-drag-drop-chip.png',
        records: imageRecords,
      },
      null,
      2,
    ),
    'utf-8',
  )
})

test('03 clipboard paste, preview and delete lifecycle sends an image', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  const imageUploadRequests = trackImageUploadFrames(page)
  const inputBytes = fs.statSync(IMAGES.a).size
  const payload = [{ name: 'synth-a.png', b64: fs.readFileSync(IMAGES.a, 'base64') }]

  await dispatchFiles(page, 'paste', payload)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  const attachedCount = await page.locator(ATTACHED_CHIP('synth-a.png')).count()
  await h.shot('03-paste-chip.png')
  await page.locator(REMOVE('synth-a.png')).first().click()
  await expect(page.locator(CHIP('synth-a.png'))).toHaveCount(0)
  await dispatchFiles(page, 'paste', payload)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()

  const { before, beforeCalls } = await h.submitMessage('Describe the pasted image.')
  await h.waitForAnswer(beforeCalls)
  const imageRecords = await h.imageRecordsSince(before)
  expect(imageRecords.length).toBeGreaterThan(0)
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-03-paste.json'),
    JSON.stringify(
      {
        test_name: '03 clipboard paste, preview and delete lifecycle sends an image',
        input_count: 1,
        input_bytes: inputBytes,
        attached_count: attachedCount,
        error: null,
        image_upload_requests: imageUploadRequests(),
        provider_image_requests: imageRecords.length,
        screenshot: '03-paste-chip.png',
        records: imageRecords,
      },
      null,
      2,
    ),
    'utf-8',
  )
})

test('04 seven images are rejected atomically with explicit feedback', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  const before = (await h.records()).length
  await installFileSelectionCapture(page)
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.seven)
  await expect.poll(async () => (await readFileSelectionCaptures(page)).length).toBe(1)
  const [capture] = await readFileSelectionCaptures(page)
  const countError = page
    .getByRole('alert')
    .filter({ hasText: /6-image limit|6 张上限|超过 6 张/ })
  await expect(countError.last()).toBeVisible({ timeout: 30_000 })
  const error = await countError.last().innerText()
  const newlyAttachedCount = await page.locator(ATTACHED_CHIP('seven-')).count()
  await h.shot('04-seven-images-rejected.png')

  expect(capture.count).toBe(7)
  expect(capture.totalBytes).toBeGreaterThan(0)
  expect(newlyAttachedCount).toBe(0)
  expect(error).toMatch(/6-image limit|6 张上限|超过 6 张/)

  await page.waitForTimeout(4_500)
  const smallB64 = fs.readFileSync(IMAGES.seven[0], 'base64')
  const sevenPayload = Array.from({ length: 7 }, (_, index) => ({
    name: `drop-${index}.png`,
    b64: smallB64,
  }))
  await dispatchFiles(page, 'drop', sevenPayload)
  await expect(countError.last()).toBeVisible({ timeout: 30_000 })
  expect(await page.locator(ATTACHED_CHIP('drop-')).count()).toBe(0)

  await page.waitForTimeout(4_500)
  const pastePayload = Array.from({ length: 7 }, (_, index) => ({
    name: `paste-${index}.png`,
    b64: smallB64,
  }))
  await dispatchFiles(page, 'paste', pastePayload)
  await expect(countError.last()).toBeVisible({ timeout: 30_000 })
  expect(await page.locator(ATTACHED_CHIP('paste-')).count()).toBe(0)

  await page.waitForTimeout(SETTLE_MS)
  const imageRecords = (await h.records()).slice(before).filter((r) => r.image_part_count > 0)
  expect(imageRecords.length).toBe(0)
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-04-seven-images.json'),
    JSON.stringify(
      {
        test_name: '04 seven images are rejected atomically with explicit feedback',
        file_picker_count: capture.count,
        input_files: capture.files,
        total_bytes: capture.totalBytes,
        newly_attached_count: newlyAttachedCount,
        error,
        drag_drop_rejected: true,
        paste_rejected: true,
        image_upload_requests: 0,
        provider_image_requests: imageRecords.length,
        screenshot: '04-seven-images-rejected.png',
      },
      null,
      2,
    ),
    'utf-8',
  )
})

test('05 six real 4.5 MiB images are rejected and existing attachments survive', async ({
  browser,
}) => {
  const h = await openChat(browser)
  const { page } = h
  const before = (await h.records()).length
  let imageUploadRequests = 0
  page.on('request', (request) => {
    if (
      ['POST', 'PUT'].includes(request.method()) &&
      (/\/files\/attachments/iu.test(request.url()) || /upload/iu.test(request.url()))
    ) {
      imageUploadRequests += 1
    }
  })

  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.existing)
  await expect(page.locator(CHIP('existing-note.txt')).first()).toBeVisible()
  await installFileSelectionCapture(page)
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.big)
  await expect.poll(async () => (await readFileSelectionCaptures(page)).length).toBe(1)
  const [capture] = await readFileSelectionCaptures(page)

  const quotaError = page
    .getByRole('alert')
    .filter({ hasText: /25\s*MiB|图片总大小超过25MiB/ })
  await expect(quotaError.last()).toBeVisible({ timeout: 30_000 })
  const error = await quotaError.last().innerText()
  const newlyAttachedCount = await page.locator(ATTACHED_CHIP('batch-large-')).count()
  await expect(page.locator(CHIP('existing-note.txt')).first()).toBeVisible()
  await h.shot('05-batch-bytes-blocked.png')

  expect(capture.count).toBe(6)
  expect(capture.totalBytes).toBeGreaterThan(25 * MIB)
  expect(capture.files.every((file) => file.size < 10 * MIB)).toBe(true)
  expect(capture.files.every((file) => file.size > 4.5 * MIB)).toBe(true)
  expect(newlyAttachedCount).toBe(0)
  expect(error).toMatch(/25\s*MiB|图片总大小超过25MiB/)

  await page.waitForTimeout(SETTLE_MS)
  const imageRecords = (await h.records()).slice(before).filter((r) => r.image_part_count > 0)
  expect(imageRecords.length).toBe(0)
  expect(imageUploadRequests).toBe(0)
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-05-batch-bytes.json'),
    JSON.stringify(
      {
        test_name:
          '05 six real 4.5 MiB images are rejected and existing attachments survive',
        input_count: capture.count,
        input_files: capture.files,
        total_bytes: capture.totalBytes,
        existing_attachment_count: 1,
        existing_attachment_preserved: true,
        newly_attached_count: newlyAttachedCount,
        quota_error_visible: true,
        error,
        image_upload_requests: imageUploadRequests,
        provider_image_requests: imageRecords.length,
        screenshot: '05-batch-bytes-blocked.png',
      },
      null,
      2,
    ),
    'utf-8',
  )

  await page.waitForTimeout(4_500)
  await page.locator(REMOVE('existing-note.txt')).first().click()
  await expect(page.locator(CHIP('existing-note.txt'))).toHaveCount(0)
  await installFileSelectionCapture(page)
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.big.slice(0, 3))
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.big.slice(3, 6))
  await expect(quotaError.last()).toBeVisible({ timeout: 60_000 })
  await expect
    .poll(() => page.locator(ATTACHED_CHIP('batch-large-')).count())
    .toBe(3)
  const rapidCaptures = await readFileSelectionCaptures(page)
  const rapidImageRecords = (await h.records())
    .slice(before)
    .filter((record) => record.image_part_count > 0)
  expect(rapidCaptures.map((item) => item.count)).toEqual([3, 3])
  expect(rapidCaptures[0].totalBytes + rapidCaptures[1].totalBytes).toBeGreaterThan(
    25 * MIB,
  )
  expect(rapidImageRecords.length).toBe(0)
  await h.shot('05-rapid-batches-cumulative.png')
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-05-rapid-batches.json'),
    JSON.stringify(
      {
        input_counts: rapidCaptures.map((item) => item.count),
        input_bytes: rapidCaptures.map((item) => item.totalBytes),
        final_attached_count: 3,
        provider_image_requests: rapidImageRecords.length,
        image_upload_requests: imageUploadRequests,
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
  const imageUploadRequests = trackImageUploadFrames(page)
  const inputBytes = fs.statSync(IMAGES.a).size
  await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
  await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
  const attachedCount = await page.locator(ATTACHED_CHIP('synth-a.png')).count()
  const { before, beforeCalls } = await h.submitMessage('Describe and remember this image.')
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
    (record) => record.stream && record.has_tool_schema,
  ).length
  await h.submitMessage('Continue explaining the image.')
  await h.waitForAnswer(beforeFollowUpCalls)
  const followUp = await h.imageRecordsSince(beforeFollowUp)
  expect(followUp.length).toBeGreaterThan(0)
  for (const record of followUp) {
    for (const image of record.images) {
      expect(image.sha256_12).not.toBe(SMALL_SHA12)
      expect(image.decoded_bytes).toBeGreaterThan(0)
    }
  }
  await h.shot('06-history-followup.png')
  fs.writeFileSync(
    path.join(LOG_DIR, 'browser-06-history.json'),
    JSON.stringify(
      {
        test_name: '06 history image follow-up reuses the sanitized copy',
        input_count: 1,
        input_bytes: inputBytes,
        attached_count: attachedCount,
        error: null,
        image_upload_requests: imageUploadRequests(),
        provider_image_requests: followUp.length,
        screenshot: '06-history-followup.png',
        conversation_url: conversationUrl,
        follow_up: followUp,
      },
      null,
      2,
    ),
    'utf-8',
  )
})

test('07 zero vision budget blocks the request', async ({ browser }) => {
  const h = await openChat(browser)
  const { page } = h
  const imageUploadRequests = trackImageUploadFrames(page)
  const inputBytes = fs.statSync(IMAGES.a).size
  const budgetResponse = await page.request.put(`${API_BASE}/api/settings/model-budget`, {
    data: { enabled: true, llm_max_calls: 0, precision: 'exact_network' },
  })
  expect(budgetResponse.ok()).toBeTruthy()

  try {
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.locator('textarea[dir="auto"]').first()).toBeVisible()
    const before = (await h.records()).length
    await page.locator('input[type="file"]').first().setInputFiles(IMAGES.a)
    await expect(page.locator(CHIP('synth-a.png')).first()).toBeVisible()
    const attachedCount = await page.locator(ATTACHED_CHIP('synth-a.png')).count()
    await h.sendForRejection('Describe this image under a zero budget.')
    const budgetText = page
      .getByRole('alert')
      .filter({ hasText: /budget|预算|exhausted/i })
      .last()
    await expect(budgetText).toBeVisible({ timeout: 120_000 })
    const budgetMessage = await budgetText.innerText()
    await h.shot('07-budget-blocked.png')
    expect(budgetMessage).toMatch(/budget|预算|exhausted/i)

    await page.waitForTimeout(SETTLE_MS)
    const imageRecords = (await h.records()).slice(before).filter((r) => r.image_part_count > 0)
    expect(imageRecords.length).toBe(0)
    fs.writeFileSync(
      path.join(LOG_DIR, 'browser-07-budget.json'),
      JSON.stringify(
        {
          test_name: '07 zero vision budget blocks the request',
          input_count: 1,
          input_bytes: inputBytes,
          attached_count: attachedCount,
          error: budgetMessage,
          image_upload_requests: imageUploadRequests(),
          provider_image_requests: imageRecords.length,
          screenshot: '07-budget-blocked.png',
        },
        null,
        2,
      ),
      'utf-8',
    )
  } finally {
    await page.request.put(`${API_BASE}/api/settings/model-budget`, {
      data: { enabled: false, llm_max_calls: null, precision: 'exact_network' },
    })
  }
})
